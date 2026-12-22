"""Bounded tabular evidence. Also loaded by path inside the opt-in trusted worker."""

from __future__ import annotations

import json
import math
from datetime import date, time, timedelta
from numbers import Integral, Real

MAX_CELLS = 10000
MAX_BYTES = 384000


def cell(value):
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
    if isinstance(value, bool):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real) and math.isfinite(value):
        return float(value)
    raise ValueError("Non-finite or unsupported result cell.")


def freeze(obj, keys=(), ordered=False):
    """Materialize complete small outputs only. Never compare head() previews."""
    import pandas as pd

    if isinstance(obj, pd.Series):
        obj = obj.to_frame(name=obj.name if obj.name is not None else "value")
    if not isinstance(obj, pd.DataFrame) or len(obj) > 2000 or not len(obj.columns):
        raise ValueError("Expected a bounded table.")
    auto = []
    if not isinstance(obj.index, pd.RangeIndex) or obj.index.name is not None:
        # Any non-default index can carry semantic labels (for example integer
        # value_counts categories or integer group keys). Only a plain
        # RangeIndex is safe to treat as generated row position.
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
    keys = list(keys) if keys else auto
    if not set(keys) <= set(columns) or len(set(keys)) != len(keys):
        raise ValueError("Missing or duplicate grouping columns.")
    rows = [[cell(v) for v in row] for row in obj.itertuples(index=False, name=None)]
    frozen = {"columns": columns, "keys": keys, "ordered": bool(ordered), "rows": rows}
    if len(json.dumps(frozen, ensure_ascii=False).encode("utf8")) > MAX_BYTES:
        raise ValueError("Result exceeds the value snapshot limit.")
    return frozen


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


def equal(a, b, atol):
    if type(a) in (float, int) and type(b) in (float, int):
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


def compare_tables(before, after, atol=0):
    """Return concise evidence, including explicit missing groups and duplicate counts."""
    validate(before)
    validate(after)
    if type(atol) not in (int, float) or not math.isfinite(atol) or atol < 0:
        raise ValueError("Invalid absolute tolerance.")
    cols = before["columns"]
    keys = before["keys"]
    if (
        set(cols) != set(after["columns"])
        or keys != after["keys"]
        or before["ordered"] != after["ordered"]
    ):
        return {"status": "unverified", "reason": "输出列、分组键或顺序规则不兼容。"}
    left, right = groups(before, cols), groups(after, cols)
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
        for r1, r2 in zip(x, y, strict=False):
            for col, a, b in zip(cols, r1, r2, strict=True):
                if not equal(a, b, atol):
                    note({"kind": "value", "key": group, "column": col, "before": a, "after": b})
    return {
        "status": "different" if count else "same",
        "count": count,
        "changes": changes,
        "before_rows": len(before["rows"]),
        "after_rows": len(after["rows"]),
    }
