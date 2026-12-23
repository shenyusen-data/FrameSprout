import os
import subprocess
import sys
import threading
import types

import pytest

from framesprout import repository, snapshot


@pytest.mark.parametrize("mode", ["no-psutil", "cannot-query", "lost-rss"])
def test_worker_cancel_is_independent_of_optional_rss(tmp_path, monkeypatch, mode):
    observed = threading.Event()
    if mode == "no-psutil":
        monkeypatch.setitem(sys.modules, "psutil", None)
    else:

        class Unobservable:
            def __init__(self, pid):
                if mode == "cannot-query":
                    raise OSError("RSS unavailable")

            def memory_info(self):
                observed.set()
                raise OSError("RSS unavailable")

            def children(self, recursive=False):
                return []

        ps = types.SimpleNamespace(
            Process=Unobservable, Error=OSError, NoSuchProcess=ProcessLookupError
        )
        monkeypatch.setitem(sys.modules, "psutil", ps)

    proc = subprocess.Popen(
        [sys.executable, "-I", "-c", "import time; time.sleep(12)"],
        cwd=tmp_path,
        start_new_session=os.name == "posix",
    )
    stop, exceeded, cancel = threading.Event(), threading.Event(), threading.Event()
    watcher = threading.Thread(target=repository.monitor, args=(proc, stop, exceeded, cancel))
    try:
        watcher.start()
        if mode == "lost-rss":
            assert observed.wait(4), "monitor never attempted an RSS reading"
        cancel.set()
        watcher.join(4)
        assert proc.poll() is not None, "cancelled child still running"
        assert not watcher.is_alive()
        assert not exceeded.is_set()
    finally:
        stop.set()
        if proc.poll() is None:
            proc.kill()
        proc.wait(4)
        watcher.join(4)


def test_cancel_before_local_input_does_not_read_zip(monkeypatch, tmp_path):
    src = tmp_path / "example.zip"
    src.write_bytes(b"placeholder")
    opts = repository.desktop_arguments(["--archive", str(src), "--no-history"])
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(
        repository, "archive_bytes", lambda *a: pytest.fail("still reading cancelled ZIP")
    )
    result, code = repository.run_repository(opts, tmp_path, cancel=cancel)
    assert code == 2 and result["cancelled"] is True


def test_cancel_between_snapshots_does_not_start_second_fetch(monkeypatch, tmp_path):
    cancel = threading.Event()
    urls = []

    def fake_download(url, *args, **kwargs):
        urls.append(url)
        assert len(urls) == 1, "second fetch started after cancellation"
        cancel.set()
        return b"unused"

    monkeypatch.setattr(repository, "download", fake_download)
    monkeypatch.setattr(repository, "isolated", lambda *a: pytest.fail("started worker after cancel"))
    opts = repository.desktop_arguments(
        ["--url", "https://github.com/example/example", "--base-ref", "v1"]
    )
    result, code = repository.run_repository(opts, tmp_path, cancel=cancel)
    assert code == 2 and result["cancelled"] is True and len(urls) == 1


def test_cancel_between_download_blocks_releases_response(monkeypatch, tmp_path):
    cancel = threading.Event()

    class Response:
        headers = {}
        closed = False
        reads = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True

        def read(self, size):
            self.reads += 1
            assert self.reads == 1, "started another read after cancellation"
            cancel.set()
            return b"unused"

    response = Response()
    monkeypatch.setattr(
        snapshot.urllib.request,
        "build_opener",
        lambda *a: types.SimpleNamespace(open=lambda *a, **kw: response),
    )
    opts = repository.desktop_arguments(["--url", "https://github.com/example/example", "--no-history"])
    result, code = repository.run_repository(opts, tmp_path, cancel=cancel)
    assert code == 2 and result["cancelled"] is True
    assert response.closed and response.reads == 1


def test_cancel_just_before_worker_launch_cannot_spawn(monkeypatch, tmp_path):
    src = tmp_path / "example.zip"
    src.write_bytes(b"unused")
    opts = repository.desktop_arguments(["--archive", str(src), "--no-history"])
    cancel = threading.Event()

    def progress(text):
        if "Notebook" in text:
            cancel.set()

    monkeypatch.setattr(
        repository.subprocess, "Popen", lambda *a, **kw: pytest.fail("spawn after cancel")
    )
    result, code = repository.run_repository(opts, tmp_path, progress, cancel)
    assert code == 2 and result["cancelled"] is True
