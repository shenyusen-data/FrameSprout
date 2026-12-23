"""Trusted smoke tests in a fresh, data-free working copy. This is NOT a security sandbox."""

from __future__ import annotations

import csv
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from .model import Analysis, Problem, contained, dump, link, load, require
from .values import MAX_CSV_BYTES, freeze_csv


def environment(folder: Path):
    essentials = {
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "PATH",
        "SYSTEMDRIVE",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in essentials}
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    for key in (
        "HOME",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "IPYTHONDIR",
        "JUPYTER_CONFIG_DIR",
        "JUPYTER_RUNTIME_DIR",
        "JUPYTER_DATA_DIR",
        "MPLCONFIGDIR",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
    ):
        sub = folder / key.lower()
        sub.mkdir(exist_ok=True, parents=True)
        env[key] = str(sub)
    env.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        MPLBACKEND="Agg",
        FRAME_SPROUT_SYNTHETIC="1",
        JUPYTER_PLATFORM_DIRS="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    return env


def stop(proc):
    """Best-effort tree termination. Never wait indefinitely for a stuck child."""
    incomplete = False
    children = []
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            incomplete = True
    elif getattr(proc, "_framesprout_guard", None) is None:
        try:
            import psutil
        except ImportError:
            incomplete = True
        else:
            try:
                children = psutil.Process(proc.pid).children(recursive=True)
            except psutil.NoSuchProcess:
                pass
            except psutil.Error:
                incomplete = True
            for c in reversed(children):
                try:
                    c.kill()
                except psutil.NoSuchProcess:
                    pass
                except psutil.Error:
                    incomplete = True
    try:
        proc.kill()
        proc.wait(timeout=5)
        if children:
            _, alive = psutil.wait_procs(children, timeout=2)
            incomplete |= bool(alive)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Problem("Worker cleanup incomplete after stop request.") from exc
    require(not incomplete, "Worker stopped. Child process cleanup could not be confirmed.")


class _JobGuard:
    """Windows kill-on-close job, with a no-op fallback when unavailable."""

    def __init__(self):
        self.handle = None
        self.kernel = None

    def close(self):
        if self.handle is None:
            return False
        try:
            closed = bool(self.kernel.CloseHandle(self.handle))
        except (AttributeError, OSError):
            closed = False
        self.handle = None
        return closed


def job_guard(proc):
    """Place a worker and all of its descendants in one Windows job."""
    guard = _JobGuard()
    if os.name != "nt":
        return guard
    handle = None
    kernel = None
    try:
        import ctypes
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = ctypes.c_void_p
        kernel.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            return guard
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
        assigned = bool(
            kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(handle, ctypes.c_void_p(int(proc._handle)))
        )
        if not assigned:
            kernel.CloseHandle(handle)
            return guard
        guard.handle = handle
        guard.kernel = kernel
    except (AttributeError, OSError, TypeError, ValueError):
        if handle and kernel:
            kernel.CloseHandle(handle)
        return guard
    return guard


def _resume_worker(proc, kernel):
    """Resume only the primary thread of our still-suspended, job-bound process."""
    import ctypes
    from ctypes import wintypes

    class ThreadEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", wintypes.LONG),
            ("tpDeltaPri", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
        ]

    def bind(name, ret, *args):
        fn = getattr(kernel, name)
        fn.restype = ret
        fn.argtypes = list(args)
        return fn

    H, D, B = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    snapshot = bind("CreateToolhelp32Snapshot", H, D, D)(4, 0)  # TH32CS_SNAPTHREAD
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise OSError("Cannot inspect suspended worker.")
    try:
        item = ThreadEntry()
        item.dwSize = ctypes.sizeof(item)
        first = bind("Thread32First", B, H, ctypes.POINTER(ThreadEntry))
        next_thread = bind("Thread32Next", B, H, ctypes.POINTER(ThreadEntry))
        ok = first(snapshot, ctypes.byref(item))
        tids = []
        while ok:
            if item.th32OwnerProcessID == proc.pid:
                tids.append(item.th32ThreadID)
            item.dwSize = ctypes.sizeof(item)
            ok = next_thread(snapshot, ctypes.byref(item))
        if ctypes.get_last_error() != 18 or len(tids) != 1:  # ERROR_NO_MORE_FILES
            raise OSError("Cannot identify suspended primary thread.")
    finally:
        kernel.CloseHandle(snapshot)
    # The Popen process handle pins the identity; re-check that the opened
    # thread handle belongs to precisely that process before touching it.
    thread = bind("OpenThread", H, D, B, D)(0x0802, False, tids[0])
    if not thread:
        raise OSError("Cannot open suspended worker thread.")
    try:
        if bind("GetProcessIdOfThread", D, H)(thread) != proc.pid:
            raise OSError("Worker thread identity changed.")
        if bind("ResumeThread", D, H)(thread) != 1:
            raise OSError("Unexpected worker suspension state.")
    finally:
        kernel.CloseHandle(thread)


