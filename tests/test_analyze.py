import json

import pytest

from framesprout.analyze import analyze
from framesprout.config import compare


@pytest.mark.parametrize(
    "expr,kind",
    [
        ('df["n"] + 4', "number"),
        ("df.n - 8", "number"),
        ('df["n"].astype("float64")', "number"),
        ('df["n"].astype(int)', "integer"),
        ('pd.to_datetime(df["n"])', "date"),
        ('df["n"].dt.year', "date"),
        ('df["n"].str.lower()', "string"),
        ('pd.to_numeric(df["n"])', "number"),
        ('df[df["n"] == True]', "boolean"),
        ("df.loc[4 <= df.n]", "integer"),
        ('df[df["n"] != "bad"]', "string"),
        ('df[df["n"].isin(["A","B"])]', "string"),
        ("df.n.sum()", "number"),
        ('df[["n"]].mean()', "number"),
    ],
)
def test_column_types(infer, expr, kind):
    m = infer('df=pd.read_csv("data.csv")\n' + expr)
    assert not m.blocked, m.issues
    col = m.sources["data.csv"].cols["n"]
    assert col.kind == kind
    assert any(e["at"] == "case.py:3" for e in col.evidence)


def test_rename_projection_and_derived_columns(infer):
    m = infer("""
        df=pd.read_csv("t.csv")
        renamed = df.rename(columns={"origin":"a"})
        renamed["product"]=renamed["a"] * renamed["qty"]
        result=renamed.groupby("team",as_index=False).agg(total=("product","sum"))
        print(result["total"])
    """)
    assert not m.blocked, m.issues
    assert set(m.sources["t.csv"].cols) == {"origin", "qty", "team"}
    assert m.result == "@display"


def test_output_only_does_not_invent_a_data_source(infer):
    m = infer("""
        import csv
        def save_csv(records, path='books.csv'):
            with open(path, 'w') as f:
                csv.writer(f).writerows(records)
        save_csv([['title'],['sample']])
    """)
    assert not m.sources and m.blocked


def test_generated_output_is_not_synthesized(infer):
    m = infer("""
        a=pd.read_csv('source.csv', usecols=['x'])
        a.to_csv('made.csv',index=False)
        b=pd.read_csv('made.csv')
    """)
    assert list(m.sources) == ["source.csv"]
    assert m.default_expect()[0]["file"] == "made.csv"


@pytest.mark.parametrize(
    "expr",
    [
        "'a.csv'",
        'Path("a.csv")',
        'Path.cwd()/"a.csv"',
        'os.path.join(".", "a.csv")',
        '"a"+".csv"',
        'f"{base}.csv"',
        'Path(__file__).parent / "a.csv"',
    ],
)
def test_static_paths(infer, expr):
    m = infer(f'from pathlib import Path\nimport os\nbase="a"\nx=pd.read_csv({expr},usecols=["v"])')
    assert not m.blocked, m.issues
    assert list(m.sources) == ["a.csv"]


@pytest.mark.parametrize(
    "path",
    [
        "../escape.csv",
        "/tmp/escape.csv",
        r"C:\data\docs.csv",
        "https://invalid.test/a.csv",
        r"\\host\share\a.csv",
        "nul.csv",
        ".git/test.csv",
        ".framesprout/attack.csv",
        "file:stream.csv",
        "wrong.xlsx",
    ],
)
def test_nonportable_input_path_is_blocked(infer, path):
    m = infer(f'x=pd.read_csv({path!r},usecols=["name"])')
    assert m.blocked and not m.sources


def test_dynamic_path_does_not_run_any_code(infer, tmp_path):
    m = infer("""
        from pathlib import Path
        Path('should-not-exist').write_text('x')
        import os
        df=pd.read_csv(os.environ.get("UNKNOWN_NAME"))
    """)
    assert m.blocked
    assert not (tmp_path / "should-not-exist").exists()
    assert any("Dynamic" in i["message"] for i in m.issues)


def test_same_module_helper(infer):
    m = infer("""
        from pandas import read_csv as read
        def get(path):
            table=read(path)
            return table[["region_id","KG_id"]]
        if __name__ == "__main__":
            result=get("mapping.csv")
    """)
    assert not m.blocked
    assert set(m.sources["mapping.csv"].cols) == {"region_id", "KG_id"}


@pytest.mark.parametrize(
    "statement",
    [
        "x=pd.read_csv(name)",
        'x=pd.read_csv("a.csv",usecols=func())',
        'x=pd.read_csv("a.csv",header=None)',
        'x=pd.read_csv("a.csv",converters={"name":str})',
        'x=pd.read_csv("a.csv",usecols=["x"])\nprint(x["unknown"])',
        'x=pd.read_csv("a.csv")\nx.to_csv("a.csv")',
        'x=pd.read_csv("a.csv")\nprint(x[lambda d: d["x"]>2])',
        "for f in files:\n    x=pd.read_csv(f)",
        'x=pd.read_csv("a.csv")\nx.query("x>1")',
        "x =",
    ],
)
def test_explicit_unsupported_cases(infer, statement):
    assert infer(statement).blocked


def test_implicit_join_is_not_silent(infer):
    code = """
        l=pd.read_csv("l.csv",usecols=["id","name"])
        r=pd.read_csv("r.csv",usecols=["id","topic"])
        result=pd.merge(l,r)
    """
    assert infer(code).blocked
    m = infer(code, {"joins": [{"left": "l.csv", "right": "r.csv", "on": ["id"]}]})
    assert not m.blocked, m.issues
    assert len(m.joins) == 1


def test_schema_stability(infer):
    src = 'df=pd.read_csv("a.csv")\ny=df[df["x"]>=3]'
    a = infer(src)
    b = infer("# extra line\n" + src)
    assert not compare(a.schema(), b.schema())
    assert a.evidence() != b.evidence()
    assert compare(a.schema(), infer(src.replace(">=", ">")).schema())


def test_notebook_only_reads_source(tmp_path):
    path = tmp_path / "demo.ipynb"
    path.write_text(
        json.dumps(
            {
                "cells": [
                    {"cell_type": "markdown", "source": "pd.read_csv('fake.csv')"},
                    {
                        "cell_type": "code",
                        "source": ["import pandas as p\n", "x=p.read_csv('real.csv')"],
                        "outputs": [{"text": "p.read_csv('secret.csv')"}],
                    },
                    {"cell_type": "code", "source": "x=x[x.cost>5]\nx"},
                ]
            }
        ),
        encoding="utf8",
    )
    m = analyze(path, path.name)
    assert list(m.sources) == ["real.csv"]
    assert m.filters[0]["at"] == "demo.ipynb:cell 3:1"
    assert m.result == "@display"


def test_notebook_magic_needs_review(tmp_path):
    p = tmp_path / "x.ipynb"
    p.write_text('{"cells":[{"cell_type":"code","source":"%run unknown.py"}]}')
    assert analyze(p, p.name).blocked
