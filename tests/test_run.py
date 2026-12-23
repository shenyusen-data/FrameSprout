import json
import shutil
from pathlib import Path

from conftest import ROOT

SOURCE = 'import pandas as pd\ndf=pd.read_csv("sales.csv",usecols=["id","region"])\n'


def entry(tmp, tail):
    (tmp / "main.py").write_text(SOURCE + tail, encoding="utf-8")


def copy_demo(tmp, name):
    for f in (ROOT / "examples" / name).iterdir():
        if f.is_file() and f.suffix in (".py", ".ipynb", ".json") and f.name != "framesprout.json":
            shutil.copyfile(f, tmp / f.name)


def test_accept_freeze_and_drift(cli, tmp_path):
    copy_demo(tmp_path, "shop")
    before = (tmp_path / "main.py").read_bytes()
    r = cli("check", "main.py", "--trusted")
    assert r["status"] == "passed"
    assert r["execution"]["merge_rows"][0] > 0
    assert r["execution"]["checks"][-1]["rows"] > 0
    cli("accept", r["run"])
    committed = (tmp_path / "framesprout.json").read_bytes()
    cli("accept", r["run"], code=2)
    again = cli("check", "--trusted", "--frozen")
    for f in ("orders.csv", "users.csv"):
        assert (
            Path(again["run"], "samples", f).read_bytes() == Path(r["run"], "samples", f).read_bytes()
        )
        assert not Path(f).exists()
    assert before == (tmp_path / "main.py").read_bytes()
    (tmp_path / "main.py").write_bytes(before.replace(b"amount", b"ammount"))
    changed = cli("check", "--trusted", "--frozen", code=1)
    assert changed["status"] == "drift"
    assert "ammount" in Path(changed["run"], "schema.diff").read_text(encoding="utf-8")
    assert not Path(changed["run"], "project").exists()
    assert committed == (tmp_path / "framesprout.json").read_bytes()


def test_protect_original_files_and_assert_file(cli, tmp_path):
    copy_demo(tmp_path, "warehouse")
    f = tmp_path / "inputs" / "shipments.csv"
    f.parent.mkdir()
    f.write_text("must not be read\n")
    out = tmp_path / "dispatch.csv"
    out.write_text("must not be replaced\n")
    r = cli("check", "report.py", "--trusted")
    assert r["execution"]["checks"][-1]["name"] == "dispatch.csv"
    assert f.read_text() == "must not be read\n"
    assert out.read_text() == "must not be replaced\n"
    assert (Path(r["run"]) / "project" / "dispatch.csv").is_file()


def test_without_trust_no_execution_or_copy(tmp_path, cli):
    entry(tmp_path, 'open("flag","w").close()')
    cli("check", "main.py", code=2)
    for action in ("scan", "generate"):
        r = cli(action, "main.py")
        assert not Path(r["run"], "project").exists()
    assert not (tmp_path / "flag").exists()


def test_failed_expectation_empty(cli, tmp_path):
    entry(tmp_path, "result=df.head(0)\n")
    r = cli("check", "main.py", "--trusted", code=1)
    assert r["status"] == "failed"
    assert r["execution"]["checks"][-1]["rows"] == 0
    cli("accept", r["run"], code=2)


def test_output_column_assertion(cli, tmp_path):
    entry(tmp_path, "result=df.copy()\n")
    Path("reviewed.json").write_text(
        json.dumps({"expect": [{"variable": "result", "columns": ["cost"]}]})
    )
    r = cli("check", "main.py", "--hints", "reviewed.json", "--trusted", code=1)
    assert "cost" in r["execution"]["checks"][-1]["message"]


def test_runtime_failure_not_leaked(cli, tmp_path):
    entry(tmp_path, 'print("not-for-report")\nraise RuntimeError("not-for-report")\n')
    r = cli("check", "main.py", "--trusted", code=1)
    assert r["execution"]["error"] == "RuntimeError"
    assert r["execution"]["line"] == 4
    for f in ["report.html", "report.json", "review.request.json"]:
        assert "not-for-report" not in Path(r["run"], f).read_text(encoding="utf-8")


def test_timeout_and_no_baseline(cli, tmp_path):
    entry(tmp_path, "import time\ntime.sleep(20)")
    r = cli("check", "main.py", "--trusted", "--timeout", "1", code=2)
    assert r["status"] == "unverified"
    assert r["execution"]["error"] == "TimeoutExpired"
    assert not Path("framesprout.json").exists()


def test_helper_inclusion_and_environment(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("UNRELATED_SAMPLE_ENV", "do-not-inherit")
    entry(tmp_path, "import helper\nhelper.check()\n")
    Path("helper.py").write_text(
        'import os\ndef check():\n    assert "UNRELATED_SAMPLE_ENV" not in os.environ'
    )
    r = cli("check", "main.py", "--trusted", "--include", "helper.py")
    assert r["status"] == "passed"
    cli("accept", r["run"])
    assert json.loads(Path("framesprout.json").read_text("utf8"))["include"] == ["helper.py"]
    cli("check", "--trusted", "--frozen", "--include", "other.py", code=2)
    again = cli("check", "--trusted", "--frozen")
    assert again["execution"]["passed"]


def test_notebook_confirm_then_execute(cli, tmp_path):
    copy_demo(tmp_path, "workshops")
    path = Path("attendance.ipynb")
    before = path.read_bytes()
    assert cli("scan", path.name, code=2)["status"] == "needs_input"
    result = cli("check", path.name, "--trusted", "--hints", "reviewed.json")
    assert result["execution"]["checks"][-1]["rows"] == 3
    assert result["execution"]["merge_rows"][0] > 0
    assert path.read_bytes() == before


def test_notebook_failure_location(cli, tmp_path):
    doc = {
        "cells": [
            {"cell_type": "markdown", "source": "# Test"},
            {"cell_type": "code", "source": SOURCE},
            {"cell_type": "code", "source": "raise ValueError('marker-not-in-report')"},
        ]
    }
    p = tmp_path / "fail.ipynb"
    p.write_text(json.dumps(doc))
    r = cli("check", p.name, "--trusted", code=1)
    assert r["execution"]["cell"] == 3
    assert r["execution"]["error"] == "ValueError"
    assert "marker-not-in-report" not in str(r)


def test_notebook_display(cli, tmp_path):
    p = tmp_path / "print.ipynb"
    p.write_text(json.dumps({"cells": [{"cell_type": "code", "source": SOURCE + "df.head(2)"}]}))
    r = cli("check", p.name, "--trusted")
    assert r["execution"]["checks"][-1]["rows"] == 2
