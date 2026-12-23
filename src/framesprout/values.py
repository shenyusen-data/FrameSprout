"""Bounded tabular evidence. Also loaded by path inside the opt-in trusted worker."""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import date, time, timedelta
from fractions import Fraction
from numbers import Integral, Real

MAX_CELLS = 10000
MAX_BYTES = 384000
MAX_MATCH_ROWS = 128
MAX_CSV_BYTES = 2_000_000


def cell(value):
    import numpy as np
    import pandas as pd

    if not pd.api.types.is_scalar(value):
        raise ValueError("Nested result cells are not supported.")
    if pd.isna(value):
        return None
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, str) and len(value) <= 512:
        return value
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real) and math.isfinite(value):
        return float(value)
    raise ValueError("Non-finite or unsupported result cell.")


def freeze(obj, keys=(), ordered=False, allow_missing_keys=False):
    """Materialize complete small outputs only. Never compare head() previews."""
    import pandas as pd

    if isinstance(obj, pd.Series):
        obj = obj.to_frame(name=obj.name if obj.name is not None else "value")
    if not isinstance(obj, pd.DataFrame) or len(obj) > 2000 or not len(obj.columns):
        raise ValueError("Expected a bounded table.")
    auto = []
    index = obj.index
    positional = (
        isinstance(index, pd.RangeIndex)
        and index.name is None
        and (
            (index.start == 0 and index.step == 1)
            # With explicit, unordered business keys a full reversal of 0..n-1
            # is only a row permutation. Slices and shifted labels are still data.
            or (keys and not ordered and index.step == -1 and index.start == len(obj) - 1)
        )
    )
    if not positional:
        # Preserve other labels even when they have no name (e.g. value_counts).
        levels = obj.index.nlevels
        used = {str(c) for c in obj.columns}
        index_columns = []
        for level, raw in enumerate(obj.index.names):
            base = (
                str(raw)
                if raw is not None and str(raw)
                else ("index" if levels == 1 else f"level_{level}")
            )
            name = base
            suffix = 2
            while name in used:
                name = f"{base}_index" if suffix == 2 else f"{base}_index_{suffix}"
                suffix += 1
            used.add(name)
            index_columns.append(name)
        obj = obj.reset_index(names=index_columns)
        auto = index_columns
    columns = [str(c) for c in obj.columns]
    if len(set(columns)) != len(columns) or len(columns) > 250 or len(obj) * len(columns) > MAX_CELLS:
        raise ValueError("Result is too large or has ambiguous columns.")
    if not all(0 < len(c) <= 160 for c in columns):
        raise ValueError("Invalid result labels.")
    keys = group_keys(columns, keys or auto, allow_missing_keys)
    rows = [[cell(v) for v in row] for row in obj.itertuples(index=False, name=None)]
    frozen = {"columns": columns, "keys": keys, "ordered": bool(ordered), "rows": rows}
    check_size(frozen)
    return frozen


def group_keys(columns, keys, allow_missing):
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate grouping columns.")
    if not set(keys) <= set(columns):
        # During verification the baseline was already validated. Keep the
        # actual columns so a dropped key can be reported as a schema change.
        if allow_missing:
            return []
        raise ValueError("Missing grouping columns.")
    return list(keys)


def freeze_csv(raw, keys=(), ordered=False, allow_missing_keys=False):
    """Compare decoded fields, never pandas' guessed dtypes or NA spellings."""
    if len(raw) > MAX_CSV_BYTES:
        raise ValueError("Result CSV exceeds the 2,000,000 byte snapshot limit.")
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, [])
        if not 1 <= len(header) <= 250:
            raise ValueError("Missing or oversized CSV header.")
        columns = [label or f"Unnamed: {i}" for i, label in enumerate(header)]
        rows = []
        for row in reader:
            if not row:
                continue
            if len(row) != len(columns):
                raise ValueError("Output CSV has inconsistent field counts.")
            rows.append(row)
            if len(rows) > 2000 or len(rows) * len(columns) > MAX_CELLS:
                raise ValueError("Result CSV exceeds the cell budget.")
    except (csv.Error, UnicodeError) as exc:
        raise ValueError("Expected a well-formed UTF-8 CSV output.") from exc
    table = {
        "columns": columns,
        "keys": group_keys(columns, keys, allow_missing_keys),
        "ordered": ordered,
        "rows": rows,
    }
    validate(table)
    return table


