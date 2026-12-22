import json

import pytest
from test_repository import NB, SHOP, WAREHOUSE, archive

from framesprout.repo_engine import evaluate
from framesprout.repo_report import audit_section, html_report
from framesprout.repository import audit_lines
from framesprout.values import compare_tables, freeze

OPTS = dict(mode="replay", limit=8, synthetic=False, rows=30, seed=42, audit=True)


def analyze(tmp_path, files, old=None):
    return evaluate(archive(files), OPTS, tmp_path, archive(old, sha="b" * 40) if old else b"")


def test_join_explains_and_reduces(tmp_path):
    audit = analyze(tmp_path, {"main.py": SHOP})["audit"]
    assert audit["status"] == "review", audit
    by_kind = {f["change"]["kind"]: f for f in audit["findings"]}
    assert {"duplicate", "null", "unmatched"} <= by_kind.keys()
    example = by_kind["duplicate"]
    assert example["change"]["file"] == "users.csv"
    assert example["small"]["diff"]["before_total"] == 101
    assert example["small"]["diff"]["after_total"] == 202
    assert example["full"]["before_step"] == 22 and example["full"]["after_step"] == 23
    assert example["full"]["diff"]["before_total"] == 3824.03
    assert example["full"]["diff"]["after_total"] == 3925.03
    assert example["full"]["diff"]["changes"][0]["key"] == {"city": "Northport"}
    assert example["baseline_rows"] == 1
    directory = tmp_path / example["dir"]
    assert len((directory / "samples/users.csv").read_text().splitlines()) == 3
    assert (directory / "control/orders.csv").read_bytes() == (
        directory / "samples/orders.csv"
    ).read_bytes()
    assert by_kind["null"]["change"]["column"] == "city"


def test_indirect_and_shared(tmp_path):
    script = 'import pandas as pd\nd=pd.read_csv("../input/sales.csv")\n'
    helper = script + 'd["brand"]=d["brand"].fillna("?")\ndef obtain():\n    return d\n'
    cell = script + 'd=d.dropna(subset=["time"])\ncount=d["brand"].value_counts().head(5)\n'
    analysis = 'from reader import obtain as fetch\nimport matplotlib.pyplot as plt\nd=fetch()\nplt.savefig("unsafe.png")\nbrand=d["brand"].value_counts().head(5)\n'
    result = analyze(
        tmp_path,
        {
            "src/reader.py": helper,
            "src/stats.py": analysis,
            "docs/study.ipynb": json.dumps({"cells": [{"cell_type": "code", "source": cell}]}),
        },
    )
    assert result["inventory"]["candidates"] == 3
    assert result["inventory"]["indirect"] == {"src/stats.py": ["src/reader.py"]}
    copies = [
        (tmp_path / row["dir"] / "samples/input/sales.csv").read_bytes() for row in result["entries"]
    ]
    assert len(set(copies)) == 1
    audit = result["audit"]
    found = next(f for f in audit["findings"] if f["change"]["column"] == "time")
    assert found["baseline_rows"] == 2
    for size, a, b in (("full", 30, 29), ("small", 2, 1)):
        diff = found[size]["diff"]
        assert {diff["before_total"], diff["after_total"]} == {a, b}
    assert found["role"] == "shared" and not list(tmp_path.rglob("*.png"))
    assert any(r["status"] == "partial" for r in result["entries"])


@pytest.mark.parametrize("replacement,expected", [(b">= 100", "different"), (b"> 100", "same")])
def test_versions_same_input(tmp_path, replacement, expected):
    result = analyze(
        tmp_path, {"main.py": SHOP.replace(b"> 100", replacement) + b"\n# comment\n"}, {"main.py": SHOP}
    )
    audit = result["audit"]
    row = audit["comparisons"][0]
    assert row["status"] == expected, row
    assert row["role"] == "version" and row["tested"] > 0
    if expected == "different":
        first = next(i for i in audit["findings"] if i["role"] == "version")
        assert first["full"]["diff"]["after_total"] == 3924.03
        assert first["full"]["diff"]["before_total"] == 3824.03
        assert first["small"]["diff"]["after_total"] - first["small"]["diff"]["before_total"] == 100


def test_no_baseline_match(tmp_path):
    r = analyze(tmp_path, {"main.py": SHOP}, {"other.py": SHOP})
    assert r["audit"]["comparisons"][0]["status"] == "unverified"


@pytest.mark.parametrize(("entry", "source"), [("report.py", WAREHOUSE), ("attendance.ipynb", NB)])
def test_unindexed_groupby_is_comparable_across_versions(tmp_path, entry, source):
    files = {entry: source}
    result = analyze(tmp_path, files, files)["audit"]
    check = result["checks"][0]
    assert check["outputs"], check
    comparison = result["comparisons"][0]
    assert comparison["status"] == "same" and comparison["tested"] > 0, comparison


@pytest.mark.parametrize("dropna", [True, False])
def test_grouped_row_count_respects_null_keys_without_index(tmp_path, dropna):
    script = (
        "import pandas as pd\n"
        'd=pd.read_csv("orders.csv",usecols=["category","amount"])\n'
        f'g=d.groupby("category",as_index=False,dropna={dropna})\n'
        'print(g.agg(total=("amount","sum")))\n'
    )
    audit = analyze(tmp_path, {"main.py": script})["audit"]
    assert audit["checks"][0]["outputs"], audit["checks"]
    findings = [
        item
        for item in audit["findings"]
        if item["change"]["kind"] == "null" and item["change"]["column"] == "category"
    ]
    assert bool(findings) == dropna
    if dropna:
        assert findings[0]["full"]["before_step"] == 30
        assert findings[0]["full"]["after_step"] == 29


