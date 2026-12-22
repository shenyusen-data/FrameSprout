"""Narrow, resource-bounded adapters for numeric, entirely synthetic data."""

import numpy as np
import pandas as pd

from .model import Unsupported, allow

FOREST = "sklearn.ensemble.RandomForestClassifier"
SPLIT = "sklearn.model_selection.train_test_split"


def seed_ok(value):
    return type(value) is int and 0 <= value < 2**32


def check_frame(x):
    allow(
        isinstance(x, pd.DataFrame)
        and 1 <= len(x) <= 1000
        and 1 <= x.shape[1] <= 64
        and x.columns.is_unique
        and all(isinstance(k, str) for k in x.columns),
        "训练或预测限 1000 行、64 个具名特征。",
    )
    allow(
        all(pd.api.types.is_numeric_dtype(d) for d in x.dtypes)
        and np.isfinite(x.to_numpy(dtype=float)).all(),
        "分类只接受有限数值特征，请先处理类别与缺失值。",
    )


class Forest:
    def __init__(self, args, kw):
        allow(
            not args
            and set(kw)
            <= {
                "n_estimators",
                "max_depth",
                "random_state",
                "min_samples_split",
                "min_samples_leaf",
                "n_jobs",
            },
            "仅支持固定参数的随机森林。",
        )
        allow(seed_ok(kw.get("random_state")), "请为模拟模型设置整数 random_state。")
        for name, low, high in (
            ("n_estimators", 1, 400),
            ("min_samples_split", 2, 1000),
            ("min_samples_leaf", 1, 1000),
        ):
            x = kw.get(name, low)
            allow(type(x) is int and low <= x <= high, "分类参数超出回放预算。")
        depth = kw.get("max_depth")
        allow(depth is None or (type(depth) is int and 1 <= depth <= 32))
        jobs = kw.get("n_jobs", 1)
        allow(jobs is None or (type(jobs) is int and jobs in (-1, 1)))
        self.params = {**kw, "n_jobs": 1}
        self.estimator = None
        self.features = None

    def fit(self, x, y):
        from sklearn.ensemble import RandomForestClassifier

        check_frame(x)
        allow(
            isinstance(y, pd.Series)
            and x.index.equals(y.index)
            and not y.isna().any()
            and pd.api.types.is_numeric_dtype(y.dtype)
            and 2 <= y.nunique() <= 16,
            "只支持与训练表逐行对应的数值分类标签，类别数为 2–16。",
        )
        allow(
            len(x) * y.nunique() * self.params.get("n_estimators", 100) <= 400000,
            "训练规模超过模拟分类预算。",
        )
        self.estimator = RandomForestClassifier(**self.params).fit(x, y)
        self.features = tuple(x.columns)
        return self

    def predict(self, x):
        check_frame(x)
        allow(
            self.estimator is not None and self.features == tuple(x.columns),
            "预测特征的列名或顺序与训练不一致。",
        )
        return self.estimator.predict(x)


class Learning:
    def __init__(self, synthetic):
        self.enabled = synthetic
        self.log = []
        self.outputs = []
        self.fitted = False

    def call(self, fn, obj, args, kw):
        allow(self.enabled, "模型回放仅允许全模拟输入。")
        allow(len(self.log) < 8, "已达到模型操作上限。")
        try:
            return self._call(fn, obj, args, kw)
        except ImportError as exc:
            raise Unsupported("此操作需要 FrameSprout 的 runner 扩展中的 scikit-learn。") from exc

    def _call(self, fn, obj, args, kw):
        if fn == FOREST:
            return Forest(args, kw)
        if fn == SPLIT:
            allow(
                len(args) == 2
                and set(kw) <= {"test_size", "random_state", "stratify"}
                and seed_ok(kw.get("random_state"))
            )
            x, y = args
            allow(
                isinstance(x, pd.DataFrame)
                and 2 <= len(x) <= 1000
                and x.shape[1] <= 64
                and isinstance(y, pd.Series)
                and x.index.equals(y.index)
            )
            strat = kw.get("stratify")
            allow(
                strat is None
                or (
                    isinstance(strat, pd.Series)
                    and strat.index.equals(y.index)
                    and strat.nunique() <= 32
                )
            )
            size = kw.get("test_size", 0.25)
            allow((type(size) is float and 0 < size < 1) or (type(size) is int and 1 <= size < len(x)))
            from sklearn.model_selection import train_test_split

            result = train_test_split(x, y, **kw)
            self.log.append(
                {
                    "op": "train_test_split",
                    "train": len(result[0]),
                    "test": len(result[1]),
                    "seed": kw["random_state"],
                }
            )
            return tuple(result)
        allow(isinstance(obj, Forest) and not kw)
        if fn == "fit":
            allow(not self.fitted and len(args) == 2, "每个入口只拟合一次分类器。")
            self.fitted = True
            obj.fit(*args)
            self.log.append(
                {
                    "op": "RandomForestClassifier.fit",
                    "rows": len(args[0]),
                    "width": len(obj.features),
                    "trees": obj.params.get("n_estimators", 100),
                    "seed": obj.params["random_state"],
                    "jobs": 1,
                }
            )
            return obj
        allow(fn == "predict" and len(args) == 1, "分类器仅允许 fit 和 predict。")
        result = obj.predict(args[0])
        allow(len(result) == len(args[0]) and np.isfinite(result).all())
        self.outputs.append(result.tolist())
        self.log.append({"op": "RandomForestClassifier.predict", "rows": len(result)})
        return result
