"""Public repository command and common desktop API."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from . import __version__
from .config import positive, validate_hints
from .model import AnalysisCancelled, Problem, check_cancelled, contained, dump, link, load, require
from .repo_report import STATES, html_report
from .runner import cleanup_residual, drain_stderr, environment, start_worker
from .runner import stop as stop_process
from .snapshot import MAX_BYTES, download, github_url

# Only this constant program and our installation path are passed to Python.
# Untrusted archive contents travel over stdin and never enter sys.path.
BOOT = (
    "import sys; sys.path.insert(0,sys.argv[1]); from framesprout.repo_engine import worker; worker()"
)

TIMEOUT_STANDARD = 90
TIMEOUT_AUDIT = 120
DIAGNOSTIC_LIMIT = 1024
RUN_LOG_LIMIT = 8 * 1024
CHECKPOINT_LIMIT = 8_000_000
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def add_parser(sub, *, allow_trusted=True):
    p = sub.add_parser(
        "repo",
        help="Replay public GitHub CSV examples without executing repository Python.",
        allow_abbrev=False,
    )
    p.add_argument("address", nargs="?", help="Public GitHub repository URL or owner/name.")
    p.add_argument("--archive", help="Use a local repository ZIP instead of the network.")
    p.add_argument("--ref", help="Branch, tag or commit. Defaults to HEAD.")
    history = p.add_mutually_exclusive_group()
    history.add_argument("--base-ref", help="Compare the same GitHub repository at this earlier ref.")
    history.add_argument("--base-archive", help="Compare with a second, older local ZIP.")
    history.add_argument(
        "--no-history", action="store_true", help="Skip automatic GitHub history lookup."
    )
    p.add_argument("--entry", help="Select one repository-relative script or notebook.")
    p.add_argument("--limit", type=int, default=8, help="Maximum entries to try (1-20).")
    p.add_argument("--rows", type=int, default=30)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--hints", help="Reviewed local JSON for one --entry.")
    p.add_argument("--synthetic", action="store_true", help="Simulate existing inputs as well.")
    p.add_argument("--json", action="store_true")
    p.add_argument("--open", action="store_true", help="Open the local report in the default browser.")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--scan-only", action="store_const", const="scan", dest="mode")
    group.add_argument("--generate-only", action="store_const", const="generate", dest="mode")
    if allow_trusted:
        group.add_argument(
            "--trusted",
            action="store_const",
            const="trusted",
            dest="mode",
            help="Actually run one reviewed Python entry using synthetic fixtures. Requires --entry and --ref FULL_COMMIT. NOT a sandbox.",
        )
    p.set_defaults(mode="replay")


class _ArgumentErrorParser(argparse.ArgumentParser):
    def error(self, message):
        raise Problem("命令行参数无效，请检查 --url、--archive 及受限仓库选项。")


def desktop_arguments(argv):
    """Parse the windowed executable's repository-only, non-trusted command line."""
    tokens = list(argv or ())
    if not tokens or tokens[0] not in ("--url", "--archive"):
        raise Problem("桌面命令行只支持 --url 或 --archive 的受限仓库模式。")
    if any(token == "--trusted" or token.startswith("--trusted=") for token in tokens):
        raise Problem("桌面命令行只支持受限仓库模式，不接受 --trusted。")
    if len(tokens) < 2 or tokens[1].startswith("--"):
        raise Problem("请在 --url 或 --archive 后提供仓库地址或本地 ZIP 路径。")
    if tokens[0] == "--url":
        translated = ["repo", tokens[1], *tokens[2:]]
    else:
        translated = ["repo", "--archive", tokens[1], *tokens[2:]]
    parser = _ArgumentErrorParser(prog="FrameSprout", add_help=False, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    add_parser(sub, allow_trusted=False)
    return parser.parse_args(translated)


def _frozen_context():
    """Keep only validated PyInstaller onefile reuse variables from this process."""
    if not getattr(sys, "frozen", False):
        return {}
    raw_meipass = getattr(sys, "_MEIPASS", "")
    if not raw_meipass:
        return {}
    try:
        meipass = Path(raw_meipass).resolve(strict=True)
        home_raw = os.environ.get("_PYI_APPLICATION_HOME_DIR", "")
        if not home_raw:
            return {}
        home = Path(home_raw).resolve(strict=True)
    except (OSError, RuntimeError):
        return {}
    if home != meipass or not home.is_dir():
        return {}
    context = {"_PYI_APPLICATION_HOME_DIR": str(home)}
    try:
        archive_raw = os.environ.get("_PYI_ARCHIVE_FILE", "")
        if archive_raw:
            archive = Path(archive_raw).resolve(strict=True)
            executable = Path(sys.executable).resolve(strict=True)
            if archive == executable:
                context["_PYI_ARCHIVE_FILE"] = str(executable)
    except (OSError, RuntimeError):
        pass
    raw_level = os.environ.get("_PYI_PARENT_PROCESS_LEVEL", "")
    if re.fullmatch(r"[0-9]{1,6}", raw_level):
        level = int(raw_level)
        if level <= 1000:
            context["_PYI_PARENT_PROCESS_LEVEL"] = str(max(1, level))
    return context


def _isolated_environment(folder):
    env = environment(folder / "runtime")
    env.update(_frozen_context())
    return env


def _safe_text(value, limit=600):
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text).strip()
    data = text.encode("utf-8", "ignore")
    if len(data) <= limit:
        return data.decode("utf-8", "ignore")
    return data[:limit].decode("utf-8", "ignore") + "…"


