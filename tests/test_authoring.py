import json
from pathlib import Path

import pytest

from framesprout.generate import synthesize
from framesprout.model import Problem


def test_dynamic_binding_stages_only_confirmed_file(tmp_path, cli):
    code = 'import pandas as pd\np="parts.csv".lower()\ndf=pd.read_csv(p, usecols=["part_id","quantity"])\n'
    f = tmp_path / "lookup.py"
    f.write_text(code)
    r = cli("scan", "lookup.py", code=2)
    hint = json.loads(Path(r["run"], "hints.example.json").read_text("utf8"))
    assert hint["paths"] == {"lookup.py:3": "REVIEW_PATH.csv"}
    hint["paths"]["lookup.py:3"] = "parts.csv"
    Path("hints.json").write_text(json.dumps(hint))
    out = cli("check", "lookup.py", "--hints", "hints.json", "--trusted")
    assert Path(out["run"], "samples/parts.csv").exists()
    assert not Path("parts.csv").exists()
    assert f.read_text() == code


def test_real_world_sales_shape(infer):
    # Independently written regression for a notebook lesson that reads from Path.cwd().
    m = infer("""
        from pathlib import Path
        root=Path.cwd()
        logs=pd.read_csv(root / "data" / "demo.csv",parse_dates=["day"])
        print(logs[["quantity", "unit_price", "paid"]].describe())
        detail=logs.groupby(["category","channel"],as_index=False).agg(
            count=("receipt_no","size"),average=("paid","mean"))
    """)
    assert not m.blocked
    src = m.sources["data/demo.csv"]
    assert len(src.cols) == 7
    assert src.cols["quantity"].kind == "integer"
    assert src.cols["unit_price"].kind == "number"
    assert src.cols["paid"].kind == "number"


def test_dynamic_hint_staleness(infer):
    m = infer('df=pd.read_csv("a.csv",usecols=["item"])', {"paths": {"case.py:2": "a.csv"}})
    assert m.blocked


def test_refuse_unknown_join_column(infer):
    m = infer(
        """
        a=pd.read_csv('left.csv',usecols=['user','other'])
        b=pd.read_csv('right.csv',usecols=['user','other'])
        result=pd.merge(a,b)
    """,
        {"joins": [{"left": "left.csv", "right": "right.csv", "on": ["user"]}]},
    )
    assert m.blocked


def test_impossible_explicit_values(infer):
    m = infer(
        """ 
        raw=pd.read_csv('orders.csv')
        result=raw[raw.state=="done"]
    """,
        {"columns": {"orders.csv": {"state": {"type": "string", "values": ["open"]}}}},
    )
    with pytest.raises(Problem, match="No joint witness"):
        synthesize(m, 30, 0)


def test_minimum_output_attestation(cli, tmp_path):
    Path("task.py").write_text('import pandas as pd\nx=pd.read_csv("file.csv",usecols=["qty"])\n')
    r = cli("check", "task.py", "--trusted")
    proposal = Path(r["run"], "contract.proposed.json")
    changed = json.loads(proposal.read_text("utf8"))
    changed["rows"] = 1
    proposal.write_text(json.dumps(changed), encoding="utf8")
    result = cli("accept", r["run"], code=2)
    assert "changed" in result["error"] and not Path("framesprout.json").exists()


def test_interactive_ai_help_is_structured(cli, tmp_path):
    Path("task.py").write_text('import pandas as pd\nx=pd.read_csv("file.csv")\nz=x[x.units > 0]')
    result = cli("generate", "task.py")
    assert result["status"] == "generated"
    assert 0 < result["coverage"][0]["matched"] < 30
    folder = Path(result["run"])
    assert "SYNTHETIC" in (folder / "report.html").read_text("utf8")
    assert (folder / "samples/SYNTHETIC.md").is_file()
    assert not (folder / "project").exists()
    assert not (folder / "job.json").exists()
