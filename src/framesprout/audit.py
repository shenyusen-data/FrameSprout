"""Repository-level synthetic probes. No modules from the snapshot are imported."""

from __future__ import annotations

import ast
import time
from dataclasses import dataclass
from itertools import islice

from .generate import synthesize
from .model import Problem, require
from .probe_replay import observe
from .regression import environment_info, ordered_changes
from .repo_engine import (
    MAX_AUDIT_FINDINGS,
    analyze_entry,
    canonical_path,
    prepare_entries,
    write_audit_progress,
)
from .scenarios import buffers, cases, fingerprints, input_id, prefix, save_bytes
from .snapshot import Snapshot
from .snapshot_paths import SnapshotPaths
from .values import compare_tables


@dataclass
class Target:
    model: object
    units: list
    paths: SnapshotPaths
    expect: list

    @property
    def name(self):
        return self.model.entry

    def locations(self):
        return {canonical_path(self.paths, k): k for k in self.model.sources}

    def for_peer(self, peer, data):
        src = self.locations()
        return {key: data[src[path]] for path, key in peer.locations().items()}

    def supports_order(self):
        for _, text in self.units:
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for item in ast.walk(tree):
                if isinstance(item, ast.Call) and getattr(item.func, "attr", None) in (
                    "nlargest",
                    "nsmallest",
                    "rank",
                    "sort_values",
                    "sort_index",
                ):
                    return True
        return False


def check_pair(left, right):
    a, b = left.locations(), right.locations()
    require(
        a
        and set(a) == set(b)
        and len(a) == len(left.model.sources)
        and len(b) == len(right.model.sources),
        "两边读取的 CSV 路径不一致。",
    )
    for loc, x in a.items():
        s, t = left.model.sources[x], right.model.sources[b[loc]]
        require(
            (s.header, s.encoding, s.delimiter, s.order)
            == (t.header, t.encoding, t.delimiter, t.order),
            "两侧输入格式不一致。",
        )
        require(set(s.cols) == set(t.cols), "两侧需要的列不同，请先核对输入结构。")
        for k, col in s.cols.items():
            kinds = {col.kind, t.cols[k].kind}
            require(len(kinds) == 1 or kinds == {"integer", "number"}, "同名输入列的类型不兼容。")


def make_frames(target, options):
    model = target.model
    require(
        sum(len(s.cols) for s in model.sources.values()) * options["rows"] <= 30000,
        "样例过大，请减少行数后再做数值检查。",
    )
    require(len(target.locations()) == len(model.sources), "同名 CSV 路径有歧义。")
    return synthesize(model, options["rows"], options["seed"])


def safe_reason(exc):
    return str(exc) if isinstance(exc, Problem) else f"{type(exc).__name__} · 本次对照未验证。"


def total(table):
    cols = [i for i, k in enumerate(table["columns"]) if k not in table["keys"]]
    if len(cols) != 1:
        return None
    values = [r[cols[0]] for r in table["rows"]]
    if not values:
        return None
    if all(type(v) in (int, float) for v in values):
        return round(sum(values), 10)
    return None


def delta(x, y, atol=0):
    diff = compare_tables(x, y, atol)
    if diff["status"] != "different":
        return diff
    if total(x) is not None and total(y) is not None:
        diff.update(before_total=total(x), after_total=total(y))
    return diff


