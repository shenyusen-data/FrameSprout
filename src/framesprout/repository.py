"""Public repository command and common desktop API."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from . import __version__
from .config import positive, validate_hints
from .model import Problem, contained, dump, load, require
from .repo_report import html_report
from .runner import environment
from .snapshot import MAX_BYTES, download, github_url

# Only this constant program and our installation path are passed to Python.
# Untrusted archive contents travel over stdin and never enter sys.path.
BOOT = (
    "import sys; sys.path.insert(0,sys.argv[1]); from framesprout.repo_engine import worker; worker()"
)


def add_parser(sub):
    p = sub.add_parser(
        "repo", help="Replay public GitHub CSV examples without executing repository Python."
    )
    p.add_argument("address", nargs="?", help="Public GitHub repository URL or owner/name.")
    p.add_argument("--archive", help="Use a local repository ZIP instead of the network.")
    p.add_argument("--ref", help="Branch, tag or commit. Defaults to HEAD.")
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
    group.add_argument(
        "--trusted",
        action="store_const",
        const="trusted",
        dest="mode",
        help="Actually run one reviewed Python entry using synthetic fixtures. Requires --entry and --ref FULL_COMMIT. NOT a sandbox.",
    )
    p.set_defaults(mode="replay")


def monitor(proc, stop, exceeded):
    try:
        import psutil

        child = psutil.Process(proc.pid)
    except ImportError:
        return
    except Exception:
        return
    try:
        while not stop.wait(0.12) and proc.poll() is None:
            if child.memory_info().rss > 640 * 1024**2:
                exceeded.set()
                proc.kill()
                return
    except (psutil.Error, OSError):
        return


def isolated(data, options, folder):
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
    proc = subprocess.Popen(
        command,
        cwd=folder,
        env=environment(folder / "runtime"),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    stop, exceeded = threading.Event(), threading.Event()
    watcher = threading.Thread(target=monitor, args=(proc, stop, exceeded), daemon=True)
    watcher.start()
    try:
        proc.communicate(payload + data, timeout=90)
    except subprocess.TimeoutExpired as exc:
        raise Problem("分析超过 90 秒，请用 --entry 缩小范围。") from exc
    finally:
        stop.set()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        watcher.join(1)
    require(not exceeded.is_set(), "分析超出内存预算，请只选一个入口。")
    require(proc.returncode == 0, "仓库分析进程提前结束。可用 --entry 指定较小的脚本。")
    return load(folder / "analysis.json", 32_000_000)


def summarize(result):
    entries = result.get("entries", [])
    counts = {
        s: sum(row["status"] == s for row in entries) for s in sorted({c["status"] for c in entries})
    }
    result["counts"] = counts
    result["missing"] = sum(v["state"] == "missing" for row in entries for v in row["inputs"].values())
    result["generated"] = sum(len(row["generated"]) for row in entries)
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


def run_repository(args, root, progress=lambda text: None):
    from .cli import run_dir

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
        require(
            bool(args.address) ^ bool(args.archive),
            "请提供一个 GitHub 仓库地址，或用 --archive 选择 ZIP。",
        )
        require(not args.hints or args.entry, "使用 --hints 时请同时指定 --entry。")
        options = {
            "mode": args.mode,
            "entry": args.entry,
            "limit": positive(args.limit, "limit", 20),
            "rows": positive(args.rows, "rows", 1000),
            "seed": positive(args.seed, "seed", 2**32 - 1, 0),
            "synthetic": args.synthetic,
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
            p = Path(args.archive)
            if not p.is_absolute():
                p = root / p
            require(
                p.suffix.lower() == ".zip" and p.is_file() and p.stat().st_size <= MAX_BYTES,
                "请选择本地仓库 ZIP（最大 40 MiB）。",
            )
            progress("正在检查本地 ZIP")
            result["repo"] = "本地 ZIP"
            data = p.read_bytes()
        else:
            repo, url = github_url(args.address, args.ref)
            result["repo"] = repo
            progress(f"正在下载 {repo} 的公开快照")
            data = download(url)
        folder = run_dir(root)
        result["run"] = folder.relative_to(root).as_posix()
        progress("正在查找脚本和 Notebook、检查输入并处理示例")
        result.update(isolated(data, options, folder))
        result["status"], code = summarize(result)
    except (Problem, OSError, ValueError, RecursionError) as exc:
        result["error"] = (
            str(exc)
            if isinstance(exc, Problem)
            else f"{type(exc).__name__} · 无法读取仓库或写入本地目录。"
        )
        code = 2
    if folder:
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


def command(args, root):
    result, code = run_repository(args, root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    else:
        print(f"FrameSprout {__version__}  ·  {result['status'].upper()}  ·  {result.get('repo', '')}")
        if args.mode == "trusted":
            print("已选择真实执行。工作副本没有安全沙箱能力。")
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
        for item in result["entries"]:
            print(" ", item["status"].upper(), item["entry"])
            for key, row in item["inputs"].items():
                print("    ", row["state"], key)
            for check in item.get("checks", []):
                print("    ", check["name"], check["rows"], "rows")
            if item.get("error"):
                print("    ", item.get("at", ""), item["error"])
        if result.get("error"):
            print("  !", result["error"])
        if result.get("run"):
            print(f"  Review: {result['run']}/report.html")
    if args.open and result.get("run"):
        path = root / result["run"] / "report.html"
        if path.is_file():
            open_report(path)
    return code
