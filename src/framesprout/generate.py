"""Construct one shared witness per key group, plus boundary and control rows."""

from __future__ import annotations

import csv
import hashlib
import operator
import random
import re
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from .model import Analysis, Column, Problem, Ref, contained, require
from .semantics import example, in_domain

COMPARE = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
    "in": lambda x, vs: x in vs,
    "not in": lambda x, vs: x not in vs,
}


def accepts(value, rule):
    values = rule["values"]
    try:
        return COMPARE[rule["op"]](value, values if rule["op"] in ("in", "not in") else values[0])
    except TypeError:
        return False


def _date_pattern(fmt):
    pattern = fmt or "%Y-%m-%d"
    require(
        len(pattern) <= 64 and not re.search(r"%(?![YymdHMSf%])", pattern),
        "Unsupported date format. Supply dates using %Y, %m, %d, %H, %M or %S.",
    )
    return pattern


def _parse_date(value, fmt):
    pattern = _date_pattern(fmt)
    try:
        return datetime.strptime(value, pattern).date()
    except re.error as exc:
        raise Problem("Invalid date format. Use each date component once.") from exc
    except ValueError:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None


def format_date(day, fmt):
    pattern = _date_pattern(fmt)
    return day.strftime(pattern)


def compatible(value, kind):
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float)
    if kind == "boolean":
        return type(value) is bool
    return isinstance(value, str) and value != ""


def _boundaries(kind, rules, fmt=""):
    numbers = []
    for rule in rules:
        for x in rule["values"]:
            if compatible(x, kind):
                yield x
            if type(x) in (int, float) and kind in ("number", "integer"):
                numbers.append(x)
                for z in (x + 1, x - 1, x + 0.01, x - 0.01):
                    if compatible(z, kind):
                        yield z
            if kind == "date" and isinstance(x, str):
                day = _parse_date(x, fmt)
                if day is not None:
                    try:
                        yield format_date(day + timedelta(days=1), fmt)
                        yield format_date(day - timedelta(days=1), fmt)
                    except (ValueError, OverflowError):
                        pass
    if kind == "number":
        ns = sorted(set(numbers))
        for a, b in pairwise(ns):
            yield (a + b) / 2


def boundaries(kind, rules):
    yield from _boundaries(kind, rules)


def candidate(kind, col, i, rng, is_key):
    name = col.name.lower()
    if col.domain and not is_key and kind == col.kind:
        value = example(col, i, rng)
        if value is not None:
            return value
    if kind == "date":
        return format_date(date(2025, 1, 1) + timedelta(days=i), col.fmt)
    if kind == "boolean":
        return bool(i % 2)
    if kind == "integer":
        if is_key or name == "id" or name.endswith("_id") or "编号" in name:
            return i + 1
        return rng.randint(1, 100)
    if kind == "number":
        return i + 1 if is_key else rng.randint(100, 25000) / 100
    if is_key:
        return f"KEY_{i + 1:05d}"
    if "city" in name or "城市" in name:
        return ("Northport", "Eastvale", "Lakeview", "Hillford")[i % 4]
    if name in ("text", "email", "message", "note", "description", "title"):
        return f"Sample topic {i % 6 + 1} for synthetic case {i + 1}"
    if name in ("label", "class", "target"):
        return f"class_{i % 2}"
    return f"sample_{(i % 4 if col.role == 'category' else i) + 1:03d}"


def pool_for(cols: list[Column], rules, seed, rows, joined):
    explicit = [
        c.kind for c in cols if c.fixed or not any("fallback type" in e["reason"] for e in c.evidence)
    ]
    kinds = set(explicit or [cols[0].kind])
    if kinds <= {"integer", "number"}:
        kind = "integer" if "integer" in kinds else "number"
    else:
        require(len(kinds) == 1, "Incompatible join-key types. Confirm matching column types in hints.")
        kind = next(iter(kinds))
    set_cols = [c for c in cols if c.values]
    for c in set_cols:
        require(
            all(compatible(v, kind) for v in c.values),
            f"Hint values do not match type {kind} for {c.name}.",
        )
    template = next((c for c in cols if c.fmt), cols[0])
    require(len({c.fmt for c in cols if c.fmt}) <= 1, "Joined dates have inconsistent formats.")
    rng = random.Random(seed)

    def stream() -> Iterator:
        if set_cols:
            for x in set_cols[0].values:
                if all(x in c.values for c in set_cols):
                    yield x
            return
        yield from _boundaries(kind, rules, template.fmt)
        for i in range(max(rows, 32)):
            yield candidate(kind, template, i, rng, joined)

    yes = []
    no = []
    for x in dict.fromkeys(stream()):
        if not set_cols and not joined and not in_domain(template, x):
            continue
        (yes if all(accepts(x, r) for r in rules) else no).append(x)
    if not yes:
        raise Problem(
            f"No joint witness for {template.name!r}. Review competing filters, type or allowed values."
        )
    # Row 0 always satisfies all supported predicates, including across joins.
    # Mix in just enough controls to demonstrate filtering, without breaking that witness.
    if not rules:
        result = [yes[i % len(yes)] for i in range(rows)]
        if template.domain == "binary" and not joined and not set_cols:
            # Prevent artificial perfect prediction from alternating categorical columns.
            rng.shuffle(result)
        return result
    result = []
    for i in range(rows):
        if no and (i % 4 == 1 or (rows == 2 and i == 1)):
            result.append(no[(i // 4) % len(no)])
        else:
            result.append(yes[i % len(yes)])
    return result


def synthesize(model: Analysis, rows: int, seed: int):
    """Union equal keys, then produce consistent sequences independently of traversal order."""
    require(not model.blocked, "Resolve blocking questions first.")
    parent = {(src.path, col): (src.path, col) for src in model.sources.values() for col in src.cols}
    require(len(parent) * rows <= 1_000_000, "Reduce rows. Fixture exceeds one million cells.")

    def root(r: Ref):
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r

    for left, right in model.joins:
        a, b = root(left), root(right)
        parent[max(a, b)] = min(a, b)
    groups = {}
    for ref in sorted(parent):
        groups.setdefault(root(ref), []).append(ref)
    rules = {}
    for item in model.filters:
        rules.setdefault(root((item["file"], item["column"])), []).append(item)
    frames = {k: {} for k in model.sources}
    for key, refs in groups.items():
        rng_seed = hashlib.sha256(repr((seed, key)).encode()).digest()
        values = pool_for(
            [model.column(r) for r in refs], rules.get(key, []), rng_seed, rows, len(refs) > 1
        )
        for file, name in refs:
            frames[file][name] = values
    return frames


def save_samples(base: Path, model: Analysis, frames):
    base.mkdir(parents=True, exist_ok=False)
    for name, fields in sorted(frames.items()):
        spec = model.sources[name]
        path = contained(base, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        order = spec.order or sorted(fields)
        with path.open("x", encoding=spec.encoding, newline="") as f:
            writer = csv.writer(f, delimiter=spec.delimiter, lineterminator="\n")
            if spec.header:
                writer.writerow(order)
            writer.writerows(zip(*(fields[k] for k in order), strict=True))