def compare_observations(x, y, role):
    """Compare every aligned full output and grouped metric available on both sides."""
    pairs = {}
    notes = []

    def add(label, left, right):
        if label in pairs:
            label = ("指标 · " if label.startswith("指标 · ") else "输出 · ") + label
            while label in pairs:
                label = "对照 · " + label
        pairs[label] = (left, right)

    left_out, right_out = set(x.outputs), set(y.outputs)
    for key in sorted(left_out & right_out):
        add(key, x.outputs[key], y.outputs[key])
    if left_out != right_out:
        only_left = sorted(left_out - right_out)
        only_right = sorted(right_out - left_out)
        parts = []
        if only_left:
            parts.append("仅对照侧有 " + ", ".join(only_left[:3]))
        if only_right:
            parts.append("仅当前侧有 " + ", ".join(only_right[:3]))
        notes.append("完整输出集合不同（" + "；".join(parts) + "）")
    elif not left_out:
        stop = x.stop or y.stop
        notes.append("两侧都没有完整输出" + (f"（{stop}）" if stop else "。"))
    left_metrics, right_metrics = set(x.metrics), set(y.metrics)
    for key in sorted(left_metrics & right_metrics):
        add(key, x.metrics[key]["table"], y.metrics[key]["table"])
    if left_metrics != right_metrics:
        only_left = len(left_metrics - right_metrics)
        only_right = len(right_metrics - left_metrics)
        notes.append(f"分组指标集合不同（仅对照侧 {only_left} 项，仅当前侧 {only_right} 项）")
    if not pairs:
        return {}, notes[0] if notes else "没有可一一对应的完整输出或分组指标。"
    return {k: delta(a, b) for k, (a, b) in pairs.items()}, "；".join(notes[:3])


def previous_targets(base, options, names):
    settings = {**options, "mode": "replay"}
    _, entries = base.discover(options.get("entry"), options["limit"])
    prepared, _ = prepare_entries(base, entries, settings)
    for name, units in entries:
        if name not in names:
            continue
        try:
            if name in prepared:
                model, paths = prepared[name]
            else:
                paths = SnapshotPaths(name, base.files, base.modules.get(name))
                model = analyze_entry(units, name, settings.get("hints", {}), paths)
            if not model.blocked:
                yield Target(
                    model, units, paths, settings.get("hints", {}).get("expect", model.default_expect())
                )
        except Exception:
            continue


