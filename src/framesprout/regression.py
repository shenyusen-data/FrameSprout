"""Prepare, review and rerun value-based tests for explicitly trusted local code."""

from __future__ import annotations

import codecs
import json
import math
import re
import sys
from importlib.metadata import PackageNotFoundError, version
from itertools import islice

from . import __version__
from .analyze import analyze
from .config import (
    check_expect,
    checked_includes,
    compare,
    names,
    positive,
    source_hashes,
    validate_hints,
)
from .generate import synthesize
from .model import Problem, contained, dump, existing_run, link, load, relpath, require
from .runner import run
from .scenarios import Change, buffers, cases, digest, fingerprints, read_inputs, save_bytes
from .values import compare_tables, validate

SUITE = "framesprout.cases.json"
BUDGET = 12_000_000


class Difference(Exception):
    """The reviewed program ran, but its result no longer satisfies the saved shape."""


class MinimumRows(Difference):
    """All stable failed checks report only too few rows, never a missing output or column."""


def add_parsers(sub):
    record = sub.add_parser(
        "record",
        help="Stage candidate value tests for a reviewed local script or notebook.",
        allow_abbrev=False,
    )
    record.add_argument("entry")
    record.add_argument("--hints")
    record.add_argument(
        "--exclude-min-rows-perturbations",
        action="store_true",
        help="Record only: report and exclude generated perturbations that fail only min_rows. "
        "Normal and reviewed inputs must still pass; no approved rule is weakened.",
    )
    record.add_argument("--include", action="append", default=[])
    record.add_argument("--seed", type=int, default=42)
    record.add_argument("--rows", type=int, default=30)
    record.add_argument("--cases", type=int, default=5, help="Up to 20 cases, including the control.")
    record.add_argument(
        "--samples", help="Use one reviewed synthetic CSV directory, e.g. a reduced example."
    )
    record.add_argument(
        "--key", action="append", default=[], help="Result grouping column, repeatable."
    )
    record.add_argument(
        "--ordered", action="store_true", help="Treat row order as significant, e.g. a ranking."
    )
    record.add_argument("--atol", type=float, default=0.0, help="Absolute numeric tolerance.")
    pin = sub.add_parser(
        "pin",
        help="Save selected results and exact inputs after review. Never overwrites.",
        allow_abbrev=False,
    )
    pin.add_argument("run", help="A record run under .framesprout/runs/.")
    pin.add_argument(
        "--case", action="append", default=[], help="Select a case ID. Default: all stable cases."
    )
    verify = sub.add_parser(
        "verify",
        help="Repeat every approved value test and compare complete small outputs.",
        allow_abbrev=False,
    )
    for cmd in (pin, verify):
        cmd.add_argument("--suite", default=SUITE)
    for cmd in (record, verify):
        cmd.add_argument(
            "--trusted", action="store_true", help="Required. Runs local code with host permissions."
        )
        cmd.add_argument("--timeout", type=int, default=60, help="Time limit per execution.")
    for cmd in (record, pin, verify):
        cmd.add_argument("--json", action="store_true")


def environment_info():
    result = {"python": sys.version.split()[0], "framesprout": __version__}
    for package in ("pandas", "numpy", "scikit-learn", "nbclient", "ipykernel"):
        try:
            result[package] = version(package)
        except PackageNotFoundError:
            pass
    return result


def suite_path(root, name):
    return contained(root, relpath(name, (".json",)))


def validate_config(config):
    require(isinstance(config, dict) and config.get("mode") == "trusted", "Invalid test mode.")
    entry = relpath(config.get("entry"), (".py", ".ipynb"))
    require(entry == config["entry"], "Invalid entry.")
    helpers = checked_includes(config.get("include"))
    require(entry.casefold() not in {p.casefold() for p in helpers}, "Duplicate entry.")
    require(helpers == config["include"], "Use portable paths for helpers.")
    validate_hints(config.get("hints"))
    require(
        check_expect(config.get("expect")) and len(config["expect"]) <= 8, "Expected 1 to 8 outputs."
    )
    require(
        isinstance(config.get("schema"), dict) and config["schema"].get("inputs"),
        "Missing input schema.",
    )
    options = config.get("capture")
    require(
        isinstance(options, dict)
        and set(options) == {"keys", "ordered"}
        and names(options["keys"])
        and type(options["ordered"]) is bool,
        "Invalid grouping or order.",
    )
    atol = config.get("atol")
    require(
        type(atol) in (int, float) and math.isfinite(atol) and atol >= 0,
        "Use a finite, nonnegative --atol.",
    )