def test_cell_comparison_respects_types_duplicates_and_order():
    import pandas as pd

    table = pd.DataFrame({"place": ["a", "a", "b"], "amount": [1.0, 2.0, None]})
    left = freeze(table, ["place"])
    other = table.iloc[::-1]
    assert compare_tables(left, freeze(other, ["place"]))["status"] == "same"
    assert (
        compare_tables(freeze(table, ordered=True), freeze(other, ordered=True))["status"]
        == "different"
    )
    changed = table.copy()
    changed.loc[0, "amount"] = 1.001
    assert compare_tables(left, freeze(changed, ["place"]), 0.01)["status"] == "same"
    assert compare_tables(left, freeze(changed, ["place"]), 0)["status"] == "different"
    missing = compare_tables(left, freeze(table.iloc[1:], ["place"]))
    assert missing["changes"][0]["kind"] == "multiplicity"


def test_repository_report_explains_audit_with_safe_local_evidence_links(tmp_path):
    result = analyze(tmp_path, {"main.py": SHOP})
    result.update(version="0.4.0", mode="replay", status="partial", rows=30, seed=42, repo="demo")
    page = html_report(result)
    assert "数值对照与待复核线索" in page
    assert "不是对真实数据或作者意图的定论" in page
    assert "重复记录" in page
    assert "缩小复现" in page
    assert 'href="evidence/01/samples/users.csv"' in page
    assert 'href="evidence/01/control/orders.csv"' in page
    assert "<script" not in page
    lines = audit_lines(result)
    assert any("待复核 #" in line and "重复记录" in line for line in lines)


def test_audit_report_escapes_untrusted_labels_and_tolerates_missing_fields():
    dangerous = '<script>alert("x")</script>'
    page = audit_section(
        {
            "status": dangerous,
            "findings": [
                {
                    "role": dangerous,
                    "entry": dangerous,
                    "other": dangerous,
                    "change": {"kind": dangerous, "file": dangerous, "column": dangerous},
                    "metric": dangerous,
                    "at": dangerous,
                    "full": {"diff": {"status": "different", "count": 1, "changes": []}},
                    "dir": dangerous,
                    "sha256": {dangerous: dangerous},
                }
            ],
            "comparisons": [{"role": dangerous, "left": dangerous, "status": dangerous}],
            "checks": [{"entry": dangerous, "status": dangerous}],
            "history": {"status": dangerous, "reason": dangerous},
        }
    )
    assert dangerous not in page
    assert "&lt;script&gt;" in page


def test_compare_observations_combines_outputs_and_metrics_for_both_roles(tmp_path):
    script = (
        "import pandas as pd\n"
        'd=pd.read_csv("orders.csv",usecols=["amount"])\n'
        'metric=d[d["amount"] > 100].groupby("amount")["amount"].sum()\n'
        "print(d.head(2))\n"
    )
    changed = script.replace("> 100", "> 0")
    version_dir, shared_dir = tmp_path / "version", tmp_path / "shared"
    version_dir.mkdir()
    shared_dir.mkdir()
    version = analyze(version_dir, {"main.py": changed}, {"main.py": script})["audit"]
    finding = next(f for f in version["findings"] if f["role"] == "version")
    assert finding["full"]["metric"].startswith("groupby.sum")
    assert finding["full"]["diff"]["status"] == "different"

    left = (
        "import pandas as pd\n"
        'd=pd.read_csv("orders.csv",usecols=["amount"])\n'
        's=d.groupby("amount")["amount"].sum()\n'
        "print(s)\n"
    )
    right = left.replace("print(s)", "print(s * 2)")
    shared = analyze(shared_dir, {"a.py": left, "b.py": right})["audit"]
    finding = next(f for f in shared["findings"] if f["role"] == "shared")
    assert finding["full"]["metric"] == "variable:@display"
    assert finding["full"]["diff"]["status"] == "different"


def test_changed_outputs_without_risk_pattern_are_not_called_unchanged(tmp_path):
    script = (
        "import pandas as pd\n"
        'd=pd.read_csv("orders.csv",usecols=["amount"])\n'
        'print(d[d["amount"] > 100])\n'
    )
    audit = analyze(tmp_path, {"main.py": script})["audit"]
    assert audit["status"] == "changed"
    assert audit["findings"] == []
    assert audit["changes"] > 0
    check = audit["checks"][0]
    assert check["status"] == "changed" and check["changed"] > 0
    changed = [probe for probe in check["probes"] if probe["status"] == "changed"]
    assert changed and changed[0]["differences"]


def test_value_snapshot_preserves_integer_category_index():
    import pandas as pd

    source = pd.Series([10, 20])
    before = freeze(source.mul(2).value_counts())
    after = freeze(source.mul(3).value_counts())
    assert before["keys"] == ["index"]
    assert compare_tables(before, after)["status"] == "different"
    grouped = freeze(pd.DataFrame({"id": [2, 2, 3], "v": [1, 2, 3]}).groupby("id")["v"].sum())
    assert grouped["keys"] == ["id"]


def test_audit_download_links_url_encode_special_names_once():
    page = audit_section(
        {
            "status": "review",
            "findings": [
                {
                    "role": "current",
                    "entry": "main.py",
                    "dir": "evidence/01",
                    "sha256": {"sales data 广东 100%.csv": "x"},
                }
            ],
        }
    )
    encoded = "evidence/01/samples/sales%20data%20%E5%B9%BF%E4%B8%9C%20100%25.csv"
    assert f'href="{encoded}"' in page
    assert "%2520" not in page
