"""Bounded symbolic walk of Python expressions, never importing the analyzed module."""

from __future__ import annotations

import ast
import tokenize
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .forms import column_selection
from .model import Analysis, Column, Problem, Ref, Source, load, name_ok, relpath, require, scalar
from .semantics import infer_domains
from .snapshot_paths import SnapshotFile, join_path

UNKNOWN = object()
# A value from an explicitly staged module. Its runtime type is checked by
# the trusted worker. Never import a project module during analysis.
HELPER = object()
HELPER_RESULT = object()
OPS = {ast.Gt: ">", ast.GtE: ">=", ast.Lt: "<", ast.LtE: "<=", ast.Eq: "==", ast.NotEq: "!="}
REVERSE = {">": "<", ">=": "<=", "<": ">", "<=": ">=", "==": "==", "!=": "!="}
TYPES = {
    "str": "string",
    "string": "string",
    "object": "string",
    "category": "string",
    "bool": "boolean",
    "boolean": "boolean",
    "datetime64[ns]": "date",
}
for bits in ("", "8", "16", "32", "64"):
    TYPES.update({"int" + bits: "integer", "uint" + bits: "integer", "float" + bits: "number"})


@dataclass
class Series:
    refs: list[Ref]
    raw: bool = True
    name: str = ""
    grouped: bool = False
    text: bool = False


@dataclass
class Mask:
    atoms: list[dict]


@dataclass
class Frame:
    sources: list[str]
    columns: dict[str, Ref | None] = field(default_factory=dict)
    sealed: bool = False
    grouped: list[str] = field(default_factory=list)
    stacked: bool = False

    def clone(self):
        return Frame(
            self.sources.copy(), self.columns.copy(), self.sealed, self.grouped.copy(), self.stacked
        )


def strings(value):
    if isinstance(value, str):
        return [value] if name_ok(value) else []
    return value if isinstance(value, list) and all(name_ok(k) for k in value) else []


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + "." + node.attr
    return ""


def read_units(path: Path):
    if path.suffix.lower() == ".ipynb":
        doc = load(path, 20_000_000)
        require(isinstance(doc.get("cells"), list), "Expected a version 4 Jupyter Notebook.")
        for i, c in enumerate(doc["cells"], 1):
            require(isinstance(c, dict), "Malformed Notebook cell.")
            if c.get("cell_type") != "code":
                continue
            source = c.get("source", "")
            if isinstance(source, list) and all(isinstance(v, str) for v in source):
                source = "".join(source)
            require(isinstance(source, str), "Malformed Notebook source.")
            yield f"cell {i}", source
    else:
        require(
            path.is_file() and path.stat().st_size <= 2_000_000, "Expected a Python script under 2 MB."
        )
        with tokenize.open(path) as f:
            yield "", f.read()


