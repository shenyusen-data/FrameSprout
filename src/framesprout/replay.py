"""A closed interpreter for tabular operations. Repository Python is never evaluated.

All reads are byte buffers chosen by the caller. File outputs are held in memory.
There is no module loader, general attribute lookup, or dynamic callable dispatch.
"""

from __future__ import annotations

import ast
import io
import operator
from pathlib import PurePosixPath

import numpy as np
import pandas as pd

from .analyze import TYPES, dotted
from .charts import summarize_chart
from .forms import column_selection, extraction, group_fill
from .learning import FOREST, SPLIT, Forest, Learning
from .model import Unsupported, allow, relpath
from .snapshot_paths import SnapshotFile, join_path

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
    "mode",
    "duplicated",
    "ffill",
    "bfill",
    "idxmax",
    "idxmin",
    "sort_index",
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
    if isinstance(obj, (np.integer, np.floating, np.bool_)):
        return obj.item()
    if isinstance(obj, TABLE):
        allow(len(obj) <= 50000 and obj.size <= 500000, "中间表过大，已停止回放。")
    return obj


def string_op(obj, method, args, kw):
    """No regex engines, file sinks or user callbacks in the string accessor."""
    allow(isinstance(obj, pd.Series) and simple(args) and simple(kw))
    if method == "extract":
        allow(
            len(args) == 1
            and args[0] in (r"(\d+)", r"([0-9]+)")
            and set(kw) <= {"expand"}
            and type(kw.get("expand", True)) is bool,
            "仅支持提取一段连续数字。",
        )
        pattern = r"(\d+)" if args[0] == r"(\d+)" else r"([0-9]+)"
        return capped(obj.str.extract(pattern, **kw))
    if method in ("split", "rsplit"):
        allow(len(args) <= 1 and set(kw) <= {"n", "expand", "pat", "regex"})
        allow(not args or "pat" not in kw)
        sep = args[0] if args else kw.get("pat")
        regex = kw.get("regex")
        allow(
            regex is False
            or (
                regex is None
                and (sep is None or (isinstance(sep, str) and len(sep) == 1) or method == "rsplit")
            ),
            "只支持字面分隔符，不执行正则。",
        )
        allow(sep is None or (isinstance(sep, str) and 0 < len(sep) <= 128))
        n = kw.get("n", -1)
        expand = kw.get("expand", False)
        allow(type(n) is int and -1 <= n <= 128 and type(expand) is bool)
        if n <= 0 or n > 8:
            # Estimate width before an unbounded split allocates a rectangular table.
            width = 1
            for v in obj:
                if isinstance(v, str):
                    size = len(v.split(None, 129)) if sep is None else 1 + v.count(sep)
                    width = max(width, min(n + 1, size) if n > 0 else size)
            allow(width <= 128 and width * len(obj) <= 500000, "拆分结果超过回放上限。")
        if method == "rsplit":
            allow("regex" not in kw)
            return capped(obj.str.rsplit(sep, n=n, expand=expand))
        return capped(obj.str.split(sep, n=n, expand=expand, regex=False))
    if method in (
        "strip",
        "lstrip",
        "rstrip",
        "lower",
        "upper",
        "capitalize",
        "title",
        "casefold",
        "len",
        "startswith",
        "endswith",
    ):
        allow(set(kw) <= {"na", "to_strip"} and len(args) <= 1)
        return capped(getattr(obj.str, method)(*args, **kw))
    if method == "contains":
        allow(kw.get("regex") is False and set(kw) <= {"na", "case", "regex"} and len(args) == 1)
        return capped(obj.str.contains(*args, **kw))
    if method == "replace":
        allow(
            kw.get("regex") is False
            and len(args) == 2
            and all(isinstance(s, str) for s in args)
            and set(kw) <= {"regex", "n"}
        )
        old, new = args
        allow(
            old
            and len(new) <= 128
            and sum((v.count(old) * len(new) + len(v)) for v in obj if isinstance(v, str)) <= 4000000
        )
        return capped(obj.str.replace(*args, **kw))
    raise Unsupported(f"暂不支持字符串方法 {method[:50]}。")


