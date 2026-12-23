import json
import os
import subprocess

import pytest

from framesprout import repository, runner
from framesprout.cli import main, parser
from framesprout.model import Problem

READ = 'import pandas as pd\ndf=pd.read_csv("items.csv",usecols=["id"])\n'


def test_trusted_confirmation_flag_cannot_be_abbreviated():
    commands = [
        ["check", "main.py", "--tr"],
        ["record", "main.py", "--tr"],
        ["verify", "--tr"],
        ["repo", "https://github.com/org/repo", "--tr", "--entry", "main.py", "--ref", "a" * 40],
    ]
    for argv in commands:
        with pytest.raises(SystemExit) as exc:
            parser().parse_args(argv)
        assert exc.value.code == 2
    assert parser().parse_args(["record", "main.py", "--trusted"]).trusted is True


def test_local_file_is_not_a_repository_shortcut(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "org").mkdir()
    (tmp_path / "org" / "data").mkdir()
    calls = []
    monkeypatch.setattr(repository, "command", lambda args, root: calls.append(args.address) or 0)
    for name in ("examples/shop/main.py", "org/report.py", "org/a.ipynb", "org/data", "../data"):
        with pytest.raises(SystemExit) as exc:
            main([name])
        assert exc.value.code == 2
        assert "usage:" in capsys.readouterr().err
    assert not calls
    for name in ("org/repo", "https://github.com/org/data"):
        assert main([name]) == 0
        assert calls.pop() == name


def test_accept_requires_a_portable_run_id(cli, tmp_path):
    directory = tmp_path / ".framesprout" / "runs"
    directory.mkdir(parents=True)
    for name in (str(directory / "real"), ".framesprout/runs/a/../b", ".framesprout/runs/bad.name"):
        result = cli("accept", name, code=2)
        assert "Choose a local" in result["error"]
    assert not (tmp_path / "framesprout.json").exists()


def test_accept_rejects_a_link_inside_the_same_runs_parent(cli, tmp_path, monkeypatch):
    directory = tmp_path / ".framesprout" / "runs"
    folder = directory / "linked"
    folder.mkdir(parents=True)
    from framesprout import model

    original = model.link
    monkeypatch.setattr(model, "link", lambda p: p == folder or original(p))
    assert "Invalid" in cli("accept", ".framesprout/runs/linked", code=2)["error"]


def test_existing_project_is_not_reused_or_overwritten(tmp_path):
    (tmp_path / "project").mkdir()
    marker = tmp_path / "project/keep"
    marker.write_bytes(b"preserve me")
    with pytest.raises(Problem, match="working copy"):
        runner.run(tmp_path, tmp_path, None, [], 10, [])
    assert marker.read_bytes() == b"preserve me"


def test_cleanup_wait_has_a_deadline_even_for_a_stuck_process(monkeypatch):
    class Stuck:
        pid = 301

        def kill(self):
            pass

        def wait(self, timeout=None):
            assert timeout is not None and 0 < timeout <= 10
            raise subprocess.TimeoutExpired("worker", timeout)

    if os.name == "posix":
        monkeypatch.setattr(os, "killpg", lambda pid, sig: None)
    else:
        import psutil

        monkeypatch.setattr(
            psutil, "Process", lambda pid: type("P", (), {"children": lambda self, **kw: []})()
        )
    with pytest.raises(Problem, match="cleanup"):
        runner.stop(Stuck())


def test_early_worker_exit_reports_diagnostics_without_leaking_stderr(tmp_path, cli):
    script = (
        READ
        + 'import os, sys\nsys.stderr.write("private-marker" * 20000)\nsys.stderr.flush()\nos._exit(17)\n'
    )
    (tmp_path / "main.py").write_text(script, encoding="utf8")
    result = cli("record", "main.py", "--trusted", "--cases", "1", code=2)
    folder = tmp_path / result["run"]
    reason = result["cases"][0]["reason"]
    assert "RunnerStopped" in reason and "return_code=17" in reason
    log = folder / "case-01" / "stderr.log"
    assert 0 < log.stat().st_size <= 8192
    for file in (log, folder / "report.json", folder / "report.html"):
        assert b"private-marker" not in file.read_bytes()


def test_failed_snapshot_has_actionable_but_safe_message(tmp_path, cli):
    script = READ + 'df["id"] = float("inf")\nprint(df)\n'
    (tmp_path / "main.py").write_text(script, encoding="utf8")
    result = cli("record", "main.py", "--trusted", "--cases", "1", code=2)
    assert "Non-finite" in result["cases"][0]["reason"]


def test_csv_snapshot_limit_is_applied_before_inspection(tmp_path, cli):
    script = READ + 'df["x"] = ["z" * 100001] * len(df)\ndf.to_csv("large.csv",index=False)\n'
    (tmp_path / "main.py").write_text(script, encoding="utf8")
    result = cli("record", "main.py", "--trusted", "--cases", "1", code=2)
    assert "2,000,000" in result["cases"][0]["reason"]
    assert not (tmp_path / result["run"] / "candidate.json").exists()
    assert cli("check", "main.py", "--trusted")["status"] == "passed"


def test_invalid_csv_is_unverified_not_a_crash(tmp_path, cli):
    script = READ + 'df.to_csv("out.csv",index=False)\nopen("out.csv","w").write(\'a\\n"broken\')\n'
    (tmp_path / "main.py").write_text(script, encoding="utf8")
    result = cli("record", "main.py", "--trusted", "--cases", "1", code=2)
    assert "CSV" in result["cases"][0]["reason"]
    assert "Traceback" not in json.dumps(result)