def check_size(table):
    if len(json.dumps(table, ensure_ascii=False).encode("utf8")) > MAX_BYTES:
        raise ValueError("Result exceeds the value snapshot limit.")


def validate(table):
    """Validate persisted, potentially hand-edited expected values."""
    if not isinstance(table, dict) or set(table) != {"columns", "keys", "ordered", "rows"}:
        raise ValueError("Invalid expected table.")
    cols, keys, rows = (table[k] for k in ("columns", "keys", "rows"))
    if not all(type(v) is list for v in (cols, keys, rows)) or type(table["ordered"]) is not bool:
        raise ValueError("Invalid table format.")
    if not (1 <= len(cols) <= 250 and len(rows) <= 2000 and len(rows) * len(cols) <= MAX_CELLS):
        raise ValueError("Result exceeds the cell budget.")
    if not all(isinstance(k, str) and 0 < len(k) <= 160 for k in cols + keys):
        raise ValueError("Invalid column.")
    if len(set(cols)) != len(cols) or len(set(keys)) != len(keys) or not set(keys) <= set(cols):
        raise ValueError("Invalid result keys.")
    for row in rows:
        if type(row) is not list or len(row) != len(cols):
            raise ValueError("Invalid result row.")
        for v in row:
            if v is None or type(v) in (bool, int):
                continue
            if (type(v) is float and math.isfinite(v)) or (type(v) is str and len(v) <= 512):
                continue
            raise ValueError("Invalid result cell.")
    check_size(table)


def equal(a, b, atol):
    if type(a) in (float, int) and type(b) in (float, int):
        if not atol:
            return a == b
        if type(a) is not type(b) and max(abs(a), abs(b)) >= 2**53:
            return abs(Fraction(a) - Fraction(b)) <= atol
        return abs(a - b) <= atol
    return type(a) is type(b) and a == b


def sort_cell(x):
    # Keep booleans separate from numbers, sort integers and floats together.
    if type(x) in (int, float):
        return ("number", x)
    return (type(x).__name__, x)


def groups(table, columns):
    indices = [table["columns"].index(c) for c in columns]
    key_indices = [columns.index(k) for k in table["keys"]]
    result = {}
    for pos, raw in enumerate(table["rows"]):
        row = [raw[i] for i in indices]
        key = [row[i] for i in key_indices]
        if table["ordered"]:
            key = [pos + 1]
        token = tuple(map(sort_cell, key))
        result.setdefault(token, []).append(row)
    for batch in result.values():
        batch.sort(key=lambda r: tuple(map(sort_cell, r)))
    return result


def align_rows(left, right, tolerances):
    """Find an injective matching. Even exact pairs may need to be reassigned."""

    def fits(a, b):
        return all(equal(x, y, t) for x, y, t in zip(a, b, tolerances, strict=True))

    if all(fits(a, b) for a, b in zip(left, right, strict=True)):
        return right
    if len(left) > MAX_MATCH_ROWS:
        return None
    edges = [[j for j, b in enumerate(right) if fits(a, b)] for a in left]
    owners = {}

    def augment(i, visited):
        for j in edges[i]:
            if j in visited:
                continue
            visited.add(j)
            if j not in owners or augment(owners[j], visited):
                owners[j] = i
                return True
        return False

    for i in sorted(range(len(left)), key=lambda i: len(edges[i])):
        augment(i, set())
    matches = {i: j for j, i in owners.items()}
    unused = iter(j for j in range(len(right)) if j not in owners)
    return [right[matches[i] if i in matches else next(unused)] for i in range(len(left))]


