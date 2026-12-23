"""No helper is imported during static analysis."""

import pytest

from framesprout.analyze import analyze
from framesprout.regression import prepare

SOURCE = 'import pandas as pd\ndf = pd.read_csv("items.csv", usecols=["id", "amount"])\n'


@pytest.mark.parametrize(
    ("tail", "expect"),
    [
        ("from helpers.clean import clean as go\nprint(go(df))", {"variable": "@display"}),
        ("from helpers import clean\nout = clean.clean(df)", {"variable": "out"}),
        ("import helpers.clean as h\nresult = h.clean(df)\nprint(result)", {"variable": "@display"}),
        ('import helpers.clean\nhelpers.clean.clean(df).to_csv("out.csv")', {"file": "out.csv"}),
        ("import helpers.clean as h\nres = h.clean(df).head(2)", {"variable": "res"}),
    ],
)
def test_helper_targets_without_import(tmp_path, tail, expect):
    from types import SimpleNamespace

    (tmp_path / "helpers").mkdir()
    (tmp_path / "helpers/clean.py").write_text('raise AssertionError("do not import")', encoding="utf8")
    (tmp_path / "main.py").write_text(SOURCE + tail, encoding="utf8")
    args = SimpleNamespace(
        entry="main.py",
        hints=None,
        include=["helpers/clean.py"],
        key=[],
        ordered=False,
        atol=0,
        rows=3,
        cases=1,
        samples=None,
        seed=42,
    )
    config, _, _ = prepare(args, tmp_path)
    assert config["expect"] == [{**expect, "min_rows": 0, "columns": []}]


def test_overwriting_last_output_invalidates_it(tmp_path):
    script = tmp_path / "main.py"
    script.write_text(SOURCE + "df = unknown(df)\n", encoding="utf8")
    assert analyze(script, script.name).default_expect() == []


def test_explicit_zero_min_rows_and_positive_minimum_are_distinct(tmp_path, cli):
    (tmp_path / "main.py").write_text(SOURCE + "result = df.head(0)\n", encoding="utf8")
    (tmp_path / "empty.json").write_text(
        '{"expect":[{"variable":"result", "min_rows":0}]}', encoding="utf8"
    )
    assert cli("check", "main.py", "--trusted", "--hints", "empty.json")["status"] == "passed"
    assert cli("check", "main.py", "--trusted", code=1)["execution"]["checks"][-1]["rows"] == 0
