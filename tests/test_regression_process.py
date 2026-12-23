"""Real CLI → trusted worker → saved baseline, without replacing the runner."""

import json
import os
import subprocess
import sys

import pytest
from conftest import ROOT

READ = 'import pandas as pd\ndf = pd.read_csv("items.csv", usecols=["id", "amount"])\n'


def invoke(root, *args, code=0):
    proc = subprocess.run(
        [sys.executable, "-P", "-B", "-X", "utf8", "-m", "framesprout", *args, "--json"],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        encoding="utf8",
        timeout=180,
    )
    assert proc.returncode == code, (args, proc.stdout, proc.stderr)
    result = json.loads(proc.stdout)
    if "run" in result:
        report = root / result["run"] / "report.json"
        assert json.loads(report.read_text(encoding="utf8")) == result
    return result


def pin(root, *args, rows=5, cases=1):
    record = invoke(
        root, "record", "main.py", "--trusted", "--rows", str(rows), "--cases", str(cases), *args
    )
    assert record["status"] == "ready"
    assert invoke(root, "pin", record["run"])["status"] == "pinned"
    return json.loads((root / "framesprout.cases.json").read_text(encoding="utf8"))


def test_include_uses_real_printed_result_and_detects_helper_change(tmp_path):
    helper = tmp_path / "helpers" / "clean.py"
    helper.parent.mkdir()
    body = 'def clean(frame):\n    return frame[frame["id"] > 2][["id", "amount"]]\n'
    helper.write_text(body, encoding="utf8")
    (tmp_path / "main.py").write_text(
        READ + "from helpers.clean import clean as filter_rows\nres = filter_rows(df)\nprint(res)\n",
        encoding="utf8",
    )
    suite = pin(tmp_path, "--include", "helpers/clean.py")
    helper.write_text(body.replace("> 2", "> 999"), encoding="utf8")
    failed = invoke(tmp_path, "verify", "--trusted", code=1)
    assert failed["status"] == "failed"
    expected = suite["cases"][0]["expected"]
    assert set(expected) == {"variable:@display"}
    table = expected["variable:@display"]
    assert len(table["rows"]) == 3
    assert [r[table["columns"].index("id")] for r in table["rows"]] == [3, 4, 5]
    assert failed["cases"][0]["results"]["variable:@display"]["after_rows"] == 0


def test_include_assignment_without_print_never_records_the_raw_input(tmp_path):
    (tmp_path / "main.py").write_text(
        READ + "import helpers as h\nfiltered = h.clean(df)\n", encoding="utf8"
    )
    (tmp_path / "helpers.py").write_text(
        "def clean(frame):\n    return frame.head(2)\n", encoding="utf8"
    )
    suite = pin(tmp_path, "--include", "helpers.py")
    assert len(suite["cases"][0]["expected"]["variable:filtered"]["rows"]) == 2


def test_helper_scalar_cannot_reuse_an_earlier_displayed_input(tmp_path):
    (tmp_path / "main.py").write_text(
        READ + "from helpers import clean\nprint(df)\nprint(clean(df))\n", encoding="utf8"
    )
    (tmp_path / "helpers.py").write_text(
        "def clean(frame):\n    print(frame)\n    return len(frame)\n", encoding="utf8"
    )
    result = invoke(
        tmp_path, "record", "main.py", "--include", "helpers.py", "--trusted", "--cases", "1", code=2
    )
    assert result["status"] == "unverified"
    assert "absent" in result["cases"][0]["reason"]
    assert not (tmp_path / result["run"] / "candidate.json").exists()


def test_notebook_helper_expression_cannot_fall_back_to_previous_cell(tmp_path):
    helper = tmp_path / "helpers.py"
    helper.write_text("def clean(frame):\n    return frame.head(2)\n", encoding="utf8")
    cells = [
        {"cell_type": "code", "source": READ + "from helpers import clean\nprint(df)"},
        {"cell_type": "markdown", "source": "Result"},
        {"cell_type": "code", "source": "clean(df)"},
    ]
    (tmp_path / "main.ipynb").write_text(json.dumps({"cells": cells, "nbformat": 4}), encoding="utf8")
    record = invoke(
        tmp_path, "record", "main.ipynb", "--include", "helpers.py", "--trusted", "--cases", "1"
    )
    assert record["cases"][0]["preview"]["variable:@display"]["total"] == 2
    helper.write_text("def clean(frame):\n    return len(frame)\n", encoding="utf8")
    invalid = invoke(
        tmp_path, "record", "main.ipynb", "--include", "helpers.py", "--trusted", "--cases", "1", code=2
    )
    assert "absent" in invalid["cases"][0]["reason"]


def test_explicit_display_hint_still_targets_helper_call(tmp_path):
    (tmp_path / "helpers.py").write_text("def clean(frame):\n    return len(frame)\n", encoding="utf8")
    (tmp_path / "main.py").write_text(
        READ + "from helpers import clean\nprint(df)\nprint(clean(df))\n",
        encoding="utf8",
    )
    (tmp_path / "hints.json").write_text(
        '{"expect":[{"variable":"@display","min_rows":0}]}', encoding="utf8"
    )
    result = invoke(
        tmp_path,
        "record",
        "main.py",
        "--include",
        "helpers.py",
        "--hints",
        "hints.json",
        "--trusted",
        "--cases",
        "1",
        code=2,
    )
    assert result["status"] == "unverified"
    assert "absent" in result["cases"][0]["reason"]
    assert not (tmp_path / result["run"] / "candidate.json").exists()


