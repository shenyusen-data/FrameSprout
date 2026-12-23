"""Internal model. Source locations are excluded from the frozen structural contract."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

Ref = tuple[str, str]
TYPES = ("integer", "number", "string", "date", "boolean")
RESERVED = re.compile(r"^(?:NUL|CON|AUX|PRN|LPT[1-9¹²³]|COM[1-9¹²³])(?:\.|$)", re.I)


class Problem(Exception):
    """Expected failure with a user-safe diagnosis."""


class AnalysisCancelled(Problem):
    """The caller cancelled this repository run."""


def check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise AnalysisCancelled("分析已取消，请重新运行。")


class Unsupported(Exception):
    """The entry would require behavior outside the finite operation set."""


def allow(condition, message="此语句不在可回放的数据操作范围内。"):
    if not condition:
        raise Unsupported(message)


def require(condition: Any, message: str):
    if not condition:
        raise Problem(message)


def relpath(raw: str, suffixes=()) -> str:
    """Require a portable repository-relative path, even when checking on Linux."""
    require(isinstance(raw, str) and raw and len(raw) < 1024, "Expected a relative file path.")
    path = PurePosixPath(raw.replace("\\", "/"))
    require(
        not path.is_absolute() and not PureWindowsPath(raw).anchor and path.parts,
        "Absolute paths cannot be synthesized. Use a relative path inside the repository.",
    )
    for part in path.parts:
        require(
            part.casefold() not in ("..", ".git", ".framesprout")
            and not RESERVED.match(part)
            and not part.endswith((" ", "."))
            and not re.search(r'[<>:"|?*\x00-\x1f]', part),
            "Unsafe or non-portable path. Use a relative file name without parent traversal.",
        )
    require(
        not suffixes or path.suffix.lower() in suffixes, f"Expected a {' or '.join(suffixes)} file."
    )
    return path.as_posix()


def link(path: Path) -> bool:
    return (
        path.is_symlink()
        or getattr(path, "is_junction", lambda: False)()
        or (path.exists() and bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400))
    )


def contained(root: Path, name: str) -> Path:
    p = root
    for part in PurePosixPath(relpath(name)).parts:
        p = p / part
        require(not link(p), "Links and junctions are not accepted in project paths.")
    require(p.resolve().is_relative_to(root.resolve()), "Path is outside the project.")
    return p


def existing_run(root: Path, name: str, purpose="record") -> Path:
    raw = Path(name)
    require(
        not raw.anchor
        and len(raw.parts) == 3
        and raw.parts[:2] == (".framesprout", "runs")
        and re.fullmatch("[A-Za-z0-9_-]+", raw.name),
        f"Choose a local {purpose} run.",
    )
    folder = root / raw
    require(
        not any(link(p) for p in (folder.parent.parent, folder.parent, folder))
        and folder.resolve().parent == root / ".framesprout" / "runs",
        f"Invalid {purpose} directory.",
    )
    return folder


def dump(path: Path, obj: Any) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")


def load(path: Path, limit=1_000_000) -> dict:
    require(path.is_file() and not link(path), f"Expected a regular file named {path.name}.")
    require(path.stat().st_size <= limit, f"{path.name} exceeds the {limit:,} byte limit.")

    def unique(pairs):
        result = {}
        for k, v in pairs:
            require(k not in result, f"Duplicate JSON key in {path.name}.")
            result[k] = v
        return result

    try:
        data = json.loads(
            path.read_text("utf-8-sig"),
            object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
    except (ValueError, RecursionError) as exc:
        raise Problem(f"Invalid JSON in {path.name}.") from exc
    require(isinstance(data, dict), f"{path.name} must contain a JSON object.")
    return data


def name_ok(name) -> bool:
    return isinstance(name, str) and 0 < len(name) <= 160 and not re.search(r"[\x00-\x1f]", name)


def scalar(v):
    return (isinstance(v, str) and len(v) <= 256 and not re.search(r"[\x00-\x1f]", v)) or (
        isinstance(v, (int, float)) and abs(v) <= 10**15 and math.isfinite(v)
    )


@dataclass
class Column:
    name: str
    kind: str = ""
    evidence: list[dict] = field(default_factory=list)
    fmt: str = ""
    values: list = field(default_factory=list)
    fixed: bool = False
    role: str = ""
    domain: str = ""
    separator: str = ""
    parts: int = 2

    def mark(self, at, why, kind=""):
        item = {"at": at, "reason": why}
        if item not in self.evidence:
            self.evidence.append(item)
        if kind and not self.fixed:
            if self.kind == "integer" and kind == "number":
                self.kind = "number"
            elif not self.kind:
                self.kind = kind
            elif self.kind == "string" and kind == "date":
                self.kind = "date"

    def spec(self):
        data = {"type": self.kind or "string"}
        if self.fmt:
            data["format"] = self.fmt
        if self.values:
            data["values"] = self.values
        return data


@dataclass
class Source:
    path: str
    delimiter: str = ","
    encoding: str = "utf-8"
    header: bool = True
    cols: dict[str, Column] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    def spec(self):
        return {
            "delimiter": self.delimiter,
            "encoding": self.encoding,
            "header": self.header,
            "order": self.order or sorted(self.cols),
            "columns": {k: v.spec() for k, v in sorted(self.cols.items())},
        }


@dataclass
class Analysis:
    entry: str
    sources: dict[str, Source] = field(default_factory=dict)
    joins: list[tuple[Ref, Ref]] = field(default_factory=list)
    filters: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    result: str = ""
    hints: dict = field(default_factory=dict)
    helper_display: dict = field(default_factory=dict)

    def note(self, at: str, message: str, *, blocking=True):
        item = {"at": at, "message": message, "level": "error" if blocking else "review"}
        if item not in self.issues:
            self.issues.append(item)

    @property
    def blocked(self):
        return any(i["level"] == "error" for i in self.issues)

    def column(self, ref: Ref):
        return self.sources[ref[0]].cols[ref[1]]

    def schema(self):
        return {
            "inputs": {k: v.spec() for k, v in sorted(self.sources.items())},
            "joins": [[list(a), list(b)] for a, b in self.joins],
            "filters": [{k: v for k, v in f.items() if k != "at"} for f in self.filters],
            "outputs": self.outputs,
        }

    def evidence(self):
        return {k: {c: col.evidence for c, col in s.cols.items()} for k, s in self.sources.items()}

    def default_expect(self, *, min_rows=1):
        if self.outputs:
            return [{"file": f, "min_rows": min_rows, "columns": []} for f in self.outputs]
        if self.result:
            return [{"variable": self.result, "min_rows": min_rows, "columns": []}]
        return []