def start_worker(command, **kwargs):
    """Launch the worker in its own group/Job before its first instruction."""
    if os.name != "nt":
        return subprocess.Popen(command, **kwargs), _JobGuard()
    kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x00000004  # CREATE_SUSPENDED
    proc = subprocess.Popen(command, **kwargs)
    guard = None
    try:
        guard = job_guard(proc)
        if guard.handle is None:
            raise OSError("Job assignment unavailable.")
        _resume_worker(proc, guard.kernel)
        proc._framesprout_guard = guard
        return proc, guard
    except BaseException as exc:
        try:
            proc.kill()  # our still-held process handle, never a PID search
            proc.wait(timeout=5)
        finally:
            if guard is not None:
                guard.close()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        if isinstance(exc, (OSError, AttributeError, TypeError, ValueError)):
            raise Problem("Windows Job containment failed; worker execution refused.") from exc
        raise


def cleanup_residual(pid):
    """POSIX group cleanup only. A dead Windows PID does not establish ownership."""
    if os.name == "nt":
        raise Problem("Worker cleanup incomplete: Windows Job closure could not be confirmed.")
    if isinstance(pid, int) and pid > 0 and os.name == "posix":
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as exc:
            raise Problem("Worker cleanup incomplete after stop request.") from exc


def drain_stderr(stream, stats):
    """Drain the pipe even on large writes. Never persist program text or paths."""
    markers = (
        b"MemoryError",
        b"DLL load failed",
        b"Fatal Python error",
        b"ImportError",
        b"PermissionError",
    )
    tail = b""
    try:
        with closing(stream):
            while chunk := stream.read(8192):
                stats["bytes"] += len(chunk)
                block = tail + chunk
                for marker in markers:
                    if marker in block:
                        stats["category"] = marker.decode("ascii")
                tail = block[-32:]
    except OSError:
        stats["incomplete"] = True


def table_meta(path: Path):
    if not path.is_file() or link(path):
        return None
    require(path.stat().st_size <= 32 * 1024 * 1024, "CSV output exceeds the 32 MiB inspection limit.")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        cols = next(reader, [])
        require(cols, "Output CSV needs a header.")
        n = 0
        for row in reader:
            if not row:
                continue
            require(len(row) == len(cols), "Output CSV has inconsistent field counts.")
            n += 1
    return {"rows": n, "columns": cols}


def verify(observed, model, expect, work, *, capture=None):
    reads = set(observed.get("reads", []))
    missing = sorted(set(model.sources) - reads)
    unexpected = reads - set(model.sources) - set(model.outputs)
    checks = []
    if missing or unexpected:
        checks.append(
            {
                "name": "input coverage",
                "passed": False,
                "unverified": True,
                "message": ("CSV not read: " + ", ".join(missing))
                if missing
                else "Unexpected CSV read in the working copy.",
            }
        )
    else:
        checks.append({"name": "input coverage", "passed": True, "count": len(model.sources)})
    if not expect:
        checks.append(
            {
                "name": "output",
                "passed": False,
                "message": "Add an expect rule for a DataFrame, Series or generated CSV.",
            }
        )
    variables = observed.get("variables", {})
    for rule in expect:
        if "variable" in rule:
            name = rule["variable"]
            meta = variables.get(name)
        else:
            name = rule["file"]
            require(
                name.casefold() not in {s.casefold() for s in model.sources},
                "Cannot validate a generated input as an output file.",
            )
            path = contained(work, name)
            if capture is not None and path.is_file():
                require(
                    path.stat().st_size <= MAX_CSV_BYTES,
                    "Result CSV exceeds the 2,000,000 byte snapshot limit.",
                )
                try:
                    table = freeze_csv(path.read_bytes(), **capture)
                except ValueError as exc:
                    raise Problem(f"Invalid CSV snapshot: {exc}") from exc
                observed["tables"]["file:" + name] = table
                meta = {"rows": len(table["rows"]), "columns": table["columns"]}
            else:
                meta = table_meta(path)
        item = {"name": name, "passed": False}
        if not meta:
            item["unverified"] = True
            item["message"] = "Expected output is absent or is not a DataFrame, Series or CSV."
        else:
            missing = sorted(set(rule.get("columns", [])) - set(meta["columns"]))
            item["rows"] = meta["rows"]
            item["column_count"] = len(meta["columns"])
            if missing:
                item["message"] = "Missing output columns: " + ", ".join(missing)
            elif meta["rows"] < rule.get("min_rows", 1):
                item["reason"] = "min_rows"
                item["message"] = (
                    f"Expected at least {rule.get('min_rows', 1)} rows, found {meta['rows']}."
                )
            else:
                item["passed"] = True
        checks.append(item)
    return checks


