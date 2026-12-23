"""Strict, declarative configuration. No expressions or model-authored commands."""

from __future__ import annotations

import difflib
import hashlib
import json
from pathlib import Path

from .model import TYPES, Problem, contained, load, name_ok, relpath, require, scalar


def keys(obj, allowed, where):
    require(isinstance(obj, dict), f"{where} must be a JSON object.")
    require(set(obj) <= set(allowed), f"Unknown key in {where}. Allowed: {', '.join(allowed)}.")


def positive(value, name, max_value, low=1):
    require(
        type(value) is int and low <= value <= max_value,
        f"{name} must be between {low} and {max_value}.",
    )
    return value


def names(lst):
    return isinstance(lst, list) and all(map(name_ok, lst)) and len(set(lst)) == len(lst)


def check_expect(lst):
    require(isinstance(lst, list) and len(lst) <= 40, "expect must be an array with up to 40 checks.")
    for item in lst:
        keys(item, ["variable", "file", "min_rows", "columns"], "expect item")
        require(
            ("file" in item) ^ ("variable" in item), "Use either file or variable for an expectation."
        )
        if "file" in item:
            require(relpath(item["file"], (".csv",)) == item["file"], "Use normalized CSV paths.")
        else:
            v = item["variable"]
            require(name_ok(v) and (v.isidentifier() or v == "@display"), "Invalid result variable.")
        positive(item.get("min_rows", 1), "min_rows", 10000000, 0)
        require(names(item.get("columns", [])), "Expected a list of distinct column names.")
    return lst


def validate_hints(obj):
    keys(obj, ["paths", "columns", "joins", "expect"], "hints")
    paths = obj.get("paths", {})
    require(
        isinstance(paths, dict) and len(paths) <= 64,
        "paths must map read locations to relative CSV file names.",
    )
    for loc, filename in paths.items():
        require(
            name_ok(loc) and relpath(filename, (".csv",)) == filename,
            "Use the reported location and a portable CSV path in paths.",
        )
    files = obj.get("columns", {})
    require(
        isinstance(files, dict) and len(files) <= 64,
        "columns must map CSV paths to column definitions.",
    )
    for path, fields in files.items():
        require(relpath(path, (".csv",)) == path, "Use normalized CSV paths in hints.")
        require(isinstance(fields, dict) and len(fields) <= 250, "Each file needs a column map.")
        for name, opts in fields.items():
            require(name_ok(name), "Invalid column name.")
            keys(opts, ["type", "values", "format"], "column hint")
            require(opts.get("type") in TYPES, "Set type to " + ", ".join(TYPES) + ".")
            if "values" in opts:
                vals = opts["values"]
                require(
                    isinstance(vals, list) and 1 <= len(vals) <= 100 and all(map(scalar, vals)),
                    "values must contain 1 to 100 finite numbers, booleans or short strings.",
                )
            if "format" in opts:
                require(
                    opts.get("type") == "date" and name_ok(opts["format"]),
                    "Only date columns accept a format.",
                )
    joins = obj.get("joins", [])
    require(isinstance(joins, list) and len(joins) <= 64, "joins must be an array.")
    for j in joins:
        keys(j, ["left", "right", "on"], "join hint")
        for side in ("left", "right"):
            require(relpath(j.get(side), (".csv",)) == j[side], "Use normalized CSV paths.")
        require(names(j.get("on")) and j["on"], "Each join hint needs a nonempty on list.")
    if "expect" in obj:
        check_expect(obj["expect"])
    return obj


def checked_includes(items):
    require(isinstance(items, list) and len(items) <= 50, "Use a list of up to 50 helper files.")
    normalized = [relpath(name, (".py",)) for name in items]
    require(len(set(x.casefold() for x in normalized)) == len(items), "Duplicate helper file.")
    return normalized


def read_contract(path: Path):
    cfg = load(path, 4_000_000)
    keys(cfg, ["version", "entry", "seed", "rows", "schema", "expect", "hints", "include"], "contract")
    checked_includes(cfg.get("include", []))
    require(
        type(cfg.get("version")) is int and cfg["version"] == 1,
        "Expected FrameSprout contract version 1.",
    )
    relpath(cfg.get("entry"), (".py", ".ipynb"))
    positive(cfg.get("seed"), "seed", 2**32 - 1, 0)
    positive(cfg.get("rows"), "rows", 10000)
    require(isinstance(cfg.get("schema"), dict), "Missing schema. Start from contract.proposed.json.")
    validate_hints(cfg.get("hints", {}))
    check_expect(cfg.get("expect"))
    return cfg


def compare(before, after):
    """Only compare the inferred schema. A maintainer owns the output assertions."""
    if before == after:
        return ""

    def lines(obj):
        return json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True).splitlines(keepends=True)

    return "".join(difflib.unified_diff(lines(before), lines(after), "approved", "inferred"))


def source_hashes(root: Path, cfg):
    hashes = {}
    for name in [cfg["entry"], *cfg.get("include", [])]:
        path = contained(root, name)
        require(
            path.is_file() and path.stat().st_size <= 20_000_000, "Missing or oversized project file."
        )
        with path.open("rb") as f:
            hashes[name] = hashlib.file_digest(f, "sha256").hexdigest()
    return hashes


def approve(run: Path, dest: Path):
    from .model import dump

    result = load(run / "report.json", 16_000_000)
    require(result.get("status") == "passed", "Only verified runs can create a baseline.")
    require(
        not dest.exists() and not dest.is_symlink(),
        "A contract already exists. Review schema.diff and merge changes manually.",
    )
    proposal = run / "contract.proposed.json"
    proposed = read_contract(proposal)
    require(
        hashlib.sha256(proposal.read_bytes()).hexdigest() == result.get("contract_sha256"),
        "The proposed contract has changed since the check. Rerun to verify the current settings.",
    )
    require(
        source_hashes(dest.parent, proposed) == result.get("source_sha256"),
        "The entry or a helper has changed since the check. Verify the current files again.",
    )
    if not proposed["expect"]:
        raise Problem("No output assertions. Add an expected result before approval.")
    dump(dest, proposed)