def _feed_process(proc, payload):
    try:
        if proc.stdin is not None:
            proc.stdin.write(payload)
            proc.stdin.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass


def monitor(proc, stop, exceeded, cancel=None, measurement=None):
    measurement = {} if measurement is None else measurement
    measurement.update(limit_mib=640, status="not_sampled")
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil is None:
        measurement["status"] = "unavailable"
    if psutil is None and cancel is None:
        return
    child = None
    while not stop.wait(0.12) and proc.poll() is None:
        if cancel is not None and cancel.is_set():
            break
        if psutil is None:
            continue
        try:
            if child is None:
                child = psutil.Process(proc.pid)
            rss = child.memory_info().rss
            complete = True
            for descendant in child.children(recursive=True):
                try:
                    rss += descendant.memory_info().rss
                except (psutil.Error, OSError):
                    complete = False
                    continue
            if not complete or measurement["status"] in ("unavailable", "partial"):
                measurement["status"] = "partial"
            else:
                measurement["status"] = "sampled"
            if rss > 640 * 1024**2:
                exceeded.set()
                break
        except (psutil.Error, OSError):
            measurement["status"] = (
                "partial" if measurement["status"] in ("sampled", "partial") else "unavailable"
            )
            # Measurement failure is not a cancellation signal. Keep listening.
            continue
    else:
        return
    try:
        stop_process(proc)
    except Problem:
        try:
            proc.kill()
        except OSError:
            pass


def count_from(value):
    return value if type(value) is int and value >= 0 else 0


def _valid_entry(row):
    return (
        isinstance(row, dict)
        and isinstance(row.get("entry"), str)
        and isinstance(row.get("dir"), str)
        and re.fullmatch(r"case-\d{2}", row["dir"])
        and isinstance(row.get("status"), str)
        and isinstance(row.get("inputs"), dict)
        and all(
            isinstance(v, dict) and isinstance(v.get("state"), str) and v["state"] in STATES
            for v in row["inputs"].values()
        )
        and isinstance(row.get("generated"), list)
        and all(isinstance(name, str) for name in row["generated"])
        and (not row["inputs"] or set(row["generated"]) <= row["inputs"].keys())
    )


def _preserved_report(folder):
    for name, limit in (("analysis.json", 32_000_000), ("checkpoint.json", CHECKPOINT_LIMIT)):
        path = folder / name
        if not path.is_file() or link(path):
            continue
        try:
            data = load(path, limit)
        except (Problem, OSError):
            continue
        inventory = data.get("inventory")
        entries = data.get("entries")
        if (
            not isinstance(inventory, dict)
            or not all(
                type(inventory.get(key)) is int
                for key in ("inspected", "candidates", "deferred", "unscanned", "skipped")
            )
            or not isinstance(inventory.get("unreadable"), list)
            or not isinstance(inventory.get("other_readers"), dict)
            or not isinstance(entries, list)
            or len(entries) > 20
            or not all(_valid_entry(row) for row in entries)
        ):
            continue
        result = {
            "snapshot_sha256": data.get("snapshot_sha256")
            if isinstance(data.get("snapshot_sha256"), str)
            else "",
            "commit": data.get("commit") if isinstance(data.get("commit"), str) else None,
            "inventory": inventory,
            "entries": entries,
        }
        if name == "checkpoint.json":
            result["checkpoint_warning"] = "仅恢复最近一次成功写入的进度；实际已处理的入口可能更多。"
        checkpoint = data.get("checkpoint")
        if isinstance(checkpoint, dict):
            result["checkpoint"] = {
                "completed": count_from(checkpoint.get("completed")),
                "total": count_from(checkpoint.get("total")),
                "stage": checkpoint.get("stage")
                if isinstance(checkpoint.get("stage"), str)
                else "entries",
            }
            if name == "checkpoint.json" and checkpoint.get("stage") == "audit":
                from .repo_engine import read_audit_progress

                confirmed = read_audit_progress(folder)
                if confirmed is not None:
                    result["checkpoint"]["confirmed_evidence_groups"] = confirmed
            for field in ("missing", "generated"):
                if field in checkpoint:
                    result["checkpoint"][field] = count_from(checkpoint[field])
        return result
    return {}


