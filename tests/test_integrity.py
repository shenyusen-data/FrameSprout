import json
from pathlib import Path

import pytest

from framesprout.config import checked_includes
from framesprout.generate import synthesize
from framesprout.model import Problem


@pytest.mark.parametrize(
    "side,expected",
    [("both", {1, 2, 3}), ("neither", {2}), ("left", {1, 2}), ("right", {2, 3})],
)
def test_interval_edges(infer, side, expected):
    model = infer(f'raw=pd.read_csv("a.csv")\ny=raw[raw.x.between(1,3,inclusive="{side}")]')
    assert not model.blocked
    data = synthesize(model, 30, 42)
    assert data["a.csv"]["x"][0] in expected
    from framesprout.generate import accepts

    assert {i for i in range(5) if all(accepts(i, r) for r in model.filters)} == expected


@pytest.mark.parametrize(
    "expr",
    [
        'd=pd.read_csv("x.csv",names=["a","a"])',
        'd=pd.read_csv(".GIT/x.csv",usecols=["a"])',
        'd=pd.read_csv("raw.csv",usecols=["a"])\nd.to_csv("RAW.CSV")',
        'i=3\nd=pd.read_csv(f"{i:03}.csv", usecols=["v"])',
        'x="x"*3\nd=pd.read_csv(f"{x}.csv",usecols=["v"])',
    ],
)
def test_ambiguous_input(infer, expr):
    assert infer(expr).blocked


@pytest.mark.parametrize("items", ["helper.py", ["a.py", "A.py"], ["../x.py"], ["secret.txt"]])
def test_bad_helpers(items):
    with pytest.raises(Problem):
        checked_includes(items)


def test_no_stale_entry_acceptance(cli, tmp_path):
    p = Path("task.py")
    p.write_text('import pandas as pd\nx=pd.read_csv("source.csv", usecols=["city"])\n')
    r = cli("check", p.name, "--trusted")
    p.write_text(p.read_text() + "out=x.head(0)\n")
    refused = cli("accept", r["run"], code=2)
    assert "changed" in refused["error"]
    assert not Path("framesprout.json").exists()


def test_missing_dynamic_hint_does_not_redirect_code(cli, tmp_path):
    p = Path("task.py")
    p.write_text('import pandas as pd\np="file.csv".lower()\nx=pd.read_csv(p, usecols=["code"])\n')
    Path("reviewed.json").write_text(json.dumps({"paths": {"task.py:3": "other.csv"}}))
    r = cli("check", p.name, "--trusted", "--hints", "reviewed.json", code=1)
    assert r["execution"]["error"] == "FileNotFoundError"


def test_nested_format_size_limit(infer):
    m = infer('x="ab"\n' + 'x=f"{x}{x}"\n' * 14 + 'd=pd.read_csv(f"{x}.csv",usecols=["v"])')
    assert m.blocked
    assert any("too large" in i["message"] for i in m.issues)