class Analyzer:
    def __init__(self, entry: str, hints: dict, *, paths=None, include=()):
        self.paths = paths
        self.included = set()
        for name in include:
            path = PurePosixPath(name).with_suffix("")
            if path.name == "__init__":
                path = path.parent
            self.included.add(".".join(path.parts))
            if path.is_relative_to(PurePosixPath(entry).parent):
                self.included.add(".".join(path.relative_to(PurePosixPath(entry).parent).parts))
        self.model = Analysis(entry, hints=hints)
        self.env = {"__file__": SnapshotFile(entry) if paths else entry}
        self.shared = {}
        self.pandas = set()
        self.numpy = set()
        self.splitters = set()
        self.displays = {"display", "IPython.display.display"}
        self.imports = {}
        self.at = ""
        self.cell = ""
        self.stack = []
        self.steps = 0
        self.used_joins = set()
        self.used_paths = set()
        self.implicit = []
        self.infer_shared = False
        self.local_modules = {}
        self.providers = {}
        self.location = entry

    def place(self, node):
        line = getattr(node, "lineno", 1)
        return f"{self.location}:{self.cell + ':' if self.cell else ''}{line}"

    def warn(self, node, msg, block=True):
        self.model.note(self.place(node), msg, blocking=block)

    def column(self, src: Source, name, at, reason, kind=""):
        require(name_ok(name), "Expected a static, nonempty column name.")
        require(name in src.cols or len(src.cols) < 250, "At most 250 columns per file are supported.")
        c = src.cols.setdefault(name, Column(name))
        c.mark(at, reason, kind)
        return (src.path, name)

    def resolve(self, frame, name, node, why="column access", kind=""):
        require(name_ok(name), "Expected a literal column name.")
        if name in frame.columns:
            ref = frame.columns[name]
            if ref:
                self.model.column(ref).mark(self.place(node), why, kind)
            return ref
        if frame.sealed:
            self.warn(
                node, f"Column {name!r} is absent from the projected columns. Check the projection."
            )
            return None
        if frame.stacked:
            refs = []
            for k in frame.sources:
                src = self.model.sources[k]
                if not src.order or name in src.cols:
                    refs.append(self.column(src, name, self.place(node), "stacked input: " + why, kind))
            if refs:
                frame.columns[name] = refs[0]
                return refs[0]
        owners = [k for k in frame.sources if name in self.model.sources[k].cols]
        if not owners:
            owners = [k for k in frame.sources if not self.model.sources[k].order]
        if not owners:
            self.warn(node, f"Column {name!r} is absent from the declared input schema.")
            return None
        if len(owners) > 1:
            self.warn(
                node,
                f"Assumed {name!r} belongs to {owners[0]}. Confirm the owner in hints.columns.",
                False,
            )
        src = self.model.sources[owners[0]]
        ref = self.column(src, name, self.place(node), why, kind)
        frame.columns[name] = ref
        return ref

    def tag(self, series, node, why, kind):
        if isinstance(series, Series) and series.raw:
            for r in series.refs:
                self.model.column(r).mark(self.place(node), why, kind)

    def source(self, node, path, kwargs):
        m = self.model
        if not isinstance(path, (str, PurePosixPath)):
            location = self.place(node)
            path = m.hints.get("paths", {}).get(location)
            if not path:
                self.warn(
                    node,
                    "Dynamic CSV path. Map this location to the actual relative CSV name in hints.paths.",
                )
                return UNKNOWN
            self.used_paths.add(location)
        key = self.paths.csv(path) if self.paths else relpath(str(path), (".csv",))
        if key in m.outputs:
            return Frame([], {}, True)
        require(len(m.sources) < 64 or key in m.sources, "At most 64 inputs are supported.")
        sep = kwargs.get("sep", kwargs.get("delimiter", ","))
        enc = kwargs.get("encoding", "utf-8")
        require(
            sep in (",", ";", "\t", "|"), "Use a one-character comma, tab, pipe or semicolon separator."
        )
        require(
            isinstance(enc, str)
            and enc.lower() in ("utf-8", "utf-8-sig", "utf8", "gbk", "gb18030", "latin-1", "latin1"),
            "Unsupported CSV encoding.",
        )
        enc = enc.lower().replace("latin1", "latin-1")
        header = kwargs.get("header", "infer")
        provided = strings(kwargs.get("names"))
        require(header in ("infer", 0, None), "Multi-row headers are not supported.")
        require(header is not None or provided, "header=None requires explicit names.")
        require("names" not in kwargs or provided, "Use static names for the header.")
        has_header = header == 0 or (header == "infer" and not provided)
        require(
            not (
                set(kwargs)
                & {
                    "skiprows",
                    "chunksize",
                    "iterator",
                    "converters",
                    "compression",
                    "skipfooter",
                    "dialect",
                    "delim_whitespace",
                    "storage_options",
                    "quoting",
                    "skipinitialspace",
                }
            ),
            "This CSV reader needs custom options. Use a plain CSV demonstration entry.",
        )
        src = m.sources.setdefault(key, Source(key, sep, enc, has_header))
        require(
            (src.delimiter, src.encoding, src.header) == (sep, enc, has_header),
            "The same input was read with conflicting CSV options.",
        )
        if provided:
            require(len(set(provided)) == len(provided), "Duplicate column names in names=.")
            require(
                not src.order or src.order == provided, "The same input has conflicting column orders."
            )
            src.order = provided
        for name, opts in m.hints.get("columns", {}).get(key, {}).items():
            self.column(src, name, "hints", "author-provided type")
            c = src.cols[name]
            c.kind = opts["type"]
            c.fixed = True
            c.values = opts.get("values", [])
            c.fmt = opts.get("format", "")
        f = Frame([key])
        uses = strings(kwargs.get("usecols"))
        require("usecols" not in kwargs or uses, "Use a static list of column names for usecols.")
        for name in provided + uses:
            f.columns[name] = self.column(src, name, self.place(node), "read_csv definition")
        if uses:
            f.columns = {k: f.columns[k] for k in uses}
            f.sealed = True
        elif provided:
            f.sealed = True
        dates = strings(kwargs.get("parse_dates"))
        require(
            "parse_dates" not in kwargs or dates or kwargs["parse_dates"] is False,
            "Use a literal list of column names for parse_dates.",
        )
        for name in dates:
            r = self.resolve(f, name, node, "read_csv parse_dates", "date")
            fmt = kwargs.get("date_format", "")
            if isinstance(fmt, dict):
                fmt = fmt.get(name, "")
            if r and fmt:
                require(isinstance(fmt, str), "Use a literal date format.")
                m.column(r).fmt = fmt
        dtypes = kwargs.get("dtype", {})
        require(isinstance(dtypes, dict), "Use a column-to-type mapping for dtype.")
        for name, t in dtypes.items():
            typ = TYPES.get(str(t).lower())
            require(typ, "Unsupported dtype. Use a simple string, number, date or boolean type.")
            self.resolve(f, name, node, "read_csv dtype", typ)
        idx = kwargs.get("index_col")
        if idx is not None and idx is not False:
            if idx == 0 and provided:
                idx = provided[0]
            require(strings(idx), "Use column names for index_col.")
            for name in strings(idx):
                self.resolve(f, name, node, "read_csv index")
        return f

    def merge(self, node, left, right, kwargs):
        require(
            isinstance(left, Frame) and isinstance(right, Frame),
            "Could not identify both merge inputs.",
        )
        lkeys = strings(kwargs.get("left_on", kwargs.get("on")))
        rkeys = strings(kwargs.get("right_on", kwargs.get("on")))
        if not lkeys and not rkeys:
            require(
                not any(
                    k in kwargs for k in ("on", "left_on", "right_on", "left_index", "right_index")
                ),
                "Dynamic or index joins need explicit column names.",
            )
            require(
                len(left.sources) == len(right.sources) == 1, "Use explicit keys in chained merges."
            )
            pair = left.sources[0], right.sources[0]
            for i, j in enumerate(self.model.hints.get("joins", [])):
                if (j["left"], j["right"]) == pair:
                    lkeys = rkeys = j["on"]
                    self.used_joins.add(i)
                    break
            if not lkeys and self.infer_shared and left.sealed and right.sealed:
                shared = set(left.columns) & set(right.columns)
                if len(shared) == 1:
                    lkeys = rkeys = sorted(shared)
                    self.warn(node, f"唯一同名列 {lkeys[0]!r} 暂作关联键，请复核。", False)
            if not lkeys:
                self.warn(
                    node,
                    f"Implicit join between {pair[0]} and {pair[1]}. Confirm the shared columns in hints.joins.",
                )
            else:
                self.implicit.append((pair, set(lkeys), self.place(node)))
        require(len(lkeys) == len(rkeys), "Merge key arity mismatch.")
        for a, b in zip(lkeys, rkeys, strict=True):
            left_ref = self.resolve(left, a, node, "join key")
            right_ref = self.resolve(right, b, node, "join key")
            require(left_ref and right_ref, "Derived merge keys require explicit source columns.")
            self.model.joins.append((left_ref, right_ref))
        merged = Frame(
            list(dict.fromkeys(left.sources + right.sources)), sealed=left.sealed and right.sealed
        )
        common = (set(left.columns) & set(right.columns)) - {
            a for a, b in zip(lkeys, rkeys, strict=True) if a == b
        }
        suffix = kwargs.get("suffixes", ["_x", "_y"])
        require(len(strings(suffix)) == 2, "Use two literal suffixes.")
        for side, s in zip([left, right], suffix, strict=True):
            for k, r in side.columns.items():
                merged.columns.setdefault(k + s if k in common else k, r)
        return merged

    def mask(self, ser, op, values, node):
        if not (
            isinstance(ser, Series)
            and ser.raw
            and len(ser.refs) == 1
            and values
            and all(scalar(v) for v in values)
        ):
            self.warn(
                node,
                "Cannot synthesize this predicate. Use a direct column compared to literal values.",
                not self.paths,
            )
            return Mask([])
        r = ser.refs[0]
        x = values[0]
        kind = (
            "boolean"
            if isinstance(x, bool)
            else "integer"
            if isinstance(x, int)
            else "number"
            if isinstance(x, float)
            else "string"
        )
        self.tag(ser, node, "predicate " + op, kind)
        return Mask(
            [{"file": r[0], "column": r[1], "op": op, "values": values, "at": self.place(node)}]
        )

    def subscript(self, node):
        left = node.value
        loc = isinstance(left, ast.Attribute) and left.attr in ("loc", "iloc")
        if loc:
            require(
                self.paths or left.attr != "iloc" or isinstance(node.slice, ast.Slice),
                "Positional iloc cannot identify input columns. Use named columns.",
            )
            left = left.value
        obj = self.value(left)
        sub = self.value(node.slice)
        if obj is HELPER_RESULT:
            return HELPER_RESULT
        if loc and node.value.attr == "iloc":
            if isinstance(obj, Series):
                return (
                    Series(obj.refs.copy(), False, obj.name)
                    if isinstance(node.slice, (ast.Slice, ast.List))
                    else UNKNOWN
                )
            if not isinstance(obj, Frame):
                return UNKNOWN
            if not isinstance(node.slice, ast.Tuple):
                return obj.clone()
            require(len(node.slice.elts) == 2, "Expected iloc[row, column].")
            idx = node.slice.elts[1]
            if isinstance(idx, ast.Slice) and not any((idx.lower, idx.upper, idx.step)):
                return obj.clone()
            names = list(obj.columns)
            if not obj.sealed:
                self.warn(node, "iloc 选列依赖文件列序，请用显式列名或 names= 确认顺序。", False)
                return Series([], False) if type(sub[1]) is int else obj.clone()
            selector = sub[1]
            if isinstance(idx, ast.Slice):
                parts = [self.value(k) if k else None for k in (idx.lower, idx.upper, idx.step)]
                if all(k is None or type(k) is int for k in parts):
                    selector = slice(*parts)
                else:
                    return obj.clone()
            if type(selector) is int or isinstance(selector, slice):
                sub = [sub[0], names[selector]]
            elif isinstance(selector, list) and all(type(k) is int for k in selector):
                sub = [sub[0], [names[k] for k in selector]]
            else:
                return obj.clone()
        if not isinstance(obj, Frame):
            if isinstance(obj, (dict, list)) and isinstance(sub, (int, str)):
                try:
                    return obj[sub]
                except (IndexError, KeyError, TypeError):
                    pass
            return UNKNOWN
        if loc and isinstance(node.slice, ast.Tuple) and len(sub) == 2:
            rows, sub = sub
            if isinstance(rows, Mask):
                self.model.filters.extend(rows.atoms)
            if self.paths and isinstance(node.slice.elts[1], ast.Slice) and sub is UNKNOWN:
                return obj.clone()
        if isinstance(sub, Mask):
            self.model.filters.extend(sub.atoms)
            return obj.clone()
        keys = strings(sub)
        if keys:
            refs = {k: self.resolve(obj, k, node) for k in keys}
            if isinstance(sub, str):
                return Series([refs[sub]] if refs[sub] else [], bool(refs[sub]), sub, bool(obj.grouped))
            return Frame(obj.sources.copy(), refs, True, obj.grouped.copy())
        if isinstance(node.slice, ast.Slice):
            return obj.clone()
        self.warn(node, "Dynamic selection. Supply static columns or a literal filter.", not self.paths)
        return obj.clone()

    def frame_call(self, node, x, method, args, kw):
        def arg(i, key=None):
            return args[i] if len(args) > i else kw.get(key, UNKNOWN)

        def cols(key):
            return strings(arg(0, key))

        def agg(name, func):
            func = func if isinstance(func, str) else ""
            kind = "number" if func in ("sum", "mean", "median", "std", "var", "prod") else ""
            self.resolve(x, name, node, "aggregate " + func, kind)

        if method in ("nlargest", "nsmallest"):
            # The method preserves the frame's columns. A ranking column must
            # be orderable by pandas; explicit numeric/date hints remain authoritative.
            fields = strings(arg(1, "columns"))
            require(fields, "Use explicit ranking columns or provide a reviewed example.")
            for name in fields:
                self.resolve(x, name, node, method, "number")
            return x.clone()
        if method == "merge":
            props = dict(kw)
            if len(args) > 2:
                props["on"] = args[2]
            return self.merge(node, x, arg(0, "right"), props)
        if method == "to_csv":
            p = arg(0, "path_or_buf")
            if p is UNKNOWN and not args and "path_or_buf" not in kw:
                return UNKNOWN
            require(isinstance(p, (str, PurePosixPath)), "Use a fixed relative path for CSV output.")
            file = self.paths.csv(p, reading=False) if self.paths else relpath(str(p), (".csv",))
            require(
                file not in self.model.sources,
                "An output would replace an input. Choose a new output path.",
            )
            if file not in self.model.outputs:
                self.model.outputs.append(file)
            return UNKNOWN
        if method == "groupby":
            group = cols("by")
            require(group, "Use named groupby columns.")
            out = x.clone()
            out.grouped = group
            for c in group:
                ref = self.resolve(out, c, node, "groupby")
                if ref:
                    self.model.column(ref).role = "category"
            return out
        if method in ("agg", "aggregate"):
            mapping = arg(0, "func")
            names = []
            if isinstance(mapping, dict):
                for k, v in mapping.items():
                    for fn in strings(v):
                        agg(k, fn)
                    names.append(k)
            elif not args and kw:
                for k, t in kw.items():
                    if k in ("axis", "engine", "engine_kwargs"):
                        continue
                    require(
                        isinstance(t, list) and len(t) == 2,
                        "Use named aggregations with literal column names.",
                    )
                    agg(*t)
                    names.append(k)
            else:
                return x.clone()
            return Frame(x.sources.copy(), dict.fromkeys(x.grouped + names), True)
        if method in (
            "sum",
            "mean",
            "min",
            "max",
            "median",
            "count",
            "size",
            "std",
            "nunique",
            "prod",
            "var",
        ):
            for name in list(x.columns):
                if name not in x.grouped:
                    agg(name, method)
            return Frame(x.sources.copy(), dict.fromkeys(x.columns), x.sealed)
        if method == "rename":
            mapping = kw.get("columns", arg(0) if kw.get("axis") in (1, "columns") else {})
            require(isinstance(mapping, dict), "Use a fixed rename(columns=...) mapping.")
            out = x if kw.get("inplace") is True else x.clone()
            for old, new in mapping.items():
                require(name_ok(new), "Invalid target column.")
                ref = self.resolve(out, old, node, "rename source")
                out.columns.pop(old, None)
                out.columns[new] = ref
            return out
        if method == "assign":
            out = x.clone()
            for k in kw:
                out.columns[k] = None
            return out
        if method in ("drop", "pop"):
            labels = kw.get("columns")
            if method == "pop" or kw.get("axis") in (1, "columns"):
                labels = arg(0, "labels")
            out = x if method == "pop" or kw.get("inplace") is True else x.clone()
            for c in strings(labels):
                ref = self.resolve(out, c, node, method)
                out.columns.pop(c, None)
                if method == "pop":
                    return Series([ref] if ref else [], bool(ref), c)
            return out
        if method == "astype":
            specs = arg(0, "dtype")
            if isinstance(specs, dict):
                for col, t in specs.items():
                    self.resolve(x, col, node, "astype", TYPES.get(str(t).lower(), ""))
            return x.clone()
        if method in (
            "sort_values",
            "set_index",
            "drop_duplicates",
            "duplicated",
            "dropna",
            "pivot",
            "pivot_table",
            "sort_index",
        ):
            fields = strings(kw.get("subset"))
            if method in ("sort_values", "set_index"):
                fields += cols("by" if method == "sort_values" else "keys")
            if method.startswith("pivot"):
                for k in ("values", "columns", "index"):
                    fields += strings(kw.get(k))
            for c in fields:
                self.resolve(x, c, node, method)
            return x.clone()
        if method in (
            "copy",
            "reset_index",
            "head",
            "tail",
            "round",
            "fillna",
            "sample",
            "replace",
            "describe",
            "ffill",
            "bfill",
        ):
            return x.clone()
        if method in ("query", "eval", "apply", "join", "pipe", "filter", "melt"):
            self.warn(
                node,
                f"Unsupported DataFrame.{method} transform. Use explicit selection or merge keys.",
                not self.paths,
            )
        return UNKNOWN

    def call(self, node):
        attr = isinstance(node.func, ast.Attribute)
        fname = dotted(node.func)
        method = node.func.attr if attr else fname
        root = fname.split(".")[0]
        pdcall = (attr and root in self.pandas) or (not attr and fname in self.imports)
        obj = self.value(node.func.value) if attr and not pdcall else UNKNOWN
        if not attr and fname in self.imports:
            method = self.imports[fname]
        args = [self.value(a) for a in node.args]
        kw = {a.arg: self.value(a.value) for a in node.keywords}

        def get(i, k=None, default=UNKNOWN):
            return args[i] if len(args) > i else kw.get(k, default)

        first = get(0)
        if pdcall and method == "read_csv":
            require(len(args) <= 1 and None not in kw, "Use explicit CSV keyword arguments.")
            return self.source(node, get(0, "filepath_or_buffer"), kw)
        if (
            self.paths
            and fname in self.splitters
            and len(args) == 2
            and isinstance(first, Frame)
            and isinstance(args[1], Series)
        ):
            return [first.clone(), first.clone(), args[1], args[1]]
        if (
            self.paths
            and pdcall
            and method == "DataFrame"
            and isinstance(first, dict)
            and all(name_ok(k) for k in first)
        ):
            return Frame([], dict.fromkeys(first), True)
        if (
            self.paths
            and pdcall
            and method == "concat"
            and isinstance(first, list)
            and first
            and all(isinstance(t, Frame) for t in first)
            and kw.get("axis", 0) == 0
        ):
            sources = list(dict.fromkeys(k for t in first for k in t.sources))
            return Frame(sources, stacked=True)
        if self.paths and pdcall and method == "get_dummies" and isinstance(first, Frame):
            for name in strings(kw.get("columns")):
                self.resolve(first, name, node, "dummy variable")
            return first.clone()
        if pdcall and method == "merge":
            if len(args) > 3:
                kw["on"] = args[3]
            return self.merge(node, get(0, "left"), get(1, "right"), kw)
        if pdcall and method in ("to_numeric", "to_datetime"):
            ser = get(0, "arg")
            self.tag(ser, node, method, "date" if method == "to_datetime" else "number")
            if isinstance(ser, Series):
                fmt = kw.get("format")
                for ref in ser.refs:
                    if fmt:
                        require(name_ok(fmt), "Use a static date format.")
                        self.model.column(ref).fmt = fmt
                    if kw.get("unit"):
                        self.model.column(ref).kind = "integer"
                return ser
            return UNKNOWN
        output = fname == "print" or (self.cell and fname in self.displays)
        if output and self.location == self.model.entry:
            for i, arg in enumerate(args):
                if isinstance(arg, (Frame, Series)) or arg is HELPER_RESULT or arg is UNKNOWN:
                    # A named but opaque transform must not fall back to its input.
                    self.model.result = "@display"
                    self.model.helper_display = {
                        "line": node.lineno,
                        "col": node.col_offset,
                        "arg": i,
                        "scope": self.stack[-1] if self.stack else "<module>",
                        "cell": self.cell,
                        "kind": "print" if fname == "print" else "display",
                    }
            return None
        if obj is HELPER_RESULT and method == "to_csv":
            return self.frame_call(node, Frame([]), method, args, kw)
        if obj is HELPER or obj is HELPER_RESULT or self.env.get(fname) is HELPER:
            return HELPER_RESULT
        if fname in ("Path.cwd", "pathlib.Path.cwd"):
            return PurePosixPath(".")
        if fname in ("Path", "pathlib.Path", "os.path.join", "os.path.dirname") or (
            self.paths and fname == "os.path.abspath"
        ):
            if all(isinstance(a, (str, PurePosixPath)) for a in args):
                path = join_path(args)
                return path.parent if fname == "os.path.dirname" else path
        if isinstance(obj, PurePosixPath):
            if method in ("resolve", "absolute"):
                return obj
            if method == "joinpath" and all(isinstance(a, str) for a in args):
                return obj.joinpath(*args)
        if fname in ("str", "list", "tuple", "set"):
            if fname == "str" and isinstance(first, (str, int, PurePosixPath)):
                return str(first)
            if fname != "str" and isinstance(first, (list, dict)):
                return list(first)
        if isinstance(obj, Frame):
            return self.frame_call(node, obj, method, args, kw)
        if isinstance(obj, Series):
            if (
                self.paths
                and method in ("split", "rsplit")
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "str"
            ):
                delim = get(0, "pat", " ")
                if delim is None:
                    delim = " "
                limit = kw.get("n", -1)
                if (
                    isinstance(delim, str)
                    and 1 <= len(delim) <= 10
                    and not any(ord(ch) < 32 for ch in delim)
                    and type(limit) is int
                ):
                    for ref in obj.refs:
                        col = self.model.column(ref)
                        if not col.fixed and not col.separator:
                            col.separator = delim
                            col.parts = limit + 1 if 1 <= limit <= 7 else 2
                return Series(obj.refs.copy(), False, obj.name)
            if method == "isin":
                return self.mask(obj, "in", first if isinstance(first, list) else [], node)
            if method == "between":
                lower, upper = get(0, "left"), get(1, "right")
                inclusive = get(2, "inclusive", "both")
                require(
                    inclusive in ("both", "neither", "left", "right"), "Use a fixed inclusive option."
                )
                lop = ">=" if inclusive in ("both", "left") else ">"
                rop = "<=" if inclusive in ("both", "right") else "<"
                return Mask(
                    self.mask(obj, lop, [lower], node).atoms + self.mask(obj, rop, [upper], node).atoms
                )
            if method in ("gt", "ge", "lt", "le", "eq", "ne"):
                return self.mask(
                    obj, dict(gt=">", ge=">=", lt="<", le="<=", eq="==", ne="!=")[method], [first], node
                )
            if method == "astype":
                self.tag(obj, node, "astype", TYPES.get(str(first).lower(), ""))
                return obj
            if method == "to_csv":
                return self.frame_call(node, Frame([]), method, args, kw)
            if self.paths and method in ("quantile", "clip"):
                self.tag(obj, node, method, "number")
                return UNKNOWN if method == "quantile" else Series(obj.refs.copy(), False, obj.name)
            if method in (
                "sum",
                "mean",
                "std",
                "median",
                "min",
                "max",
                "agg",
                "count",
                "nunique",
                "size",
            ):
                if method in ("sum", "mean", "median", "std"):
                    self.tag(obj, node, "aggregate " + method, "number")
                return Series([], False, obj.name) if obj.grouped else UNKNOWN
            if method == "reset_index":
                return Frame([], {}, False)
            if method in ("notna", "isna", "notnull", "isnull", "contains", "startswith", "endswith"):
                self.warn(
                    node, f"Predicate {method} needs author-supplied examples in hints.columns.", False
                )
                return Mask([])
            return Series(obj.refs.copy(), False, obj.name, obj.grouped)
        if fname in self.providers:
            child, target = self.providers[fname]
            return child.invoke(child.env.get(target), args, get)
        return self.invoke(self.env.get(fname), args, get)

    def invoke(self, fn, args, get):
        if isinstance(fn, ast.FunctionDef):
            require(
                fn.name not in self.stack and len(self.stack) < 5,
                "Recursive call or helper nesting beyond 5 levels.",
            )
            prev = self.env
            self.env = prev.copy()
            params = fn.args.posonlyargs + fn.args.args
            base = len(params) - len(fn.args.defaults)
            for i, arg in enumerate(params):
                fallback = self.value(fn.args.defaults[i - base]) if i >= base else UNKNOWN
                self.env[arg.arg] = get(i, arg.arg, fallback)
            self.stack.append(fn.name)
            try:
                return self.statements(fn.body)
            finally:
                self.stack.pop()
                self.env = prev
        return UNKNOWN

    def value(self, node):
        self.steps += 1
        require(self.steps <= 60000, "Analysis exceeds the 60,000 expression budget.")
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self.env.get(
                node.id, node.id if node.id in ("int", "float", "bool", "str") else UNKNOWN
            )
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [self.value(e) for e in node.elts]
        if isinstance(node, ast.Dict):
            return {self.value(k): self.value(v) for k, v in zip(node.keys, node.values, strict=True)}
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.Subscript):
            return self.subscript(node)
        if self.paths and column_selection(node):
            # The prefix-filtered names are resolved from actual columns by replay.
            # Keep the fixed portion of a list expression as source evidence.
            self.warn(node, "按前缀或后缀筛选的动态列将在回放时从表头确认。", False)
            return []
        if isinstance(node, ast.Attribute):
            if (
                self.paths
                and isinstance(node.value, ast.Name)
                and node.value.id in self.numpy
                and node.attr in TYPES
            ):
                return node.attr
            obj = self.value(node.value)
            if obj is HELPER or obj is HELPER_RESULT:
                return obj
            if isinstance(obj, PurePosixPath) and node.attr == "parent":
                return obj.parent
            if isinstance(obj, Series):
                if node.attr == "dt":
                    self.tag(obj, node, "datetime accessor", "date")
                elif node.attr == "str":
                    self.tag(obj, node, "text accessor", "string")
                return Series(obj.refs, False, obj.name)
            if isinstance(obj, Frame) and node.attr not in (
                "columns",
                "index",
                "size",
                "dtypes",
                "shape",
                "empty",
                "values",
                "ndim",
                "T",
                "plot",
                "style",
                "attrs",
            ):
                ref = self.resolve(obj, node.attr, node)
                return Series([ref] if ref else [], bool(ref), node.attr)
        if isinstance(node, ast.JoinedStr):
            parts = []
            length = 0
            for v in node.values:
                if isinstance(v, ast.FormattedValue) and (v.format_spec or v.conversion != -1):
                    return UNKNOWN
                piece = self.value(v.value if isinstance(v, ast.FormattedValue) else v)
                if not isinstance(piece, (str, int, PurePosixPath)):
                    return UNKNOWN
                text = str(piece)
                length += len(text)
                require(length <= 4096, "Formatted expression is too large.")
                parts.append(text)
            return "".join(parts)
        if isinstance(node, ast.UnaryOp):
            v = self.value(node.operand)
            if isinstance(node.op, ast.USub) and isinstance(v, (int, float)):
                return -v
            if isinstance(node.op, ast.Invert) and isinstance(v, Mask) and len(v.atoms) == 1:
                neg = {
                    ">": "<=",
                    ">=": "<",
                    "<": ">=",
                    "<=": ">",
                    "==": "!=",
                    "!=": "==",
                    "in": "not in",
                    "not in": "in",
                }
                a = v.atoms[0]
                return Mask([{**a, "op": neg[a["op"]]}])
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = self.value(node.left), self.value(node.comparators[0])
            op = OPS.get(type(node.ops[0]))
            if op and isinstance(a, Series):
                return self.mask(a, op, [b], node)
            if op and isinstance(b, Series):
                return self.mask(b, REVERSE[op], [a], node)
        if isinstance(node, ast.BinOp):
            a, b = self.value(node.left), self.value(node.right)
            if isinstance(node.op, ast.BitAnd) and isinstance(a, Mask) and isinstance(b, Mask):
                require(len(a.atoms) + len(b.atoms) <= 256, "Too many filter conditions.")
                return Mask(a.atoms + b.atoms)
            if isinstance(node.op, ast.BitOr) and isinstance(a, Mask) and isinstance(b, Mask):
                terms = a.atoms + b.atoms
                if terms and all(
                    t["op"] in ("==", "in")
                    and (t["file"], t["column"]) == (terms[0]["file"], terms[0]["column"])
                    for t in terms
                ):
                    require(sum(len(t["values"]) for t in terms) <= 1024, "Too many filter values.")
                    return Mask(
                        [{**terms[0], "op": "in", "values": [v for t in terms for v in t["values"]]}]
                    )
                self.warn(
                    node, "Disjunctions across different fields require a simpler demonstration entry."
                )
                return Mask([])
            if (
                isinstance(node.op, ast.Div)
                and isinstance(a, PurePosixPath)
                and isinstance(b, (str, PurePosixPath))
            ):
                return a / b
            if isinstance(node.op, ast.Add) and isinstance(a, (str, list)) and type(a) is type(b):
                require(len(a) + len(b) <= 4096, "Constant expression is too large.")
                return a + b
            if isinstance(a, Series) or isinstance(b, Series):
                kind = (
                    "string"
                    if isinstance(node.op, ast.Add)
                    and any(
                        isinstance(v, str) or (self.paths and isinstance(v, Series) and v.text)
                        for v in (a, b)
                    )
                    else "number"
                )
                for ser in (a, b):
                    self.tag(ser, node, "arithmetic", kind)
                return Series([], False, text=kind == "string")
        return UNKNOWN

    def assign(self, target, what, node):
        if isinstance(target, ast.Name):
            self.env[target.id] = what
            if not self.stack and not self.model.helper_display:
                if (
                    (what is UNKNOWN and self.model.result != target.id)
                    or what is HELPER_RESULT
                    or (isinstance(what, (Frame, Series)) and not what.grouped)
                ):
                    self.model.result = target.id
                elif self.model.result == target.id:
                    self.model.result = ""
        elif isinstance(target, ast.Subscript):
            key = target.slice
            obj = target.value
            if (
                isinstance(obj, ast.Attribute)
                and obj.attr in ("loc", "iloc")
                and isinstance(key, ast.Tuple)
            ):
                if self.paths:
                    self.value(key.elts[0])
                obj = obj.value
                key = key.elts[-1]
            base = self.value(obj)
            if isinstance(base, Frame):
                for c in strings(self.value(key)):
                    base.columns[c] = None
                    if isinstance(what, Series) and what.raw and len(what.refs) == 1:
                        base.columns[c] = what.refs[0]
                if not self.stack and not self.model.helper_display and isinstance(obj, ast.Name):
                    self.model.result = obj.id
        elif isinstance(target, (ast.List, ast.Tuple)) and isinstance(what, list):
            for name, v in zip(target.elts, what, strict=True):
                self.assign(name, v, node)

    def path_guard(self, test):
        """Recognize only a snapshot membership test. Never consult os.path on the host."""
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            result = self.path_guard(test.operand)
            return not result if type(result) is bool else UNKNOWN
        if not isinstance(test, ast.Call) or test.keywords:
            return UNKNOWN
        fn = dotted(test.func)
        if fn in ("os.path.exists", "os.path.isfile", "os.path.isdir") and len(test.args) == 1:
            raw = self.value(test.args[0])
        elif (
            isinstance(test.func, ast.Attribute)
            and test.func.attr in ("exists", "is_file", "is_dir")
            and not test.args
        ):
            raw = self.value(test.func.value)
            if not isinstance(raw, PurePosixPath):
                return UNKNOWN
        else:
            return UNKNOWN
        if isinstance(raw, (str, PurePosixPath)):
            return self.paths.exists(raw, kind=test.func.attr.replace("is_", "is"))
        return UNKNOWN

    def statements(self, body):
        for s in body:
            try:
                if (
                    isinstance(s, ast.ImportFrom)
                    and self.paths
                    and self.location == self.model.entry
                    and s.module in self.paths.modules
                ):
                    if s.module not in self.local_modules:
                        path, units = self.paths.modules[s.module]
                        child = Analyzer(path, self.model.hints, paths=self.paths)
                        child.model = self.model
                        child.infer_shared = self.infer_shared
                        child.used_paths = self.used_paths
                        child.used_joins = self.used_joins
                        child.implicit = self.implicit
                        previous = self.model.result
                        child.statements(ast.parse(units[0][1]).body)
                        self.model.result = previous
                        self.local_modules[s.module] = child
                    child = self.local_modules[s.module]
                    for a in s.names:
                        alias = a.asname or a.name
                        item = child.env.get(a.name)
                        if isinstance(item, ast.FunctionDef):
                            self.providers[alias] = (child, a.name)
                        elif isinstance(item, (Frame, Series)):
                            self.env[alias] = item
                        else:
                            self.warn(s, "Cannot infer this sibling import.")
                elif isinstance(s, ast.Import):
                    for a in s.names:
                        if a.name == "pandas":
                            self.pandas.add(a.asname or "pandas")
                        elif a.name == "numpy":
                            self.numpy.add(a.asname or "numpy")
                        elif a.name in self.included:
                            self.env[a.asname or a.name.split(".")[0]] = HELPER
                elif (
                    self.paths
                    and isinstance(s, ast.ImportFrom)
                    and s.module == "sklearn.model_selection"
                ):
                    for a in s.names:
                        if a.name == "train_test_split":
                            self.splitters.add(a.asname or a.name)
                elif isinstance(s, ast.ImportFrom) and s.module == "IPython.display":
                    self.displays.update(a.asname or a.name for a in s.names if a.name == "display")
                elif isinstance(s, ast.ImportFrom) and s.module == "pandas":
                    for a in s.names:
                        self.imports[a.asname or a.name] = a.name
                elif isinstance(s, ast.ImportFrom) and self.included:
                    for a in s.names:
                        if s.module in self.included or f"{s.module}.{a.name}" in self.included:
                            if a.name == "*":
                                self.warn(s, "Use named imports for included helpers.")
                            self.env[a.asname or a.name] = HELPER
                elif isinstance(s, ast.FunctionDef):
                    self.env[s.name] = s
                elif isinstance(s, ast.Return):
                    return self.value(s.value)
                elif isinstance(s, (ast.AnnAssign, ast.Assign)):
                    val = self.value(s.value)
                    for t in s.targets if isinstance(s, ast.Assign) else [s.target]:
                        self.assign(t, val, s)
                elif isinstance(s, ast.Expr):
                    previous_display = self.model.helper_display
                    val = self.value(s.value)
                    if (
                        self.cell
                        and (
                            isinstance(val, (Frame, Series))
                            or val is HELPER_RESULT
                            or (val is UNKNOWN and previous_display is self.model.helper_display)
                        )
                        and s == body[-1]
                        and not self.stack
                    ):
                        self.model.result = "@display"
                        self.model.helper_display = {"cell": self.cell, "kind": "expression"}
                elif (
                    isinstance(s, ast.If)
                    and isinstance(s.test, ast.Compare)
                    and isinstance(s.test.left, ast.Name)
                    and s.test.left.id == "__name__"
                    and len(s.test.ops) == 1
                    and isinstance(s.test.ops[0], ast.Eq)
                    and isinstance(s.test.comparators[0], ast.Constant)
                    and s.test.comparators[0].value == "__main__"
                ):
                    self.statements(s.body if self.location == self.model.entry else s.orelse)
                elif (
                    self.paths
                    and isinstance(s, ast.If)
                    and type(choice := self.path_guard(s.test)) is bool
                ):
                    previous = self.paths.guards.setdefault(self.place(s), choice)
                    require(previous == choice, "同一处路径判断有不同结果，需手动复核。")
                    self.warn(s, "按原始仓库快照选择路径分支，未查询主机。", False)
                    self.statements(s.body if choice else s.orelse)
                elif (
                    self.paths
                    and isinstance(s, ast.For)
                    and isinstance(s.target, ast.Name)
                    and not s.orelse
                ):
                    values = self.value(s.iter)
                    if (
                        isinstance(values, list)
                        and len(values) <= 32
                        and all(isinstance(v, str) for v in values)
                    ):
                        if any(
                            isinstance(n, (ast.For, ast.While, ast.Return, ast.Continue, ast.Break))
                            for line in s.body
                            for n in ast.walk(line)
                        ):
                            self.warn(s, "未推断嵌套循环或跳转中的字段，回放将在此处停止。", False)
                            continue
                        for val in values:
                            self.env[s.target.id] = val
                            self.statements(s.body)
                    else:
                        self.warn(s, "只分析最多 32 个静态字段名的循环。", False)
                elif any(
                    isinstance(child, ast.Call)
                    and (
                        dotted(child.func).split(".")[-1] in ("read_csv", "merge", "to_csv")
                        or (
                            dotted(child.func) in ({"print"} | self.displays)
                            and any(not isinstance(a, ast.Constant) for a in child.args)
                        )
                    )
                    for child in ast.walk(s)
                ):
                    self.warn(
                        s, "A data operation occurs inside unsupported control flow.", not self.paths
                    )
            except Problem as exc:
                self.warn(s, str(exc))
            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                AttributeError,
                RecursionError,
                OverflowError,
            ):
                self.warn(s, "Expression not supported. Simplify the operation and rerun scan.")
        return UNKNOWN

    def run(self, path):
        return self.run_units(read_units(path))

    def run_units(self, units):
        m = self.model
        for cell, source in units:
            self.cell = cell
            if cell and any(line.lstrip().startswith(("%", "!", "?")) for line in source.splitlines()):
                magic = [
                    line.lstrip()
                    for line in source.splitlines()
                    if line.lstrip().startswith(("%", "!", "?"))
                ]
                setup = self.paths and all(
                    t.startswith(("!pip install ", "%pip install ", "%matplotlib ")) for t in magic
                )
                m.note(
                    cell,
                    "Magic or shell syntax is outside the supported Python subset.",
                    blocking=not setup,
                )
                continue
            try:
                tree = ast.parse(source)
            except SyntaxError as exc:
                m.note(f"{cell or m.entry}:{exc.lineno}", "Python syntax error.")
                continue
            self.statements(tree.body)
        if not m.sources:
            m.note(m.entry, "No supported CSV input found. Output-only files do not count as inputs.")
        for k in set(m.hints.get("columns", {})) - set(m.sources):
            m.note(m.entry, f"Unknown input in hints: {k}.")
        if self.used_paths != set(m.hints.get("paths", {})):
            m.note(m.entry, "Stale path hint. Recheck current read_csv locations with scan --draft.")
        for pair, keys, at in self.implicit:
            actual = set(m.sources[pair[0]].cols) & set(m.sources[pair[1]].cols)
            if actual != keys:
                m.note(at, "Implicit merge keys disagree with the shared columns. Make on= explicit.")
        if len(self.used_joins) != len(m.hints.get("joins", [])):
            m.note(m.entry, "Unused implicit join hint. Check the left and right source paths.")
        for src in m.sources.values():
            if not src.cols and src.path in self.shared:
                for field_name, (kind, where) in self.shared[src.path].items():
                    self.column(src, field_name, where, "同目录入口引用相同的缺失 CSV（推断）", kind)
                m.note(src.path, "从同目录其他入口推断列名与类型，仅用于模拟，请复核。", blocking=False)
            if self.paths:
                infer_domains(src)
            if not src.cols:
                m.note(src.path, "No column names found. Add them under hints.columns.")
            if src.order and set(src.order) != set(src.cols):
                m.note(src.path, "names= disagrees with inferred column names.")
            for name, c in src.cols.items():
                if not c.kind:
                    c.kind = provisional_type(name)
                    c.mark(src.path, "fallback type (review)", c.kind)
                    m.note(
                        src.path,
                        f"Provisional type for {name!r}: {c.kind}. Override via column hints if needed.",
                        blocking=False,
                    )
        paths = list(m.sources) + m.outputs
        if len({s.casefold() for s in paths}) != len(paths):
            m.note(m.entry, "CSV paths differ only in case. Use distinct portable names.")
        return m


def provisional_type(name: str):
    """Last resort for identifiers with no stronger evidence. Every guess is reviewable."""
    key = name.lower().replace(" ", "_")
    if key in {
        "id",
        "age",
        "year",
        "month",
        "count",
        "qty",
        "quantity",
        "units",
        "数量",
        "年龄",
    } or key.endswith(("_id", "_count", "编号")):
        return "integer"
    if key in {"date", "timestamp", "日期"} or key.endswith(("_date", "_at", "日期")):
        return "date"
    if key in {
        "amount",
        "cost",
        "price",
        "sales",
        "score",
        "total",
        "value",
        "rate",
        "revenue",
        "单价",
        "价格",
        "金额",
    } or key.endswith(("_price", "_amount", "_cost", "_score", "金额")):
        return "number"
    if key.startswith(("is_", "has_")):
        return "boolean"
    return "string"


def analyze(path: Path, entry: str, hints=None, *, include=()):
    return Analyzer(entry, hints or {}, include=include).run(path)
