"""The repository root is always the directory from which FrameSprout is invoked."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .analyze import analyze
from .config import (
    approve,
    checked_includes,
    compare,
    positive,
    read_contract,
    source_hashes,
    validate_hints,
)
from .generate import save_samples, synthesize
from .model import Problem, contained, dump, existing_run, link, load, relpath, require
from .report import write_reports
from .runner import run


def parser():
    p = argparse.ArgumentParser(
        prog="framesprout",
        description="Grow deterministic example CSV files from pandas code.",
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = p.add_subparsers(dest="action", required=True)
    for action, desc in (
        ("scan", "Infer columns and constraints without running the project."),
        ("generate", "Also write synthetic CSVs. No project execution."),
        ("check", "Run one explicitly trusted entry in an independent working copy."),
    ):
        a = sub.add_parser(action, help=desc, allow_abbrev=False)
        a.add_argument(
            "entry", nargs="?", help="Relative .py or .ipynb path. Omit if a contract selects it."
        )
        a.add_argument("--hints", help="Relative path to a reviewed declarative JSON hint file.")
        a.add_argument("--rows", type=int, help="Rows per input, 1–10000 (default 30).")
        a.add_argument("--seed", type=int, help="Nonnegative 32-bit seed (default 42).")
        a.add_argument("--json", action="store_true", help="Print a machine-readable summary.")
        group = a.add_mutually_exclusive_group()
        group.add_argument(
            "--frozen", action="store_true", help="Require the approved framesprout.json, as in CI."
        )
        group.add_argument(
            "--draft", action="store_true", help="Explore changes without using the saved contract."
        )
        if action == "check":
            a.add_argument(
                "--trusted",
                action="store_true",
                help="Execute reviewed local code. The copy is NOT a security sandbox.",
            )
            a.add_argument(
                "--timeout", type=int, default=120, help="Total run timeout in seconds (1–3600)."
            )
            a.add_argument(
                "--include",
                action="append",
                default=[],
                help="Also stage this relative .py helper (repeatable).",
            )
    from .regression import add_parsers
    from .repository import add_parser

    add_parser(sub)
    add_parsers(sub)
    a = sub.add_parser(
        "accept",
        help="Create a new contract from a verified run, never replace one.",
        allow_abbrev=False,
    )
    a.add_argument("run", help="Path to a passed run under .framesprout/runs/.")
    a.add_argument("--json", action="store_true")
    return p


def run_dir(root):
    folder = root
    for name in (".framesprout", "runs"):
        folder = folder / name
        require(not link(folder), "The results directory cannot be a link or junction.")
        folder.mkdir(exist_ok=True)
        require(folder.resolve().is_relative_to(root), "Results must be inside this project.")
    return Path(tempfile.mkdtemp(dir=folder, prefix=datetime.now(UTC).strftime("%Y%m%d-%H%M%S-")))


def analyze_run(args, root, folder, result):
    contract = root / "framesprout.json"
    cfg = None
    if not args.draft and contract.exists():
        cfg = read_contract(contract)
    require(not args.frozen or cfg, "--frozen needs an approved framesprout.json in this directory.")
    include = checked_includes(getattr(args, "include", []))
    if cfg:
        require(
            not args.hints and args.rows is None and args.seed is None and not include,
            "A contract fixes hints, seed, rows and helpers. Use --draft to explore changes.",
        )
        include = checked_includes(cfg.get("include", []))
    entry = args.entry or (cfg or {}).get("entry")
    require(entry, "Specify a relative .py or .ipynb entry path.")
    entry = relpath(entry, (".py", ".ipynb"))
    require(
        not cfg or entry == cfg["entry"], "Entry differs from the contract. Use --draft to explore."
    )
    path = contained(root, entry)
    require(path.is_file(), "Entry not found. Run from the project root with a relative path.")
    hints = (cfg or {}).get("hints", {})
    if args.hints:
        hints = validate_hints(load(contained(root, args.hints)))
    rows = positive(cfg["rows"] if cfg else args.rows if args.rows is not None else 30, "rows", 10000)
    seed = positive(
        cfg["seed"] if cfg else args.seed if args.seed is not None else 42, "seed", 2**32 - 1, 0
    )
    model = analyze(path, entry, hints, include=include)
    expect = cfg["expect"] if cfg else hints.get("expect", model.default_expect())
    schema = model.schema()
    result.update(
        entry=entry,
        approved=bool(cfg),
        inputs=len(model.sources),
        columns=sum(len(s.cols) for s in model.sources.values()),
        joins=len(model.joins),
        filters=len(model.filters),
        rows=rows,
        seed=seed,
        issues=model.issues,
        evidence=model.evidence(),
        expect=expect,
    )
    proposed = {
        "version": 1,
        "entry": entry,
        "schema": schema,
        "seed": seed,
        "rows": rows,
        "hints": hints,
        "include": include,
        "expect": expect,
    }
    dump(folder / "contract.proposed.json", proposed)
    result["contract_sha256"] = hashlib.sha256(
        (folder / "contract.proposed.json").read_bytes()
    ).hexdigest()
    if cfg:
        diff = compare(cfg["schema"], schema)
        if diff:
            (folder / "schema.diff").write_text(diff, encoding="utf-8")
            result.update(
                status="drift",
                error="Input or output schema changed. Review schema.diff before regenerating.",
            )
            return 1
    if model.blocked:
        result.update(
            status="needs_input", error="Resolve the highlighted questions before generating samples."
        )
        return 2
    if args.action == "scan":
        result["status"] = "scanned"
        return 0
    try:
        frames = synthesize(model, rows, seed)
        save_samples(folder / "samples", model, frames)
    except (Problem, UnicodeError) as exc:
        result.update(
            status="needs_input",
            error=str(exc)
            if isinstance(exc, Problem)
            else "A sample cannot use the requested encoding.",
        )
        return 2
    result["generated"] = sorted(frames)
    (folder / "samples" / "SYNTHETIC.md").write_text(
        f"# Synthetic data generated by FrameSprout\n\nEach input contains {rows} simulated rows. Seed {seed}. "
        "For testing code only. These records cannot establish real findings.\n\n"
        "虚构样本，仅用于测试程序。请勿将运行结果当作原始分析结论。\n",
        encoding="utf-8",
    )
    from .generate import accepts

    result["coverage"] = [
        {
            "file": f["file"],
            "column": f["column"],
            "at": f["at"],
            "matched": sum(accepts(v, f) for v in frames[f["file"]][f["column"]]),
            "total": rows,
        }
        for f in model.filters
    ]
    if args.action == "generate":
        result["status"] = "generated"
        return 0
    require(expect, "No verifiable output. Add an expect rule or print a DataFrame/Series.")
    require(
        not any(h.casefold() == entry.casefold() for h in include), "Do not include the entry twice."
    )
    result["source_sha256"] = source_hashes(root, proposed)
    result["execution"] = run(
        root, folder, model, expect, positive(args.timeout, "timeout", 3600), include
    )
    if result["execution"].get("unverified") or result["execution"].get("cleanup_incomplete"):
        result["status"] = "unverified"
        return 2
    result["status"] = "passed" if result["execution"]["passed"] else "failed"
    return 0 if result["status"] == "passed" else 1


def display(result, as_json):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return
    print(f"FrameSprout {__version__}  |  {result['status'].upper()}")
    if "entry" in result:
        print(
            f"  {result['entry']}  |  CSV: {result['inputs']}   Fields: {result['columns']}   "
            f"Key pairs: {result['joins']}   Filters: {result['filters']}"
        )
    if "generated" in result:
        print(f"  SYNTHETIC  {result['rows']} rows per input  |  seed {result['seed']}")
        for name in result["generated"]:
            print("  + samples/" + name)
    for c in result.get("coverage", []):
        print(f"  Match: {c['file']}  {c['column']}  {c['matched']}/{c['total']}  ({c['at']})")
    for item in result.get("issues", [])[:10]:
        print(f"  {item['level']}  {item['at']}  {item['message']}")
    if len(result.get("issues", [])) > 10:
        print("  See report.html for all diagnostics.")
    if result.get("error"):
        print(f"  ! {result['error']}")
    ex = result.get("execution", {})
    if ex.get("error"):
        print(
            "  !",
            ex["error"],
            " ".join(
                f"{k}={ex[k]}"
                for k in ("cell", "line", "column", "module", "timeout", "return_code")
                if ex.get(k)
            ),
        )
        if ex["error"] == "ModuleNotFoundError":
            print("  Check project dependencies and FrameSprout's runner or notebook extra.")
    for item in ex.get("checks", []):
        msg = item.get("message", str(item.get("rows", "")) + (" rows" if "rows" in item else ""))
        print("  " + ("PASS" if item["passed"] else "FAIL") + f"  {item['name']}  {msg}")
    if result.get("run"):
        print(f"  Review: {result['run']}/report.html")
        if result["status"] == "passed" and not result["approved"]:
            print(f"  To save after review: framesprout accept {result['run']}")
    if result["status"] == "accepted":
        print("  Created framesprout.json. Use check --trusted --frozen to verify it.")


def configure_output(args):
    if hasattr(sys.stdout, "reconfigure"):
        if getattr(args, "json", False):
            sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
        else:
            sys.stdout.reconfigure(errors="backslashreplace")


def main(argv=None):
    from .snapshot import SLUG

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and (
        argv[0].startswith("https://")
        or (
            SLUG.fullmatch(argv[0])
            and not argv[0].lower().endswith((".py", ".ipynb"))
            and not Path(argv[0]).exists()
        )
    ):
        argv.insert(0, "repo")
    args = parser().parse_args(argv)
    configure_output(args)
    root = Path.cwd().resolve()
    if args.action in ("record", "pin", "verify"):
        from .regression import command as regression_command

        return regression_command(args, root)
    if args.action == "repo":
        from .repository import command

        return command(args, root)
    result = {
        "tool": "framesprout",
        "version": __version__,
        "synthetic": True,
        "status": "error",
        "action": args.action,
    }
    folder = None
    code = 2
    try:
        if args.action == "accept":
            folder_to_approve = existing_run(root, args.run, "check")
            approve(folder_to_approve, root / "framesprout.json")
            result["status"] = "accepted"
            code = 0
        else:
            if args.action == "check":
                if not args.trusted:
                    result["reason"] = "authorization_required"
                require(
                    args.trusted,
                    "check runs project code. Use --trusted only after review, or use scan/generate.",
                )
            folder = run_dir(root)
            result["run"] = folder.relative_to(root).as_posix()
            code = analyze_run(args, root, folder, result)
    except Problem as exc:
        result["error"] = str(exc)
    except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError, csv.Error) as exc:
        result["error"] = f"{type(exc).__name__}: check file access, size and encoding."
    if folder:
        try:
            write_reports(folder, result)
        except (OSError, ValueError, Problem, RecursionError):
            result.update(status="error", error="Could not save all run reports.")
            code = 2
    display(result, args.json)
    return code
