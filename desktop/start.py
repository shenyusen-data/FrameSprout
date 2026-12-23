"""PyInstaller GUI entry. No shell or command evaluation."""

import json
import os
import sys
from pathlib import Path

from framesprout import __version__
from framesprout.cli import configure_output, run_dir
from framesprout.model import Problem
from framesprout.repository import desktop_arguments, open_report, run_repository, write_run_log


def main():
    from framesprout.gui import main as start_gui

    return start_gui()


def _redirected_streams():
    """A windowed build can still be launched with redirected console pipes."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            try:
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
            except (OSError, ValueError):
                pass
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    import ctypes
    import msvcrt

    kernel = ctypes.windll.kernel32
    kernel.GetStdHandle.restype = ctypes.c_void_p
    for stream, number in (("stdout", -11), ("stderr", -12)):
        if getattr(sys, stream) is not None:
            continue
        handle = kernel.GetStdHandle(number)
        if handle and kernel.GetFileType(ctypes.c_void_p(handle)) in (1, 3):
            try:
                fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
                setattr(sys, stream, os.fdopen(fd, "w", encoding="utf8"))
            except OSError:
                # No writable console. The windowed app also keeps a run log.
                continue


def _early_failure(root, result):
    try:
        folder = run_dir(root)
        result["run"] = folder.relative_to(root).as_posix()
        write_run_log(folder, result, [])
    except (OSError, Problem):
        _emit_error("无法在当前目录保存运行日志。")
    _emit_error(result["error"])


def _emit_error(message):
    stream = getattr(sys, "stderr", None)
    if stream is None:
        return
    try:
        stream.write(_sanitize_line(message) + "\n")
        stream.flush()
    except (OSError, UnicodeError):
        pass


def _sanitize_line(message):
    text = str(message).replace("\r", " ").replace("\n", " ")
    text = "".join(char for char in text if ord(char) >= 32)
    return text[:800]


def _show_result(args, result):
    stream = getattr(sys, "stdout", None)
    if stream is None:
        return
    try:
        if getattr(args, "json", False):
            stream.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
        else:
            from framesprout.gui import result_text

            stream.write(result_text(result) + "\n")
        stream.flush()
    except (OSError, UnicodeError, TypeError, ValueError):
        pass


def entry(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--framesprout-worker"]:
        from framesprout.repo_engine import worker

        if sys.stdin is None:
            # Windows GUI builds have no console. Read the parent's inherited pipe.
            import ctypes
            import io
            import msvcrt

            stdin = ctypes.windll.kernel32.GetStdHandle
            stdin.restype = ctypes.c_void_p
            fd = msvcrt.open_osfhandle(stdin(-10), os.O_RDONLY | os.O_BINARY)
            sys.stdin = io.TextIOWrapper(os.fdopen(fd, "rb"), encoding="utf8")
        worker()
        return 0
    if not arguments:
        return main()
    _redirected_streams()
    root = Path.cwd().resolve()
    try:
        args = desktop_arguments(arguments)
    except Problem as exc:
        _early_failure(root, {"version": __version__, "status": "error", "error": str(exc)})
        return 2
    configure_output(args)
    result, code = run_repository(args, root)
    if result.get("error") and not result.get("run"):
        _early_failure(root, result)
    _show_result(args, result)
    if getattr(args, "open", False) and result.get("run"):
        from framesprout.gui import report_file

        path = report_file(root, result["run"])
        if path is not None:
            try:
                open_report(path)
            except OSError:
                pass
    return code


if __name__ == "__main__":
    raise SystemExit(entry())