class Audit:
    def __init__(self, folder, options):
        self.folder = folder
        self.options = options
        self.end = time.monotonic() + 30
        self.attempts = 0
        self.stored = 0
        self.findings = []
        self.comparisons = []
        self.checks = []
        self.controls = {}

    def run(self, t, data, ordered=False):
        require(
            self.attempts < 360 and time.monotonic() < self.end,
            "达到数值探测预算，请用 --entry 单独检查。",
        )
        self.attempts += 1
        return observe(t, data, ordered)

    def evidence(self, item, data, control=None):
        require(len(self.findings) < MAX_AUDIT_FINDINGS, "达到证据数量上限。")
        size = sum(map(len, data.values())) + sum(map(len, (control or {}).values()))
        require(self.stored + size <= 8_000_000, "达到证据字节上限。")
        sub = f"evidence/{len(self.findings) + 1:02d}"
        item.update(dir=sub, sha256=fingerprints(data))
        save_bytes(self.folder / sub / "samples", data)
        if control is not None:
            item["control_sha256"] = fingerprints(control)
            save_bytes(self.folder / sub / "control", control)
        self.stored += size
        self.findings.append(item)
        write_audit_progress(self.folder, len(self.findings))

    @staticmethod
    def risk(before, after, change):
        if before.stop or after.stop:
            return None
        for a, b in zip(before.effects, after.effects, strict=False):
            if (a["op"], a["at"]) != (b["op"], b["at"]):
                continue
            difference = b["rows"] - a["rows"]
            if a["op"] == "merge" and change.kind == "duplicate" and difference > 0:
                label = "重复一行后，合并结果增加"
            elif a["op"] == "merge" and change.kind == "unmatched" and difference < 0:
                label = "关联键无法匹配，合并结果减少"
            elif (
                a["op"] == "groupby"
                and change.kind == "null"
                and b["before"] - b["rows"] > a["before"] - a["rows"]
            ):
                label = "分组时有空键记录未计入"
            else:
                continue
            diffs, reason = compare_observations(before, after, "version")
            if reason:
                continue
            for metric, diff in diffs.items():
                if diff["status"] == "different":
                    return {
                        "label": label,
                        "metric": metric,
                        "at": a["at"],
                        "before_step": a["rows"],
                        "after_step": b["rows"],
                        "diff": diff,
                    }
        return None

    def risk_evidence(self, t, frames, change, full):
        for count in dict.fromkeys((1, 2, self.options["rows"])):
            reduced = prefix(frames, count)
            a = buffers(t.model, reduced)
            b = buffers(t.model, change.apply(reduced))
            small = self.risk(self.run(t, a), self.run(t, b), change)
            if not small or any(small[k] != full[k] for k in ("label", "at", "metric")):
                continue
            if self.risk(self.run(t, a), self.run(t, b), change) != small:
                continue
            self.evidence(
                {
                    "role": "current",
                    "status": "review",
                    "entry": t.name,
                    "change": change.details(),
                    "full": full,
                    "small": small,
                    "baseline_rows": count,
                },
                b,
                a,
            )
            return True
        return False

    def current(self, t):
        row = {"entry": t.name, "status": "unverified", "probes": [], "changed": 0, "unchanged": 0}
        self.checks.append(row)
        frames = make_frames(t, self.options)
        raw = buffers(t.model, frames)
        normal = self.run(t, raw)
        row.update(
            sha256=fingerprints(raw),
            reads=normal.reads,
            effects=normal.effects,
            metrics=sorted(normal.metrics),
            outputs=sorted(normal.outputs),
        )
        if normal.stop:
            row.update(reason=normal.stop, at=normal.at)
        if not normal.metrics and not normal.outputs:
            row.setdefault("reason", "未取得可比较的数值输出。")
            return
        self.controls[t.name] = normal
        if normal.stop:
            return
        again = self.run(t, raw)
        if again != normal:
            row.update(reason="相同输入的两次结果不同，未生成结论。")
            self.controls.pop(t.name, None)
            return
        kinds = set()
        for change in ordered_changes(t.model, frames, 14)[1:]:
            data = buffers(t.model, change.apply(frames))
            check = self.run(t, data)
            probe = {"change": change.details(), "input_id": input_id(data)}
            row["probes"].append(probe)
            if check.stop:
                probe.update(status="unverified", reason=check.stop, at=check.at)
                continue
            diffs, reason = compare_observations(normal, check, "version")
            if reason or any(d["status"] == "unverified" for d in diffs.values()):
                changed = {
                    k: {**d, "changes": d.get("changes", [])[:3]}
                    for k, d in diffs.items()
                    if d["status"] == "different"
                }
                if not changed:
                    probe.update(status="unverified", reason=reason or "输出不能逐项对齐。")
                    continue
                probe.update(
                    status="changed", reason=reason, effects=check.effects[:8], differences=changed
                )
            else:
                changed = {
                    k: {**d, "changes": d.get("changes", [])[:3]}
                    for k, d in diffs.items()
                    if d["status"] == "different"
                }
                probe.update(
                    status="changed" if changed else "same",
                    effects=check.effects[:8],
                    differences=changed,
                )
            if changed and change.kind not in kinds:
                risk = self.risk(normal, check, change)
                if risk:
                    if self.risk_evidence(t, frames, change, risk):
                        kinds.add(change.kind)
                        probe["evidence"] = self.findings[-1]["dir"]
                    else:
                        probe.update(status="unverified", reason="无法稳定复现同一差异。")
        row["changed"] = sum(c["status"] == "changed" for c in row["probes"])
        row["unchanged"] = sum(c["status"] == "same" for c in row["probes"])
        if row["probes"] and all(c["status"] != "unverified" for c in row["probes"]):
            row["status"] = "changed" if row["changed"] else "checked"
        elif any(c["status"] != "unverified" for c in row["probes"]):
            row["status"] = "partial"

    def pair_result(self, left, right, raw, role, ordered):
        a = self.run(left, raw, ordered)
        b = self.run(right, left.for_peer(right, raw), ordered)
        diffs, reason = compare_observations(a, b, role)
        return a, b, diffs, reason

    @staticmethod
    def details(a, b, metric, diff):
        result = {
            "metric": metric,
            "diff": diff,
            "at": a.metrics.get(metric, {}).get("at", a.at),
            "other_at": b.metrics.get(metric, {}).get("at", b.at),
        }
        for key, obs in (("left", a), ("right", b)):
            result[key + "_steps"] = [
                s for s in obs.effects if s.get("before", s["rows"]) != s["rows"] or s["op"] == "merge"
            ][:8]
            if obs.stop:
                result[key + "_stop"] = obs.stop
        return result

    def pair(self, left, right, role):
        row = {
            "role": role,
            "left": left.name,
            "right": right.name,
            "status": "unverified",
            "tested": 0,
            "unverified": 0,
            "evidence": [],
        }
        self.comparisons.append(row)
        try:
            check_pair(left, right)
            frames = make_frames(left, self.options)
            ordered = role == "version" and (left.supports_order() or right.supports_order())
            row["ordered"] = ordered
            base = buffers(left.model, frames)
            row["shared_inputs"] = fingerprints(base)
            row["compares"] = ["outputs", "metrics"]
            matched = set()
            for change in islice(cases(left.model, frames, extra_filters=right.model.filters), 32):
                raw = buffers(left.model, change.apply(frames))
                a, b, diffs, reason = self.pair_result(left, right, raw, role, ordered)
                repeat = None
                reductions = {}
                if not diffs:
                    row["unverified"] += 1
                    row.setdefault("reason", reason or "分组或输出结构不同。")
                    if change.kind == "normal":
                        return
                    continue
                if change.kind == "normal":
                    row["metrics"] = sorted(diffs)
                    notes = [s for s in (a.stop, b.stop) if s]
                    if reason:
                        notes.append(reason)
                    row["scope_notes"] = list(dict.fromkeys(notes))
                    repeat = self.pair_result(left, right, raw, role, ordered)
                    if (a, b, diffs, reason) != repeat:
                        row["reason"] = "重复运行结果不一致。"
                        return
                incompatible = {k: d for k, d in diffs.items() if d["status"] == "unverified"}
                if reason or incompatible:
                    row["unverified"] += 1
                    row.setdefault("reason", reason or "部分分组或输出结构不兼容。")
                if len(incompatible) == len(diffs):
                    if change.kind == "normal":
                        return
                    continue
                row["tested"] += 1
                for metric, diff in diffs.items():
                    if diff["status"] != "different" or (metric, change.kind, change.column) in matched:
                        continue
                    full = self.details(a, b, metric, diff)
                    if repeat is None:
                        repeat = self.pair_result(left, right, raw, role, ordered)
                    if repeat[2].get(metric) != diff:
                        row["unverified"] += 1
                        row["reason"] = "同一输入的差异无法重现。"
                        continue
                    small_data, small = raw, full
                    count = self.options["rows"]
                    for n in [2] if role == "shared" else [1, 2]:
                        if n >= count:
                            continue
                        cached = reductions.get(n)
                        if cached is None:
                            reduced = buffers(left.model, change.apply(prefix(frames, n)))
                            primary = self.pair_result(left, right, reduced, role, ordered)
                            cached = reductions[n] = [reduced, primary, None]
                        reduced, primary, repeated = cached
                        sx, sy, ds, _ = primary
                        d = ds.get(metric)
                        if not d or d["status"] != "different" or not same_symptom(diff, d, metric):
                            continue
                        if repeated is None:
                            repeated = cached[2] = self.pair_result(left, right, reduced, role, ordered)
                        if repeated[2].get(metric) != d:
                            continue
                        small_data, small, count = reduced, self.details(sx, sy, metric, d), n
                        break
                    self.evidence(
                        {
                            "role": role,
                            "status": "review",
                            "entry": left.name,
                            "other": right.name,
                            "change": change.details(),
                            "full": full,
                            "small": small,
                            "baseline_rows": count,
                            "full_input_id": input_id(raw),
                        },
                        small_data,
                    )
                    row["evidence"].append(self.findings[-1]["dir"])
                    matched.add((metric, change.kind, change.column))
                    if len(matched) >= 4:
                        row["status"] = "different"
                        row["limited"] = True
                        return
            if row["evidence"]:
                row["status"] = "different"
            elif row["tested"] and not row["unverified"]:
                row["status"] = "same"
        except Exception as exc:
            row.update(status="different" if row["evidence"] else "unverified", reason=safe_reason(exc))
            row["unverified"] += 1