def check_suite(suite):
    require(
        suite.get("format") == 1
        and isinstance(suite.get("cases"), list)
        and 1 <= len(suite["cases"]) <= 20,
        "Expected 1–20 saved tests.",
    )
    config = suite.get("config")
    validate_config(config)
    source = suite.get("source")
    environment = suite.get("environment")
    require(
        isinstance(source, dict)
        and set(source) == {config["entry"], *config["include"]}
        and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in source.values()),
        "Invalid baseline source fingerprints.",
    )
    require(
        isinstance(environment, dict) and all(isinstance(v, str) for v in environment.values()),
        "Invalid baseline environment.",
    )
    outputs = {
        ("file:" + x["file"] if "file" in x else "variable:" + x["variable"]) for x in config["expect"]
    }
    seen = set()
    for case in suite["cases"]:
        require(
            isinstance(case, dict)
            and re.fullmatch(r"case-\d{2}", case.get("id", ""))
            and case["id"] not in seen,
            "Missing or duplicate case ID.",
        )
        seen.add(case["id"])
        require(
            isinstance(case.get("expected"), dict) and set(case["expected"]) == outputs,
            "Expected outputs changed.",
        )
        for label, table in case["expected"].items():
            validate(table)
            if label.startswith("file:"):
                require(
                    all(isinstance(v, str) for row in table["rows"] for v in row),
                    "CSV baseline lost field spelling. Review the output and record a new suite.",
                )
            require(
                table["ordered"] == config["capture"]["ordered"]
                and (not config["capture"]["keys"] or table["keys"] == config["capture"]["keys"]),
                "Inconsistent comparison settings.",
            )
        require(
            isinstance(case.get("change"), dict)
            and isinstance(case.get("inputs"), dict)
            and set(case["inputs"]) == set(config["schema"]["inputs"]),
            "Incomplete saved inputs.",
        )
        decode_case(case, config)
    return config


def decode_case(case, config):
    data = {}
    for name, text in case["inputs"].items():
        spec = config["schema"]["inputs"][name]
        encoding = spec["encoding"]
        require(
            encoding in ("utf-8", "utf-8-sig", "utf8", "gbk", "gb18030", "latin-1", "latin1")
            and isinstance(text, str),
            "Invalid fixture encoding.",
        )
        raw = text.encode(encoding)
        if encoding == "utf-8-sig" and digest(raw) != case["sha256"][name]:
            # This decoder also accepts files without a BOM, but its encoder
            # always adds one. Test the only other representation; the full
            # fingerprint comparison below must still pass for every input.
            raw = raw.removeprefix(codecs.BOM_UTF8)
        data[name] = raw
    require(fingerprints(data) == case["sha256"], "Input fingerprint mismatch. Review the saved CSV.")
    require(sum(map(len, data.values())) <= 4_000_000, "One sample exceeds 4 MB.")
    return data


def check_legacy_target(suite, root, model=None):
    config = suite["config"]
    version = suite["environment"].get("framesprout")
    model = model or analyze(
        contained(root, config["entry"]), config["entry"], config["hints"], include=config["include"]
    )
    implicit = "expect" not in config["hints"]

    def targets(rules):
        return [(r.get("file"), r.get("variable")) for r in rules]

    legacy = version in ("0.4.0", "0.4.1")
    if legacy and implicit:
        require(
            targets(config["expect"]) == targets(model.default_expect()),
            "The baseline may target an input or intermediate result (including old --include suites). "
            "Review the intended output and record a new suite.",
        )
    if legacy and any(rule.get("variable") == "@display" for rule in config["expect"]):
        raise Problem(
            "The displayed output site cannot be confirmed for this baseline. "
            "Review the result and record a new suite with the current version.",
        )


