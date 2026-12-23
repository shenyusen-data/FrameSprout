"""Per-entry processing for public snapshots. No target imports or interpreter calls."""

from __future__ import annotations

import copy
import csv
import io
import json
import os
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

from .analyze import Analyzer
from .generate import accepts, save_samples, synthesize
from .model import Problem, contained, dump, load, name_ok, require
from .report import ai_handoff
from .scenarios import csv_bytes
from .semantics import LABELS
from .snapshot import MIB, Snapshot
from .snapshot_paths import SnapshotPaths

CHECKPOINT_LIMIT = 8_000_000
AUDIT_PROGRESS = "audit-progress.json"
MAX_AUDIT_FINDINGS = 32


def _checkpoint_bytes(report, completed, total, stage, limit=CHECKPOINT_LIMIT):
    """Keep committed entry results if the worker stops before the final report."""
    view = {k: report.get(k) for k in ("snapshot_sha256", "commit", "inventory")}
    view["checkpoint"] = {"completed": completed, "total": total, "stage": stage}
    entries = view["entries"] = []
    for row in report["entries"]:
        item = {
            k: row[k]
            for k in (
                "entry",
                "dir",
                "status",
                "inputs",
                "generated",
                "existing",
                "checks",
                "at",
                "preview",
                "partial_preview",
                "merge_rows",
                "aligned",
                "reads",
            )
            if k in row
        }
        if row.get("error"):
            item["error"] = row["error"][:1000]
        entries.append(item)

    def encoded():
        return json.dumps(view, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
            "utf8"
        )

    raw = encoded()
    if len(raw) <= limit:
        return raw
    # Drop previews and column evidence before sacrificing completed counts.
    for i, row in enumerate(entries):
        entries[i] = {
            key: row[key]
            for key in ("entry", "dir", "status", "generated", "at", "error")
            if key in row
        }
        entries[i]["inputs"] = {name: {"state": v["state"]} for name, v in row["inputs"].items()}
    raw = encoded()
    if len(raw) <= limit:
        return raw
    saved = view["checkpoint"]
    saved["missing"] = sum(v["state"] == "missing" for r in entries for v in r["inputs"].values())
    saved["generated"] = sum(len(r["generated"]) for r in entries)
    for row in entries:
        row.update(inputs={}, generated=[])
    inventory = view["inventory"]
    view["inventory"] = {
        **{
            k: inventory.get(k, 0)
            for k in ("inspected", "candidates", "deferred", "unscanned", "skipped")
        },
        "unreadable": [],
        "other_readers": {},
    }
    raw = encoded()
    require(len(raw) <= limit, "无法在大小限制内保存进度。")
    return raw


def _replace_progress(path, raw, delays=()):
    """Publish a complete small progress record, leaving the last good record on failure."""
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
        for delay in (*delays, None):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _write_checkpoint(path, report, completed, total, stage):
    raw = _checkpoint_bytes(report, completed, total, stage)
    _replace_progress(path, raw, (0.02, 0.04, 0.08))


def write_audit_progress(folder, count):
    # No replay values, paths, or finding details. At most one no-retry write per completed group.
    raw = json.dumps({"schema": 1, "confirmed_groups": count}, separators=(",", ":")).encode("ascii")
    try:
        _replace_progress(folder / AUDIT_PROGRESS, raw)
    except OSError:
        pass  # Optional telemetry must not terminate audit or spend its deadline retrying.


def read_audit_progress(folder):
    """A lower bound from this run, not an audit result; ignore stale-format or incomplete data."""
    try:
        data = load(folder / AUDIT_PROGRESS, 128)
    except (Problem, OSError):
        return None
    count = data.get("confirmed_groups")
    if (
        set(data) == {"schema", "confirmed_groups"}
        and type(data["schema"]) is int
        and data["schema"] == 1
        and type(count) is int
        and 1 <= count <= MAX_AUDIT_FINDINGS
    ):
        return count
    return None


def locate(snapshot, entry, table, paths=None):
    local = (PurePosixPath(entry).parent / table).as_posix()
    locations = paths.lookups.get(table, (local, table)) if paths else (local, table)
    matches = list(dict.fromkeys(k for k in locations if k in snapshot.files))
    if len(matches) > 1:
        return {"state": "ambiguous", "options": matches}
    if not matches:
        return {"state": "missing"}
    key = matches[0]
    if snapshot.files[key].file_size > 2 * MIB:
        return {"state": "large", "path": key}
    return {"state": "present", "path": key}