def test_range_shift_in_a_real_program_changes_the_result(tmp_path):
    body = READ + "df.index = pd.RangeIndex(10, 10 + len(df))\nprint(df)\n"
    entry = tmp_path / "main.py"
    entry.write_text(body, encoding="utf8")
    suite = pin(tmp_path)
    assert suite["cases"][0]["expected"]["variable:@display"]["keys"] == ["index"]
    entry.write_text(body.replace("10", "20"), encoding="utf8")
    assert invoke(tmp_path, "verify", "--trusted", code=1)["status"] == "failed"


def test_csv_output_preserves_field_spelling_including_nulls(tmp_path):
    entry = tmp_path / "main.py"
    body = (
        READ
        + """
df["code"] = pd.Series(range(1, len(df) + 1)).astype(str).str.zfill(4)
df["missing"] = "NA"
df["flag"] = "True"
df["number"] = "1.00"
df[["code", "missing", "flag", "number"]].to_csv("out.csv", index=False)
"""
    )
    entry.write_text(body, encoding="utf8")
    suite = pin(tmp_path, rows=3)
    assert invoke(tmp_path, "verify", "--trusted")["status"] == "passed"
    entry.write_text(
        body.replace(".str.zfill(4)", "")
        .replace('"NA"', '""')
        .replace('"True"', '"true"')
        .replace('"1.00"', '"1"'),
        encoding="utf8",
    )
    result = invoke(tmp_path, "verify", "--trusted", code=1)
    table = suite["cases"][0]["expected"]["file:out.csv"]
    assert table["rows"][0] == ["0001", "NA", "True", "1.00"]
    diff = result["cases"][0]["results"]["file:out.csv"]
    assert {c["column"] for c in diff["changes"]} == {"code", "missing", "flag", "number"}


def test_stale_pre_fix_numeric_csv_baseline_requires_review(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + 'df[["id"]].to_csv("ids.csv", index=False)', encoding="utf8")
    suite = pin(tmp_path, rows=1)
    suite["environment"]["framesprout"] = "0.4.0"
    suite["cases"][0]["expected"]["file:ids.csv"]["rows"] = [[1]]
    (tmp_path / "framesprout.cases.json").write_text(json.dumps(suite), encoding="utf8")
    old = invoke(tmp_path, "verify", "--trusted", code=2)
    assert "record" in old["error"] and "CSV" in old["error"]


def test_missing_output_grouping_column_is_a_schema_failure(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + 'print(df[["id", "amount"]])', encoding="utf8")
    pin(tmp_path, "--key", "id")
    entry.write_text(READ + 'print(df[["amount"]])', encoding="utf8")
    failed = invoke(tmp_path, "verify", "--trusted", code=1)
    assert "id" in failed["cases"][0]["results"]["variable:@display"]["reason"]


def test_missing_expected_output_is_not_a_verified_difference(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + "print(df)", encoding="utf8")
    pin(tmp_path)
    entry.write_text(READ, encoding="utf8")
    report = invoke(tmp_path, "verify", "--trusted", code=2)
    assert "absent" in report["cases"][0]["reason"]


def test_nullable_boolean_and_column_change_are_not_unverified(tmp_path):
    entry = tmp_path / "main.py"
    body = READ + 'df["big"] = (df["amount"] > 100).astype("boolean")\nprint(df[["id", "big"]])\n'
    entry.write_text(body, encoding="utf8")
    suite = pin(tmp_path)
    assert all(type(r[1]) is bool for r in suite["cases"][0]["expected"]["variable:@display"]["rows"])
    entry.write_text(body + "# reviewed\n", encoding="utf8")
    clean = invoke(tmp_path, "verify", "--trusted")
    assert clean["source"] != clean["baseline_source"]
    assert clean["status"] == "passed"
    entry.write_text(body.replace('["id", "big"]', '["id"]'), encoding="utf8")
    failed = invoke(tmp_path, "verify", "--trusted", code=1)
    assert "big" in failed["cases"][0]["results"]["variable:@display"]["reason"]


def test_successful_execution_with_changed_output_schema_fails(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + 'print(df[["id", "amount"]])', encoding="utf8")
    pin(tmp_path)
    entry.write_text(READ + 'print(df[["id"]])', encoding="utf8")
    failed = invoke(tmp_path, "verify", "--trusted", code=1)
    assert failed["status"] == "failed"
    assert "amount" in failed["cases"][0]["results"]["variable:@display"]["reason"]