def pin(args, root, report):
    folder = existing_run(root, args.run)
    source = load(folder / "report.json", BUDGET)
    require(
        source.get("action") == "record" and source.get("status") == "ready",
        "Record a stable run before pinning.",
    )
    path = folder / "candidate.json"
    suite = load(path, BUDGET)
    require(
        digest(path.read_bytes()) == source.get("candidate_sha256"), "Candidate changed. Record again."
    )
    config = check_suite(suite)
    check_legacy_target(suite, root)
    require(
        source_hashes(root, config) == suite["source"], "Code changed since recording. Record again."
    )
    if args.case:
        selected = set(args.case)
        suite["cases"] = [c for c in suite["cases"] if c["id"] in selected]
        require(len(suite["cases"]) == len(selected), "Unknown or incomplete case.")
    for case in suite["cases"]:
        sample_dir = folder / case["id"] / "samples"
        require(not link(sample_dir) and not link(sample_dir.parent), "Invalid sample directory.")
        read_inputs(sample_dir, config["schema"], case["sha256"])
    dest = suite_path(root, args.suite)
    require(
        not dest.exists() and dest.parent.is_dir(),
        "Choose a new JSON file. Existing suites are preserved.",
    )
    dump(dest, suite)
    report.update(status="pinned", suite=args.suite, selected=[c["id"] for c in suite["cases"]])
    return 0


def ordered_changes(model, frames, n):
    """Cover different classes before repeating columns of a class."""
    options = {}
    for item in islice(cases(model, frames), 256):
        options.setdefault(item.kind, []).append(item)
    kinds = ("normal", "duplicate", "unmatched", "boundary", "null", "outlier", "near")
    result = []
    while len(result) < n and any(options.values()):
        for kind in kinds:
            if options.get(kind):
                result.append(options[kind].pop(0))
                if len(result) == n:
                    break
    return result


def prepare(args, root):
    entry = relpath(args.entry, (".py", ".ipynb"))
    hints = validate_hints(load(contained(root, args.hints))) if args.hints else {}
    include = checked_includes(args.include)
    model = analyze(contained(root, entry), entry, hints, include=include)
    require(not model.blocked, "Input could not be inferred. Run scan to review the missing fields.")
    config = {
        "entry": entry,
        "hints": hints,
        "schema": model.schema(),
        "mode": "trusted",
        "include": include,
        "expect": hints.get("expect", model.default_expect(min_rows=0)),
        "capture": {"keys": args.key, "ordered": args.ordered},
        "atol": args.atol,
        "rows": positive(args.rows, "rows", 1000),
        "seed": positive(args.seed, "seed", 2**32 - 1, 0),
    }
    validate_config(config)
    if any(rule.get("variable") == "@display" for rule in config["expect"]):
        require(model.helper_display, "Cannot resolve @display. Use a named output in hints.expect.")
    positive(args.cases, "cases", 20)
    if args.samples:
        base = contained(root, args.samples)
        require(base.is_dir(), "Missing synthetic sample directory.")
        data = {}
        for name in model.sources:
            path = contained(base, name)
            require(
                path.is_file() and path.stat().st_size + sum(map(len, data.values())) <= 4_000_000,
                "Expected synthetic CSV files under 4 MB in total.",
            )
            data[name] = path.read_bytes()
        return config, model, [(Change("reviewed"), data)]
    frames = synthesize(model, config["rows"], config["seed"])
    changes = ordered_changes(model, frames, args.cases)
    return config, model, ((c, buffers(model, c.apply(frames))) for c in changes)


def differences(expected, actual, atol):
    require(expected and set(expected) == set(actual), "Output not produced.")
    return {k: compare_tables(expected[k], actual[k], atol) for k in sorted(expected)}