def compare_tables(before, after, atol=0):
    """Return concise evidence, including explicit missing groups and duplicate counts."""
    validate(before)
    validate(after)
    if type(atol) not in (int, float) or not math.isfinite(atol) or atol < 0:
        raise ValueError("Invalid absolute tolerance.")
    cols = before["columns"]
    keys = before["keys"]
    removed = sorted(set(cols) - set(after["columns"]))
    added = sorted(set(after["columns"]) - set(cols))
    if not removed and not added and cols != after["columns"]:
        changes = [
            {"kind": "column_order", "key": {}, "column": old, "before": old, "after": new}
            for old, new in zip(cols, after["columns"], strict=True)
            if old != new
        ]
        return {
            "status": "different",
            "reason": "输出列顺序变化。",
            "count": len(changes),
            "changes": changes[:12],
            "before_rows": len(before["rows"]),
            "after_rows": len(after["rows"]),
        }
    if removed or added:
        details = []
        for label, names in (("缺少列", removed), ("新增列", added)):
            if names:
                details.append(label + " " + "、".join(names[:12]))
        changes = []
        if keys and keys == after["keys"] and not before["ordered"] and not after["ordered"]:
            # A slice can expose a formerly implicit index and lose duplicates
            # in the same operation. Retain the evidence under the common keys.
            left, right = groups(before, keys), groups(after, keys)
            for token in sorted(left.keys() & right.keys()):
                if len(left[token]) != len(right[token]):
                    changes.append(
                        {
                            "kind": "multiplicity",
                            "key": dict(zip(keys, [v[1] for v in token], strict=True)),
                            "before": len(left[token]),
                            "after": len(right[token]),
                        }
                    )
        changes.extend(
            {
                "kind": "schema",
                "key": {},
                "column": col,
                "before": col if col in removed else None,
                "after": col if col in added else None,
            }
            for col in removed + added
        )
        return {
            "status": "different",
            "reason": "输出结构变化，" + "，".join(details) + "。",
            "count": len(changes),
            "changes": changes[:12],
            "before_rows": len(before["rows"]),
            "after_rows": len(after["rows"]),
        }
    if keys != after["keys"] or before["ordered"] != after["ordered"]:
        return {"status": "unverified", "reason": "分组键或顺序规则不兼容。"}
    left, right = groups(before, cols), groups(after, cols)
    tolerances = [0 if col in keys else atol for col in cols]
    ambiguous = False
    changes = []
    count = 0

    def note(item):
        nonlocal count
        count += 1
        if len(changes) < 12:
            changes.append(item)

    for token in sorted(left.keys() | right.keys()):
        x, y = left.get(token, []), right.get(token, [])
        group = dict(zip(["#"] if before["ordered"] else keys, [v[1] for v in token], strict=True))
        if len(x) != len(y):
            kind = "added" if not x else "missing" if not y else "multiplicity"
            note(
                {
                    "kind": kind,
                    "key": group,
                    "before": len(x),
                    "after": len(y),
                    "example": dict(zip(cols, (y or x)[0], strict=True)),
                }
            )
        elif atol and len(x) > 1:
            y = align_rows(x, y, tolerances)
            if y is None:
                ambiguous = True
                continue
        for r1, r2 in zip(x, y, strict=False):
            for col, a, b, tolerance in zip(cols, r1, r2, tolerances, strict=True):
                if not equal(a, b, tolerance):
                    note({"kind": "value", "key": group, "column": col, "before": a, "after": b})
    if ambiguous and not count:
        return {
            "status": "unverified",
            "reason": f"同组超过 {MAX_MATCH_ROWS} 行，无法在预算内确认容差匹配。请用 --key 指定更细的分组。",
        }
    return {
        "status": "different" if count else "same",
        "count": count,
        "changes": changes,
        "before_rows": len(before["rows"]),
        "after_rows": len(after["rows"]),
    }
