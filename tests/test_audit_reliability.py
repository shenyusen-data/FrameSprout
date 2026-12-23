from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace

import pytest

from framesprout import audit as audit_module
from framesprout.audit import Audit, compare_observations, total
from framesprout.generate import boundaries, synthesize
from framesprout.model import Analysis, Column, Problem, Source
from framesprout.repo_report import _download_links
from framesprout.scenarios import Change, cases


@dataclass(frozen=True)
class Observation:
    outputs: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    effects: tuple = ()
    stop: str = ""
    at: str = "case.py:1"


class FakeTarget:
    def __init__(self, name="left.py"):
        self.name = name
        self.model = SimpleNamespace(filters=[])
        self.paths = None

    def supports_order(self):
        return False


def metric_result(after):
    metrics = {f"metric_{i}": {"at": "case.py:2"} for i in range(1, 5)}
    observation = Observation(metrics=metrics)
    diff = {
        "status": "different",
        "count": 1,
        "changes": [{"kind": "value", "key": {}, "column": "x", "before": 1, "after": after}],
    }
    return observation, observation, {name: dict(diff) for name in metrics}, ""


class RecordingAudit(Audit):
    def __init__(self, folder, options, responder):
        super().__init__(folder, options)
        self.responder = responder
        self.calls = []

    def pair_result(self, left, right, raw, role, ordered):
        self.calls.append(raw)
        return self.responder(len(self.calls), raw)

    def evidence(self, item, data, control=None):
        item = dict(item)
        item.update(dir=f"evidence/{len(self.findings) + 1:02d}")
        self.findings.append(item)
        return item


def pair_options(rows=3):
    return {"rows": rows, "seed": 1}


def install_pair_stubs(monkeypatch, change, rows=3):
    monkeypatch.setattr(audit_module, "check_pair", lambda left, right: None)
    monkeypatch.setattr(
        audit_module,
        "make_frames",
        lambda target, options: {"a.csv": {"x": [1, 2, 3][: options["rows"]]}},
    )

    def fake_buffers(model, frames):
        return {"marker": bytes([len(frames["a.csv"]["x"])])}

    monkeypatch.setattr(audit_module, "buffers", fake_buffers)
    monkeypatch.setattr(
        audit_module,
        "cases",
        lambda *args, **kwargs: iter([change]),
    )


def test_compare_observations_reports_asymmetric_metric_counts():
    table = {"columns": ["x"], "keys": [], "ordered": False, "rows": [[1]]}
    left = SimpleNamespace(
        outputs={"full": table},
        metrics={"common": {"table": table}, "only_left": {"table": table}},
        stop="",
        at="case.py:1",
    )
    right = SimpleNamespace(
        outputs={"full": table},
        metrics={
            "common": {"table": table},
            "only_right_1": {"table": table},
            "only_right_2": {"table": table},
            "only_right_3": {"table": table},
        },
        stop="",
        at="case.py:1",
    )

    diffs, note = compare_observations(left, right, "version")

    assert diffs["full"]["status"] == "same"
    assert "仅对照侧 1 项，仅当前侧 1 项" not in note
    assert "仅对照侧 1 项，仅当前侧 3 项" in note


def test_total_returns_none_for_an_empty_grouped_table():
    table = {"columns": ["city", "amount"], "keys": ["city"], "ordered": False, "rows": []}

    assert total(table) is None
    assert total({**table, "rows": [["Northport", 2.5]]}) == 2.5


def test_compact_iso_boundaries_still_have_calendar_neighbors():
    values = list(boundaries("date", [{"values": ["20240301"]}]))
    assert "2024-02-29" in values and "2024-03-02" in values


def test_repeated_date_directives_are_reported_as_invalid(infer):
    model = infer(
        """
        df=pd.read_csv("a.csv")
        d=pd.to_datetime(df["day"],format="%Y/%Y")
        out=df[df["day"] > "2030/2030"]
        """
    )
    with pytest.raises(Problem, match="date format"):
        synthesize(model, 2, 1)


def test_evidence_links_refuse_invalid_paths_instead_of_retargeting():
    hashes = {"../sales.csv": "bad", "good.csv": "ok", "C:\\outside.csv": "bad"}
    links = _download_links("evidence/01/samples", hashes)
    assert 'href="evidence/01/samples/good.csv"' in links
    assert links.count("href=") == 1
    assert "href=" not in _download_links("../evidence/01/control", {"orders.csv": "bad"})