def _completion_message(prefix, suffix, partial):
    checkpoint = partial.get("checkpoint", {})
    completed = checkpoint.get("completed", len(partial.get("entries", [])))
    total = checkpoint.get("total", completed)
    if not total:
        return prefix + suffix
    if completed == total and checkpoint.get("stage") == "audit":
        middle = f"已保留 {completed}/{total} 个入口，数值对照未完成。"
        if (count := checkpoint.get("confirmed_evidence_groups")) is not None:
            middle += f"已确认写完至少 {count} 组审计证据。"
    else:
        middle = f"已保留 {completed}/{total} 个已完成入口。"
    return prefix + middle + suffix


def write_run_log(folder, result, steps):
    lines = [f"FrameSprout {__version__}", f"mode: {result.get('mode', '')}"]
    if result.get("repo"):
        lines.append("repo: " + _safe_text(result["repo"], 300))
    for step in steps[:32]:
        lines.append("progress: " + _safe_text(step, 400))
    lines.append(f"status: {result.get('status', 'error')}")
    if result.get("error"):
        lines.append("error: " + _safe_text(result["error"], 1200))
    resource = result.get("memory_budget", {})
    if resource.get("status") in {"partial", "unavailable", "not_sampled"}:
        lines.append("memory_budget: " + resource["status"])
    if result.get("worker_log"):
        lines.append("worker_log: " + _safe_text(result["worker_log"], 80))
    raw = ("\n".join(lines) + "\n").encode("utf-8", "ignore")
    if len(raw) > RUN_LOG_LIMIT:
        raw = raw[-RUN_LOG_LIMIT:].decode("utf-8", "ignore").encode("utf-8", "ignore")
    with (folder / "run.log").open("xb") as out:
        out.write(raw)