def same_symptom(full, small, metric):
    def signature(change):
        a, b = change["before"], change["after"]
        numeric = type(a) in (int, float) and type(b) in (int, float)
        direction = (a > b) - (a < b) if numeric else None
        # In a count table a missing group represents a zero count. A single
        # remaining record can therefore move the difference to a missing key.
        if metric.startswith("value_counts · ") and numeric:
            return change["key"], direction
        return change["kind"], change.get("column"), change["key"], direction

    return any(signature(x) == signature(y) for x in full["changes"] for y in small["changes"])


def audit(snapshot, targets, options, folder, base_data):
    history = {"status": "unavailable", "reason": "没有指定旧版，当前为离线或仅检查本版。"}
    if not base_data and options.get("history_repo") and targets:
        from .history import find_base

        history, base_data = find_base(
            options["history_repo"], snapshot.commit, [(t.name, t.units) for t in targets]
        )
    worker = Audit(folder, options)
    for t in targets:
        try:
            worker.current(t)
        except Exception as exc:
            worker.checks[-1].update(status="unverified", reason=safe_reason(exc))
    for i, x in enumerate(targets):
        for y in targets[i + 1 :]:
            if x.name not in worker.controls or y.name not in worker.controls:
                continue
            if set(x.locations()) != set(y.locations()):
                continue
            if not (worker.controls[x.name].metrics.keys() & worker.controls[y.name].metrics.keys()):
                continue
            worker.pair(x, y, "shared")
    if base_data:
        try:
            base = Snapshot(base_data)
            if options.get("base_ref") and len(options["base_ref"]) == 40:
                require(base.commit == options["base_ref"].lower(), "对照快照提交号不匹配。")
            if history["status"] != "selected":
                history = {
                    "status": "selected",
                    "method": "explicit",
                    "reason": "作者指定的对照版本。",
                    "base": base.commit or base.digest,
                }
            history["snapshot_sha256"] = base.digest
            now = {t.name: t for t in targets}
            older = {t.name: t for t in previous_targets(base, options, now)}
            for name, target in now.items():
                if name in older:
                    worker.pair(older[name], target, "version")
                else:
                    worker.comparisons.append(
                        {
                            "role": "version",
                            "left": name,
                            "right": name,
                            "status": "unverified",
                            "tested": 0,
                            "reason": "旧版范围内找不到可用的同名入口。",
                        }
                    )
        except Exception as exc:
            history.update(status="unavailable", reason=safe_reason(exc))
    complete = (
        bool(worker.checks)
        and all(c["status"] in ("checked", "changed") for c in worker.checks)
        and all(c["status"] == "same" for c in worker.comparisons)
    )
    if worker.findings:
        status = "review"
    elif complete and any(c.get("changed") for c in worker.checks):
        status = "changed"
    elif complete:
        status = "checked"
    else:
        status = "unverified"
    return {
        "mode": "synthetic_replay",
        "environment": environment_info(),
        "status": status,
        "history": history,
        "attempts": worker.attempts,
        "checks": worker.checks,
        "comparisons": worker.comparisons,
        "findings": worker.findings,
        "changes": sum(c.get("changed", 0) for c in worker.checks),
    }
