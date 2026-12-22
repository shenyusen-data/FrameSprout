"""Trusted smoke tests in a fresh, data-free working copy. This is NOT a security sandbox."""

from __future__ import annotations

import csv
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from .model import Analysis, contained, dump, link, load, require


def environment(folder: Path):
    essentials = {
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "PATH",
        "SYSTEMDRIVE",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in essentials}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    for key in (
        "HOME",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "IPYTHONDIR",
        "JUPYTER_CONFIG_DIR",
        "JUPYTER_RUNTIME_DIR",
        "JUPYTER_DATA_DIR",
        "MPLCONFIGDIR",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
    ):
        sub = folder / key.lower()
        sub.mkdir(exist_ok=True, parents=True)
        env[key] = str(sub)
    env.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        MPLBACKEND="Agg",
        FRAME_SPROUT_SYNTHETIC="1",
        JUPYTER_PLATFORM_DIRS="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    return env


def stop(proc):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        try:
            import psutil
        except ImportError:
            proc.kill()
        else:
            try:
                children = psutil.Process(proc.pid).children(recursive=True)
            except psutil.NoSuchProcess:
                children = []
            for c in children:
                try:
                    c.kill()
                except psutil.NoSuchProcess:
                    pass
            proc.kill()
    proc.wait()


def table_meta(path: Path):
    if not path.is_file() or link(path):
        return None
    require(path.stat().st_size <= 32 * 1024 * 1024, "CSV output exceeds the 32 MiB inspection limit.")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        cols = next(reader, [])
        n = 0
        for row in reader:
            if not row:
                continue
            require(len(row) == len(cols), "Output CSV has inconsistent field counts.")
            n += 1
    return {"rows": n, "columns": cols}


def verify(observed, model, expect, work):
    reads = set(observed.get("reads", []))
    missing = sorted(set(model.sources) - reads)
    unexpected = reads - set(model.sources) - set(model.outputs)
    checks = []
    if missing or unexpected:
        checks.append(
            {
                "name": "input coverage",
                "passed": False,
                "message": ("CSV not read: " + ", ".join(missing))
                if missing
                else "Unexpected CSV read in the working copy.",
            }
        )
    else:
        checks.append({"name": "input coverage", "passed": True, "count": len(model.sources)})
    if not expect:
        checks.append(
            {
                "name": "output",
                "passed": False,
                "message": "Add an expect rule for a DataFrame, Series or generated CSV.",
            }
        )
    variables = observed.get("variables", {})
    for rule in expect:
        if "variable" in rule:
            name = rule["variable"]
            meta = variables.get(name)
        else:
            name = rule["file"]
            require(
                name.casefold() not in {s.casefold() for s in model.sources},
                "Cannot validate a generated input as an output file.",
            )
            meta = table_meta(contained(work, name))
        item = {"name": name, "passed": False}
        if not meta:
            item["message"] = "Expected output is absent or is not a DataFrame, Series or CSV."
        else:
            missing = sorted(set(rule.get("columns", [])) - set(meta["columns"]))
            item["rows"] = meta["rows"]
            item["column_count"] = len(meta["columns"])
            if meta["rows"] < rule.get("min_rows", 1):
                item["message"] = (
                    f"Expected at least {rule.get('min_rows', 1)} rows, found {meta['rows']}."
                )
            elif missing:
                item["message"] = "Missing output columns: " + ", ".join(missing)
            else:
                item["passed"] = True
        checks.append(item)
    return checks


def run(
    root: Path, folder: Path, model: Analysis, expect, timeout: int, include: list[str], *, capture=None
):
    work = folder / "project"
    work.mkdir()
    for key in dict.fromkeys([model.entry, *include]):
        src = contained(root, key)
        dst = contained(work, key)
        require(
            src.is_file() and src.stat().st_size <= 20_000_000,
            "Each included file must be under 20 MB.",
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    for key in model.sources:
        dst = contained(work, key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        require(not dst.exists(), "Input path conflicts with a staged file.")
        shutil.copyfile(contained(folder / "samples", key), dst)
    job = {
        "entry": model.entry,
        "timeout": timeout,
        "names": [r["variable"] for r in expect if "variable" in r],
    }
    if capture is not None:
        job["capture"] = capture
    dump(folder / "job.json", job)
    env = environment(folder / "runtime")
    worker = Path(__file__).with_name("_worker.py").resolve()
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(worker), str(folder)]
    start = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=(os.name == "posix"),
    )
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop(proc)
        return {"passed": False, "error": "TimeoutExpired", "timeout": timeout}
    except KeyboardInterrupt:
        stop(proc)
        raise
    duration = round(time.monotonic() - start, 3)
    if proc.returncode or not (folder / "observed.json").is_file():
        error = (
            load(folder / "failure.json")
            if (folder / "failure.json").is_file()
            else {"error": "RunnerStopped"}
        )
        return {"passed": False, "elapsed_s": duration, "return_code": proc.returncode, **error}
    obs = load(folder / "observed.json", 4_000_000)
    checks = verify(obs, model, expect, work)
    values = {}
    if capture is not None and all(c["passed"] for c in checks):
        import io

        import pandas as pd

        from .values import freeze

        for rule in expect:
            if "file" in rule:
                path = contained(work, rule["file"])
                require(path.stat().st_size <= 2_000_000, "Result CSV exceeds the snapshot limit.")
                values["file:" + rule["file"]] = freeze(
                    pd.read_csv(io.BytesIO(path.read_bytes()), nrows=2001), **capture
                )
            else:
                name = rule["variable"]
                values["variable:" + name] = obs["tables"][name]
    return {
        **({"tables": values} if capture is not None else {}),
        "passed": all(c["passed"] for c in checks),
        "elapsed_s": duration,
        "checks": checks,
        "merge_rows": obs.get("merge_rows", []),
    }
