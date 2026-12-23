"""Offline acceptance observer for a locally built FrameSprout EXE (not part of the EXE)."""

import argparse
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path


def now():
    return datetime.now(UTC).isoformat()


def receipt(path, data):
    # Independent, create-only files: an interrupted validator cannot replace the target's exit.
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=True, indent=2, allow_nan=False)
        file.flush()
        os.fsync(file.fileno())


def object_json(path, limit=32_000_000):
    try:
        with path.open("rb") as file:
            data = file.read(limit + 1)
        if len(data) <= limit:
            obj = json.loads(data.decode("utf-8"))
            if isinstance(obj, dict):
                return obj
    except (OSError, ValueError, RecursionError):
        pass
    return None


def artifacts(dest, *, watch_audit=False):
    folders = [p for p in (dest / ".framesprout" / "runs").glob("*") if p.is_dir()]
    result = {"run_count": len(folders)}
    if len(folders) != 1:
        return result, None
    folder = folders[0]
    names = ("checkpoint.json", "analysis.json", "worker.log", "run.log", "report.json", "report.html")
    result["files"] = [name for name in names if (folder / name).is_file()]
    result["entry_reports"] = sum(1 for _ in folder.glob("case-*/report.json"))
    if "checkpoint.json" in result["files"]:
        cp = (object_json(folder / "checkpoint.json", 8_000_000) or {}).get("checkpoint")
        if isinstance(cp, dict):
            result["checkpoint"] = {k: cp[k] for k in ("stage", "completed", "total") if k in cp}
    if watch_audit:
        # Only directory names. A visible group is not a completed finding.
        try:
            with os.scandir(folder / "evidence") as listing:
                groups = sorted(
                    e.name
                    for e in listing
                    if len(e.name) == 2
                    and e.name.isascii()
                    and e.name.isdecimal()
                    and 1 <= int(e.name) <= 32
                    and e.is_dir(follow_symlinks=False)
                )
        except FileNotFoundError:
            groups = []
        except OSError:
            groups = None
        if groups is not None:
            result["audit_evidence"] = {
                "groups_seen": len(groups),
                "last_group": groups[-1] if groups else None,
            }
    return result, folder


def verify(dest, code, *, expect="replay", entries=None, samples=None, watch_audit=False):
    state, folder = artifacts(dest, watch_audit=watch_audit)
    files = state.get("files", [])
    issues = []
    out, err = dest / "stdout.raw", dest / "stderr.raw"
    out_size, err_size = out.stat().st_size, err.stat().st_size
    if code != (0 if expect == "replay" else 2):
        issues.append("unexpected_exit")
    if "run.log" not in files:
        issues.append("missing_run_log")
    if expect == "reject-trusted":
        try:
            with err.open("rb") as file:
                denied = file.read(65536).decode("utf-8")
        except UnicodeDecodeError:
            denied = ""
        if "--trusted" not in denied or "不接受" not in denied:
            issues.append("missing_trusted_refusal")
    else:
        data = object_json(out) if out_size else None
        if data is None:
            issues.append("invalid_stdout" if out_size else "missing_stdout")
        if "report.json" not in files:
            issues.append("missing_root_report")
        elif (saved := object_json(folder / "report.json")) is None:
            issues.append("invalid_root_report")
        elif data is not None and saved != data:
            issues.append("stdout_report_mismatch")
        if "report.html" not in files:
            issues.append("missing_html")
        if data is not None:
            if expect == "invalid-zip":
                if data.get("status") != "error" or "BadZipFile" not in str(data.get("error", "")):
                    issues.append("unexpected_report")
            else:
                if data.get("status") != "replayed":
                    issues.append("unexpected_report")
                if entries is not None and data.get("counts") != {"replayed": entries}:
                    issues.append("entry_count")
                if samples is not None and data.get("generated") != samples:
                    issues.append("sample_count")
    mei = sorted(p.name for p in (dest / "temp").glob("_MEI*"))
    if mei:
        issues.append("mei_remaining")
    return {
        "verdict": "not_verified" if issues else "verified",
        "target_returncode": code,
        "issues": issues,
        "stdout_bytes": out_size,
        "stderr_bytes": err_size,
        "artifacts": state,
        "mei_remaining": mei,
    }


def observe(command, dest, *, expect="replay", entries=None, samples=None, watch_audit=False):
    dest = dest.resolve()
    dest.mkdir()  # Deliberately refuse to reuse earlier evidence.
    temp = dest / "temp"
    temp.mkdir()
    env = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp)}
    start = time.monotonic()
    with (
        (dest / "stdout.raw").open("xb") as stdout,
        (dest / "stderr.raw").open("xb") as stderr,
        (dest / "stages.jsonl").open("x", encoding="utf-8") as stages,
    ):
        proc = subprocess.Popen(
            command,
            cwd=dest,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        receipt(dest / "started.json", {"started_utc": now(), "target_pid": proc.pid})
        prev = None
        while True:
            try:
                code = proc.wait(timeout=0.1 if watch_audit else 0.5)
                break
            except subprocess.TimeoutExpired:
                pass
            # Best-effort diagnostics only: an observation error cannot terminate the target or
            # turn an unknown code into a success. Raw process output is already in separate files.
            try:
                state, _ = artifacts(dest, watch_audit=watch_audit)
                if state != prev:
                    stages.write(
                        json.dumps({"utc": now(), "artifacts": state}, ensure_ascii=True) + "\n"
                    )
                    stages.flush()
                    prev = state
            except OSError:
                continue
        receipt(
            dest / "target-exit.json",
            {
                "ended_utc": now(),
                "target_pid": proc.pid,
                "returncode": code,
                "elapsed_seconds": round(time.monotonic() - start, 3),
            },
        )
    result = verify(
        dest, code, expect=expect, entries=entries, samples=samples, watch_audit=watch_audit
    )
    receipt(dest / "verification.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("new_directory", type=Path, help="must not already exist")
    parser.add_argument(
        "--expect", choices=("replay", "invalid-zip", "reject-trusted"), default="replay"
    )
    parser.add_argument("--entries", type=int, help="expected replayed entry count")
    parser.add_argument("--samples", type=int, help="expected number of generated samples")
    parser.add_argument(
        "--watch-audit",
        action="store_true",
        help="also sample numbered audit evidence directories (not proof of completion)",
    )
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    archive = args.archive.resolve(strict=True)
    command = [str(exe), "--archive", str(archive)]
    command += ["--trusted"] if args.expect == "reject-trusted" else ["--no-history", "--json"]
    # Accept local, operator-selected fixtures only; no repository URL or remote execution.
    result = observe(
        command,
        args.new_directory,
        expect=args.expect,
        entries=args.entries,
        samples=args.samples,
        watch_audit=args.watch_audit,
    )
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["verdict"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
