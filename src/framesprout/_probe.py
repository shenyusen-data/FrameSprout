"""Worker-only instrumentation shared by script and Jupyter runners.

Do not import this module in the CLI process. Both runners load it with runpy
inside the explicitly trusted interpreter.
"""

import builtins
import functools
import hashlib
import json
import runpy
import sys
from pathlib import Path

import pandas as pd

ROOT = Path.cwd().resolve()
READS = set()
JOINS = []
DISPLAY = []
TARGET = {}
PRINT = builtins.print
READ_CSV = pd.read_csv
OBJECTS = (pd.DataFrame, pd.Series)


@functools.wraps(READ_CSV)
def read(*args, **kwargs):
    obj = READ_CSV(*args, **kwargs)
    path = args[0] if args else kwargs.get("filepath_or_buffer")
    if isinstance(path, (str, Path)):
        try:
            READS.add(Path(path).resolve().relative_to(ROOT).as_posix())
        except (ValueError, OSError):
            pass
    return obj


def observe(obj):
    if isinstance(obj, OBJECTS):
        DISPLAY[:] = [obj]


def capture_print(*args, **kwargs):
    if not TARGET:
        for arg in args:
            observe(arg)
    elif TARGET.get("active", True) and "arg" in TARGET:
        caller = sys._getframe(1)
        if caller.f_globals.get("__name__") == "__main__" and caller.f_lineno == TARGET["line"]:
            DISPLAY.clear()
            if TARGET["arg"] < len(args):
                observe(args[TARGET["arg"]])
    return PRINT(*args, **kwargs)


def wrap_merge(fn):
    @functools.wraps(fn)
    def merge(*args, **kw):
        result = fn(*args, **kw)
        if isinstance(result, pd.DataFrame):
            JOINS.append(len(result))
        return result

    return merge


def describe(obj):
    if not isinstance(obj, OBJECTS):
        return None
    columns = (
        obj.columns if isinstance(obj, pd.DataFrame) else [obj.name] if obj.name is not None else []
    )
    return {"rows": len(obj), "columns": [str(c) for c in columns][:500]}


def finish(namespace, names, dest, capture=None):
    data = {}
    for name in names:
        obj = (DISPLAY[-1] if DISPLAY else None) if name == "@display" else namespace.get(name)
        data[name] = describe(obj)
    result = {"variables": data, "reads": sorted(READS), "merge_rows": JOINS}
    if capture is not None:
        freeze = runpy.run_path(str(Path(__file__).with_name("values.py")))["freeze"]
        tables = {}
        for name in names:
            obj = (DISPLAY[-1] if DISPLAY else None) if name == "@display" else namespace.get(name)
            if isinstance(obj, OBJECTS):
                tables[name] = freeze(obj, **capture)
        result["tables"] = tables
    with Path(dest).open("x", encoding="utf-8") as f:
        json.dump(result, f)


def cell_start(info):
    # An included helper may return a scalar. Never reuse a previous cell's
    # table, or an incidental print inside the helper, in that case.
    TARGET["active"] = hashlib.sha256(info.raw_cell.strip().encode()).hexdigest() == TARGET["cell"]
    if TARGET["active"]:
        DISPLAY.clear()


def cell_end(result):
    if not TARGET or (TARGET.get("active") and "arg" not in TARGET):
        observe(result.result)


def install(target=None):
    if target:
        TARGET.update(target)
    pd.read_csv = read
    pd.merge = wrap_merge(pd.merge)
    pd.DataFrame.merge = wrap_merge(pd.DataFrame.merge)
    builtins.print = capture_print
    try:
        shell = builtins.get_ipython()
    except AttributeError:
        return
    if shell:
        if TARGET:
            shell.events.register("pre_run_cell", cell_start)
        shell.events.register("post_run_cell", cell_end)
