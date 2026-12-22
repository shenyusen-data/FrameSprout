"""Measure supported calculations on synthetic buffers, including pre-chart aggregates."""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import pandas as pd

from .model import Problem, Unsupported
from .replay import AGGS, TABLE, Groups, Replay
from .values import freeze


@dataclass
class Observation:
    outputs: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    effects: list = field(default_factory=list)
    reads: list = field(default_factory=list)
    stop: str = ""
    at: str = ""
    omissions: list = field(default_factory=list)


class ProbeReplay(Replay):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metrics = {}
        self.effects = []

    def plot(self, full, args, kw):
        # Observe data before presentation. No repo file, callback or chart is opened.
        if full in {
            "matplotlib.pyplot.savefig",
            "matplotlib.pyplot.close",
            "matplotlib.pyplot.show",
            "matplotlib.pyplot.figure",
            "matplotlib.pyplot.scatter",
            "matplotlib.pyplot.title",
            "matplotlib.pyplot.xlabel",
            "matplotlib.pyplot.ylabel",
            "matplotlib.pyplot.xticks",
            "seaborn.boxplot",
            "Series.plot",
        }:
            if full == "matplotlib.pyplot.savefig":
                self.omit("只对照图前的数值，没有保存原图。")
            return None
        raise Unsupported("无法确认此图形操作之后的结果。")

    def measure(self, op, table):
        if not isinstance(table, TABLE) or len(self.metrics) >= 16 or table.size > 2000:
            return
        try:
            data = freeze(table)
        except (ValueError, TypeError, OverflowError):
            return
        if not data["keys"]:
            return
        label = f"{op} · {', '.join(data['keys'])} · {', '.join(c for c in data['columns'] if c not in data['keys'])}"
        # Multiple indistinguishable computations are ambiguous. Do not pair by order.
        self.metrics[label] = None if label in self.metrics else {"at": self.at, "table": data}

    def merge(self, left, right, kw):
        result = super().merge(left, right, kw)
        self.effects.append(
            {"op": "merge", "at": self.at, "left": len(left), "right": len(right), "rows": len(result)}
        )
        return result

    def method(self, obj, method, args, kw):
        if method in {"fit", "predict", "fit_transform"}:
            raise Unsupported("模型训练及预测超出数值对照范围。")
        result = super().method(obj, method, args, kw)
        if method == "value_counts" and isinstance(obj, pd.Series) and not args and not kw:
            self.measure("value_counts", result)
        elif isinstance(obj, Groups) and method in AGGS:
            self.measure("groupby." + method, result)
        elif (
            method in {"dropna", "drop_duplicates"}
            and isinstance(obj, pd.DataFrame)
            and isinstance(result, pd.DataFrame)
        ):
            self.effects.append({"at": self.at, "op": method, "before": len(obj), "rows": len(result)})
        elif method == "groupby" and isinstance(obj, pd.DataFrame) and isinstance(result, Groups):
            # size() also returns key columns with as_index=False. Count the
            # grouped positions so dropna is honored in either output layout.
            included = sum(len(positions) for positions in result.obj.indices.values())
            self.effects.append({"at": self.at, "op": "groupby", "before": len(obj), "rows": included})
        return result


def observe(target, data, ordered=False):
    """Every call has fresh interpreter state. Only caller-provided synthetic bytes enter."""
    vm = ProbeReplay(target.model, data, paths=target.paths, synthetic=True)
    result = Observation()
    try:
        vm.run(target.units)
    except (Problem, Unsupported) as exc:
        result.stop = str(exc)
    except Exception as exc:
        result.stop = f"{type(exc).__name__} · 无法完成该组测试。"
    result.reads = sorted(vm.reads)
    result.effects = vm.effects[:40]
    result.at = vm.at
    result.omissions = list(vm.omitted)
    if set(vm.reads) != set(data):
        result.stop = result.stop or "未读完推断的模拟输入。"
        return result
    result.metrics = {k: v for k, v in vm.metrics.items() if v}
    if result.stop:
        return result
    for rule in target.expect:
        try:
            if "file" in rule:
                raw = vm.outputs[rule["file"]]
                obj = pd.read_csv(io.BytesIO(raw), nrows=2001)
                name = "file:" + rule["file"]
            else:
                key = rule["variable"]
                obj = vm.display if key == "@display" else vm.env.get(key)
                name = "variable:" + key
            result.outputs[name] = freeze(obj, ordered=ordered)
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            result.stop = "无法取得完整的小型输出表。"
            result.outputs = {}
            break
    return result