def repeat(root, work, model, config, data, timeout, *, verifying=False):
    observations = []
    failed = []
    capture = dict(config["capture"])
    if verifying:
        capture["allow_missing_keys"] = True
    for attempt in (work, work / "repeat"):
        save_bytes(attempt / "samples", data)
        result = run(
            root,
            attempt,
            model,
            config["expect"],
            timeout,
            config["include"],
            capture=capture,
        )
        if not result["passed"]:
            checks = result.get("checks")
            if checks and all("passed" in item for item in checks):
                failed = [
                    item.get("message") or item.get("name", "output")
                    for item in checks
                    if not item["passed"]
                ]
                if any(item.get("unverified") for item in checks):
                    raise Problem(" / ".join(failed))
                observations.append(result)
                continue
            failure = result.get("error", "Required CSV or output assertion not satisfied.")
            where = " ".join(
                f"{k}={result[k]}"
                for k in ("cell", "line", "module", "column", "timeout", "return_code", "diagnostic")
                if k in result
            )
            raise Problem(f"{failure} {where}".strip())
        observations.append(result)
    first, second = observations
    if not first["passed"] or not second["passed"]:
        require(first.get("checks") == second.get("checks"), "Repeated executions disagree.")
        failures = [item for item in first["checks"] if not item["passed"]]
        exc = (
            MinimumRows
            if failures and all(item.get("reason") == "min_rows" for item in failures)
            else Difference
        )
        raise exc("Saved output expectations no longer hold: " + " / ".join(failed))
    stable = differences(first["tables"], second["tables"], 0)
    require(all(v["status"] == "same" for v in stable.values()), "Repeated executions disagree.")
    return observations[0]


def compatible_inputs(schema):
    # Filter values, source lines, inferred domains and joins can change without
    # invalidating historical CSV bytes. A new required column cannot.
    result = {}
    for name, v in schema["inputs"].items():
        result[name] = {k: v[k] for k in ("delimiter", "encoding", "header")}
        result[name]["columns"] = v["order"] if not v["header"] else sorted(v["columns"])
    return result


def exercise(args, root, folder, report):
    timeout = positive(args.timeout, "timeout", 3600)
    recording = args.action == "record"
    env = environment_info()
    report.update(
        environment=env, mode="trusted", memory_budget={"limit_mib": None, "status": "not_enforced"}
    )
    if recording:
        config, model, pairs = prepare(args, root)
        suite = {
            "format": 1,
            "config": config,
            "environment": env,
            "source": source_hashes(root, config),
            "cases": [],
        }
        todo = ((f"case-{i:02d}", c.details(), data, None) for i, (c, data) in enumerate(pairs, 1))
    else:
        suite = load(suite_path(root, args.suite), BUDGET)
        config = check_suite(suite)
        report.update(
            suite=args.suite, baseline_source=suite["source"], baseline_environment=suite["environment"]
        )
        model = analyze(
            contained(root, config["entry"]),
            config["entry"],
            config["hints"],
            include=config["include"],
        )
        check_legacy_target(suite, root, model)
        drift = compare(compatible_inputs(config["schema"]), compatible_inputs(model.schema()))
        if drift:
            with (folder / "schema.diff").open("x", encoding="utf8") as f:
                f.write(drift)
        require(
            not drift and not model.blocked,
            "Input schema changed or could not be confirmed. Review schema.diff or scan.",
        )
        todo = ((c["id"], c["change"], decode_case(c, config), c["expected"]) for c in suite["cases"])
    report.update(entry=model.entry, source=source_hashes(root, config), atol=config["atol"])
    total = 0
    for cid, change, data, expected in todo:
        row = {"id": cid, "change": change, "sha256": fingerprints(data), "status": "unverified"}
        report["cases"].append(row)
        total += sum(map(len, data.values()))
        require(
            total <= 8_000_000 and sum(map(len, data.values())) <= 4_000_000,
            "Reduce --rows or --cases.",
        )
        try:
            if not model.helper_display and any(
                r.get("variable") == "@display" for r in config["expect"]
            ):
                raise Problem(
                    "Expected display output is absent or no longer resolves to a display site."
                )
            obs = repeat(root, folder / cid, model, config, data, timeout, verifying=not recording)
            row["merge_rows"] = obs["merge_rows"]
            if recording:
                case = {
                    "id": cid,
                    "change": change,
                    "sha256": row["sha256"],
                    "expected": obs["tables"],
                    "inputs": {k: raw.decode(model.sources[k].encoding) for k, raw in data.items()},
                }
                decode_case(case, config)
                suite["cases"].append(case)
                row["status"] = "stable"
                row["preview"] = {
                    k: {**v, "rows": v["rows"][:6], "total": len(v["rows"])}
                    for k, v in obs["tables"].items()
                }
            else:
                row["results"] = differences(expected, obs["tables"], config["atol"])
                states = {item["status"] for item in row["results"].values()}
                row["status"] = (
                    "failed"
                    if "different" in states
                    else "unverified"
                    if "unverified" in states
                    else "passed"
                )
        except Difference as exc:
            if recording:
                row["reason"] = str(exc)
                if (
                    isinstance(exc, MinimumRows)
                    and change.get("kind") not in ("normal", "reviewed")
                    and change.get("kind")
                    in {"duplicate", "unmatched", "boundary", "null", "outlier", "near"}
                ):
                    if args.exclude_min_rows_perturbations:
                        row["status"] = "excluded"
                    else:
                        row["reason"] += (
                            " Keep the rule, or explicitly --exclude-min-rows-perturbations."
                        )
            else:
                row["status"] = "failed"
                row["reason"] = str(exc)
        except Problem as exc:
            row["reason"] = str(exc)
        except (OSError, ValueError, KeyError, TypeError, ImportError, OverflowError) as exc:
            row["reason"] = f"{type(exc).__name__}: no comparable table."
    require(source_hashes(root, config) == report["source"], "Code changed during the run.")
    states = {row["status"] for row in report["cases"]}
    if "failed" in states:
        report["status"] = "failed"
        return 1
    if not states or "unverified" in states:
        return 2
    if recording:
        path = folder / "candidate.json"
        check_suite(suite)
        require(
            len(json.dumps(suite, ensure_ascii=False, indent=2).encode()) < BUDGET,
            "Reduce the number of cases or rows.",
        )
        dump(path, suite)
        report.update(status="ready", candidate_sha256=digest(path.read_bytes()))
    else:
        report["status"] = "passed"
    return 0