def run(
    root: Path, folder: Path, model: Analysis, expect, timeout: int, include: list[str], *, capture=None
):
    work = folder / "project"
    try:
        work.mkdir()
    except FileExistsError as exc:
        raise Problem("A fresh working copy is required. Choose a new run directory.") from exc
    for key in dict.fromkeys([model.entry, *include]):
        src = contained(root, key)
        dst = contained(work, key)
        require(
            src.is_file() and src.stat().st_size <= 20_000_000,
            "Each included file must be under 20 MB.",
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    for key in model.sources:
        dst = contained(work, key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        require(not dst.exists(), "Input path conflicts with a staged file.")
        shutil.copyfile(contained(folder / "samples", key), dst)
    job = {
        "entry": model.entry,
        "timeout": timeout,
        "names": [r["variable"] for r in expect if "variable" in r],
    }
    if "@display" in job["names"] and model.helper_display:
        job["helper_display"] = model.helper_display
    if capture is not None:
        job["capture"] = capture
    dump(folder / "job.json", job)
    env = environment(folder / "runtime")
    worker = Path(__file__).with_name("_worker.py").resolve()
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(worker), str(folder)]
    start = time.monotonic()
    proc, job = start_worker(
        cmd,
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=(os.name == "posix"),
    )
    stats = {"bytes": 0}
    reader = threading.Thread(target=drain_stderr, args=(proc.stderr, stats), daemon=True)
    reader.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        stop(proc)
    except KeyboardInterrupt:
        stop(proc)
        raise
    finally:
        closed = job.close()
        reader.join(1)
    cleanup_error = ""
    if not closed:
        try:
            cleanup_residual(proc.pid)
        except Problem as exc:
            cleanup_error = str(exc)
    duration = round(time.monotonic() - start, 3)
    resource = {"memory_budget": {"limit_mib": None, "status": "not_enforced"}}
    if cleanup_error and not (timed_out or proc.returncode or not (folder / "observed.json").is_file()):
        dump(folder / "stderr.log", {"return_code": proc.returncode, "stderr": stats.copy()})
        return {
            "passed": False,
            "elapsed_s": duration,
            "return_code": proc.returncode,
            "error": cleanup_error,
            "cleanup_incomplete": True,
            **resource,
        }
    if timed_out or proc.returncode or not (folder / "observed.json").is_file():
        if timed_out:
            error = {"error": "TimeoutExpired", "timeout": timeout, "unverified": True}
        elif (folder / "failure.json").is_file():
            error = load(folder / "failure.json")
        else:
            error = {"error": "RunnerStopped"}
        if reader.is_alive():
            stats["incomplete"] = True
        if "category" in stats:
            error["diagnostic"] = stats["category"]
        if cleanup_error:
            error["cleanup"] = cleanup_error
        dump(folder / "stderr.log", {"return_code": proc.returncode, "stderr": stats.copy()})
        return {
            "passed": False,
            "elapsed_s": duration,
            "return_code": proc.returncode,
            **resource,
            **error,
        }
    obs = load(folder / "observed.json", 4_000_000)
    checks = verify(obs, model, expect, work, capture=capture)
    values = {}
    if capture is not None and all(c["passed"] for c in checks):
        for rule in expect:
            if "file" in rule:
                name = "file:" + rule["file"]
                values[name] = obs["tables"][name]
            else:
                name = rule["variable"]
                values["variable:" + name] = obs["tables"][name]
    return {
        **resource,
        **({"tables": values} if capture is not None else {}),
        "passed": all(c["passed"] for c in checks),
        "elapsed_s": duration,
        "checks": checks,
        "merge_rows": obs.get("merge_rows", []),
    }