def inspect_table(raw, src):
    """Read a bounded prefix without interpreting formulas or following paths."""
    if raw.startswith(b"version https://git-lfs.github.com/spec/v1"):
        return "lfs", None, []
    if not raw.strip():
        return "empty", None, []
    f = io.StringIO(raw.decode(src.encoding), newline="")
    reader = csv.reader(f, delimiter=src.delimiter, strict=True)
    names = next(reader, None) if src.header else src.order
    if (
        not names
        or len(names) > 250
        or len(set(names)) != len(names)
        or not all(name_ok(n) for n in names)
    ):
        return "unusable", None, []
    count = 0
    max_rows = min(1000, 100000 // len(names))
    for row in reader:
        if not row:
            continue
        if len(row) != len(names) or any(len(s) > 4096 or "\x00" in s for s in row):
            return "unusable", None, []
        count += 1
        if count > max_rows:
            return "large", None, names
    if not count:
        return "empty", None, names
    return "present", raw, names


def analyze_entry(units, name, hints, paths=None, shared=None):
    walker = Analyzer(name, hints, paths=paths)
    walker.infer_shared = True
    walker.shared = shared or {}
    return walker.run_units(units)


def align_keys(model, frames, available):
    """Bridge joins in RAM only. Never persist values copied from an existing file."""
    linked = {}
    for left, right in model.joins:
        if (left[0] in available) != (right[0] in available):
            old, new = (left, right) if left[0] in available else (right, left)
            linked.setdefault(old[0], []).append((old[1], new))
    updates = {}
    for file, pairs in linked.items():
        src = model.sources[file]
        reader = csv.reader(
            io.StringIO(available[file].decode(src.encoding), newline=""), delimiter=src.delimiter
        )
        head = next(reader) if src.header else src.order
        cols = src.order or head
        require(all(c in cols for c, _ in pairs), "已有表缺少关联列。")
        indexes = [cols.index(c) for c, _ in pairs]
        keys = list(
            dict.fromkeys(
                tuple(row[i] for i in indexes) for row in reader if row and all(row[i] for i in indexes)
            )
        )
        require(keys, "已有表缺少可用关联值。")
        for i, (_, ref) in enumerate(pairs):
            column = frames[ref[0]][ref[1]]
            replacements = [keys[j % len(keys)][i] for j in range(len(column))]
            require(
                id(column) not in updates or updates[id(column)] == replacements,
                "多个已有表的关联键不一致。",
            )
            updates[id(column)] = replacements
    for fields in frames.values():
        for col in fields.values():
            if id(col) in updates:
                col[:] = updates[id(col)]
    return bool(updates)


def execute(model, units, buffers, expect, folder, record, real, paths=None):
    try:
        from .replay import Replay, Unsupported, meta
    except ImportError:
        record.update(
            status="needs_input", error="缺少 pandas，请安装 FrameSprout 的 runner 扩展后重试。"
        )
        return
    vm = Replay(model, buffers, paths=paths, synthetic=not real)
    record["learning"] = vm.learning.log
    record["trace"] = vm.trace
    record["merge_rows"] = vm.merges
    record["skipped_imports"] = vm.skips
    record["omitted"] = vm.omitted
    try:
        vm.run(units)
        checks = []
        require(set(model.sources) == vm.reads, "实际读取的输入与推断清单不一致。")
        for rule in expect:
            if "file" in rule:
                name = rule["file"]
                require(name not in model.sources, "不能把输入当作结果。")
                raw = vm.outputs.get(name)
                info = None
                if raw:
                    reader = csv.reader(io.StringIO(raw.decode("utf8"), newline=""))
                    cols = next(reader, [])
                    info = {"rows": sum(1 for row in reader if row), "columns": cols}
            else:
                name = rule["variable"]
                info = meta(vm.display if name == "@display" else vm.env.get(name))
            passed = bool(
                info
                and info["rows"] >= rule.get("min_rows", 1)
                and set(rule.get("columns", [])) <= set(info["columns"])
            )
            checks.append(
                {
                    "name": name,
                    "passed": passed,
                    "rows": info["rows"] if info else None,
                    "width": len(info["columns"]) if info else None,
                }
            )
        record["checks"] = checks
        require(checks, "没有可验收的表格结果。请添加 expect 规则。")
        if not all(c["passed"] for c in checks):
            record.update(status="failed", error="结果为空、缺少规定列，或不满足最低行数。")
        else:
            record["status"] = "replayed"
        if not real:
            if record["status"] == "replayed":
                record["preview"] = vm.preview(expect[-1])
                for num, predictions in enumerate(vm.learning.outputs, 1):
                    path = folder / "model" / f"predictions-{num:02d}.csv"
                    path.parent.mkdir(exist_ok=True)
                    with path.open("x", encoding="utf-8", newline="") as f:
                        writer = csv.writer(f)
                        writer.writerow(["sample_row", "synthetic_prediction"])
                        writer.writerows(enumerate(predictions, 1))
                    record.setdefault("predictions", []).append(path.name)
            for name, raw in vm.outputs.items():
                path = contained(folder / "outputs", name)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as f:
                    f.write(raw)
                record.setdefault("exports", []).append(name)
    except Unsupported as exc:
        record.update(status="partial" if vm.reads else "unsupported", error=str(exc), at=vm.at)
    except Problem as exc:
        record.update(status="failed", error=str(exc), at=vm.at)
    except Exception as exc:
        # pandas errors can contain data. Keep diagnostics structural.
        record.update(
            status="failed", error=f"{type(exc).__name__} · 请核对数据类型、列名与语法。", at=vm.at
        )
    finally:
        record["reads"] = sorted(vm.reads)
        if not real and record["status"] == "partial" and vm.last_table is not None:
            record["partial_preview"] = vm.preview(None)
        if vm.charts and not real:
            record["charts"] = vm.charts


def trusted_entry(snapshot, model, folder, record):
    from .runner import run

    require(record["expect"], "未识别到输出，无法验收。")
    root = folder / "reviewed"
    root.mkdir()
    target = contained(root, model.entry)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = snapshot.read(model.entry, 2 * MIB)
    if model.entry.lower().endswith(".ipynb"):
        # Discard stored outputs, metadata and rich content while retaining cell numbering.
        document = json.loads(raw.decode("utf-8-sig"))
        cells = [
            {"cell_type": "code", "source": c.get("source", "")}
            if c.get("cell_type") == "code"
            else {"cell_type": "markdown", "source": ""}
            for c in document["cells"]
        ]
        dump(target, {"cells": cells})
    else:
        with target.open("xb") as f:
            f.write(raw)
    ex = run(root, folder, model, record["expect"], 60, [])
    record["execution"] = ex
    record["status"] = "passed" if ex["passed"] else "failed"
    record["merge_rows"] = ex.get("merge_rows", [])
    record["checks"] = [
        {
            "name": c["name"],
            "passed": c["passed"],
            "rows": c.get("rows"),
            "width": c.get("column_count"),
        }
        for c in ex.get("checks", [])
        if c["name"] != "input coverage"
    ]
    if not ex["passed"]:
        record["error"] = ex.get("error", "输入或输出断言未通过。")
        record["at"] = f"{model.entry} " + (
            "cell " + str(ex["cell"]) if ex.get("cell") else str(ex.get("line", ""))
        )


def schema_key(paths, src):
    """Only share evidence for the same directory, lookup alternatives and CSV layout."""
    return (paths.parent, paths.lookups[src.path], src.delimiter, src.encoding, src.header)


def canonical_path(paths, key):
    choices = paths.lookups[key]
    return next((path for path in choices if path in paths.files), choices[0])


def share_columns(prepared):
    """Resolve compatible columns only for the same canonical CSV in this snapshot."""
    groups = {}
    for model, paths in prepared.values():
        if model.blocked:
            continue
        for key, source in model.sources.items():
            if source.header and not source.order and source.cols:
                groups.setdefault(canonical_path(paths, key), []).append((model, source))
    for name, items in groups.items():
        if len(items) < 2:
            continue
        all_cols = {}
        conflict = len({(s.encoding, s.delimiter) for _, s in items}) > 1
        for _, source in items:
            for field, col in source.cols.items():
                old = all_cols.get(field)
                if old and old.kind != col.kind and {old.kind, col.kind} != {"integer", "number"}:
                    conflict = True
                if not old or (old.kind == "number" and col.kind == "integer"):
                    all_cols[field] = col
        if conflict or len(all_cols) > 250:
            for model, _ in items:
                model.note(name, "共享表的字段或格式冲突，分开生成并等待复核。", blocking=False)
            continue
        for _model, source in items:
            for field, c in all_cols.items():
                if field not in source.cols:
                    source.cols[field] = copy.deepcopy(c)
                    source.cols[field].mark(name, "同一仓库路径下其他入口所需字段")


def prepare_entries(snap, entries, options):
    prepared = {}
    candidates = {}
    conflicts = set()
    if len(entries) < 2 or options["mode"] == "trusted" or options.get("hints"):
        return prepared, candidates
    for name, units in entries:
        paths = SnapshotPaths(name, snap.files, snap.modules.get(name))
        try:
            model = analyze_entry(units, name, {}, paths)
        except (
            Problem,
            ValueError,
            TypeError,
            IndexError,
            KeyError,
            AttributeError,
            OverflowError,
            RecursionError,
        ):
            # The per-entry path will provide a diagnostic without blocking its neighbors.
            continue
        prepared[name] = (model, paths)
        if model.blocked:
            continue
        for key, src in model.sources.items():
            if not src.header or src.order or locate(snap, name, key, paths)["state"] != "missing":
                continue
            signature = schema_key(paths, src)
            fields = candidates.setdefault(signature, {})
            for field, c in src.cols.items():
                kind = "" if any("fallback type" in ev["reason"] for ev in c.evidence) else c.kind
                prior = fields.get(field)
                if prior and kind and prior[0] and prior[0] != kind:
                    if {kind, prior[0]} <= {"integer", "number"}:
                        kind = "integer"
                    else:
                        conflicts.add(signature)
                if not prior or kind:
                    fields[field] = (kind, name)
    share_columns(prepared)
    return prepared, {k: v for k, v in candidates.items() if k not in conflicts and 0 < len(v) <= 250}


def process(snapshot, name, units, options, folder, record, prepared, candidates, targets=None):
    hints = options.get("hints", {})
    if name in prepared:
        model, paths = prepared[name]
    else:
        paths = (
            None
            if options["mode"] == "trusted"
            else SnapshotPaths(name, snapshot.files, snapshot.modules.get(name))
        )
        model = analyze_entry(units, name, hints, paths)
    shared = {}
    existing = {}
    headers = {}
    manifest = record["inputs"]
    for key, src in model.sources.items():
        item = manifest[key] = locate(snapshot, name, key, paths)
        if (
            paths
            and item["state"] == "missing"
            and not src.cols
            and schema_key(paths, src) in candidates
        ):
            shared[key] = candidates[schema_key(paths, src)]
        if item["state"] == "present":
            try:
                state, raw, names = inspect_table(snapshot.read(item["path"], 2 * MIB), src)
                item["state"] = state
                if raw is not None:
                    existing[key] = raw
                if names and not src.cols:
                    headers[key] = {col: {"type": "string"} for col in names}
            except (UnicodeError, csv.Error, Problem):
                item["state"] = "unusable"
    if headers or shared:
        model = analyze_entry(
            units, name, {**hints, "columns": {**hints.get("columns", {}), **headers}}, paths, shared
        )
    if headers:
        model.note(name, "只从已有表头取得列名，未指定的类型需复核。", blocking=False)
    if paths:
        for key, note in paths.notes.items():
            model.note(key, note, blocking=False)
    for key, src in model.sources.items():
        manifest[key]["columns"] = {c: col.kind for c, col in src.cols.items()}
        domains = {n: LABELS[col.domain] for n, col in src.cols.items() if col.domain}
        if domains:
            manifest[key]["domains"] = domains
    record.update(
        issues=model.issues,
        evidence=model.evidence(),
        schema=model.schema(),
        expect=hints.get("expect", model.default_expect()),
    )
    if model.blocked or any(s["state"] == "ambiguous" for s in manifest.values()):
        record.update(status="needs_input", error="输入或路径存在歧义，需人工确认。")
        return
    if options["mode"] == "scan":
        record["status"] = "scanned"
        return
    if options["synthetic"]:
        existing = {}
    rows, seed = options["rows"], options["seed"]
    frames = {}
    if set(model.sources) != set(existing):
        frames = synthesize(model, rows, seed)
        frames = {k: v for k, v in frames.items() if k not in existing}
        # Bound serialized output in addition to the generator's cell count.
        budget = 0
        for key, values in frames.items():
            budget += len(csv_bytes(model.sources[key], values))
            require(budget <= 12 * MIB, "样本超过 12 MiB，请减少 --rows。")
        save_samples(folder / "samples", model, frames)
        (folder / "samples" / "SYNTHETIC.md").write_text(
            f"模拟测试数据 · {rows} 行 / 表 · Seed {seed}。仅用于测试，不代表真实结论。请按文本查看来自外部项目的字段和值。\n",
            encoding="utf8",
        )
    record["generated"] = sorted(frames)
    record["existing"] = sorted(existing)
    record["coverage"] = [
        {
            "file": f["file"],
            "column": f["column"],
            "op": f["op"],
            "matched": sum(accepts(v, f) for v in frames[f["file"]][f["column"]]),
            "total": rows,
        }
        for f in model.filters
        if f["file"] in frames
    ]
    if options["mode"] == "generate":
        record["status"] = "generated"
        return
    if options["mode"] == "trusted":
        trusted_entry(snapshot, model, folder, record)
        return
    if targets is not None:
        from .audit import Target

        targets.append(Target(model, units, paths, record["expect"]))
    record["aligned"] = align_keys(model, frames, existing)
    buffers = {**existing, **{k: csv_bytes(model.sources[k], v) for k, v in frames.items()}}
    execute(model, units, buffers, record["expect"], folder, record, bool(existing), paths)


def evaluate(data, options, folder, base_data=b"", checkpoint=None):
    snap = Snapshot(data)
    if options["mode"] == "trusted":
        require(
            snap.commit
            and snap.commit == options.get("commit")
            and options.get("entry")
            and options.get("synthetic"),
            "快照与确认过的提交不符，已阻止执行。",
        )
    info, entries = snap.discover(options.get("entry"), options["limit"])
    report = {"snapshot_sha256": snap.digest, "commit": snap.commit, "inventory": info, "entries": []}
    checkpoint = Path(checkpoint) if checkpoint else None

    def save_checkpoint(completed, stage):
        if checkpoint is None:
            return
        try:
            _write_checkpoint(checkpoint, report, completed, len(entries), stage)
        except (OSError, TypeError, ValueError, RecursionError, Problem) as exc:
            report["checkpoint_warning"] = f"{type(exc).__name__} · 未能保存中间进度。"

    save_checkpoint(0, "prepare")
    prepared, candidates = prepare_entries(snap, entries, options)
    targets = [] if options.get("audit") and options["mode"] == "replay" else None
    for i, (name, units) in enumerate(entries, 1):
        sub = folder / f"case-{i:02d}"
        sub.mkdir()
        record = {"entry": name, "dir": sub.name, "status": "error", "inputs": {}, "generated": []}
        report["entries"].append(record)
        try:
            process(snap, name, units, options, sub, record, prepared, candidates, targets)
        except Problem as exc:
            record.update(status="needs_input", error=str(exc))
        except (
            OSError,
            UnicodeError,
            ValueError,
            KeyError,
            AttributeError,
            IndexError,
            TypeError,
            OverflowError,
            RecursionError,
            csv.Error,
            zipfile.BadZipFile,
        ) as exc:
            record.update(status="error", error=f"{type(exc).__name__} · 无法处理此入口。")
        dump(sub / "report.json", record)
        if record.get("schema"):
            ai_handoff(sub, record, record["schema"])
        save_checkpoint(i, "audit" if targets is not None and i == len(entries) else "entries")
    if targets is not None:
        try:
            from .audit import audit

            report["audit"] = audit(snap, targets, options, folder, base_data)
        except Exception as exc:
            report["audit"] = {
                "status": "unverified",
                "reason": f"{type(exc).__name__} · 未能完成数值对照。",
                "comparisons": [],
                "findings": [],
            }
    return report


def worker():
    import sys
    from pathlib import Path

    opts = json.loads(sys.stdin.buffer.readline(1_000_001))
    try:
        base_size = opts.get("base_size", 0)
        require(0 <= base_size <= 40 * MIB, "旧版快照大小无效。")
        data = sys.stdin.buffer.read(40 * MIB + 1 + base_size)
        split = len(data) - base_size
        report = evaluate(
            data[:split],
            opts,
            Path.cwd(),
            data[split:],
            checkpoint=Path("checkpoint.json"),
        )
    except Problem as exc:
        report = {"error": str(exc)}
    except Exception as exc:
        report = {"error": f"无法解析仓库快照（{type(exc).__name__}）。"}
    dump(Path("analysis.json"), report)
