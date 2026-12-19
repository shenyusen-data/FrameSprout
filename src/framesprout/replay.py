"""A closed interpreter for tabular operations. Repository Python is never evaluated.

All reads are byte buffers chosen by the caller. File outputs are held in memory.
There is no module loader, general attribute lookup, or dynamic callable dispatch.
"""

from __future__ import annotations

import ast
import io
import operator
from pathlib import PurePosixPath

import pandas as pd

from .analyze import TYPES, dotted
from .model import relpath

TABLE = (pd.DataFrame, pd.Series)
AGGS = {
    "mean",
    "sum",
    "count",
    "size",
    "median",
    "nunique",
    "min",
    "max",
    "std",
    "var",
    "prod",
    "first",
    "last",
}
BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
}
FRAME_OPS = {
    "head",
    "tail",
    "copy",
    "dropna",
    "fillna",
    "drop_duplicates",
    "rename",
    "drop",
    "round",
    "sort_values",
    "reset_index",
    "set_index",
    "value_counts",
    "describe",
    "pivot",
    "isin",
    "between",
    "isna",
    "notna",
    "isnull",
    "notnull",
    "eq",
    "ne",
    "gt",
    "ge",
    "lt",
    "le",
}
READ_OPTS = {
    "sep",
    "delimiter",
    "encoding",
    "header",
    "names",
    "usecols",
    "dtype",
    "parse_dates",
    "date_format",
    "index_col",
    "keep_default_na",
    "na_values",
    "dayfirst",
    "decimal",
    "thousands",
    "skip_blank_lines",
    "nrows",
    "low_memory",
    "true_values",
    "false_values",
}
MERGE_OPTS = {"how", "on", "left_on", "right_on", "sort", "suffixes", "indicator", "validate"}


class Unsupported(Exception):
    """The entry would require behavior outside the finite operation set."""


def allow(condition, message="此语句不在可回放的 pandas 子集内。"):
    if not condition:
        raise Unsupported(message)