def positions(key):
    if isinstance(key, tuple):
        return len(key) == 2 and all(positions(k) for k in key)
    if isinstance(key, slice):
        return key.step != 0 and all(
            k is None or type(k) is int for k in (key.start, key.stop, key.step)
        )
    if isinstance(key, list):
        return all(type(k) is int for k in key) or all(type(k) is bool for k in key)
    return type(key) is int


def assign_table(table, key, value, indexer):
    allow(isinstance(table, pd.DataFrame))
    if indexer:
        allow(indexer != "iloc" or positions(key))
        if isinstance(key, tuple):
            allow(len(key) == 2)
            row, col = key
        else:
            row, col = key, slice(None)
        for axis in (row, col):
            allow(
                isinstance(axis, (int, str, slice, pd.Series))
                or (isinstance(axis, list) and simple(axis))
            )
        allow(isinstance(value, (*TABLE, str, int, float, bool, np.ndarray)) or value is None)
        if indexer == "loc":
            table.loc[key] = value
        else:
            table.iloc[key] = value
    else:
        many = isinstance(key, list) and key and all(isinstance(k, str) for k in key)
        allow(isinstance(key, str) or many)
        allow(len(set(table.columns).union(key if many else [key])) <= 250)
        allow(isinstance(value, (*TABLE, str, int, float, bool, np.ndarray)) or value is None)
        table[key] = value
    allow(table.shape[1] <= 250)
    capped(table)


class Groups:
    def __init__(self, obj):
        self.obj = obj