@pytest.mark.parametrize("rows", [1, 2])
def test_empty_filtered_outputs_are_real_tables(tmp_path, rows):
    (tmp_path / "main.py").write_text(
        READ + 'd = df[df["amount"] > 100]\nprint(d.groupby("id")["amount"].sum())\n', encoding="utf8"
    )
    suite = pin(tmp_path, cases=5, rows=rows)
    assert len(suite["cases"]) == 5
    tables = [case["expected"]["variable:@display"] for case in suite["cases"]]
    assert any(not t["rows"] and t["columns"] for t in tables)
    assert any(t["rows"] for t in tables)
    assert invoke(tmp_path, "verify", "--trusted")["status"] == "passed"


def test_reviewed_gbk_input_order_keys_and_absolute_tolerance(tmp_path):
    samples = tmp_path / "reviewed"
    samples.mkdir()
    (samples / "items.csv").write_bytes("id,amount\n甲,1.0\n甲,1.002\n甲,1.02\n".encode("gbk"))
    entry = tmp_path / "main.py"
    body = READ.replace("usecols", 'encoding="gbk", usecols') + 'print(df[["id","amount"]])\n'
    entry.write_text(body, encoding="utf8")
    suite = pin(tmp_path, "--samples", "reviewed", "--key", "id", "--ordered", "--atol", "0.005")
    assert suite["cases"][0]["expected"]["variable:@display"]["rows"][0] == ["甲", 1.0]
    entry.write_text(body.replace("print", 'df["amount"] += 0.004\nprint'), encoding="utf8")
    assert invoke(tmp_path, "verify", "--trusted")["status"] == "passed"
    entry.write_text(body.replace("print", 'df["amount"] += 0.006\nprint'), encoding="utf8")
    assert invoke(tmp_path, "verify", "--trusted", code=1)["status"] == "failed"
    entry.write_text(body.replace("print", 'df["id"] = ["甲","乙","甲"]\nprint'), encoding="utf8")
    assert invoke(tmp_path, "verify", "--trusted", code=1)["status"] == "failed"
    entry.write_text(
        body.replace("print", "df = df.iloc[::-1].reset_index(drop=True)\nprint"), encoding="utf8"
    )
    assert invoke(tmp_path, "verify", "--trusted", code=1)["status"] == "failed"


def test_mixed_results_missing_dependency_unstable_and_timeout(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + "print(df)\n", encoding="utf8")
    pin(tmp_path, cases=3)
    entry.write_text(
        READ
        + """
if len(df) > 5:
    df["amount"] += 1
if df.isna().any().any():
    import framesprout_definitely_missing_package_041
print(df)
""",
        encoding="utf8",
    )
    mixed = invoke(tmp_path, "verify", "--trusted", code=1)
    assert [c["status"] for c in mixed["cases"]] == ["passed", "failed", "unverified"]
    assert "ModuleNotFoundError" in mixed["cases"][-1]["reason"]
    entry.write_text(
        READ + 'import os\ndf["amount"]=os.getcwd().endswith("repeat" + os.sep + "project")\nprint(df)',
        encoding="utf8",
    )
    unstable = invoke(tmp_path, "verify", "--trusted", code=2)
    assert all("Repeated executions disagree" in c["reason"] for c in unstable["cases"])
    entry.write_text(READ + "import time\ntime.sleep(30)\nprint(df)", encoding="utf8")
    timed = invoke(tmp_path, "verify", "--trusted", "--timeout", "1", code=2)
    assert timed["status"] == "unverified"
    assert all("TimeoutExpired" in c["reason"] for c in timed["cases"])


def test_damaged_suite_does_not_execute(tmp_path):
    (tmp_path / "framesprout.cases.json").write_bytes(b'{"cases":')
    report = invoke(tmp_path, "verify", "--trusted", code=2)
    assert "Invalid JSON" in report["error"]
    assert report["cases"] == []


@pytest.mark.parametrize("signature", [b"", b"\xef\xbb\xbf"], ids=["no-bom", "with-bom"])
def test_reviewed_utf8_sig_csv_replays_the_original_bytes(tmp_path, signature):
    samples = tmp_path / "reviewed"
    samples.mkdir()
    name = "items.csv"
    raw = signature + "id,amount\r\n甲,7\r\n".encode()
    (samples / name).write_bytes(raw)
    entry = tmp_path / "main.py"
    entry.write_text(
        READ.replace("usecols", 'encoding="utf-8-sig", usecols') + "print(df)\n",
        encoding="utf8",
    )
    suite = pin(tmp_path, "--samples", "reviewed")
    assert suite["cases"][0]["expected"]["variable:@display"]["rows"] == [["甲", 7]]
    # Verification reconstructs the signed-off bytes from the portable suite,
    # not from the reviewed directory used only when recording.
    (samples / name).unlink()
    verified = invoke(tmp_path, "verify", "--trusted")
    assert verified["status"] == "passed"
    replayed = tmp_path / verified["run"] / "case-01" / "samples" / name
    assert replayed.read_bytes() == raw
    suite["cases"][0]["inputs"][name] += "x,8\r\n"
    (tmp_path / "framesprout.cases.json").write_text(json.dumps(suite), encoding="utf8")
    rejected = invoke(tmp_path, "verify", "--trusted", code=2)
    assert "Input fingerprint mismatch" in rejected["error"] and rejected["cases"] == []