def isolated(data, options, folder, base_data=b"", cancel=None):
    if base_data:
        options = {**options, "base_size": len(base_data)}
    payload = json.dumps(options, ensure_ascii=False).encode("utf8") + b"\n"
    require(len(payload) <= 1_000_000, "配置文件过大。")
    command = [
        sys.executable,
        "-I",
        "-B",
        "-X",
        "utf8",
        "-c",
        BOOT,
        str(Path(__file__).resolve().parents[1]),
    ]
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--framesprout-worker"]
    check_cancelled(cancel)
    proc, job = start_worker(
        command,
        cwd=folder,
        env=_isolated_environment(folder),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=(os.name == "posix"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    stop_event, exceeded = threading.Event(), threading.Event()
    measurement = {"status": "not_sampled", "limit_mib": 640}
    watcher = threading.Thread(
        target=monitor, args=(proc, stop_event, exceeded, cancel, measurement), daemon=True
    )
    watcher.start()
    diagnostics = {"bytes": 0}
    feeder = threading.Thread(
        target=_feed_process, args=(proc, payload + data + base_data), daemon=True
    )
    reader = threading.Thread(target=drain_stderr, args=(proc.stderr, diagnostics), daemon=True)
    feeder.start()
    reader.start()
    timed_out = False
    cleanup_error = ""
    try:
        proc.wait(timeout=TIMEOUT_AUDIT if options.get("audit") else TIMEOUT_STANDARD)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        stop_event.set()
        if proc.poll() is None:
            try:
                stop_process(proc)
            except Problem as exc:
                cleanup_error = str(exc)
        if not job.close():
            try:
                cleanup_residual(proc.pid)
            except Problem as exc:
                cleanup_error = cleanup_error or str(exc)
        feeder.join(1)
        reader.join(1)
        watcher.join(1)
    cancelled = bool(cancel is not None and cancel.is_set())
    stderr_bytes = diagnostics["bytes"]
    diagnostic = [
        "worker diagnostics",
        f"exit_code: {proc.returncode}",
        f"stderr_bytes: {stderr_bytes}",
    ]
    if "category" in diagnostics:
        diagnostic.append("category: " + diagnostics["category"])
    if reader.is_alive() or diagnostics.get("incomplete"):
        diagnostic.append("stderr_complete: false")
    log_field = {"memory_budget": measurement.copy()}
    if stderr_bytes or timed_out or exceeded.is_set() or proc.returncode:
        log_text = "\n".join(diagnostic) + "\n"
        if len(log_text.encode("utf8")) > DIAGNOSTIC_LIMIT:
            log_text = log_text.encode("utf8")[:DIAGNOSTIC_LIMIT].decode("utf8", "ignore")
        try:
            with (folder / "worker.log").open("x", encoding="utf8", newline="\n") as out:
                out.write(log_text)
            log_field["worker_log"] = "worker.log"
        except OSError:
            log_field["log_warning"] = "无法写入 worker.log。"
    failure = None
    if cancelled:
        failure = ("分析已取消，", "请重新运行。")
    elif timed_out:
        failure = (
            "分析超时，",
            "请用 --entry 缩小范围或加 --no-history 跳过历史。",
        )
    elif exceeded.is_set():
        failure = ("分析超出内存预算，", "请只选一个入口。")
    elif proc.returncode:
        failure = ("仓库分析进程提前结束，", "可用 --entry 指定较小的脚本。")
    if failure:
        partial = _preserved_report(folder)
        message = _completion_message(
            *failure,
            partial,
        )
        return {
            **partial,
            "error": message + cleanup_error,
            **({"timed_out": True} if timed_out else {}),
            **({"cancelled": True} if cancelled else {}),
            **log_field,
        }
    if cleanup_error:
        return {**_preserved_report(folder), "error": cleanup_error, **log_field}
    report = load(folder / "analysis.json", 32_000_000)
    try:
        checkpoint = folder / "checkpoint.json"
        if checkpoint.is_file() and not link(checkpoint):
            checkpoint.unlink()
    except OSError:
        report["checkpoint_warning"] = "完整结果已生成，临时进度文件仍在运行目录中。"
    report.update(log_field)
    return report


def summarize(result):
    entries = result.get("entries", [])
    counts = {
        s: sum(row["status"] == s for row in entries) for s in sorted({c["status"] for c in entries})
    }
    result["counts"] = counts
    result["missing"] = sum(v["state"] == "missing" for row in entries for v in row["inputs"].values())
    result["generated"] = sum(len(row["generated"]) for row in entries)
    for field in ("missing", "generated"):
        if field in result.get("checkpoint", {}):
            result[field] = result["checkpoint"][field]
    if result.get("cancelled"):
        return "cancelled", 2
    if result.get("timed_out"):
        return "timeout", 2
    if result.get("error"):
        return "error", 2
    if not entries:
        result["error"] = (
            "未发现包含 pandas CSV 读取的入口。请检查其他数据格式、未扫描文件或手动指定 --entry。"
        )
        return "no_entry", 2
    ok = {"scan": "scanned", "generate": "generated", "replay": "replayed", "trusted": "passed"}[
        result["mode"]
    ]
    limited = any(result["inventory"].get(k) for k in ("deferred", "unscanned", "unreadable"))
    if counts.get(ok) == len(entries) and not limited:
        return ok, 0
    if counts.get(ok) or "partial" in counts or "failed" in counts:
        return ("failed" if set(counts) == {"failed"} else "partial"), 1
    return "needs_input", 2


def archive_bytes(root, filename):
    p = Path(filename)
    if not p.is_absolute():
        p = root / p
    require(
        p.suffix.lower() == ".zip" and p.is_file() and 0 < p.stat().st_size <= MAX_BYTES,
        "请选择本地仓库 ZIP（最大 40 MiB）。",
    )
    with p.open("rb") as src:
        data = src.read(MAX_BYTES + 1)
    require(0 < len(data) <= MAX_BYTES, "ZIP 大小无效。")
    return data


def run_repository(args, root, progress=lambda text: None, cancel=None):
    from .cli import run_dir

    steps = []

    def note(text):
        steps.append(_safe_text(text, 400))
        progress(text)

    result = {
        "version": __version__,
        "action": "repo",
        "mode": args.mode,
        "entries": [],
        "status": "error",
        "rows": args.rows,
        "seed": args.seed,
        "synthetic_only": args.synthetic,
    }
    folder = None
    try:
        check_cancelled(cancel)
        require(
            bool(args.address) ^ bool(args.archive),
            "请提供一个 GitHub 仓库地址，或用 --archive 选择 ZIP。",
        )
        require(not args.hints or args.entry, "使用 --hints 时请同时指定 --entry。")
        require(
            not (args.base_archive or args.base_ref) or args.mode == "replay",
            "版本对照仅用于受限回放。",
        )
        require(not args.base_ref or args.address, "--base-ref 需要 GitHub 仓库地址。")
        require(not args.base_archive or args.archive, "--base-archive 需要当前的 --archive。")
        base_data = b""
        options = {
            "mode": args.mode,
            "entry": args.entry,
            "limit": positive(args.limit, "limit", 20),
            "rows": positive(args.rows, "rows", 1000),
            "seed": positive(args.seed, "seed", 2**32 - 1, 0),
            "synthetic": args.synthetic,
            "audit": args.mode == "replay",
        }
        if args.mode == "trusted":
            require(
                args.address and args.entry and re.fullmatch("[a-fA-F0-9]{40}", args.ref or ""),
                "真实执行需要已审阅的公开仓库、--entry 及 --ref 完整 40 位提交号，不能对可变分支或本地 ZIP 使用。",
            )
            options["commit"] = args.ref.lower()
            options["synthetic"] = result["synthetic_only"] = True
        if args.hints:
            options["hints"] = validate_hints(load(contained(root, args.hints)))
        if args.archive:
            require(not args.ref, "本地 ZIP 无需 --ref。")
            note("正在检查本地 ZIP")
            result["repo"] = "本地 ZIP"
            check_cancelled(cancel)
            data = archive_bytes(root, args.archive)
            if args.base_archive:
                check_cancelled(cancel)
                base_data = archive_bytes(root, args.base_archive)
        else:
            repo, url = github_url(args.address, args.ref)
            result["repo"] = repo
            base_url = github_url(args.address, args.base_ref)[1] if args.base_ref else None
            note(f"正在下载 {repo} 的公开快照")
            data = download(url, cancel) if cancel is not None else download(url)
            if base_url:
                check_cancelled(cancel)
                note("正在下载指定的对照版本")
                base_data = download(base_url, cancel) if cancel is not None else download(base_url)
                options["base_ref"] = args.base_ref
            elif args.mode == "replay" and not args.no_history:
                options["history_repo"] = repo
        check_cancelled(cancel)
        folder = run_dir(root)
        result["run"] = folder.relative_to(root).as_posix()
        note("正在查找脚本和 Notebook、检查输入并处理示例")
        result.update(isolated(data, options, folder, base_data, cancel))
        result["status"], code = summarize(result)
    except AnalysisCancelled as exc:
        result.update(status="cancelled", error=str(exc), cancelled=True)
        code = 2
    except (Problem, OSError, ValueError, RecursionError) as exc:
        result["error"] = (
            str(exc)
            if isinstance(exc, Problem)
            else f"{type(exc).__name__} · 无法读取仓库或写入本地目录。"
        )
        code = 2
    if folder:
        try:
            write_run_log(folder, result, steps)
            result["log"] = "run.log"
        except (OSError, ValueError):
            result["log_warning"] = "无法写入 run.log。"
        try:
            dump(folder / "report.json", result)
            with (folder / "report.html").open("x", encoding="utf8") as out:
                out.write(html_report(result))
        except (OSError, ValueError, RecursionError):
            result.update(status="error", error="无法保存完整报告。")
            return result, 2
    return result, code


def open_report(path):
    import webbrowser

    if os.name == "nt":
        os.startfile(str(path.resolve()))
    else:
        webbrowser.open(path.resolve().as_uri())


def audit_lines(result):
    audit = result.get("audit")
    if not isinstance(audit, dict):
        return []
    labels = {
        "review": "待复核",
        "changed": "观察到数值变化",
        "checked": "本轮未见差异",
        "unverified": "未完成",
    }
    roles = {"current": "同版变化", "shared": "多入口对照", "version": "两版对照"}
    kinds = {
        "normal": "正常输入",
        "duplicate": "重复记录",
        "null": "空值",
        "unmatched": "无法关联",
        "boundary": "筛选边界",
        "near": "边界附近",
        "outlier": "范围外的值",
        "reviewed": "指定样例",
    }

    def rows(key):
        value = audit.get(key)
        return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []

    findings = rows("findings")
    comparisons = rows("comparisons")
    checks = rows("checks")
    try:
        observed = int(audit.get("changes", 0) or 0)
    except (TypeError, ValueError):
        observed = 0
    if not observed:
        for check in checks:
            try:
                observed += int(check.get("changed", 0) or 0)
            except (TypeError, ValueError):
                pass
    lines = [
        f"数值对照 {labels.get(audit.get('status'), str(audit.get('status', '')))}"
        f" · 探测 {audit.get('attempts', 0)} 次 · 待复核 {len(findings)} 处"
        f" · 当前入口 {len(checks)} 个 · 变化扰动 {observed} 次"
    ]
    history = audit.get("history")
    if isinstance(history, dict) and history:
        hlabels = {"selected": "已选定旧版", "unavailable": "未取得历史对照"}
        text = hlabels.get(history.get("status"), str(history.get("status", "历史对照")))
        for key, title in (("entry", "入口"), ("base", "旧版"), ("reason", "说明")):
            if history.get(key):
                value = str(history[key])
                if key == "base":
                    value = value[:12]
                text += f" · {title} {value}"
        lines.append("  " + text)
    for row in comparisons:
        role = roles.get(row.get("role"), str(row.get("role", "对照")))
        left, right = row.get("left", ""), row.get("right", "")
        arrow = f" {left} → {right}" if right else f" {left}"
        status = {
            "different": "待复核",
            "same": "未见差异",
            "unverified": "未验证",
        }.get(row.get("status"), str(row.get("status", "")))
        detail = f"已比较 {row.get('tested', 0)} 项"
        if row.get("unverified"):
            detail += f"，未验证 {row['unverified']} 项"
        if row.get("reason"):
            detail += " · " + str(row["reason"])
        lines.append(f"  {status} · {role}{arrow} · {detail}")
    for number, item in enumerate(findings, 1):
        change = item.get("change") if isinstance(item.get("change"), dict) else {}
        raw_kind = str(change.get("kind", "输入变化"))
        parts = [kinds.get(raw_kind, raw_kind)]
        if change.get("file"):
            where = str(change["file"])
            if change.get("column"):
                where += "." + str(change["column"])
            parts.append(where)
        full = item.get("full") if isinstance(item.get("full"), dict) else {}
        metric = item.get("metric") or full.get("metric")
        if metric:
            parts.append("输出 " + str(metric))
        role = roles.get(item.get("role"), str(item.get("role", "对照")))
        lines.append(
            f"  待复核 #{number} · {role} · {item.get('entry', '')}"
            + (f" → {item['other']}" if item.get("other") else "")
            + " · "
            + " · ".join(parts)
        )
    return lines


def command(args, root):
    result, code = run_repository(args, root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    else:
        print(f"FrameSprout {__version__}  ·  {result['status'].upper()}  ·  {result.get('repo', '')}")
        if args.mode == "trusted":
            print("真实执行需要显式授权；工作副本没有安全沙箱能力。")
        else:
            print("受限模式，不导入仓库代码。模拟数据仅用于测试。")
        if result.get("commit"):
            print("Commit", result["commit"])
        if "inventory" in result:
            n = result["inventory"]
            print(
                f"检查 {n['inspected']} 个文件，发现 {n['candidates']} 个候选，"
                f"缺少 {result['missing']} 份输入，生成 {result['generated']} 份样本。"
            )
            if args.mode == "replay":
                print(
                    f"通过 {result['counts'].get('replayed', 0)} 个入口，部分完成 {result['counts'].get('partial', 0)} 个，另有 {n['deferred']} 个候选待处理。"
                )
        for item in result["entries"]:
            print(" ", item["status"].upper(), item["entry"])
            for key, row in item["inputs"].items():
                print("    ", row["state"], key)
            for check in item.get("checks", []):
                print("    ", check["name"], check["rows"], "rows")
            if item.get("error"):
                print("    ", item.get("at", ""), item["error"])
        for line in audit_lines(result):
            print(line)
        if result.get("error"):
            print("  !", result["error"])
        if result.get("run"):
            print(f"  Review: {result['run']}/report.html")
    if args.open and result.get("run"):
        path = root / result["run"] / "report.html"
        if path.is_file():
            open_report(path)
    return code
