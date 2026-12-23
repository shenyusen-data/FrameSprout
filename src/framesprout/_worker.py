"""Execution entrypoint. Receives trusted requests, emits structured metadata only."""

from __future__ import annotations

import hashlib
import json
import re
import runpy
import sys
import traceback
from pathlib import Path


def notebook(job, probe, out):
    import nbformat
    from nbclient import NotebookClient
    from nbclient.exceptions import CellExecutionError, CellTimeoutError

    # Keep cells in memory. Ignore saved outputs, kernel choices and front-end metadata.
    raw = json.loads(Path(job["entry"]).read_text("utf-8-sig"))
    code = [
        (n, "".join(c["source"])) for n, c in enumerate(raw["cells"], 1) if c.get("cell_type") == "code"
    ]
    # Distinguish repeated cells without shifting user line numbers or hiding their last expression.
    code = [(n, f"{s}\n# FrameSprout original cell {n}") for n, s in code]
    target = job.get("helper_display", {})
    if target:
        selected = next(s for n, s in code if f"cell {n}" == target["cell"])
        target["cell"] = hashlib.sha256(selected.strip().encode()).hexdigest()
    start = (
        f"_framesprout = __import__('runpy').run_path({str(probe)!r})\n"
        f"_framesprout['install']({target!r})"
    )
    finish = (
        f"_framesprout['finish'](globals(), {job['names']!r}, {str(out)!r}, {job.get('capture')!r})"
    )
    doc = nbformat.v4.new_notebook(
        cells=[
            nbformat.v4.new_code_cell(start),
            *(nbformat.v4.new_code_cell(s) for _, s in code),
            nbformat.v4.new_code_cell(finish),
        ]
    )
    idx = [0]

    def before(cell, cell_index, **kwargs):
        idx[0] = cell_index

    client = NotebookClient(
        doc,
        timeout=job["timeout"],
        kernel_name="python3",
        allow_errors=False,
        record_timing=False,
        on_cell_start=before,
        resources={"metadata": {"path": str(Path.cwd())}},
    )
    try:
        # Scope the event loop to this execution. On Windows, ZMQ needs add_reader()
        # and the Proactor-to-selector adapter may outlive interpreter shutdown.
        import asyncio

        def loop_factory():
            loop = asyncio.SelectorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            return loop

        with asyncio.Runner(loop_factory=loop_factory) as event_loop:
            event_loop.run(client.async_execute())
    except (CellExecutionError, CellTimeoutError) as exc:
        i = idx[0]
        original = code[i - 1][0] if 1 <= i <= len(code) else None
        error = str(getattr(exc, "ename", type(exc).__name__))
        return {
            "error": error if re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", error) else "NotebookError",
            "cell": original,
        }
    return None


def script(job, probe, out):
    state = runpy.run_path(str(probe))
    state["install"](job.get("helper_display"))
    path = Path(job["entry"]).resolve()
    sys.path[:0] = list(dict.fromkeys([str(path.parent), str(Path.cwd())]))
    sys.argv = [job["entry"]]
    namespace = runpy.run_path(str(path), run_name="__main__")
    state["finish"](namespace, job["names"], out, job.get("capture"))


def main():
    folder = Path(sys.argv[1]).resolve()
    job = json.loads((folder / "job.json").read_text("utf-8"))
    out = folder / "observed.json"
    probe = Path(__file__).with_name("_probe.py").resolve()
    error = None
    try:
        if job["entry"].lower().endswith(".ipynb"):
            error = notebook(job, probe, out)
        else:
            script(job, probe, out)
    except (Exception, SystemExit, KeyboardInterrupt) as exc:  # noqa: BLE001 - worker boundary
        error = {"error": type(exc).__name__}
        # Only known FrameSprout snapshot diagnostics may cross this boundary.
        # Exception strings from a target script can contain data or credentials.
        if (
            isinstance(exc, ValueError)
            and len(exc.args) == 1
            and type(exc.args[0]) is str
            and exc.args[0]
            in {
                "Non-finite or unsupported result cell.",
                "Nested result cells are not supported.",
                "Expected a bounded table.",
                "Result is too large or has ambiguous columns.",
                "Invalid result labels.",
                "Missing grouping columns.",
                "Duplicate grouping columns.",
                "Result exceeds the value snapshot limit.",
            }
        ):
            error["diagnostic"] = exc.args[0]
        for s in traceback.extract_tb(exc.__traceback__):
            if Path(s.filename).name == Path(job["entry"]).name:
                error["line"] = s.lineno
        if isinstance(exc, ModuleNotFoundError) and (exc.name or "").isidentifier():
            error["module"] = exc.name
        if (
            isinstance(exc, KeyError)
            and exc.args
            and isinstance(exc.args[0], str)
            and exc.args[0].isidentifier()
        ):
            error["column"] = exc.args[0]
    if error:
        with (folder / "failure.json").open("x", encoding="utf-8") as f:
            json.dump(error, f)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
