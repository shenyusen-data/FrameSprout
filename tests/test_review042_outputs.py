"""Public regression workflows for independent 0.4.1 review findings."""

import json
from textwrap import indent

import pytest
from test_regression_process import READ, invoke, pin

from framesprout.analyze import analyze
from framesprout.values import compare_tables, freeze_csv


@pytest.mark.parametrize(
    "body",
    [
        READ + 'out = df.nlargest(2, "id")\nprint(out)\n',
        READ + "out = df.take(range(2))\nprint(out)\n",
        READ + "def show(x):\n    print(x.head(2))\nshow(df)\n",
        "def main():\n"
        + indent(READ + "print(df.head(2))\n", "    ")
        + 'if __name__ == "__main__":\n    main()\n',
        READ + "print(df.head(2))\nscratch = df.copy()\n",
    ],
    ids=["ranking", "opaque", "function", "main", "later-assignment"],
)
def test_real_output_not_raw_input(tmp_path, body):
    entry = tmp_path / "main.py"
    entry.write_text(body, encoding="utf8")
    model = analyze(entry, entry.name)
    assert model.default_expect(min_rows=0)[0]["variable"] == "@display"
    suite = pin(tmp_path)
    assert len(suite["cases"][0]["expected"]["variable:@display"]["rows"]) == 2
    entry.write_text(body.replace("2", "1"), encoding="utf8")
    assert invoke(tmp_path, "verify", "--trusted", code=1)["status"] == "failed"


def test_notebook_display_result(tmp_path):
    entry = tmp_path / "analysis.ipynb"

    def write(n):
        cells = [
            READ,
            f"from IPython.display import display as show\nshow(df.head({n}))\nscratch = df.copy()",
        ]
        entry.write_text(
            json.dumps({"nbformat": 4, "cells": [{"cell_type": "code", "source": s} for s in cells]}),
            encoding="utf8",
        )

    write(2)
    model = analyze(entry, entry.name)
    assert model.default_expect(min_rows=0)[0]["variable"] == "@display"
    report = invoke(tmp_path, "record", entry.name, "--cases", "1", "--rows", "5", "--trusted")
    assert report["cases"][0]["preview"]["variable:@display"]["total"] == 2
    invoke(tmp_path, "pin", report["run"])
    write(1)
    assert invoke(tmp_path, "verify", "--trusted", code=1)["status"] == "failed"


def test_output_column_order_is_observable():
    left = freeze_csv(b"a,b\n1,2\n")
    right = freeze_csv(b"b,a\n2,1\n")
    diff = compare_tables(left, right)
    assert diff["status"] == "different"
    assert diff["changes"][0]["kind"] == "column_order"


def test_old_implicit_input_baseline_cannot_verify(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + 'out = df.nlargest(2, "id")\nprint(out)\n', encoding="utf8")
    suite = pin(tmp_path)
    suite["environment"]["framesprout"] = "0.4.1"
    rule = suite["config"]["expect"][0]
    old_label = "variable:" + rule["variable"]
    rule["variable"] = "df"
    for case in suite["cases"]:
        case["expected"]["variable:df"] = case["expected"].pop(old_label)
    dest = tmp_path / "framesprout.cases.json"
    dest.write_text(json.dumps(suite), encoding="utf8")
    old = dest.read_bytes()
    result = invoke(tmp_path, "verify", "--trusted", code=2)
    assert "record" in result["error"] and dest.read_bytes() == old


