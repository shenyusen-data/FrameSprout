"""PyInstaller GUI entry. No shell or command evaluation."""

import sys
from pathlib import Path

from framesprout.gui import arguments, main
from framesprout.repository import run_repository


def entry():
    if sys.argv[1:] == ["--framesprout-worker"]:
        from framesprout.repo_engine import worker

        if sys.stdin is None:
            # Windows GUI builds have no console. Read the parent's inherited pipe.
            import ctypes
            import io
            import msvcrt
            import os

            stdin = ctypes.windll.kernel32.GetStdHandle
            stdin.restype = ctypes.c_void_p
            fd = msvcrt.open_osfhandle(stdin(-10), os.O_RDONLY | os.O_BINARY)
            sys.stdin = io.TextIOWrapper(os.fdopen(fd, "rb"), encoding="utf8")
        worker()
        return 0
    if len(sys.argv) == 3 and sys.argv[1] in ("--archive", "--url"):
        args = arguments(archive=sys.argv[2]) if sys.argv[1] == "--archive" else arguments(sys.argv[2])
        _, code = run_repository(args, Path.cwd().resolve())
        return code
    main()
    return 0


if __name__ == "__main__":
    raise SystemExit(entry())