@pytest.mark.parametrize(
    "change",
    [
        Change("duplicate", "a.csv", "id"),
        Change("null", "a.csv", "value", None),
    ],
)
def test_empty_table_change_is_skipped_without_index_error(change):
    frames = {"a.csv": {"id": [], "value": []}}

    assert change.apply(frames)["a.csv"] == {"id": [], "value": []}


def test_cases_skip_mutations_when_the_filtered_table_is_empty():
    model = Analysis(entry="case.py")
    model.sources["a.csv"] = Source(
        path="a.csv",
        cols={"amount": Column("amount", "number")},
    )
    model.filters = [
        {"file": "a.csv", "column": "amount", "op": ">", "values": [100], "at": "case.py:2"}
    ]

    assert list(cases(model, {"a.csv": {"amount": []}})) == [Change("normal")]


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        (">", "2030/01/02"),
        ("<", "2019/12/31"),
    ],
)
def test_non_iso_date_boundaries_are_synthesized_in_column_format(infer, condition, expected):
    boundary = "2030/01/01" if condition == ">" else "2020/01/01"
    model = infer(
        f"""
        df=pd.read_csv("a.csv")
        d=pd.to_datetime(df["day"],format="%Y/%m/%d")
        out=df[df["day"] {condition} "{boundary}"]
        """
    )

    assert not model.blocked, model.issues
    assert model.column(("a.csv", "day")).fmt == "%Y/%m/%d"
    values = synthesize(model, 2, 1)["a.csv"]["day"]
    assert values[0] == expected
    assert all(datetime.strptime(value, "%Y/%m/%d") for value in values)


@pytest.mark.parametrize(
    "change",
    [
        Change("normal"),
        Change("null", "a.csv", "x", None),
    ],
)
@pytest.mark.parametrize(("role", "marker"), [("shared", b"\x02"), ("version", b"\x01")])
def test_pair_repeats_once_per_shared_input_for_multiple_metrics(
    tmp_path, monkeypatch, change, role, marker
):
    install_pair_stubs(monkeypatch, change)
    worker = RecordingAudit(
        tmp_path,
        pair_options(),
        lambda call, raw: metric_result(2),
    )
    left, right = FakeTarget("left.py"), FakeTarget("right.py")

    worker.pair(left, right, role)

    assert [call["marker"] for call in worker.calls] == [b"\x03", b"\x03", marker, marker]
    assert len(worker.findings) == 4
    assert worker.comparisons[-1]["status"] == "different"


def test_pair_rejects_an_unstable_independent_repeat(tmp_path, monkeypatch):
    change = Change("null", "a.csv", "x", None)
    install_pair_stubs(monkeypatch, change)
    worker = RecordingAudit(
        tmp_path,
        pair_options(),
        lambda call, raw: metric_result(call),
    )

    worker.pair(FakeTarget("left.py"), FakeTarget("right.py"), "shared")

    assert [call["marker"] for call in worker.calls] == [b"\x03", b"\x03"]
    assert worker.findings == []
    assert worker.comparisons[-1]["status"] == "unverified"
    assert worker.comparisons[-1]["reason"] == "同一输入的差异无法重现。"


def test_risk_evidence_keeps_its_independent_stability_run(tmp_path, monkeypatch):
    def fake_buffers(model, frames):
        return b"changed" if frames["a.csv"]["x"][0] is None else b"control"

    monkeypatch.setattr(audit_module, "buffers", fake_buffers)

    class StableRiskAudit(Audit):
        def __init__(self, folder, options):
            super().__init__(folder, options)
            self.run_calls = []
            self.full = {
                "label": "关联键无法匹配，合并结果减少",
                "at": "case.py:3",
                "metric": "metric_1",
                "diff": {},
            }

        def run(self, target, data, ordered=False):
            self.run_calls.append(data)
            return Observation()

        def risk(self, before, after, change):
            return self.full

        def evidence(self, item, data, control=None):
            item = dict(item)
            item.update(dir=f"evidence/{len(self.findings) + 1:02d}")
            self.findings.append(item)
            return item

    worker = StableRiskAudit(tmp_path, {"rows": 2})
    target = SimpleNamespace(model=object(), name="left.py")
    frames = {"a.csv": {"x": [1, 2]}}
    change = Change("null", "a.csv", "x", None)

    assert worker.risk_evidence(target, frames, change, worker.full) is True
    assert worker.run_calls == [b"control", b"changed", b"control", b"changed"]
    assert len(worker.findings) == 1