def test_negative_min_rows_is_explicit_opt_in_and_never_weakens_suite(tmp_path):
    (tmp_path / "main.py").write_text(READ + 'print(df[df["amount"] > 100])\n', encoding="utf8")
    hints = {"expect": [{"variable": "@display", "min_rows": 3, "columns": []}]}
    (tmp_path / "rules.json").write_text(json.dumps(hints), encoding="utf8")
    args = ("record", "main.py", "--trusted", "--hints", "rules.json", "--cases", "5", "--rows", "4")
    strict = invoke(tmp_path, *args, code=2)
    assert not (tmp_path / strict["run"] / "candidate.json").exists()
    record = invoke(tmp_path, *args, "--exclude-min-rows-perturbations")
    excluded = [r for r in record["cases"] if r["status"] == "excluded"]
    assert excluded and all(r["change"]["kind"] != "normal" and r["reason"] for r in excluded)
    invoke(tmp_path, "pin", record["run"])
    suite = json.loads((tmp_path / "framesprout.cases.json").read_text(encoding="utf8"))
    assert suite["config"]["expect"] == hints["expect"]
    assert {c["id"] for c in suite["cases"]}.isdisjoint(c["id"] for c in excluded)
    assert invoke(tmp_path, "verify", "--trusted")["status"] == "passed"


def test_auth_failure_is_explained(tmp_path):
    result = invoke(tmp_path, "verify", code=2)
    assert result["status"] == "unverified" and result["reason"] == "authorization_required"


@pytest.mark.parametrize("dest", ["csv", "memory"])
def test_col_order_changed_in_real_verify(tmp_path, dest):
    entry = tmp_path / "main.py"
    output = 'out.to_csv("test.csv", index=False)' if dest == "csv" else "print(out)"
    body = READ + 'out = df[["id", "amount"]]\n' + output
    entry.write_text(body, encoding="utf8")
    pin(tmp_path)
    entry.write_text(
        body.replace('out = df[["id", "amount"]]', 'out = df[["amount", "id"]]'), encoding="utf8"
    )
    failed = invoke(tmp_path, "verify", "--trusted", code=1)
    diff = next(iter(failed["cases"][0]["results"].values()))
    assert diff["changes"][0]["kind"] == "column_order"


def test_anonymous_transform_without_print_selects_actual_variable(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + 'top = df.nlargest(2, "id")', encoding="utf8")
    assert analyze(entry, entry.name).default_expect()[0]["variable"] == "top"


def test_display_cannot_enlarge_after_print(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(
        READ + "out = df.head(2).copy()\nprint(out); print(out.head(1))\nout.loc[:, 'id'] = 0\n",
        encoding="utf8",
    )
    suite = pin(tmp_path)
    table = suite["cases"][0]["expected"]["variable:@display"]
    assert len(table["rows"]) == 1 and table["rows"][0][table["columns"].index("id")] == 1


@pytest.mark.parametrize("reviewed", [True, False])
def test_never_exclude_normal_or_reviewed_case(tmp_path, reviewed):
    (tmp_path / "main.py").write_text(READ + "print(df)\n", encoding="utf8")
    (tmp_path / "rules.json").write_text(
        '{"expect":[{"variable":"@display","min_rows":99}]}', encoding="utf8"
    )
    args = [
        "record",
        "main.py",
        "--trusted",
        "--hints",
        "rules.json",
        "--exclude-min-rows-perturbations",
        "--cases",
        "1",
        "--rows",
        "2",
    ]
    if reviewed:
        samples = tmp_path / "sample"
        samples.mkdir()
        (samples / "items.csv").write_text("id,amount\n1,2\n", encoding="utf8")
        args.extend(["--samples", "sample"])
    result = invoke(tmp_path, *args, code=2)
    assert result["cases"][0]["status"] == "unverified"
    assert not (tmp_path / result["run"] / "candidate.json").exists()


def test_unsupported_conditional_display_cannot_record_raw_input(tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(READ + "if len(df):\n    print(df.head(1))\n", encoding="utf8")
    assert analyze(entry, entry.name).blocked


@pytest.mark.parametrize("op", ["nlargest", "nsmallest"])
def test_ranking_infers_its_csv_keys_even_without_usecols(tmp_path, op):
    entry = tmp_path / "main.py"
    entry.write_text(
        f'import pandas as pd\ndf = pd.read_csv("items.csv")\nprint(df.{op}(2, "rank_score"))\n',
        encoding="utf8",
    )
    model = analyze(entry, entry.name)
    assert not model.blocked and model.sources["items.csv"].cols["rank_score"].kind == "number"
