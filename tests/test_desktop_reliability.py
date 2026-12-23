import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import ROOT

from framesprout import gui, repo_engine, repo_report, repository
from framesprout.model import Problem

URL = "https://github.com/org/repo"
SHA = "a" * 40
CODE = 'import pandas as pd\ndf=pd.read_csv("a.csv",usecols=["id","value"])\nprint(df.head())\n'


def _archive(files, sha=SHA):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.comment = sha.encode()
        for name, content in files.items():
            bundle.writestr("root/" + name, content)
    return buffer.getvalue()


def _sample_result(**changes):
    result = {
        "entries": [{}, {}],
        "counts": {"replayed": 1, "partial": 1},
        "inventory": {"deferred": 3},
        "missing": 4,
        "generated": 5,
    }
    result.update(changes)
    return result


class ImmediateThread:
    def __init__(self, target, args=(), kwargs=None, daemon=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon

    def start(self):
        self.target(*self.args, **self.kwargs)


@pytest.fixture
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display is unavailable: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def _load_desktop():
    path = ROOT / "desktop" / "start.py"
    spec = importlib.util.spec_from_file_location("framesprout_desktop_start", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_python(code):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )


def test_gui_test_module_loads_when_tkinter_is_unavailable():
    script = """
import builtins
import importlib.util
import sys

original = builtins.__import__

def blocked(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "tkinter" or name.startswith("tkinter."):
        raise ModuleNotFoundError("No module named 'tkinter'", name="tkinter")
    return original(name, globals, locals, fromlist, level)

builtins.__import__ = blocked
path = sys.argv[1]
spec = importlib.util.spec_from_file_location("gui_tests_without_tk", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print("loaded")
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    completed = subprocess.run(
        [sys.executable, "-c", script, str(ROOT / "tests" / "test_gui_v4.py")],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert "loaded" in completed.stdout


def test_gui_main_reports_missing_tkinter_without_traceback():
    completed = _run_python(
        """
import builtins

original = builtins.__import__

def blocked(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "tkinter" or name.startswith("tkinter."):
        raise ModuleNotFoundError("No module named 'tkinter'", name="tkinter")
    return original(name, globals, locals, fromlist, level)

builtins.__import__ = blocked
from framesprout import gui
raise SystemExit(gui.main())
"""
    )
    assert completed.returncode == 2
    assert "Traceback" not in completed.stderr
    assert "Tcl/Tk" in completed.stderr or "FrameSprout.exe" in completed.stderr


def test_gui_startup_error_falls_back_to_message_box_without_stderr(monkeypatch):
    messages = []
    monkeypatch.setattr(gui, "_message_box", messages.append)
    monkeypatch.setattr(gui.sys, "stderr", None)
    gui._startup_error("图形界面不可用")
    assert messages == ["图形界面不可用"]


def test_gui_arguments_require_existing_local_zip(tmp_path):
    missing = tmp_path / "missing.zip"
    current = tmp_path / "current.zip"
    current.write_bytes(b"PK")

    with pytest.raises(Problem):
        gui.arguments(archive=str(missing))
    with pytest.raises(Problem):
        gui.arguments(archive=str(current), base_archive=str(missing))

    valid = gui.arguments(archive=str(current))
    assert valid.archive == str(current)


def test_desktop_cli_accepts_restricted_repository_options_and_rejects_trusted(tmp_path):
    archive = tmp_path / "sample.zip"
    archive.write_bytes(b"PK")
    args = repository.desktop_arguments(
        [
            "--url",
            URL,
            "--no-history",
            "--entry",
            "main.py",
            "--ref",
            "v2",
            "--rows",
            "5",
        ]
    )
    assert args.action == "repo"
    assert args.address == URL
    assert args.no_history is True
    assert args.entry == "main.py"
    assert args.ref == "v2"
    assert args.rows == 5
    assert args.mode == "replay"

    archived = repository.desktop_arguments(["--archive", str(archive), "--base-archive", str(archive)])
    assert archived.archive == str(archive)
    assert archived.base_archive == str(archive)
    assert archived.mode == "replay"

    for extra in (["--trusted"], ["--trusted", "--entry", "main.py", "--ref", SHA]):
        with pytest.raises(Problem):
            repository.desktop_arguments(["--url", URL, *extra])
    with pytest.raises(Problem):
        repository.desktop_arguments(["--url"])
    with pytest.raises(Problem):
        repository.desktop_arguments(["--url", URL, "--not-a-repo-option"])


def test_desktop_entry_parses_extra_flags_without_opening_gui(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    desktop = _load_desktop()
    captured = []

    def fake_run(args, root):
        captured.append((args, root))
        return {"error": None, "status": "scanned", "entries": []}, 0

    monkeypatch.setattr(desktop, "main", lambda: pytest.fail("GUI must not open"))
    monkeypatch.setattr(desktop, "run_repository", fake_run)
    monkeypatch.setattr(desktop.sys, "stdout", None)
    assert desktop.entry(["--url", URL, "--no-history"]) == 0
    assert captured[0][0].address == URL
    assert captured[0][0].no_history is True

    captured.clear()
    assert desktop.entry(["--url", URL, "--trusted"]) == 2
    assert captured == []

    captured.clear()
    assert desktop.entry(["--not-a-desktop-flag"]) == 2
    assert captured == []

    monkeypatch.setattr(desktop, "main", lambda: 2)
    assert desktop.entry([]) == 2


def test_invalid_windowed_commands_have_a_local_diagnosis(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    desktop = _load_desktop()
    monkeypatch.setattr(desktop.sys, "stdout", None)
    monkeypatch.setattr(desktop.sys, "stderr", None)
    monkeypatch.setattr(desktop, "main", lambda: pytest.fail("unexpected GUI"))
    for argv in (["--url", URL, "--bad-argument"], ["--archive", "not-here.zip"]):
        assert desktop.entry(argv) == 2
    logs = list(tmp_path.glob(".framesprout/runs/*/run.log"))
    assert len(logs) == 2
    assert all("error" in p.read_text(encoding="utf8") for p in logs)
    assert all("not-here.zip" not in p.read_text(encoding="utf8") for p in logs)


def test_report_path_rejects_outside_and_unrelated_workspace_files(tmp_path):
    for parent in ("unrelated", ".framesprout/other", ".framesprout/runs/bad.name"):
        folder = tmp_path / parent
        folder.mkdir(parents=True)
        (folder / "report.html").write_text("other", encoding="utf8")
        assert gui.report_file(tmp_path, parent) is None
    actual = tmp_path / ".framesprout/runs/valid-12"
    actual.mkdir(parents=True)
    report = actual / "report.html"
    report.write_text("review", encoding="utf8")
    assert gui.report_file(tmp_path, ".framesprout/runs/valid-12") == report
    assert gui.report_file(tmp_path, str(actual)) is None
    assert gui.report_file(tmp_path, ".framesprout/runs/valid-12/../valid-12") is None


@pytest.mark.parametrize("entrypoint", ["cli", "desktop"])
def test_redirected_json_is_utf8_even_on_legacy_windows_codepages(entrypoint, monkeypatch, tmp_path):
    from framesprout import cli

    monkeypatch.chdir(tmp_path)
    buf = io.BytesIO()
    out = io.TextIOWrapper(buf, encoding="gbk")
    monkeypatch.setattr(sys, "stdout", out)
    if entrypoint == "desktop":
        desktop = _load_desktop()
        monkeypatch.setattr(desktop, "run_repository", lambda *args: ({"entry": "例子.py"}, 0))
        assert desktop.entry(["--url", URL, "--json"]) == 0
    else:
        (tmp_path / "例子.py").write_text(CODE, encoding="utf8")
        assert cli.main(["scan", "例子.py", "--json"]) == 0
    out.flush()
    assert json.loads(buf.getvalue().decode("utf8"))["entry"] == "例子.py"


def test_oversized_checkpoint_keeps_completed_counts():
    row = {
        "entry": "main.py",
        "dir": "case-01",
        "status": "replayed",
        "generated": ["x.csv"],
        "inputs": {"x.csv": {"state": "missing", "columns": {"c": "x" * 6000}}},
    }
    raw = repo_engine._checkpoint_bytes(
        {"inventory": {"candidates": 1}, "entries": [row]}, 1, 1, "audit", limit=2048
    )
    assert len(raw) <= 2048
    snapshot = json.loads(raw)
    assert snapshot["entries"][0]["generated"] == ["x.csv"]
    assert snapshot["entries"][0]["inputs"]["x.csv"]["state"] == "missing"


def test_oversized_checkpoint_keeps_entry_failure_context():
    row = {
        "entry": "main.py",
        "dir": "case-01",
        "status": "needs_input",
        "at": "main.py cell 2",
        "error": "ambiguous path needs review",
        "generated": [],
        "inputs": {"x.csv": {"state": "ambiguous", "columns": {"c": "x" * 6000}}},
    }
    raw = repo_engine._checkpoint_bytes(
        {"inventory": {"candidates": 1}, "entries": [row]}, 1, 1, "audit", limit=1200
    )
    snapshot = json.loads(raw)
    assert snapshot["entries"][0]["at"] == "main.py cell 2"
    assert snapshot["entries"][0]["error"] == "ambiguous path needs review"


def test_checkpoint_save_survives_a_stale_temp_file(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    report = {
        "snapshot_sha256": "a" * 64,
        "commit": None,
        "inventory": {
            "inspected": 1,
            "candidates": 1,
            "deferred": 0,
            "unscanned": 0,
            "skipped": 0,
            "unreadable": [],
            "other_readers": {},
        },
        "entries": [],
    }
    (folder / "checkpoint.json.tmp").write_bytes(b"stale")
    repo_engine._write_checkpoint(folder / "checkpoint.json", report, 0, 1, "prepare")
    saved = json.loads((folder / "checkpoint.json").read_text("utf8"))
    assert saved["checkpoint"] == {"completed": 0, "total": 1, "stage": "prepare"}


def test_memory_monitor_accounts_for_child_process_tree(monkeypatch):
    class Info:
        def __init__(self, rss):
            self.rss = rss

    class Node:
        def __init__(self, rss, children=()):
            self.rss = rss
            self.kids = list(children)

        def memory_info(self):
            return Info(self.rss)

        def children(self, recursive=False):
            return list(self.kids)

    class Proc:
        pid = 424242
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

    child = Node(700 * 1024**2)
    root = Node(10 * 1024**2, [child])
    monkeypatch.setitem(
        sys.modules, "psutil", SimpleNamespace(Process=lambda pid: root, Error=Exception)
    )
    stopped = []

    def cleanup(proc):
        stopped.append(True)
        proc.kill()

    monkeypatch.setattr(repository, "stop_process", cleanup)
    stop = threading.Event()
    exceeded = threading.Event()
    proc = Proc()
    watcher = threading.Thread(target=repository.monitor, args=(proc, stop, exceeded))
    watcher.start()
    deadline = time.monotonic() + 2
    try:
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        stop.set()
        watcher.join(2)
    assert stopped
    assert exceeded.is_set()
    assert proc.returncode == -9


class _ByteSink:
    def __init__(self):
        self.data = bytearray()
        self.closed = False

    def write(self, data):
        self.data.extend(data)
        return len(data)

    def flush(self):
        return None

    def close(self):
        self.closed = True


class _FakePopen:
    def __init__(self, command, **kwargs):
        self.command = command
        self.kwargs = kwargs
        self.stdin = _ByteSink()
        self.stderr = io.BytesIO(b"")
        self.returncode = None
        self.pid = 99999999
        self.timeouts = []
        type(self).last = self

    def _finish(self):
        if self.returncode is None:
            folder = Path(self.kwargs["cwd"])
            (folder / "analysis.json").write_text(
                json.dumps(
                    {
                        "entries": [],
                        "inventory": {
                            "inspected": 0,
                            "candidates": 0,
                            "deferred": 0,
                            "unscanned": 0,
                            "skipped": 0,
                            "unreadable": [],
                            "other_readers": {},
                        },
                    }
                ),
                encoding="utf8",
            )
        self.returncode = 0
        return 0

    def communicate(self, input=None, timeout=None):
        self.stdin.write(input or b"")
        self.stdin.close()
        self._finish()
        return b"", b""

    def wait(self, timeout=None):
        self.timeouts.append(timeout)
        return self._finish()

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_frozen_worker_reuses_only_validated_pyinstaller_context(monkeypatch, tmp_path):
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    meipass = tmp_path / "mei"
    meipass.mkdir()
    executable = Path(sys.executable).resolve()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setenv("SECRET_TOKEN", "do-not-pass")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "untrusted"))
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", str(meipass))
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", str(executable))
    monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "1")
    monkeypatch.setenv("_PYI_SPLASH_IPC", "1234")
    monkeypatch.setattr(
        repository,
        "start_worker",
        lambda *a, **kw: (_FakePopen(*a, **kw), SimpleNamespace(close=lambda: True)),
    )

    repository.isolated(b"PK", {"mode": "scan"}, isolated)
    assert _FakePopen.last.timeouts == [90]
    child_env = _FakePopen.last.kwargs["env"]
    assert child_env["_PYI_APPLICATION_HOME_DIR"] == str(meipass.resolve())
    assert Path(child_env["_PYI_ARCHIVE_FILE"]).resolve() == executable
    assert int(child_env["_PYI_PARENT_PROCESS_LEVEL"]) >= 1
    assert "SECRET_TOKEN" not in child_env
    assert "PYTHONPATH" not in child_env
    assert "_PYI_SPLASH_IPC" not in child_env
    assert Path(child_env["TEMP"]).resolve() == (isolated / "runtime" / "temp").resolve()

    forged = tmp_path / "forged"
    forged.mkdir()
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", str(forged))
    repository.isolated(b"PK", {"mode": "replay", "audit": True}, isolated)
    assert _FakePopen.last.timeouts == [120]
    child_env = _FakePopen.last.kwargs["env"]
    assert "_PYI_APPLICATION_HOME_DIR" not in child_env
    assert "_PYI_ARCHIVE_FILE" not in child_env
    assert "_PYI_PARENT_PROCESS_LEVEL" not in child_env


def test_evaluate_checkpoints_each_completed_entry(monkeypatch, tmp_path):
    files = {"a.py": CODE, "b.py": CODE}
    folder = tmp_path / "run"
    folder.mkdir()
    checkpoint = folder / "checkpoint.json"
    original = repo_engine.process
    calls = 0

    def stop_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt
        return original(*args, **kwargs)

    monkeypatch.setattr(repo_engine, "process", stop_second)
    config = {"limit": 8, "rows": 3, "seed": 42, "mode": "replay", "synthetic": False}
    with pytest.raises(KeyboardInterrupt):
        repo_engine.evaluate(_archive(files), config, folder, checkpoint=checkpoint)

    saved = json.loads(checkpoint.read_text("utf8"))
    assert saved["checkpoint"] == {"completed": 1, "total": 2, "stage": "entries"}
    assert len(saved["entries"]) == 1
    assert saved["entries"][0]["status"] == "replayed"


def test_checkpoint_serialization_is_bounded():
    record = {
        "snapshot_sha256": "a" * 64,
        "commit": None,
        "inventory": {
            "inspected": 1,
            "candidates": 1,
            "deferred": 0,
            "unscanned": 0,
            "skipped": 0,
            "unreadable": [],
            "other_readers": {},
        },
        "entries": [
            {
                "entry": "main.py",
                "dir": "case-01",
                "status": "error",
                "error": "x" * 20_000_000,
                "inputs": {},
                "generated": [],
            }
        ],
    }
    raw = repo_engine._checkpoint_bytes(record, completed=1, total=1, stage="entries")
    assert len(raw) <= repo_engine.CHECKPOINT_LIMIT
    saved = json.loads(raw)
    assert saved["checkpoint"] == {"completed": 1, "total": 1, "stage": "entries"}


class _HangingPopen:
    payload = b"\x1b[31mWARN\x00\r\n" + b"discarded-" * 3000 + b"TAIL-SAFE\n"

    def __init__(self, command, **kwargs):
        self.command = command
        self.kwargs = kwargs
        self.stdin = _ByteSink()
        self.stderr = io.BytesIO(self.payload)
        self.returncode = None
        self.pid = 99999999
        type(self).last = self

    def communicate(self, input=None, timeout=None):
        raise subprocess.TimeoutExpired(self.command, timeout)

    def wait(self, timeout=None):
        if self.returncode is not None:
            return self.returncode
        raise subprocess.TimeoutExpired(self.command, timeout)

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_timeout_preserves_bounded_checkpoint_and_safe_stderr(monkeypatch, tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    checkpoint = {
        "snapshot_sha256": "a" * 64,
        "commit": None,
        "inventory": {
            "inspected": 3,
            "candidates": 3,
            "deferred": 0,
            "unscanned": 0,
            "skipped": 0,
            "unreadable": [],
            "other_readers": {},
        },
        "entries": [
            {
                "entry": "main.py",
                "dir": "case-01",
                "status": "replayed",
                "inputs": {},
                "generated": ["a.csv"],
            }
        ],
        "checkpoint": {"completed": 1, "total": 3, "stage": "entries"},
    }
    (folder / "checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf8")
    monkeypatch.setattr(
        repository,
        "start_worker",
        lambda *a, **kw: (_HangingPopen(*a, **kw), SimpleNamespace(close=lambda: True)),
    )
    monkeypatch.setattr(repository, "stop_process", lambda proc: proc.kill())

    partial = repository.isolated(b"PK", {"mode": "replay", "audit": True}, folder)
    assert partial["timed_out"] is True
    assert partial["worker_log"] == "worker.log"
    assert "分析超时" in partial["error"] and "1/3" in partial["error"]
    assert len(partial["entries"]) == 1

    log = (folder / "worker.log").read_bytes()
    assert len(log) <= repository.DIAGNOSTIC_LIMIT
    assert b"\x00" not in log and b"\x1b" not in log
    assert str(len(_HangingPopen.payload)).encode() in log
    assert b"TAIL-SAFE" not in log
    assert b"discarded-" not in log
    assert b"WARN" not in log

    result = {
        "version": "test",
        "action": "repo",
        "mode": "replay",
        "status": "error",
        "rows": 30,
        "seed": 42,
        "synthetic_only": False,
        **partial,
    }
    result["status"], code = repository.summarize(result)
    assert result["status"] == "timeout"
    assert code == 2
    assert result["counts"] == {"replayed": 1}
    assert result["generated"] == 1
    page = repo_report.html_report(result)
    assert "分析超时" in page
    assert "main.py" in page
    assert "TAIL-SAFE" not in page


class _BlockingStderr:
    def __init__(self):
        self.gate = threading.Event()
        self.started = threading.Event()
        self.closed = False

    def read(self, size):
        self.started.set()
        self.gate.wait(10)
        return b""

    def close(self):
        self.closed = True


def test_timeout_does_not_close_blocked_stderr_from_main_thread(monkeypatch, tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    stream = _BlockingStderr()

    class BlockedPopen(_HangingPopen):
        def __init__(self, command, **kwargs):
            super().__init__(command, **kwargs)
            self.stderr = stream

    monkeypatch.setattr(
        repository,
        "start_worker",
        lambda *a, **kw: (BlockedPopen(*a, **kw), SimpleNamespace(close=lambda: True)),
    )
    monkeypatch.setattr(repository, "stop_process", lambda proc: proc.kill())
    started = time.monotonic()
    partial = repository.isolated(b"PK", {"mode": "scan"}, folder)
    elapsed = time.monotonic() - started
    assert partial["timed_out"] is True
    assert stream.started.is_set()
    assert stream.closed is False
    assert elapsed < 5
    stream.gate.set()


def test_cancel_event_stops_repository_worker(monkeypatch, tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    cancel = threading.Event()

    class Child:
        def memory_info(self):
            return SimpleNamespace(rss=1024)

        def children(self, recursive=False):
            return []

    class CancelPopen(_HangingPopen):
        def __init__(self, command, **kwargs):
            super().__init__(command, **kwargs)
            self.ready = threading.Event()

        def wait(self, timeout=None):
            if not self.ready.wait(timeout):
                raise subprocess.TimeoutExpired(self.command, timeout)
            return self.returncode

        def kill(self):
            self.returncode = -9
            self.ready.set()

    monkeypatch.setitem(
        sys.modules,
        "psutil",
        SimpleNamespace(Process=lambda pid: Child(), Error=Exception),
    )
    monkeypatch.setattr(
        repository,
        "start_worker",
        lambda *a, **kw: (CancelPopen(*a, **kw), SimpleNamespace(close=lambda: True)),
    )
    monkeypatch.setattr(repository, "stop_process", lambda proc: proc.kill())
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    try:
        result = repository.isolated(b"PK", {"mode": "scan"}, folder, cancel=cancel)
    finally:
        timer.cancel()
    assert result["cancelled"] is True
    assert "取消" in result["error"]


def test_run_repository_keeps_partial_report_on_timeout(monkeypatch, tmp_path):
    archive = tmp_path / "sample.zip"
    archive.write_bytes(_archive({"main.py": CODE}))
    args = repository.desktop_arguments(["--archive", str(archive), "--no-history"])
    partial = {
        "snapshot_sha256": "a" * 64,
        "commit": None,
        "inventory": {
            "inspected": 2,
            "candidates": 2,
            "deferred": 0,
            "unscanned": 0,
            "skipped": 0,
            "unreadable": [],
            "other_readers": {},
        },
        "entries": [
            {
                "entry": "main.py",
                "dir": "case-01",
                "status": "replayed",
                "inputs": {},
                "generated": ["a.csv"],
            }
        ],
        "checkpoint": {"completed": 1, "total": 2, "stage": "entries"},
        "timed_out": True,
        "worker_log": "worker.log",
    }

    def timed_out(*args, **kwargs):
        run = Path(args[2])
        (run / "worker.log").write_text("bounded\n", encoding="utf8")
        return {**partial, "error": "分析超时，已保留 1/2 个已完成入口。"}

    monkeypatch.setattr(repository, "isolated", timed_out)
    monkeypatch.chdir(tmp_path)
    result, code = repository.run_repository(args, tmp_path)
    assert code == 2
    assert result["status"] == "timeout"
    assert len(result["entries"]) == 1
    assert result["counts"] == {"replayed": 1}
    run = tmp_path / result["run"]
    saved = json.loads((run / "report.json").read_text("utf8"))
    assert saved == result
    assert "main.py" in (run / "report.html").read_text("utf8")
    assert (run / "worker.log").is_file()
    run_log = (run / "run.log").read_bytes()
    assert len(run_log) <= repository.RUN_LOG_LIMIT
    assert b"timeout" in run_log and b"1/2" in run_log


def test_gui_detail_feedback_three_states_and_bounded_report_path(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(gui.threading, "Thread", ImmediateThread)
    window = gui.Window(tk_root, tmp_path / "workspace")

    def broken(*args, **kwargs):
        raise OSError("disk <boom> \x00 " + "x" * 2000)

    monkeypatch.setattr(gui, "run_repository", broken)
    window.url.set(URL)
    window.start()
    window.poll()
    detail = window.detail.cget("text")
    assert window.detail.winfo_manager() == "pack"
    assert "disk <boom>" in detail
    assert "\x00" not in detail
    assert len(detail) <= 601

    results = iter([(_sample_result(), 0), (_sample_result(), 1), ({"error": "坏了"}, 2)])

    def run_result(*args, **kwargs):
        return next(results)

    monkeypatch.setattr(gui, "run_repository", run_result)
    expected = [
        ("已完成", gui.GREEN, 100),
        ("需要复核", gui.WARN, 50),
        ("未完成", gui.ERROR, 0),
    ]
    for label, color, progress in expected:
        window.url.set(URL)
        window.start()
        window.poll()
        assert window.status.cget("text") == label
        assert window.status.cget("fg") == color
        assert int(float(window.progress.cget("value"))) == progress

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "report.html").write_text("<html>outside</html>", encoding="utf8")
    opened = []
    monkeypatch.setattr(gui, "open_report", opened.append)
    monkeypatch.setattr(
        gui,
        "run_repository",
        lambda *args, **kwargs: (_sample_result(run="../outside"), 0),
    )
    window.url.set(URL)
    window.start()
    window.poll()
    assert window.report is None
    assert str(window.view["state"]) == "disabled"
    assert opened == []
    assert "路径" in window.detail.cget("text")


def test_gui_close_cancels_pending_poll(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(gui.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(gui, "run_repository", lambda *args, **kwargs: (_sample_result(), 0))
    window = gui.Window(tk_root, tmp_path / "workspace")
    scheduled = []
    cancelled = []
    original_after = tk_root.after

    def after(delay, callback=None, *args):
        token = original_after(delay, callback, *args)
        scheduled.append(token)
        return token

    tk_root.after = after
    tk_root.after_cancel = cancelled.append
    window.url.set(URL)
    window.start()
    assert scheduled and window._poll_id == scheduled[-1]
    window.close()
    assert cancelled == scheduled
    assert window._poll_id is None


def test_gui_close_cancels_running_worker(tk_root, tmp_path, monkeypatch):
    started = threading.Event()
    stopped = threading.Event()
    release = threading.Event()
    captured = {}

    def slow_run(args, workspace, progress, cancel=None):
        captured["cancel"] = cancel
        started.set()
        if cancel is None:
            release.wait(5)
        else:
            cancel.wait(5)
        stopped.set()
        return _sample_result(), 2

    monkeypatch.setattr(gui, "run_repository", slow_run)
    window = gui.Window(tk_root, tmp_path / "workspace")
    window.url.set(URL)
    try:
        window.start()
        assert started.wait(2)
        window.close()
        assert stopped.wait(2)
        assert captured["cancel"] is not None
        assert captured["cancel"].is_set()
    finally:
        release.set()
        if captured.get("cancel") is not None:
            captured["cancel"].set()


def test_invalid_second_request_does_not_offer_the_previous_report(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(gui.threading, "Thread", ImmediateThread)
    folder = tmp_path / ".framesprout/runs/one"
    folder.mkdir(parents=True)
    report = folder / "report.html"
    report.write_text("OK", encoding="utf8")
    monkeypatch.setattr(gui, "open_report", lambda path: None)
    monkeypatch.setattr(
        gui, "run_repository", lambda *args: (_sample_result(run=".framesprout/runs/one"), 0)
    )
    window = gui.Window(tk_root, tmp_path)
    window.url.set(URL)
    window.start()
    window.poll()
    assert window.report == report
    window.start(archive=str(tmp_path / "missing.zip"))
    assert window.report is None
    assert window.status.cget("text") == "未开始"
    assert str(window.view["state"]) == str(window.files["state"]) == "disabled"
    assert not window.audit_panel.winfo_manager()
    assert int(float(window.progress.cget("value"))) == 0


def test_timed_out_result_text_keeps_completed_counts():
    result = _sample_result(
        error="分析超时，已保留 1/2 个已完成入口。",
        timed_out=True,
        entries=[{}],
        counts={"replayed": 1},
    )
    text = gui.result_text(result)
    assert "分析超时" in text
    assert "共处理 1 个入口" in text
    assert "回放通过 1 个" in text
