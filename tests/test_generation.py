import csv
from pathlib import Path

import pytest

from framesprout.config import validate_hints
from framesprout.generate import accepts, save_samples, synthesize
from framesprout.model import Problem

LEFT = 'df=pd.read_csv("a.csv")\n'


@pytest.mark.parametrize(
    "condition",
    [
        "df.x > 100",
        "df.x >= -1",
        "df.x < 0",
        "df.x <= -2",
        "3 < df.x",
        'df.x == "ok"',
        'df.x != "stop"',
        'df.x.isin(["a","b"])',
        '~df.x.isin(["a","b"])',
        "df.x.between(2,5)",
        "(df.x==4) | (df.x==8)",
        "(df.x>0.5) & (df.x<0.50001)",
        '(df.x>1) & (df.y=="paid")',
        'df.x.eq("sent")',
        'df.x.ne("bad")',
    ],
)
def test_witness_and_control(infer, condition):
    m = infer(LEFT + f"out=df[{condition}]")
    assert not m.blocked, m.issues
    x = synthesize(m, 30, 42)["a.csv"]
    assert m.filters
    selected = [all(accepts(x[f["column"]][i], f) for f in m.filters) for i in range(30)]
    assert selected[0]
    assert any(not ok for ok in selected)


def test_unsatisfiable(infer):
    m = infer(LEFT + "out=df[(df.x>=3) & (df.x<3)]")
    with pytest.raises(Problem, match="No joint witness"):
        synthesize(m, 30, 42)


def test_multi_join_transitive(infer):
    m = infer("""
        a=pd.read_csv('a.csv')
        b=pd.read_csv('b.csv')
        c=pd.read_csv('c.csv')
        i=a.merge(b,left_on=['id','k'],right_on=['ref','k2'])
        j=i.merge(c,left_on='ref',right_on='cid')
    """)
    assert not m.blocked, m.issues
    f = synthesize(m, 20, 5)
    assert f["a.csv"]["id"] == f["b.csv"]["ref"] == f["c.csv"]["cid"]
    assert f["a.csv"]["k"] == f["b.csv"]["k2"]


def test_join_filter_and_constraints(infer):
    m = infer("""
        a=pd.read_csv('a.csv')
        b=pd.read_csv('b.csv')
        l=a[a.user_id>=999]
        r=b[b.user_id<1002]
        x=l.merge(r,on="user_id")
    """)
    f = synthesize(m, 12, 0)
    assert f["a.csv"]["user_id"] == f["b.csv"]["user_id"]
    assert 999 <= f["a.csv"]["user_id"][0] < 1002


def test_dates_and_sep(infer, tmp_path):
    m = infer(
        LEFT.replace('"a.csv"', '"a.csv",sep=";",parse_dates=["start"]')
        + 'd=pd.to_datetime(df["end"],format="%Y/%m/%d")'
    )
    f = synthesize(m, 3, 42)
    assert f["a.csv"]["start"][0] == "2025-01-01"
    assert f["a.csv"]["end"][1] == "2025/01/02"
    save_samples(tmp_path / "new", m, f)
    assert (tmp_path / "new/a.csv").read_text().splitlines()[0] == "end;start"


def test_no_header_order(infer, tmp_path):
    m = infer('d=pd.read_csv("data.csv",header=None,names=["z","a"],dtype={"z":"int64","a":"str"})')
    f = synthesize(m, 10, 9)
    save_samples(tmp_path / "data", m, f)
    with (tmp_path / "data/data.csv").open() as fd:
        rows = list(csv.reader(fd))
    assert len(rows) == 10 and rows[0][0].isdigit() and rows[0][1].startswith("sample")


def test_seed_and_quantity(infer):
    m = infer(LEFT + "df['n']=df['amount']*2")
    a = synthesize(m, 28, 1)
    assert len(a["a.csv"]["amount"]) == 28
    assert a == synthesize(m, 28, 1)
    assert a != synthesize(m, 28, 2)


def test_bad_hints_are_rejected():
    for cfg in [
        {"commands": []},
        {"columns": {"../test.csv": {}}},
        {"columns": {"a.csv": {"x": {"type": "eval"}}}},
        {"joins": [{}]},
        {"expect": [{"file": "output.csv", "variable": "df"}]},
    ]:
        with pytest.raises(Problem):
            validate_hints(cfg)


def test_unknown_hints_rejected(infer):
    m = infer(LEFT, {"columns": {"missing.csv": {"x": {"type": "integer"}}}})
    assert m.blocked


def test_hints_add_only_confirmed_values(infer):
    m = infer(LEFT, {"columns": {"a.csv": {"track": {"type": "string", "values": ["one", "two"]}}}})
    assert not m.blocked
    assert synthesize(m, 6, 1)["a.csv"]["track"] == ["one", "two"] * 3


def test_repr_escaping_with_unicode_file(cli, tmp_path):
    p = tmp_path / "例子.py"
    p.write_text(
        'import pandas as pd\nx=pd.read_csv("表格.csv",usecols=["<script>","x"])', encoding="utf8"
    )
    r = cli("generate", p.name)
    html = Path(r["run"], "report.html").read_text(encoding="utf8")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert Path(r["run"], "samples", "表格.csv").exists()


def test_no_auto_hints(cli, tmp_path):
    p = tmp_path / "example.py"
    p.write_text("import pandas as pd\n" + LEFT)
    Path("reviewed.json").write_text('{"columns":{"a.csv":{"title":{"type":"string"}}}}')
    r = cli("scan", p.name, code=2)
    assert r["columns"] == 0
    cli("generate", p.name, "--hints", "reviewed.json")
    cli("generate", p.name, "--frozen", code=2)


def test_ai_handoff_omits_code_and_comparison_values(cli, tmp_path):
    p = tmp_path / "example.py"
    p.write_text("import pandas as pd\n" + LEFT + 'd=df[df.x=="INTERNAL_CATEGORY"]')
    r = cli("scan", p.name)
    req = Path(r["run"], "review.request.json").read_text(encoding="utf8")
    assert "INTERNAL_CATEGORY" not in req and "read_csv" not in req


@pytest.mark.parametrize("option", ["--rows", "--seed"])
def test_invalid_parameters(cli, tmp_path, option):
    Path("case.py").write_text(LEFT)
    cli("generate", "case.py", option, "-1", code=2)