def command(args, root):
    from .cli import run_dir
    from .testing_report import trusted_report

    report = {"version": __version__, "action": args.action, "status": "unverified", "cases": []}
    folder = None
    code = 2
    try:
        if args.action == "pin":
            code = pin(args, root, report)
        else:
            if not args.trusted:
                report["reason"] = "authorization_required"
                raise Problem(
                    "Execution not authorized. Use --trusted only for reviewed local code, helpers and cases."
                )
            folder = run_dir(root)
            report["run"] = folder.relative_to(root).as_posix()
            code = exercise(args, root, folder, report)
    except Problem as exc:
        report["error"] = str(exc)
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        ImportError,
        OverflowError,
        RecursionError,
    ) as exc:
        report["error"] = f"{type(exc).__name__}: invalid configuration, input or unsupported output."
    if folder:
        try:
            with (folder / "report.html").open("x", encoding="utf8") as out:
                out.write(trusted_report(report))
            dump(folder / "report.json", report)
        except (OSError, ValueError, TypeError):
            report.update(status="unverified", error="Cannot save regression report.")
            code = 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    else:
        print(f"FrameSprout {__version__} · {args.action} · {report['status'].upper()}")
        if (
            "baseline_source" in report
            and "source" in report
            and report["source"] != report["baseline_source"]
        ):
            print("源码与记录时不同，复测检查的是输出。")
        for row in report["cases"]:
            print(row["id"], row["change"].get("kind"), row["status"], row.get("reason", ""))
            for label, diff in row.get("results", {}).items():
                print("  ", label, diff["status"], diff.get("count", ""), diff.get("reason", ""))
        if "error" in report:
            print(report["error"])
        if folder:
            print("报告", report["run"] + "/report.html")
        if report["status"] == "ready":
            print("核对输入与期望后保存", "framesprout pin", report["run"])
        if report["status"] == "pinned":
            print("已保存", args.suite, "· 使用 framesprout verify --trusted 复测指定的可信项目。")
    return code
