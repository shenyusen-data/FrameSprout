"""Single-change synthetic inputs shared by replay, differential and trusted tests."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import asdict, dataclass

from .model import contained, require


def csv_bytes(src, fields):
    f = io.StringIO(newline="")
    writer = csv.writer(f, delimiter=src.delimiter, lineterminator="\n")
    order = src.order or sorted(fields)
    if src.header:
        writer.writerow(order)
    writer.writerows(zip(*(fields[k] for k in order), strict=True))
    return f.getvalue().encode(src.encoding)


def buffers(model, frames):
    return {name: csv_bytes(model.sources[name], fields) for name, fields in frames.items()}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprints(data):
    return {name: digest(blob) for name, blob in sorted(data.items())}


def input_id(data):
    return digest(json.dumps(fingerprints(data), sort_keys=True).encode())


def save_bytes(root, data):
    root.mkdir(parents=True, exist_ok=False)
    for name, raw in data.items():
        path = contained(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(raw)


@dataclass(frozen=True)
class Change:
    kind: str
    file: str = ""
    column: str = ""
    value: object = None
    at: str = ""

    def details(self):
        result = asdict(self)
        if self.file:
            result["row"] = 1
        return result

    def apply(self, frames):
        if not self.file:
            return frames
        # A synthesized foreign key may alias the other side. Mutate only one copy.
        table = {k: list(v) for k, v in frames[self.file].items()}
        if self.kind == "duplicate":
            if not table or any(not col for col in table.values()):
                return frames
            for col in table.values():
                col.append(col[0])
        else:
            if not table.get(self.column):
                return frames
            table[self.column][0] = self.value
        return {**frames, self.file: table}


def prefix(frames, count):
    return {name: {k: v[:count] for k, v in table.items()} for name, table in frames.items()}


def unmatched(col, values):
    if col.kind in ("integer", "number"):
        return max([0] + [v for v in values if type(v) in (int, float)]) + 1
    if col.kind == "string":
        value = "missing_key"
        while value in values:
            value += "_"
        return value
    return None


def cases(model, frames, *, extra_filters=()):
    """Order cheap, interpretable probes first. Never infer that a change is a bug."""
    yield Change("normal")
    seen = set()

    def distinct(sequence):
        for item in sequence:
            key = (item.kind, item.file, item.column, str(item.value))
            if key not in seen:
                seen.add(key)
                yield item

    def mutations():
        def has_rows(file):
            table = frames.get(file, {})
            return bool(table) and all(table.values())

        for left, right in model.joins:
            for target, other in ((left, right), (right, left)):
                file, field = target
                if not has_rows(file):
                    continue
                yield Change("duplicate", file, field)
                new = unmatched(model.column(target), frames[file][field] + frames[other[0]][other[1]])
                if new is not None:
                    yield Change("unmatched", file, field, new)
        filters = [*model.filters, *extra_filters]
        for rule in filters:
            file, field = rule["file"], rule["column"]
            column = frames.get(file, {}).get(field)
            if not column:
                continue
            for value in rule["values"][:3]:
                if value != column[0]:
                    yield Change("boundary", file, field, value, rule.get("at", ""))
                if type(value) in (float, int) and model.sources[file].cols[field].kind in (
                    "integer",
                    "number",
                ):
                    step = 1 if model.sources[file].cols[field].kind == "integer" else 0.01
                    for near in (value - step, value + step):
                        if near != column[0]:
                            yield Change("near", file, field, near, rule.get("at", ""))
        for file in sorted(frames):
            if not any(file in (a[0], b[0]) for a, b in model.joins) and has_rows(file):
                yield Change("duplicate", file)
        fields = [
            (file, field, model.sources[file].cols[field])
            for file in sorted(frames)
            for field in sorted(frames[file])
            if frames[file][field]
        ]

        def priority(item):
            _, _, col = item
            reasons = " ".join(e["reason"] for e in col.evidence)
            return (not any(k in reasons for k in ("dropna", "groupby", "subset")), col.kind != "date")

        for file, field, _col in sorted(fields, key=priority):
            yield Change("null", file, field, None)
        for file, field, col in fields:
            if col.kind in ("integer", "number"):
                yield Change("outlier", file, field, -1)
                yield Change("outlier", file, field, 1000001)

    yield from distinct(mutations())


def read_inputs(root, schema, hashes):
    require(
        isinstance(hashes, dict) and set(hashes) == set(schema["inputs"]) and hashes,
        "The saved file list does not match the input schema.",
    )
    result = {}
    total = 0
    for name, expected in hashes.items():
        path = contained(root, name)
        require(path.is_file(), "A saved input is missing.")
        total += path.stat().st_size
        require(total <= 4_000_000, "Saved inputs exceed 4 MB.")
        data = path.read_bytes()
        require(digest(data) == expected, "A saved CSV changed. Review it and record a new case.")
        result[name] = data
    return result
