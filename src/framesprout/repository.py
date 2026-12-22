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


def isolated(data, options, folder, base_data=b""):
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
        proc.communicate(payload + data + base_data, timeout=120 if options.get("audit") else 90)
    except subprocess.TimeoutExpired as exc:
        raise Problem("分析超时，请用 --entry 缩小范围或加 --no-history 跳过历史。") from exc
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
            progress("正在检查本地 ZIP")
            result["repo"] = "本地 ZIP"
            data = archive_bytes(root, args.archive)
            if args.base_archive:
                base_data = archive_bytes(root, args.base_archive)
        else:
            repo, url = github_url(args.address, args.ref)
            result["repo"] = repo
            base_url = github_url(args.address, args.base_ref)[1] if args.base_ref else None
            progress(f"正在下载 {repo} 的公开快照")
            data = download(url)
            if base_url:
                progress("正在下载指定的对照版本")
                base_data = download(base_url)
                options["base_ref"] = args.base_ref
            elif args.mode == "replay" and not args.no_history:
                options["history_repo"] = repo
        folder = run_dir(root)
        result["run"] = folder.relative_to(root).as_posix()
        progress("正在查找脚本和 Notebook、检查输入并处理示例")
        result.update(isolated(data, options, folder, base_data))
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
