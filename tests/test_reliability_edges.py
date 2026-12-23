"""Compatibility, real process cleanup and both CSV capture paths."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from framesprout import runner
from framesprout.analyze import analyze
from framesprout.probe_replay import observe


def test_replay_csv_fields_remain_text(tmp_path):
    script = tmp_path / "main.py"
    body = """
import pandas as pd
d = pd.read_csv("a.csv", dtype={"code": "str"}, usecols=["code"])
d.to_csv("out.csv", index=False)
"""
    script.write_text(body, encoding="utf8")
    model = analyze(script, "main.py")
    target = SimpleNamespace(model=model, units=[("", body)], paths=None, expect=model.default_expect())
    obs = observe(target, {"a.csv": b"code\n0001\n0002\n"})
    assert not obs.stop
    assert obs.outputs["file:out.csv"]["rows"] == [["0001"], ["0002"]]


def test_stale_helper_target_requires_fresh_review(cli, tmp_path):
    entry = tmp_path / "main.py"
    entry.write_text(
        'import pandas as pd\nfrom helper import head\ndf = pd.read_csv("a.csv", usecols=["id"])\n'
        "out = head(df)\nprint(out)\n",
        encoding="utf8",
    )
    (tmp_path / "helper.py").write_text("def head(frame):\n    return frame.head(2)\n", encoding="utf8")
    (tmp_path / "review.json").write_text(
        '{"expect":[{"variable":"df", "min_rows":1, "columns":[]}]}', encoding="utf8"
    )
    run = cli(
        "record",
        "main.py",
        "--trusted",
        "--include",
        "helper.py",
        "--cases",
        "1",
        "--hints",
        "review.json",
    )
    cli("pin", run["run"])
    path = tmp_path / "framesprout.cases.json"
    saved = json.loads(path.read_text(encoding="utf8"))
    saved["environment"]["framesprout"] = "0.4.0"
    path.write_text(json.dumps(saved), encoding="utf8")
    # Explicit output selection remains authoritative, even in an older suite.
    assert cli("verify", "--trusted")["status"] == "passed"
    saved["config"]["hints"] = {}
    path.write_text(json.dumps(saved), encoding="utf8")
    old = cli("verify", "--trusted", code=2)
    assert "record" in old["error"] and "--include" in old["error"]


def test_worker_stop_reaps_real_child_and_grandchild(tmp_path):
    psutil = pytest.importorskip("psutil")
    source = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(40)'])
print(child.pid, flush=True)
time.sleep(40)
"""
    command = [sys.executable, "-I", "-B", "-c", source]
    with subprocess.Popen(
        command, cwd=tmp_path, stdout=subprocess.PIPE, text=True, start_new_session=os.name == "posix"
    ) as proc:
        child = psutil.Process(int(proc.stdout.readline()))
        try:
            runner.stop(proc)
            assert proc.poll() is not None
            child.wait(timeout=5)
            assert not child.is_running()
        finally:
            if proc.poll() is None:
                proc.kill()
            if child.is_running():
                child.kill()


def test_normal_worker_exit_reaps_background_descendants(cli, tmp_path):
    psutil = pytest.importorskip("psutil")
    script = """
import pandas as pd
import subprocess
import sys
df = pd.read_csv("a.csv", usecols=["id"])
child = subprocess.Popen(
    [sys.executable, "-I", "-c", "import time; time.sleep(40)"],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
open("child.pid", "w").write(str(child.pid))
print(df)
"""
    (tmp_path / "main.py").write_text(script, encoding="utf8")
    run = cli("record", "main.py", "--trusted", "--cases", "1")
    pids = [int(path.read_text("utf8")) for path in (tmp_path / run["run"]).rglob("child.pid")]
    try:
        assert pids
        for pid in pids:
            if not psutil.pid_exists(pid):
                continue
            proc = psutil.Process(pid)
            try:
                proc.wait(timeout=3)
            except psutil.TimeoutExpired:
                pytest.fail(f"background descendant {pid} survived normal worker exit")
    finally:
        for pid in pids:
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass


def test_hand_edited_invalid_metadata_is_rejected_before_execution(cli, tmp_path):
    script = tmp_path / "main.py"
    script.write_text(
        'import pandas as pd\ndf=pd.read_csv("a.csv",usecols=["id"])\nprint(df)', encoding="utf8"
    )
    run = cli("record", "main.py", "--trusted", "--cases", "1")
    cli("pin", run["run"])
    suite = Path("framesprout.cases.json")
    saved = json.loads(suite.read_text(encoding="utf8"))
    for field, value in (("source", []), ("environment", "not a mapping")):
        suite.write_text(json.dumps({**saved, field: value}), encoding="utf8")
        rejected = cli("verify", "--trusted", code=2)
        assert rejected["cases"] == [] and "error" in rejected
        assert not (tmp_path / rejected["run"] / "case-01").exists()
