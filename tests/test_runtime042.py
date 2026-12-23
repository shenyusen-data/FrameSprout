import ctypes
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from framesprout import repo_engine, repository, runner, snapshot
from framesprout.model import AnalysisCancelled, Problem


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object")
@pytest.mark.parametrize("mode", ["normal", "timeout_without_psutil"])
def test_job_contains_actual_interpreter_and_its_child(tmp_path, monkeypatch, mode):
    # The test owns one handle and one dedicated Job; no system-wide kill by name/PID.
    import _winapi
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
    k.IsProcessInJob.restype = wintypes.BOOL
    program = (
        "import os,sys,time,subprocess,pathlib; "
        "c=subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(12)']); "
        "p=pathlib.Path('ready.tmp'); p.write_text(f'{os.getpid()} {c.pid}'); p.replace('ready'); "
        "p=pathlib.Path('finish'); "
        "exec('for _ in range(300):\\n if p.exists(): break\\n time.sleep(.025)')"
    )
    # This helper is part of the worker launch contract; test both real venv interpreter
    # and the child it starts. An active outer job is not sufficient for a pass.
    if mode == "timeout_without_psutil":
        monkeypatch.setitem(sys.modules, "psutil", None)
    handles = []
    proc, job = runner.start_worker([sys.executable, "-I", "-c", program], cwd=tmp_path)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (tmp_path / "ready").exists():
            time.sleep(0.02)
        for pid in (tmp_path / "ready").read_text().split():
            h = _winapi.OpenProcess(0x00101000, False, int(pid))
            handles.append(h)
            member = wintypes.BOOL()
            assert k.IsProcessInJob(h, job.handle, ctypes.byref(member)) and member.value
        assert len(handles) == 2
        if mode == "normal":
            (tmp_path / "finish").touch()
            assert proc.wait(4) == 0
        else:
            with pytest.raises(subprocess.TimeoutExpired):
                proc.wait(0.1)
            runner.stop(proc)
        assert job.close()
        assert all(_winapi.WaitForSingleObject(h, 4000) == 0 for h in handles)
    finally:
        job.close()
        for h in handles:
            _winapi.CloseHandle(h)
        proc.wait(15)


@pytest.mark.skipif(os.name != "nt", reason="Windows admission")
def test_job_assignment_failure_refuses_to_execute(tmp_path, monkeypatch):
    monkeypatch.setattr(
        runner, "job_guard", lambda proc: SimpleNamespace(handle=None, close=lambda: False)
    )
    with pytest.raises(Problem, match="Job"):
        runner.start_worker([sys.executable, "-I", "-c", "open('ran','w').close()"], cwd=tmp_path)
    assert not (tmp_path / "ran").exists()


def test_checkpoint_retries_transient_reader_lock(tmp_path, monkeypatch):
    dest = tmp_path / "checkpoint.json"
    replace = os.replace
    calls = []

    def briefly_locked(src, dst):
        calls.append(str(dst))
        if len(calls) == 1:
            raise PermissionError("locked")
        replace(src, dst)

    monkeypatch.setattr(repo_engine.os, "replace", briefly_locked)
    repo_engine._write_checkpoint(dest, {"inventory": {}, "entries": []}, 1, 1, "audit")
    assert len(calls) == 2 and json.loads(dest.read_text())["checkpoint"]["completed"] == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_cancel_wins_when_read_ends_with_transport_error(monkeypatch):
    cancel = threading.Event()

    class Response:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self, n):
            cancel.set()
            raise TimeoutError()

    monkeypatch.setattr(
        snapshot.urllib.request,
        "build_opener",
        lambda *a: SimpleNamespace(open=lambda *a, **kw: Response()),
    )
    with pytest.raises(AnalysisCancelled):
        snapshot.download("https://codeload.github.com/example/example/zip/HEAD", cancel)


def test_archive_rejects_drive_qualified_filename_even_as_only_root():
    stream = io.BytesIO()
    with ZipFile(stream, "w") as out:
        out.writestr("C:/orders.csv", "x\n1\n")
    with pytest.raises(Problem, match="路径"):
        snapshot.Snapshot(stream.getvalue())


def test_partial_progress_warns_checkpoint_may_lag(tmp_path):
    inventory = dict(
        inspected=1, candidates=1, deferred=0, unscanned=0, skipped=0, unreadable=[], other_readers={}
    )
    (tmp_path / "checkpoint.json").write_text(
        json.dumps(
            dict(
                inventory=inventory, entries=[], checkpoint=dict(completed=0, total=1, stage="prepare")
            )
        )
    )
    assert "checkpoint_warning" in repository._preserved_report(tmp_path)


def test_monitor_reports_unavailable_measurement(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    seen = {}
    repository.monitor(SimpleNamespace(), threading.Event(), threading.Event(), None, seen)
    assert seen["status"] == "unavailable"


def test_cancelled_audit_explicitly_says_unfinished():
    partial = dict(checkpoint=dict(completed=2, total=2, stage="audit"))
    assert "数值对照未完成" in repository._completion_message("取消", "", partial)


def test_desktop_error_redirected_as_utf8(tmp_path, monkeypatch):
    import runpy

    desktop = runpy.run_path(str(Path(__file__).resolve().parents[1] / "desktop" / "start.py"))
    monkeypatch.chdir(tmp_path)
    buf = io.BytesIO()
    stream = io.TextIOWrapper(buf, encoding="gbk")
    monkeypatch.setattr(sys, "stderr", stream)
    assert desktop["entry"](["--archive", "example.zip", "--trusted"]) == 2
    stream.flush()
    assert "--trusted" in buf.getvalue().decode("utf8")


def test_rejected_command_never_imports_gui(tmp_path):

    desktop = str(Path(__file__).resolve().parents[1] / "desktop" / "start.py")
    code = (
        "import sys,runpy; mod=runpy.run_path(sys.argv[1]); "
        "assert mod['entry'](['--archive','x','--trusted'])==2; "
        "assert 'framesprout.gui' not in sys.modules"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    completed = subprocess.run(
        [sys.executable, "-c", code, desktop], cwd=tmp_path, env=env, capture_output=True, timeout=15
    )
    assert completed.returncode == 0, completed.stderr