def simple(value, depth=0):
    if depth > 5:
        return False
    if type(value) in (int, float, bool, str, type(None)):
        return True
    if isinstance(value, (list, tuple)):
        return len(value) <= 256 and all(simple(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return len(value) <= 256 and all(
            isinstance(k, str) and simple(v, depth + 1) for k, v in value.items()
        )
    return False


def check_dtype(spec):
    items = spec.values() if isinstance(spec, dict) else [spec]
    allow(all(isinstance(t, str) and t.lower() in TYPES for t in items), "不支持自定义 dtype。")


def meta(obj):
    if not isinstance(obj, TABLE):
        return None
    cols = (
        list(obj.columns)
        if isinstance(obj, pd.DataFrame)
        else [obj.name]
        if obj.name is not None
        else []
    )
    return {"rows": len(obj), "columns": [str(c)[:160] for c in cols[:250]]}


def capped(obj):
    if isinstance(obj, TABLE):
        allow(len(obj) <= 50000 and obj.size <= 500000, "中间表过大，已停止回放。")
    return obj


class Groups:
    def __init__(self, obj):
        self.obj = obj


class Replay:
    def __init__(self, model, buffers):
        self.model = model
        self.buffers = buffers
        self.env = {"__file__": model.entry, "__name__": "__main__"}
        self.imports = {}
        self.functions = {}
        self.depth = 0
        self.steps = 0
        self.reads = set()
        self.outputs = {}
        self.trace = []
        self.merges = []
        self.display = None
        self.at = model.entry
        self.cell = ""
        self.skips = []
        self.last = None

    def read(self, path, kw):
        allow(isinstance(path, (str, PurePosixPath)) and simple(kw))
        key = relpath(str(path), (".csv",))
        allow(key in self.buffers or key in self.outputs, "读取目标不在声明的 CSV 清单中。")
        allow(set(kw) <= READ_OPTS, "读取选项超出支持范围。")
        if "dtype" in kw:
            check_dtype(kw["dtype"])
        if "encoding" in kw:
            allow(kw["encoding"].lower() in ("utf-8", "utf-8-sig", "utf8", "gbk", "gb18030", "latin-1"))
        for option in ("sep", "delimiter"):
            if option in kw:
                allow(kw[option] in (",", ";", "\t", "|"))
        if key in self.buffers:
            raw = self.buffers[key]
            self.reads.add(key)
        else:
            raw = self.outputs[key]
        result = capped(pd.read_csv(io.BytesIO(raw), **kw))
        self.event(f"读取 {key}", result)
        return result

    def event(self, label, table):
        if isinstance(table, TABLE):
            self.last = meta(table)
            if len(self.trace) < 60:
                self.trace.append(
                    {
                        "at": self.at,
                        "op": label,
                        "rows": len(table),
                        "width": table.shape[1] if isinstance(table, pd.DataFrame) else 1,
                    }
                )

    def merge(self, left, right, kw):
        allow(isinstance(left, pd.DataFrame) and isinstance(right, pd.DataFrame))
        allow(set(kw) <= MERGE_OPTS and simple(kw))
        allow(kw.get("how", "inner") in ("left", "right", "inner", "outer"))
        product = len(left) * len(right)
        if product > 50000 or product * (left.shape[1] + right.shape[1]) > 500000:
            left_key = kw.get("left_on", kw.get("on"))
            right_key = kw.get("right_on", kw.get("on"))
            if left_key is None or right_key is None:
                left_key = right_key = sorted(set(left.columns) & set(right.columns))
            allow(
                not left.duplicated(subset=left_key).any()
                or not right.duplicated(subset=right_key).any(),
                "多对多关联可能产生过多行。",
            )
            allow(
                (len(left) + len(right)) * (left.shape[1] + right.shape[1]) <= 500000,
                "关联规模超出限制。",
            )
        result = capped(pd.merge(left, right, **kw))
        self.merges.append(len(result))
        self.event("合并", result)
        return result

    def method(self, obj, method, args, kw):
        if method == "merge":
            other = args[0] if args else kw.pop("right", None)
            allow(len(args) <= 1)
            return self.merge(obj, other, kw)
        allow(simple(args) and simple(kw), "仅支持常量参数。")
        if method == "to_csv":
            allow(
                isinstance(obj, TABLE)
                and len(args) <= 1
                and set(kw) <= {"path_or_buf", "index", "columns", "header"}
            )
            path = args[0] if args else kw.pop("path_or_buf", None)
            allow(isinstance(path, str))
            key = relpath(path, (".csv",))
            allow(key in self.model.outputs and key not in self.buffers)
            allow(kw.get("header", True) is True)
            buf = io.StringIO()
            obj.to_csv(buf, **kw)
            raw = buf.getvalue().encode("utf8")
            allow(len(raw) <= 4_000_000, "输出超过 4 MB。")
            self.outputs[key] = raw
            self.event(f"导出 {key}", obj)
            return None
        if method == "groupby":
            allow(
                isinstance(obj, pd.DataFrame)
                and len(args) <= 1
                and set(kw) <= {"by", "as_index", "sort", "dropna", "observed"}
            )
            return Groups(obj.groupby(*args, **kw))
        grouped = isinstance(obj, Groups)
        table = obj.obj if grouped else obj
        allow(grouped or isinstance(obj, TABLE))
        if method in ("agg", "aggregate"):
            # pandas accepts arbitrary method names for aggregation. Permit reductions only.
            if args:
                allow(len(args) == 1 and not kw)
                spec = args[0]
                reducers = spec.values() if isinstance(spec, dict) else [spec]
                for f in reducers:
                    allow(
                        all(
                            isinstance(s, str) and s in AGGS
                            for s in (f if isinstance(f, list) else [f])
                        )
                    )
            else:
                allow(
                    kw
                    and all(isinstance(v, tuple) and len(v) == 2 and v[1] in AGGS for v in kw.values())
                )
            return capped(table.agg(*args, **kw))
        if method in AGGS:
            allow(
                not args
                and set(kw) <= {"axis", "numeric_only", "skipna", "min_count", "dropna", "ddof"}
            )
            return capped(getattr(table, method)(**kw))
        allow(not grouped)
        if method == "astype":
            allow(len(args) == 1 and not kw)
            check_dtype(args[0])
            return capped(obj.astype(args[0]))
        allow(method in FRAME_OPS, f"暂不回放方法 {method[:60]}。")
        allow(not kw.get("inplace") and "key" not in kw)
        if method == "pivot":
            allow(len(obj) <= 600 and not args and set(kw) <= {"columns", "index", "values"})
        if method == "round":
            digits = args[0] if args else kw.get("decimals", 0)
            allow(type(digits) is int and abs(digits) <= 15)
        # Resolve on the known class, never via DataFrame's column fallback.
        cls = pd.DataFrame if isinstance(obj, pd.DataFrame) else pd.Series
        allow(hasattr(cls, method))
        return capped(getattr(cls, method)(obj, *args, **kw))

    def preview(self, rule):
        """Return a bounded table for a synthetic run. Never called on existing data."""
        if "file" in rule:
            import csv

            data = self.outputs.get(rule["file"])
            if not data:
                return None
            rows = csv.reader(io.StringIO(data.decode("utf8"), newline=""))
            headings = next(rows, [])
            from itertools import islice

            body = list(islice(rows, 5))
        else:
            key = rule["variable"]
            obj = self.display if key == "@display" else self.env.get(key)
            if not isinstance(obj, TABLE):
                return None
            table = obj.to_frame() if isinstance(obj, pd.Series) else obj
            table = table.iloc[:5, :8]
            keep_index = not isinstance(table.index, pd.RangeIndex) or table.index.name is not None
            headings = ([table.index.name or "index"] if keep_index else []) + list(table.columns)
            body = list(table.itertuples(index=keep_index, name=None))

        def row_text(row):
            return [str(cell)[:85] for cell in row[:8]]

        return {"columns": row_text(headings), "rows": [row_text(row) for row in body]}

    def call(self, n):
        allow(all(k.arg is not None for k in n.keywords) and len(n.args) + len(n.keywords) < 100)
        name = dotted(n.func)
        root, _, suffix = name.partition(".")
        full = self.imports.get(root, root) + ("." + suffix if suffix else "")
        args = [self.expr(a) for a in n.args]
        kw = {a.arg: self.expr(a.value) for a in n.keywords}
        allow(len(kw) == len(n.keywords))
        if full == "pandas.read_csv":
            allow(len(args) <= 1)
            path = args[0] if args else kw.pop("filepath_or_buffer", None)
            return self.read(path, kw)
        if full == "pandas.merge":
            allow(len(args) <= 2)
            left = args[0] if args else kw.pop("left", None)
            right = args[1] if len(args) > 1 else kw.pop("right", None)
            return self.merge(left, right, kw)
        if full in ("pandas.to_numeric", "pandas.to_datetime"):
            allow(len(args) == 1 and isinstance(args[0], pd.Series) and simple(kw))
            allow(set(kw) <= {"format", "errors", "dayfirst", "utc", "unit", "yearfirst", "downcast"})
            return (pd.to_numeric if full.endswith("numeric") else pd.to_datetime)(args[0], **kw)
        if full == "print":
            allow(set(kw) <= {"sep", "end", "flush"})
            for item in args:
                if isinstance(item, TABLE):
                    self.display = item
                    self.event("显示结果", item)
            return None
        if full in ("pathlib.Path", "os.path.join", "pathlib.Path.cwd", "os.path.dirname"):
            allow(not kw and all(isinstance(a, (str, PurePosixPath)) for a in args))
            p = PurePosixPath(*args)
            return p.parent if full == "os.path.dirname" else p
        if full == "len" and len(args) == 1 and isinstance(args[0], TABLE):
            return len(args[0])
        if full in self.functions:
            fn = self.functions[full]
            params = fn.args.args
            allow(
                self.depth < 4
                and len(args) <= len(params)
                and not fn.args.defaults
                and not fn.args.kwonlyargs
                and not fn.args.posonlyargs
                and not fn.args.kwarg
                and not fn.args.vararg
            )
            env = self.env
            values = {p.arg: v for p, v in zip(params, args, strict=False)}
            allow(not (set(values) & set(kw)) and set(values) | set(kw) == {p.arg for p in params})
            self.env = {**env, **values, **kw}
            self.depth += 1
            before = self.at
            try:
                result = self.statements(fn.body)
            finally:
                self.env = env
                self.depth -= 1
            self.at = before
            return result
        if isinstance(n.func, ast.Attribute):
            obj = self.expr(n.func.value)
            if n.func.attr == "to_csv" and args and isinstance(args[0], PurePosixPath):
                args[0] = str(args[0])
            return self.method(obj, n.func.attr, args, kw)
        raise Unsupported("不支持的函数调用，未执行仓库 Python。")

    def expr(self, n):
        self.steps += 1
        allow(self.steps <= 4000, "入口超出回放步数。")
        if isinstance(n, ast.Constant):
            v = n.value
            allow(simple(v) and (not isinstance(v, str) or len(v) <= 4096))
            return v
        if isinstance(n, ast.JoinedStr):
            pieces = []
            size = 0
            for v in n.values:
                if isinstance(v, ast.FormattedValue):
                    allow(v.format_spec is None and v.conversion == -1)
                    v = v.value
                part = self.expr(v)
                allow(isinstance(part, (str, int, PurePosixPath)))
                size += len(str(part))
                allow(size <= 4096)
                pieces.append(str(part))
            return "".join(pieces)
        if isinstance(n, ast.Name):
            if n.id in ("int", "str", "bool", "float"):
                return n.id
            allow(n.id in self.env, f"找不到受支持的变量 {n.id[:60]}。")
            return self.env[n.id]
        if isinstance(n, (ast.Tuple, ast.List)):
            allow(len(n.elts) <= 256)
            items = [self.expr(e) for e in n.elts]
            return tuple(items) if isinstance(n, ast.Tuple) else items
        if isinstance(n, ast.Dict):
            allow(len(n.keys) <= 256)
            return {self.expr(k): self.expr(v) for k, v in zip(n.keys, n.values, strict=True)}
        if isinstance(n, ast.Call):
            return self.call(n)
        if isinstance(n, ast.Attribute):
            if isinstance(n.value, ast.Attribute) and n.value.attr == "dt":
                s = self.expr(n.value.value)
                allow(
                    isinstance(s, pd.Series)
                    and n.attr in ("month", "year", "day", "hour", "dayofweek", "date")
                )
                return getattr(s.dt, n.attr)
            value = self.expr(n.value)
            if isinstance(value, PurePosixPath) and n.attr == "parent":
                return value.parent
            if isinstance(value, TABLE) and n.attr == "shape":
                return value.shape
            allow(
                isinstance(value, pd.DataFrame)
                and n.attr in value.columns
                and not hasattr(pd.DataFrame, n.attr)
            )
            return value[n.attr]
        if isinstance(n, ast.Subscript):
            loc = isinstance(n.value, ast.Attribute) and n.value.attr == "loc"
            obj = self.expr(n.value.value if loc else n.value)
            key = self.expr(n.slice)
            if isinstance(obj, Groups):
                allow(isinstance(key, (str, list)))
                return Groups(obj.obj[key])
            allow(isinstance(obj, (*TABLE, tuple, list, dict)))
            res = capped(obj.loc[key] if loc else obj[key])
            if isinstance(key, pd.Series) or (loc and isinstance(key, tuple)):
                self.event("筛选", res)
            return res
        if isinstance(n, ast.Slice):
            return slice(*(self.expr(i) if i else None for i in (n.lower, n.upper, n.step)))
        if isinstance(n, ast.UnaryOp):
            v = self.expr(n.operand)
            if isinstance(n.op, ast.USub) and isinstance(v, (float, int)):
                return -v
            if isinstance(n.op, ast.Invert) and isinstance(v, pd.Series):
                return ~v
        if isinstance(n, (ast.Compare, ast.BinOp)):
            if isinstance(n, ast.Compare):
                allow(len(n.ops) == 1)
                code, right = type(n.ops[0]), n.comparators[0]
            else:
                code, right = type(n.op), n.right
            allow(code in BINARY)
            x, y = self.expr(n.left), self.expr(right)
            if code is ast.Div and isinstance(x, PurePosixPath) and isinstance(y, (str, PurePosixPath)):
                return x / y
            if code is ast.Add and isinstance(x, str) and isinstance(y, str):
                allow(len(x) + len(y) <= 4096)
                return x + y
            if code in (ast.Add, ast.Sub, ast.Mult, ast.Div):
                for v in (x, y):
                    allow(
                        (isinstance(v, pd.Series) and pd.api.types.is_numeric_dtype(v.dtype))
                        or (type(v) in (float, int) and abs(v) < 10**15),
                        "仅回放数值列运算。",
                    )
            else:
                allow(all(isinstance(v, (pd.Series, str, int, float, bool)) for v in (x, y)))
            return capped(BINARY[code](x, y))
        raise Unsupported(f"暂不支持表达式 {type(n).__name__}。")

    def statements(self, body):
        for s in body:
            self.at = f"{self.model.entry}:{self.cell + ':' if self.cell else ''}{s.lineno}"
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                prefix = s.module if isinstance(s, ast.ImportFrom) else None
                for a in s.names:
                    name = prefix + "." + a.name if prefix else a.name
                    if name not in {
                        "pandas",
                        "pandas.read_csv",
                        "pandas.merge",
                        "pandas.to_datetime",
                        "pandas.to_numeric",
                        "pathlib",
                        "pathlib.Path",
                        "os",
                        "os.path",
                        "__future__.annotations",
                    }:
                        self.skips.append({"at": self.at, "module": name[:90]})
                        continue
                    self.imports[a.asname or a.name] = name
            elif isinstance(s, ast.FunctionDef):
                allow(not s.decorator_list and not self.depth)
                self.functions[s.name] = s
            elif isinstance(s, ast.Return) and self.depth:
                return self.expr(s.value) if s.value else None
            elif isinstance(s, ast.If):
                allow(
                    isinstance(s.test, ast.Compare)
                    and isinstance(s.test.left, ast.Name)
                    and s.test.left.id == "__name__"
                    and not self.depth
                )
                if self.expr(s.test):
                    self.statements(s.body)
                else:
                    self.statements(s.orelse)
            elif isinstance(s, (ast.Assign, ast.AnnAssign)):
                value = self.expr(s.value)
                for t in s.targets if isinstance(s, ast.Assign) else [s.target]:
                    if isinstance(t, ast.Name):
                        allow(t.id not in self.imports and t.id not in {"__name__", "__file__"})
                        self.env[t.id] = value
                        self.event(t.id, value)
                    elif isinstance(t, ast.Subscript):
                        table = self.expr(t.value)
                        key = self.expr(t.slice)
                        allow(
                            isinstance(table, pd.DataFrame)
                            and isinstance(key, str)
                            and isinstance(value, (pd.Series, int, float, str, bool))
                            and table.shape[1] < 250
                        )
                        table[key] = value
                        self.event("计算 " + key, table)
                    else:
                        raise Unsupported("暂不支持复杂赋值。")
            elif isinstance(s, ast.Expr):
                if isinstance(s.value, ast.Constant):
                    continue
                value = self.expr(s.value)
                if self.cell and s is body[-1] and isinstance(value, TABLE):
                    self.display = value
                    self.event("单元格输出", value)
            elif not isinstance(s, ast.Pass):
                raise Unsupported(f"暂不支持语句 {type(s).__name__}。")
        return None

    def run(self, units):
        for cell, code in units:
            self.cell = cell
            self.statements(ast.parse(code).body)
        if self.skips:
            raise Unsupported("有未加载的外部模块，无法确认完整入口。")