class Replay:
    def __init__(self, model, buffers, *, paths=None, synthetic=False):
        self.learning = Learning(synthetic)
        self.paths = paths
        self.model = model
        self.buffers = buffers
        self.env = {
            "__file__": SnapshotFile(model.entry) if paths else model.entry,
            "__name__": "__main__",
        }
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
        self.skipped_names = {}
        self.omitted = []
        self.charts = []
        self.current_chart = None
        self.last = None
        self.last_table = None
        self.location = model.entry
        self.providers = {}
        self.local_modules = {}

    def import_sibling(self, node):
        if node.module not in self.local_modules:
            path, units = self.paths.modules[node.module]
            child = type(self)(
                self.model, self.buffers, paths=self.paths, synthetic=self.learning.enabled
            )
            child.learning = self.learning
            child.location = path
            child.env.update(__name__=node.module, __file__=SnapshotFile(path))
            for label in (
                "reads",
                "outputs",
                "trace",
                "merges",
                "omitted",
                "skips",
                "learning",
                "charts",
            ):
                setattr(child, label, getattr(self, label))
            if hasattr(self, "metrics"):
                child.metrics = self.metrics
                child.effects = self.effects
            try:
                child.statements(ast.parse(units[0][1]).body)
            except Exception:
                self.at = child.at
                raise
            self.local_modules[node.module] = child
        child = self.local_modules[node.module]
        for a in node.names:
            alias = a.asname or a.name
            allow(alias not in self.imports and alias not in self.env)
            if a.name in child.functions:
                self.providers[alias] = (child, a.name)
            else:
                allow(isinstance(child.env.get(a.name), TABLE), "未识别同目录模块的导出对象。")
                self.env[alias] = child.env[a.name]

    def read(self, path, kw):
        allow(isinstance(path, (str, PurePosixPath)) and simple(kw))
        key = self.paths.csv(path) if self.paths else relpath(str(path), (".csv",))
        allow(key in self.buffers or key in self.outputs, "读取目标不在声明的 CSV 清单中。")
        allow(set(kw) <= READ_OPTS, "读取选项超出支持范围。")
        if "dtype" in kw:
            check_dtype(kw["dtype"])
        if "encoding" in kw:
            allow(
                kw["encoding"].lower()
                in ("utf-8", "utf-8-sig", "utf8", "gbk", "gb18030", "latin-1", "latin1")
            )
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
            self.last_table = table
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

    def omit(self, label):
        if len(self.omitted) < 40:
            self.omitted.append({"at": self.at, "op": label})

    def prepare(self, full, args, kw):
        """Only skip recognized, isolated setup actions. Never count them as a pass."""
        if full == "google.colab.files.upload":
            allow(not args and not kw)
            label = "未发起 Colab 上传，后续 CSV 只能来自快照或模拟样本"
        elif full == "os.makedirs":
            allow(
                len(args) == 1
                and isinstance(args[0], (str, PurePosixPath))
                and set(kw) <= {"exist_ok"}
                and simple(kw)
            )
            label = "未创建输出目录"
        elif full == "pandas.set_option":
            allow(
                len(args) == 2
                and not kw
                and simple(args)
                and isinstance(args[0], str)
                and args[0].startswith("display.")
            )
            label = "未改变 pandas 全局显示选项"
        elif full == "warnings.filterwarnings":
            allow(args == ["ignore"] and not kw)
            label = "未改变警告设置"
        else:
            allow(
                full == "seaborn.set_style" and len(args) == 1 and isinstance(args[0], str) and not kw
            )
            label = "未改变图表样式"
        self.omit(label)
        return None

    def plot(self, full, args, kw):
        """Translate a single-panel plot into bounded, inert numeric data."""
        if full in ("matplotlib.pyplot.figure", "matplotlib.pyplot.show"):
            allow(
                not args
                and (
                    not kw
                    or (
                        full.endswith(".figure")
                        and set(kw) == {"figsize"}
                        and isinstance(kw["figsize"], (tuple, list))
                        and len(kw["figsize"]) == 2
                        and all(type(n) in (float, int) and 0 < n < 100 for n in kw["figsize"])
                    )
                )
            )
            self.current_chart = None
            return None
        if full == "matplotlib.pyplot.savefig":
            raise Unsupported("内置图表保存在本地报告，未调用 savefig 写入仓库指定的位置。")
        label = full.removeprefix("matplotlib.pyplot.")
        if label in ("title", "xlabel", "ylabel", "xticks"):
            allow(self.current_chart is not None, "没有可设置标签的单幅图表。")
            if label == "xticks":
                allow(
                    not args
                    and set(kw) == {"rotation"}
                    and type(kw["rotation"]) is int
                    and kw["rotation"] in (0, 45, 90)
                )
                self.current_chart["rotation"] = kw["rotation"]
            else:
                allow(not kw and len(args) == 1 and isinstance(args[0], str) and len(args[0]) <= 125)
                self.current_chart[label] = args[0]
            return None
        allow(len(self.charts) < 8 and self.current_chart is None, "只回放单幅图表，最多 8 张。")
        alpha = 1.0
        if full == "Series.plot":
            allow(len(args) == 1 and isinstance(args[0], pd.Series) and set(kw) <= {"kind"})
            kind = kw.get("kind", "line")
            allow(kind in ("bar", "line"))
            x, y = args[0].index, args[0]
        elif full in ("matplotlib.pyplot.scatter", "seaborn.boxplot"):
            kind = "scatter" if full.endswith("scatter") else "box"
            if kind == "scatter":
                alpha = kw.pop("alpha", 1.0)
                allow(type(alpha) in (float, int))
            if args:
                allow(len(args) == 2 and not kw and kind == "scatter")
                x, y = args
            else:
                allow(set(kw) == {"x", "y"})
                x, y = kw["x"], kw["y"]
            allow(isinstance(x, pd.Series) and isinstance(y, pd.Series) and x.index.equals(y.index))
            if kind == "scatter":
                allow(pd.api.types.is_numeric_dtype(x.dtype))
        else:
            raise Unsupported("此图表调用超出内置绘图范围。")
        allow(pd.api.types.is_numeric_dtype(y.dtype) and len(y) <= 1000, "图表仅支持最多 1000 个数值。")
        self.current_chart = summarize_chart(kind, x.tolist(), y.tolist(), alpha)
        self.charts.append(self.current_chart)
        self.event("绘制图表 · " + kind, y)
        return None

    def method(self, obj, method, args, kw):
        if isinstance(obj, Forest):
            allow(method in ("fit", "predict"))
            return self.learning.call(method, obj, args, kw)
        if method == "plot" and not args and isinstance(obj, pd.Series):
            return self.plot("Series.plot", [obj], kw)
        if isinstance(obj, PurePosixPath):
            if method == "mkdir" and not args and set(kw) <= {"parents", "exist_ok"} and simple(kw):
                self.omit("未创建输出目录")
                return None
            if method in ("resolve", "absolute") and not args and not kw:
                return obj
            if method == "joinpath" and not kw and all(isinstance(a, str) for a in args):
                return obj.joinpath(*args)
            raise Unsupported("仅可在快照内拼接路径。")
        if method == "merge":
            other = args[0] if args else kw.pop("right", None)
            allow(len(args) <= 1)
            return self.merge(obj, other, kw)
        if isinstance(obj, (float, int)) and method == "round" and not kw:
            allow(not args or (len(args) == 1 and type(args[0]) is int and abs(args[0]) <= 15))
            return float(np.round(obj, *args))
        if (
            method == "fillna"
            and isinstance(obj, TABLE)
            and len(args) == 1
            and isinstance(args[0], TABLE)
        ):
            allow(not kw)
            return capped(obj.fillna(args[0]))
        allow(simple(args) and simple(kw), "仅支持常量参数。")
        if method == "info":
            allow(isinstance(obj, TABLE) and not args and not kw)
            obj.info(buf=io.StringIO())
            self.event("查看结构", obj)
            return None
        if method == "map":
            allow(
                isinstance(obj, pd.Series)
                and len(args) == 1
                and isinstance(args[0], dict)
                and set(kw) <= {"na_action"}
            )
            return capped(obj.map(args[0], **kw))
        if method == "replace":
            allow(
                isinstance(obj, TABLE)
                and 1 <= len(args) <= 2
                and set(kw) <= {"regex"}
                and kw.get("regex", False) is False
            )
            return capped(obj.replace(*args, regex=False))
        if method in ("asfreq", "resample"):
            allow(
                isinstance(obj, pd.Series)
                and isinstance(obj.index, pd.DatetimeIndex)
                and 0 < len(obj) <= 50000
                and not obj.index.hasnans
            )
            allow(len(args) == 1 and not kw and args[0] in ("D", "MS", "YS"))
            allow((obj.index.max() - obj.index.min()).days <= 10000, "时间轴超过 10000 天。")
            if method == "resample":
                return Groups(obj.resample(args[0]))
            return capped(obj.asfreq(args[0]))
        if method == "quantile":
            allow(isinstance(obj, pd.Series) and len(args) <= 1 and set(kw) <= {"q", "interpolation"})
            q = args[0] if args else kw.get("q", 0.5)
            allow(type(q) in (int, float) and 0 <= q <= 1)
            return capped(obj.quantile(*args, **kw))
        if method == "clip":
            allow(isinstance(obj, TABLE) and len(args) <= 2 and set(kw) <= {"lower", "upper", "axis"})
            return capped(obj.clip(*args, **kw))
        if method == "to_numpy":
            allow(isinstance(obj, TABLE) and not args and not kw)
            return obj.to_numpy(copy=True)
        if method == "corr":
            allow(
                isinstance(obj, pd.DataFrame)
                and not args
                and set(kw) <= {"numeric_only"}
                and obj.shape[1] <= 250
            )
            return capped(obj.corr(**kw))
        if method == "to_csv":
            allow(
                isinstance(obj, TABLE)
                and len(args) <= 1
                and set(kw) <= {"path_or_buf", "index", "columns", "header"}
            )
            path = args[0] if args else kw.pop("path_or_buf", None)
            allow(isinstance(path, str))
            key = self.paths.csv(path, reading=False) if self.paths else relpath(path, (".csv",))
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
        if method == "transform" and grouped:
            allow(
                len(args) == 1
                and not kw
                and args[0]
                in {"sum", "mean", "min", "max", "count", "size", "median", "nunique", "std"}
            )
            return capped(table.transform(args[0]))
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
        allow(not kw.get("inplace") and "key" not in kw, "不回放原地修改或自定义排序函数。")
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
        if rule and "file" in rule:
            import csv

            data = self.outputs.get(rule["file"])
            if not data:
                return None
            rows = csv.reader(io.StringIO(data.decode("utf8"), newline=""))
            headings = next(rows, [])
            from itertools import islice

            body = list(islice(rows, 5))
        else:
            if rule is None:
                obj = self.last_table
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

    def special_form(self, n):
        """Recognize a closed column expression without ever calling the supplied code."""
        call = n.func
        if call.attr == "transform":
            op = group_fill(n.args[0])
            allow(op and not n.keywords and len(n.args) == 1, "未执行自定义分组函数。")
            group = self.expr(call.value)
            allow(isinstance(group, Groups) and isinstance(group.obj.obj, pd.Series))
            return capped(group.obj.obj.fillna(group.obj.transform(op)))
        name = n.args[0]
        allow(
            isinstance(name, ast.Name)
            and call.attr in ("map", "apply")
            and len(n.args) == 1
            and not n.keywords,
            "未执行自定义列函数。",
        )
        form = extraction(self.functions[name.id][0], self.imports)
        allow(form, "未调用自定义列函数，请改用受支持的向量操作。")
        s = self.expr(call.value)
        allow(isinstance(s, pd.Series) and len(s) <= 1000)
        prefix, trim, suffix, default = form
        result = []
        for value in s:
            allow(
                isinstance(value, str) and len(value) <= 4096 and value.count(prefix) <= 1,
                "分隔符位置有歧义，未调用自定义函数。",
            )
            _, found, rest = value.partition(prefix)
            if trim:
                rest = rest.lstrip()
            field, end, _ = rest.partition(suffix)
            allow(not (found and end and not field and trim), "空字段需要复核。")
            result.append(field if found and end and field else default)
        out = pd.Series(result, index=s.index, name=s.name)
        self.event("按固定边界提取文本", out)
        return out

    def frame_from_columns(self, args, kw):
        allow(len(args) == 1 and not kw and isinstance(args[0], dict) and 1 <= len(args[0]) <= 250)
        fields = args[0]
        length = None
        index = None
        for name, values in fields.items():
            allow(
                isinstance(name, str)
                and len(name) <= 160
                and isinstance(values, (pd.Series, np.ndarray))
                and values.ndim == 1
            )
            if length is None:
                length = len(values)
            allow(length == len(values) and length <= 50000 and length * len(fields) <= 500000)
            if isinstance(values, pd.Series):
                allow(index is None or index.equals(values.index))
                index = values.index
        return capped(pd.DataFrame(fields))

    def dummies(self, args, kw):
        allow(
            len(args) == 1
            and isinstance(args[0], pd.DataFrame)
            and simple(kw)
            and set(kw) <= {"drop_first", "columns"}
        )
        table = args[0]
        cols = kw.get("columns")
        allow(
            isinstance(cols, list)
            and 0 < len(cols) <= 32
            and all(isinstance(x, str) for x in cols)
            and len(set(cols)) == len(cols)
            and table.columns.is_unique
        )
        allow(type(kw.get("drop_first", False)) is bool)
        width = table.shape[1] - len(cols)
        for col in cols:
            series = table[col]
            width += (
                len(series.cat.categories)
                if isinstance(series.dtype, pd.CategoricalDtype)
                else series.nunique()
            )
        allow(width <= 250 and width * len(table) <= 500000, "分类展开后的列太多。")
        result = capped(pd.get_dummies(table, **kw))
        allow(result.columns.is_unique)
        self.event("分类编码", result)
        return result

    def call(self, n):
        allow(all(k.arg is not None for k in n.keywords) and len(n.args) + len(n.keywords) < 100)
        name = dotted(n.func)
        root, _, suffix = name.partition(".")
        full = self.imports.get(root, root) + ("." + suffix if suffix else "")
        if (
            isinstance(n.func, ast.Attribute)
            and n.func.attr in ("apply", "applymap", "map", "transform")
            and n.args
            and (
                isinstance(n.args[0], ast.Lambda)
                or (isinstance(n.args[0], ast.Name) and n.args[0].id in self.functions)
            )
        ):
            return self.special_form(n)
        args = [self.expr(a) for a in n.args]
        kw = {a.arg: self.expr(a.value) for a in n.keywords}
        allow(len(kw) == len(n.keywords))
        if full in (SPLIT, FOREST) and root in self.imports:
            return self.learning.call(full, None, args, kw)
        if full == "pandas.DataFrame":
            return self.frame_from_columns(args, kw)
        if full == "pandas.get_dummies":
            return self.dummies(args, kw)
        if root in self.skipped_names:
            skipped = self.skipped_names[root] + ("." + suffix if suffix else "")
            if skipped in ("google.colab.files.upload", "warnings.filterwarnings"):
                return self.prepare(skipped, args, kw)
            raise Unsupported(f"未加载外部依赖，无法继续调用 {skipped[:120]}。")
        if root in self.imports and full in ("os.makedirs", "seaborn.set_style", "pandas.set_option"):
            return self.prepare(full, args, kw)
        if full.startswith(("matplotlib.pyplot.", "seaborn.")) and root in self.imports:
            return self.plot(full, args, kw)
        if full == "pandas.read_csv":
            allow(len(args) <= 1)
            path = args[0] if args else kw.pop("filepath_or_buffer", None)
            return self.read(path, kw)
        if full == "pandas.concat":
            allow(
                len(args) == 1
                and isinstance(args[0], (list, tuple))
                and 1 <= len(args[0]) <= 32
                and all(isinstance(x, TABLE) for x in args[0])
            )
            allow(
                simple(kw)
                and set(kw) <= {"axis", "ignore_index", "sort", "join"}
                and kw.get("axis", 0) == 0
            )
            width = len(
                set().union(*(x.columns if isinstance(x, pd.DataFrame) else [x.name] for x in args[0]))
            )
            allow(width <= 250 and sum(len(x) for x in args[0]) * max(width, 1) <= 500000)
            return capped(pd.concat(args[0], **kw))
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
        if full in (
            "pathlib.Path",
            "os.path.join",
            "pathlib.Path.cwd",
            "os.path.dirname",
            "os.path.abspath",
        ):
            allow(not kw and all(isinstance(a, (str, PurePosixPath)) for a in args))
            p = join_path(args)
            return p.parent if full == "os.path.dirname" else p
        if full == "len" and len(args) == 1 and isinstance(args[0], TABLE):
            return len(args[0])
        if full in self.providers:
            child, target = self.providers[full]
            try:
                return child.invoke(target, args, kw)
            except Exception:
                self.at = child.at
                raise
        if full in self.functions:
            return self.invoke(full, args, kw)
        if isinstance(n.func, ast.Attribute):
            if isinstance(n.func.value, ast.Attribute) and n.func.value.attr == "str":
                return string_op(self.expr(n.func.value.value), n.func.attr, args, kw)
            obj = self.expr(n.func.value)
            if n.func.attr == "to_csv" and args and isinstance(args[0], PurePosixPath):
                args[0] = str(args[0])
            return self.method(obj, n.func.attr, args, kw)
        raise Unsupported("不支持的函数调用，未执行仓库 Python。")

    def invoke(self, full, args, kw):
        fn, defaults = self.functions[full]
        params = fn.args.args
        allow(
            self.depth < 4
            and len(args) <= len(params)
            and not fn.args.kwonlyargs
            and not fn.args.posonlyargs
            and not fn.args.kwarg
            and not fn.args.vararg
        )
        env = self.env
        values = {p.arg: v for p, v in zip(params, args, strict=False)}
        allow(
            not (set(values) & set(kw))
            and set(defaults) | set(values) | set(kw) == {p.arg for p in params}
        )
        self.env = {**env, **defaults, **values, **kw}
        self.depth += 1
        before = self.at
        try:
            result = self.statements(fn.body)
        finally:
            self.env = env
            self.depth -= 1
        self.at = before
        return result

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
                allow(
                    isinstance(part, (str, int, float, PurePosixPath, pd.Timestamp))
                    or (
                        isinstance(part, tuple) and len(part) <= 2 and all(type(s) is int for s in part)
                    )
                )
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
        if spec := column_selection(n):
            expr, method, parts = spec
            obj = self.expr(expr)
            allow(
                isinstance(obj, pd.DataFrame)
                and obj.shape[1] <= 250
                and all(isinstance(c, str) for c in obj.columns)
            )
            check = str.startswith if method == "startswith" else str.endswith
            return [c for c in obj.columns if check(c, parts)]
        if isinstance(n, ast.Attribute):
            if isinstance(n.value, ast.Name) and self.imports.get(n.value.id) == "numpy":
                if n.attr == "nan":
                    return np.nan
                allow(
                    n.attr in TYPES and n.attr not in {"category", "object", "float", "int", "str"},
                    "不支持此 numpy 属性。",
                )
                return n.attr
            if isinstance(n.value, ast.Attribute) and n.value.attr == "dt":
                s = self.expr(n.value.value)
                allow(
                    isinstance(s, pd.Series)
                    and n.attr in ("month", "year", "day", "hour", "dayofweek", "date")
                )
                return getattr(s.dt, n.attr)
            value = self.expr(n.value)
            if isinstance(value, PurePosixPath) and n.attr in ("parent", "name", "stem", "suffix"):
                return getattr(value, n.attr)
            if isinstance(value, pd.DataFrame) and n.attr in ("columns", "dtypes", "index"):
                return getattr(value, n.attr)
            if isinstance(value, TABLE) and n.attr == "shape":
                return value.shape
            allow(
                isinstance(value, pd.DataFrame)
                and n.attr in value.columns
                and not hasattr(pd.DataFrame, n.attr)
            )
            return value[n.attr]
        if isinstance(n, ast.Subscript):
            attr = n.value.attr if isinstance(n.value, ast.Attribute) else ""
            loc = attr in ("loc", "iloc")
            obj = self.expr(n.value.value if loc or attr == "str" else n.value)
            key = self.expr(n.slice)
            if attr == "str":
                allow(isinstance(obj, pd.Series) and type(key) is int)
                return capped(obj.str[key])
            if loc:
                allow(
                    isinstance(obj, TABLE) and (attr == "loc" or positions(key)),
                    "仅支持整数位置或切片。",
                )
            if isinstance(obj, Groups):
                allow(isinstance(key, (str, list)))
                return Groups(obj.obj[key])
            allow(isinstance(obj, (*TABLE, tuple, list, dict)))
            res = capped(obj.iloc[key] if attr == "iloc" else obj.loc[key] if loc else obj[key])
            if isinstance(key, pd.Series) or loc:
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
            if code is ast.Add and isinstance(x, list) and isinstance(y, list):
                allow(
                    len(x) + len(y) <= 250 and all(isinstance(s, str) for s in x + y),
                    "只拼接有限的列名清单。",
                )
                return x + y
            if code is ast.Add and isinstance(x, str) and isinstance(y, str):
                allow(len(x) + len(y) <= 4096)
                return x + y
            if code is ast.Add and all(
                isinstance(v, str)
                or (isinstance(v, pd.Series) and pd.api.types.is_string_dtype(v.dtype))
                for v in (x, y)
            ):
                cols = [v for v in (x, y) if isinstance(v, pd.Series)]
                allow(len(cols) == 1 or cols[0].index.equals(cols[1].index))
                size = sum(
                    len(v) * len(cols[0])
                    if isinstance(v, str)
                    else sum(len(s) for s in v if isinstance(s, str))
                    for v in (x, y)
                )
                allow(size <= 4000000, "合并后的文本超过长度限制。")
                return capped(x + y)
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
            self.at = f"{self.location}:{self.cell + ':' if self.cell else ''}{s.lineno}"
            if (
                isinstance(s, ast.ImportFrom)
                and self.paths
                and self.location == self.model.entry
                and s.module in self.paths.modules
            ):
                self.import_sibling(s)
            elif isinstance(s, (ast.Import, ast.ImportFrom)):
                prefix = s.module if isinstance(s, ast.ImportFrom) else None
                for a in s.names:
                    name = prefix + "." + a.name if prefix else a.name
                    if name not in {
                        "pandas",
                        FOREST,
                        SPLIT,
                        "re",
                        "numpy",
                        "pandas.get_dummies",
                        "pandas.DataFrame",
                        "matplotlib.pyplot",
                        "seaborn",
                        "pandas.read_csv",
                        "pandas.concat",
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
                        self.skipped_names[a.asname or a.name] = name
                        continue
                    self.imports[a.asname or a.name] = name
            elif isinstance(s, ast.FunctionDef):
                allow(not s.decorator_list and not self.depth)
                # Defaults are bound once, only when they are simple literals or path variables.
                defaults = {}
                for arg, node in zip(reversed(s.args.args), reversed(s.args.defaults), strict=False):
                    allow(isinstance(node, (ast.Name, ast.Constant)))
                    value = self.expr(node)
                    allow(
                        type(value) in (str, int, bool, float, type(None))
                        or isinstance(value, PurePosixPath)
                    )
                    defaults[arg.arg] = value
                self.functions[s.name] = (s, defaults)
            elif isinstance(s, ast.Return) and self.depth:
                return self.expr(s.value) if s.value else None
            elif isinstance(s, ast.For) and self.paths:
                allow(
                    isinstance(s.target, ast.Name)
                    and not s.orelse
                    and s.target.id not in self.imports
                    and s.target.id not in {"__file__", "__name__"}
                )
                names = self.expr(s.iter)
                allow(
                    isinstance(names, (tuple, list))
                    and len(names) <= 32
                    and all(isinstance(v, str) for v in names)
                )
                allow(
                    not any(
                        isinstance(n, (ast.For, ast.While, ast.Break, ast.Continue, ast.Return))
                        for line in s.body
                        for n in ast.walk(line)
                    )
                )
                for val in names:
                    self.env[s.target.id] = val
                    self.statements(s.body)
            elif isinstance(s, ast.If) and self.paths and self.at in self.paths.guards:
                choice = self.paths.guards[self.at]
                self.statements(s.body if choice else s.orelse)
            elif isinstance(s, ast.Assert) and self.paths:
                # Verify a synthetic or existing input, without resolving the original path on disk.
                test = s.test
                allow(
                    isinstance(test, ast.Call)
                    and not test.keywords
                    and dotted(test.func) in ("os.path.exists", "os.path.isfile")
                    and len(test.args) == 1
                )
                raw = self.expr(test.args[0])
                allow(
                    isinstance(raw, (str, PurePosixPath)) and self.paths.csv(raw) in self.buffers,
                    "输入存在性断言未通过。",
                )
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
                    elif isinstance(t, (ast.List, ast.Tuple)):
                        allow(
                            isinstance(value, tuple)
                            and len(value) == len(t.elts)
                            and all(isinstance(item, TABLE) for item in value)
                        )
                        for label, part in zip(t.elts, value, strict=True):
                            allow(
                                isinstance(label, ast.Name)
                                and label.id not in self.imports
                                and label.id not in {"__file__", "__name__"}
                            )
                            self.env[label.id] = part
                            self.event(label.id, part)
                    elif isinstance(t, ast.Subscript):
                        if (
                            isinstance(t.value, ast.Attribute)
                            and t.value.attr == "rcParams"
                            and self.imports.get(dotted(t.value.value)) == "matplotlib.pyplot"
                        ):
                            allow(
                                isinstance(t.slice, ast.Constant)
                                and isinstance(t.slice.value, str)
                                and simple(value)
                            )
                            self.omit("未改变绘图全局设置")
                            continue
                        indexer = (
                            t.value.attr
                            if isinstance(t.value, ast.Attribute) and t.value.attr in ("loc", "iloc")
                            else None
                        )
                        table = self.expr(t.value.value if indexer else t.value)
                        key = self.expr(t.slice)
                        assign_table(table, key, value, indexer)
                        label = "按位置赋值" if indexer else "计算列"
                        self.event(label, table)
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
            if cell and any(line.lstrip().startswith(("%", "!", "?")) for line in code.splitlines()):
                self.at = f"{self.model.entry}:{cell}"
                raise Unsupported("包含安装、魔法或终端命令，未执行该单元格。")
            self.statements(ast.parse(code).body)
        if self.skips:
            raise Unsupported("有未加载的外部模块，无法确认完整入口。")
        if self.omitted:
            raise Unsupported("有未执行的准备操作，无法确认完整入口。")
