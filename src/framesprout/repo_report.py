"""Offline, script-free repository view."""

from pathlib import Path
from urllib.parse import quote

from .charts import svg
from .model import Problem, relpath
from .report import e

STATUS = {
    "scanned": "已分析",
    "generated": "已生成",
    "replayed": "回放通过",
    "passed": "真实执行通过",
    "partial": "部分完成",
    "failed": "结果未通过",
    "needs_input": "需要复核",
    "error": "处理失败",
    "timeout": "分析超时",
    "cancelled": "分析已取消",
    "no_entry": "未找到入口",
    "unsupported": "超出回放范围",
}
STATES = {
    "missing": "缺失",
    "present": "已有",
    "large": "超过读取上限",
    "empty": "空表",
    "lfs": "LFS 占位",
    "unusable": "格式不支持",
    "ambiguous": "路径有歧义",
}
AUDIT_STATUS = {
    "review": ("待复核", "pending"),
    "changed": ("观察到数值变化", "pending"),
    "checked": ("本轮未见差异", "good"),
    "unverified": ("未完成", "pending"),
}
AUDIT_ROLES = {
    "current": "同版合成输入变化",
    "shared": "同仓库多入口对照",
    "version": "两版代码对照",
}
CHANGE_KINDS = {
    "normal": "正常输入",
    "duplicate": "重复记录",
    "null": "空值",
    "unmatched": "无法关联",
    "boundary": "筛选边界",
    "near": "边界附近",
    "outlier": "范围外的值",
    "reviewed": "指定样例",
}
DIFF_KINDS = {
    "value": "数值变化",
    "added": "新增分组",
    "missing": "缺少分组",
    "multiplicity": "重复次数变化",
}


def tag(status):
    cls = (
        "good"
        if status in ("replayed", "passed")
        else "stop"
        if status in ("error", "failed")
        else "pending"
    )
    return f'<span class="tag {cls}">{STATUS[status]}</span>'


def card(row):
    sub = row["dir"]
    status = row["status"]
    out = [f"<section><h2>{e(row['entry'])} {tag(status)}</h2>"]
    if row.get("error"):
        out.append(f'<p class="message">{e(row.get("at", ""))} {e(row["error"])}</p>')
    for item in row.get("checks", []):
        shape = f"{item['rows']} 行 · {item['width']} 列" if item["rows"] is not None else "未产生结果"
        label = "显示结果" if item["name"] == "@display" else item["name"]
        state = "通过" if item["passed"] else "未通过"
        out.append(f'<p class="check"><b>{state}　{e(label)}</b>　{shape}</p>')
    preview = row.get("preview") or row.get("partial_preview")
    if preview and preview["columns"]:
        out.append('<div class="scroll"><table><thead><tr>')
        out.extend(f"<th>{e(name)}</th>" for name in preview["columns"])
        out.append("</tr></thead><tbody>")
        for data in preview["rows"]:
            out.append("<tr>" + "".join(f"<td>{e(cell)}</td>" for cell in data) + "</tr>")
        label = "暂停时的中间表 · 尚未通过验收" if row.get("partial_preview") else "模拟结果预览"
        out.append(f'</tbody></table></div><p class="caption">{label} · 最多 5 行、8 列</p>')
    if row.get("learning"):
        out.append("<details open><summary>模拟数据建模 · 不代表真实预测能力</summary><ul>")
        for step in row["learning"]:
            if step["op"] == "train_test_split":
                msg = f"训练 {step['train']} 行，测试 {step['test']} 行，种子 {step['seed']}"
            elif step["op"].endswith(".fit"):
                msg = f"使用 {step['rows']} 行、{step['width']} 个特征训练 {step['trees']} 棵树，种子 {step['seed']}，限单任务"
            else:
                msg = f"对 {step['rows']} 行样本进行预测"
            out.append(f"<li>{e(step['op'])}　{msg}</li>")
        out.append("</ul></details>")
    for name in row.get("predictions", []):
        out.append(
            f'<p><a download href="{sub}/model/{quote(name)}">下载全部模拟预测值 ↓</a>　按样本顺序由 FrameSprout 导出</p>'
        )
    if row.get("charts"):
        out.append("<details open><summary>内置绘图 · 仅基于模拟数据</summary>")
        out.extend(svg(chart) for chart in row["charts"])
        out.append("</details>")
    if row.get("merge_rows"):
        out.append("<p>合并行数　" + " → ".join(str(n) for n in row["merge_rows"]) + "</p>")
    if row["inputs"]:
        out.append(
            '<div class="scroll"><table><tr><th>输入 CSV</th><th>仓库内状态</th><th>本次使用</th><th>来源字段</th></tr>'
        )
        for name, src in row["inputs"].items():
            state = STATES[src["state"]]
            path = e(src.get("path", name))
            if src.get("options"):
                path = e(" / ".join(src["options"]))
            action = "未加载"
            if name in row["generated"]:
                action = f'<a download href="{sub}/samples/{quote(name)}">模拟样本 ↓</a>'
            elif name in row.get("existing", []):
                action = "已有表 · 仅内存" if name in row.get("reads", []) else "已有表 · 已识别"
            fields = " · ".join(e(c) for c in src.get("columns", {})) or "待确认"
            out.append(
                f'<tr><td>{path}</td><td>{state}</td><td>{action}</td><td class="fields">{fields}</td></tr>'
            )
        out.append("</table></div>")
        rules = [
            (name, col, why)
            for name in row["generated"]
            for col, why in row["inputs"][name].get("domains", {}).items()
        ]
        if rules:
            out.append("<details><summary>模拟字段规则 · 请核对业务含义</summary><ul>")
            for name, col, why in rules:
                out.append(f"<li>{e(name)} · <b>{e(col)}</b>　{e(why)}</li>")
            out.append("</ul></details>")
    for name in row.get("exports", []):
        out.append(
            f'<p><a download href="{sub}/outputs/{quote(name)}">下载回放输出　{e(name)} ↓</a></p>'
        )
    if row.get("aligned"):
        out.append("<p>关联时临时使用已有表的键。下载样本保留虚构键，未保存原表键值。</p>")
    if row.get("existing"):
        out.append("<p>已有表只在内存中处理，含已有数据的结果不导出。</p>")
    if row.get("omitted"):
        out.append("<details><summary>未执行的准备操作</summary><ul>")
        for item in row["omitted"]:
            out.append(f"<li>{e(item['at'])}　{e(item['op'])}</li>")
        out.append("</ul></details>")
    if row.get("skipped_imports"):
        out.append(
            "<p>未加载的模块　" + "、".join(e(i["module"]) for i in row["skipped_imports"]) + "</p>"
        )
    if row.get("coverage"):
        out.append("<details><summary>模拟输入的单项筛选命中数</summary><ul>")
        for c in row["coverage"]:
            out.append(f"<li>{e(c['file'])} · {e(c['column'])}　{c['matched']} / {c['total']} 行</li>")
        out.append("</ul></details>")
    if row.get("trace"):
        out.append(
            '<details><summary>逐步查看计算过程</summary><div class="scroll"><table><tr><th>代码位置</th><th>操作</th><th>行数</th><th>列数</th></tr>'
        )
        for ev in row["trace"]:
            out.append(
                f"<tr><td>{e(ev['at'])}</td><td>{e(ev['op'])}</td><td>{ev['rows']}</td><td>{ev['width']}</td></tr>"
            )
        out.append("</table></div></details>")
    if row.get("evidence"):
        out.append("<details><summary>输入类型与推断依据</summary><ul>")
        for name, cols in row["evidence"].items():
            for col, why in cols.items():
                where = " · ".join(e(w["at"]) + " " + e(w["reason"]) for w in why[:8])
                kind = row["inputs"].get(name, {}).get("columns", {}).get(col, "?")
                out.append(f"<li><b>{e(name)} · {e(col)} ({e(kind)})</b>　{where}</li>")
        out.append("</ul></details>")
    issues = row.get("issues", [])
    if issues:
        flag = " open" if any(i["level"] == "error" for i in issues) else ""
        out.append(f"<details{flag}><summary>复核提示 · {len(issues)}</summary><ul>")
        for i in issues:
            out.append(f"<li>{e(i['at'])}　{e(i['message'])}</li>")
        out.append("</ul></details>")
    out.append(f'<p class="links"><a href="{sub}/report.json">入口记录</a>')
    if row.get("schema"):
        out.append(
            f'　<a href="{sub}/hints.example.json" download>配置草稿</a>　<a href="{sub}/AI-REVIEW.md" download>可选 AI 复核</a>'
        )
    out.append("</p></section>")
    return "".join(out)


def _safe_dict(value):
    return value if isinstance(value, dict) else {}


def _safe_list(value):
    return value if isinstance(value, list) else []


def _audit_tag(status):
    label, tone = AUDIT_STATUS.get(status, (str(status or "状态未知"), "pending"))
    return f'<span class="tag {tone}">{e(label)}</span>'


def _display_value(value):
    if value is None:
        return "空值"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return format(value, ".12g")
    return str(value)


def _download_links(base, hashes):
    links = []
    for name in sorted(_safe_dict(hashes)):
        try:
            relative = quote(relpath(base) + "/" + relpath(name, (".csv",)), safe="/")
        except Problem:
            # Dropping ".." would create a valid-looking link to a different file.
            continue
        links.append(f'<a download href="{relative}">{e(name)}</a>')
    return "　".join(links) or '<span class="muted">未保存样例文件</span>'


def _audit_change(change):
    change = _safe_dict(change)
    kind = str(change.get("kind", ""))
    parts = [CHANGE_KINDS.get(kind, kind or "输入变化")]
    if change.get("file"):
        where = str(change["file"]) + " 第 1 行"
        if change.get("column"):
            where += " · " + str(change["column"])
        parts.append(where)
    if change.get("value") is not None:
        parts.append("=" + _display_value(change["value"]))
    if change.get("at"):
        parts.append("位置 " + str(change["at"]))
    return "　".join(parts)


def _audit_diff(diff, title):
    diff = _safe_dict(diff)
    status = str(diff.get("status", ""))
    if status == "unverified":
        return f"<p><b>{e(title)}</b>　{e(diff.get('reason', '结构不兼容'))}</p>"
    if status == "same":
        return f"<p><b>{e(title)}</b>　本次数值一致。</p>"
    pieces = [f"<b>{e(title)}</b>"]
    if "before_rows" in diff or "after_rows" in diff:
        pieces.append(f"行数 {e(diff.get('before_rows', '?'))} → {e(diff.get('after_rows', '?'))}")
    if "before_total" in diff and "after_total" in diff:
        pieces.append(
            f"合计 {e(_display_value(diff['before_total']))} → {e(_display_value(diff['after_total']))}"
        )
    if diff.get("count"):
        pieces.append(f"{e(diff['count'])} 处差异")
    out = ['<div class="audit-diff"><p>' + "　".join(pieces) + "</p>"]
    rows = []
    for change in _safe_list(diff.get("changes"))[:6]:
        change = _safe_dict(change)
        key = change.get("key")
        group = (
            " · ".join(f"{k}={_display_value(v)}" for k, v in key.items())
            if isinstance(key, dict)
            else "全部"
        )
        kind = str(change.get("kind", ""))
        if kind in ("value", "schema"):
            field = "输出列" if kind == "schema" else str(change.get("column", ""))
            before = _display_value(change.get("before"))
            after = _display_value(change.get("after"))
        elif kind in ("added", "missing", "multiplicity"):
            field = DIFF_KINDS[kind] + " · 行数"
            before = _display_value(change.get("before"))
            after = _display_value(change.get("after"))
        else:
            field, before, after = kind or "变化", "", ""
        rows.append(
            f"<tr><td>{e(group)}</td><td>{e(field)}</td><td>{e(before)}</td><td>{e(after)}</td></tr>"
        )
    if rows:
        out.append(
            '<div class="scroll"><table><thead><tr><th>分组</th><th>变化项</th>'
            "<th>对照</th><th>当前</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        )
        try:
            total = int(diff.get("count", 0) or 0)
        except (TypeError, ValueError):
            total = 0
        if total > len(rows):
            out.append(f'<p class="caption">共 {e(diff["count"])} 处，仅列出前 {len(rows)} 处。</p>')
    out.append("</div>")
    return "".join(out)


def _audit_steps(details, side, label):
    steps = _safe_list(_safe_dict(details).get(side + "_steps"))
    if not steps:
        return ""
    shown = []
    for step in steps[:8]:
        step = _safe_dict(step)
        at = e(step.get("at", ""))
        op = e(step.get("op", ""))
        if "before" in step:
            shown.append(f"{at} {op}：{e(step['before'])} → {e(step.get('rows', '?'))} 行")
        else:
            shown.append(f"{at} {op}：{e(step.get('rows', '?'))} 行")
    return f"<p><b>{e(label)}</b>　" + "；".join(shown) + "</p>"


def audit_section(audit):
    if not isinstance(audit, dict):
        return ""
    status = str(audit.get("status", "unverified"))
    findings = [item for item in _safe_list(audit.get("findings")) if isinstance(item, dict)]
    comparisons = [item for item in _safe_list(audit.get("comparisons")) if isinstance(item, dict)]
    checks = [item for item in _safe_list(audit.get("checks")) if isinstance(item, dict)]
    history = _safe_dict(audit.get("history"))
    try:
        observed_changes = int(audit.get("changes", 0) or 0)
    except (TypeError, ValueError):
        observed_changes = 0
    if not observed_changes:
        for check in checks:
            try:
                observed_changes += int(check.get("changed", 0) or 0)
            except (TypeError, ValueError):
                pass
    out = [
        '<section class="audit"><h2>数值对照与待复核线索 ' + _audit_tag(status) + "</h2>",
        '<p class="notice">以下是根据模拟输入得到的“待复核”线索，不是对真实数据或作者意图的定论。'
        "受限回放不会执行仓库 Python。完整输出与图前分组指标按版本比较；模型训练、任意库和"
        "不支持的图后操作不在本轮对照范围。</p>",
    ]
    metrics = (
        f'<div class="audit-metrics"><span>探测尝试 <b>{e(audit.get("attempts", 0))}</b></span>'
        f"<span>当前入口 {len(checks)}</span>"
        f"<span>对照记录 {len(comparisons)}</span>"
        f"<span>待复核线索 {len(findings)}</span>"
        f"<span>数值变化扰动 {observed_changes}</span></div>"
    )
    out.append(metrics)
    if history:
        history_status = str(history.get("status", ""))
        label = {
            "selected": "已选定对照版本",
            "unavailable": "未取得历史对照",
        }.get(history_status, history_status or "历史对照")
        parts = [f"<b>历史对照</b>　{e(label)}"]
        if history.get("method"):
            parts.append("方式 " + e(history["method"]))
        if history.get("entry"):
            parts.append("入口 " + e(history["entry"]))
        if history.get("base"):
            parts.append("旧版 " + e(str(history["base"])[:12]))
        if history.get("reason"):
            parts.append(e(history["reason"]))
        out.append("<p>" + "　·　".join(parts) + "</p>")
    if findings:
        out.append("<h3>待复核线索</h3>")
        for number, item in enumerate(findings, 1):
            role = str(item.get("role", ""))
            entry = str(item.get("entry", "当前入口"))
            other = str(item.get("other", ""))
            out.append('<article class="audit-finding">')
            role_label = AUDIT_ROLES.get(role, role or "数值对照")
            heading = f"#{number}　{e(role_label)}　{e(entry)}"
            if other:
                heading += " → " + e(other)
            out.append(f"<h4>{heading} {_audit_tag('review')}</h4>")
            out.append("<p><b>触发的变化</b>　" + e(_audit_change(item.get("change"))) + "</p>")
            full = _safe_dict(item.get("full"))
            metric = item.get("metric") or full.get("metric")
            if metric:
                out.append("<p><b>输出</b>　" + e(metric) + "</p>")
            if item.get("label"):
                out.append("<p><b>为什么值得复核</b>　" + e(item["label"]) + "</p>")
            if item.get("at"):
                where = str(item["at"])
                if item.get("other_at"):
                    where += " → " + str(item["other_at"])
                out.append("<p><b>计算位置</b>　" + e(where) + "</p>")
            full_diff = _safe_dict(full.get("diff"))
            full_rows = full_diff.get("before_rows", "?")
            out.append(
                f"<p><b>完整合成规模</b>　{e(full_rows)} 行（缩小前）；"
                f"复测{'稳定' if full else '记录缺失'}</p>"
            )
            if full.get("diff"):
                out.append(_audit_diff(full["diff"], "缩小前差异"))
            small = _safe_dict(item.get("small"))
            if small.get("diff"):
                out.append(
                    f"<p><b>缩小复现</b>　{e(item.get('baseline_rows', '?'))} 行；两次运行结果一致</p>"
                )
                out.append(_audit_diff(small["diff"], "缩小后差异"))
            out.append(_audit_steps(full, "left", "对照侧步骤"))
            out.append(_audit_steps(full, "right", "当前侧步骤"))
            if item.get("dir"):
                directory = str(item["dir"])
                out.append(
                    "<p><b>缩小样例</b>　"
                    + _download_links(directory + "/samples", item.get("sha256"))
                    + "</p>"
                )
                if item.get("control_sha256"):
                    out.append(
                        "<p><b>对照输入</b>　"
                        + _download_links(directory + "/control", item.get("control_sha256"))
                        + "</p>"
                    )
            out.append("</article>")
    else:
        if observed_changes:
            out.append(
                "<p>本轮没有形成可稳定缩小复现的自动待复核线索，但有 "
                f"{observed_changes} 次单输入扰动改变了数值结果。"
                "这类变化可能符合正常筛选或业务规则，已在逐入口记录中保留差异摘要。</p>"
            )
        else:
            out.append("<p>本轮没有形成可稳定复现的待复核线索。</p>")
    if comparisons:
        out.append("<details><summary>逐项对照记录 · " + str(len(comparisons)) + "</summary>")
        for item in comparisons:
            role = str(item.get("role", ""))
            title = f"{AUDIT_ROLES.get(role, role or '对照')}　{item.get('left', '')} → {item.get('right', '')}"
            out.append('<p class="audit-comparison"><b>' + e(title) + "</b>　")
            out.append(_audit_tag(str(item.get("status", "unverified"))))
            tested = f" {e(item.get('tested', 0))} 项已比较"
            if item.get("unverified"):
                tested += f"，{e(item['unverified'])} 项未验证"
            if item.get("limited"):
                tested += "（达到线索上限）"
            out.append(e(tested) + "</p>")
            if item.get("reason"):
                out.append('<p class="message">' + e(item["reason"]) + "</p>")
            for note in _safe_list(item.get("scope_notes"))[:4]:
                out.append("<p>范围说明　" + e(note) + "</p>")
        out.append("</details>")
    if checks:
        out.append("<details><summary>逐入口数值探测 · " + str(len(checks)) + "</summary><ul>")
        for item in checks:
            line = f"{item.get('entry', '入口')}　{_audit_tag(str(item.get('status', 'unverified')))}"
            if item.get("outputs"):
                line += "　完整输出 " + str(len(_safe_list(item["outputs"])))
            if item.get("metrics"):
                line += "　图前指标 " + str(len(_safe_list(item["metrics"])))
            if item.get("changed"):
                line += f"　数值变化扰动 {item['changed']} 次"
            if item.get("reason"):
                line += "　" + str(item["reason"])
            if item.get("at"):
                line += f"　位置 {item['at']}"
            out.append("<li>" + e(line) + "</li>")
            changed_probes = [
                probe
                for probe in _safe_list(item.get("probes"))
                if isinstance(probe, dict) and probe.get("status") == "changed"
            ]
            if changed_probes:
                out.append(
                    "<details><summary>改变结果的扰动 · " + str(len(changed_probes)) + "</summary><ul>"
                )
                for probe in changed_probes[:8]:
                    diffs = _safe_dict(probe.get("differences"))
                    summaries = []
                    for label, diff in list(diffs.items())[:4]:
                        diff = _safe_dict(diff)
                        examples = []
                        for change in _safe_list(diff.get("changes"))[:2]:
                            change = _safe_dict(change)
                            key = _safe_dict(change.get("key"))
                            key_text = " · ".join(f"{k}={_display_value(v)}" for k, v in key.items())
                            field = change.get("column") or DIFF_KINDS.get(
                                str(change.get("kind")), "变化"
                            )
                            examples.append(
                                f"{key_text + ' ' if key_text else ''}{field} "
                                f"{_display_value(change.get('before'))} → "
                                f"{_display_value(change.get('after'))}"
                            )
                        summaries.append(
                            f"{label}: {diff.get('count', 0)} 处"
                            + ("（" + "；".join(examples) + "）" if examples else "")
                        )
                    out.append(
                        "<li>"
                        + e(_audit_change(probe.get("change")))
                        + (("　" + e("；".join(summaries))) if summaries else "")
                        + "</li>"
                    )
                if len(changed_probes) > 8:
                    out.append(f"<li>另有 {len(changed_probes) - 8} 次变化未展开。</li>")
                out.append("</ul></details>")
        out.append("</ul></details>")
    out.append("</section>")
    return "".join(out)


def html_report(result):
    inv = result.get("inventory", {})
    css = Path(__file__).with_name("review.css").read_text("utf8")
    trusted = result["mode"] == "trusted"
    note = (
        "真实执行需要显式授权；工作副本没有安全沙箱能力。"
        if trusted
        else "受限回放只计算明确支持的数据操作，未直接运行仓库程序或安装其依赖。"
    )
    resource = result.get("memory_budget", {})
    if resource.get("status") in ("unavailable", "partial", "not_sampled"):
        note += " 本次未取得完整的进程树内存采样，不能确认内存预算得到执行。"
    metrics = [
        ("检查文件", inv.get("inspected", 0)),
        ("缺失输入", result.get("missing", 0)),
        ("生成样本", result.get("generated", 0)),
        (
            "执行通过" if trusted else "回放通过",
            result.get("counts", {}).get("passed" if trusted else "replayed", 0),
        ),
    ]
    stats = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in metrics)
    details = ""
    if result.get("error"):
        details += f'<p class="message">{e(result["error"])}</p>'
    for key in ("checkpoint_warning", "log_warning"):
        if result.get(key):
            details += f'<p class="message">{e(result[key])}</p>'
    if "generated" in result.get("checkpoint", {}):
        details += "<p>中间进度仅保留汇总，完整入口报告请查看各 case 目录。</p>"
    if inv:
        details += f"<p>发现 {inv['candidates']} 个候选，处理 {len(result['entries'])} 个。缺失输入和模拟样本按入口分别计数。</p>"
        if result["mode"] == "replay":
            details += f"<p>部分完成 {result.get('counts', {}).get('partial', 0)} 个入口。仅当全部候选通过且无待处理或无法扫描的入口时，仓库才会标记为回放通过。</p>"
        if (
            inv["unreadable"]
            or inv["skipped"]
            or inv["unscanned"]
            or inv["deferred"]
            or inv["other_readers"]
        ):
            items = [
                f"忽略 {inv['skipped']} 项 · 未扫描 {inv['unscanned']} 项 · 候选待处理 {inv['deferred']} 项"
            ]
            items.extend(f"未能解析 {e(k)}" for k in inv["unreadable"])
            items.extend(
                f"其他读取方式 {e(k)} · {e(', '.join(v))}" for k, v in inv["other_readers"].items()
            )
            details += (
                "<details><summary>扫描范围与限制</summary><ul>"
                + "".join(f"<li>{t}</li>" for t in items)
                + "</ul></details>"
            )
    cards = "".join(card(r) for r in result["entries"])
    audit_html = audit_section(result.get("audit"))
    rev = e((result.get("commit") or result.get("snapshot_sha256", ""))[:12])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>FrameSprout · 仓库报告</title><style>{css}
h2{{flex-wrap:wrap}} .fields{{white-space:normal;min-width:155px}} .links{{margin:18px 0 0}}
.caption{{font-size:12px;margin:7px 0 18px}}figure{{margin:16px auto;max-width:700px}}figcaption{{font-size:14px;font-weight:600}}figure svg{{display:block;height:auto}}.scroll{{margin-top:10px}}
.check{{padding:8px 12px;background:#edf6f0;border-radius:8px}}h1{{margin-bottom:5px}}
header strong{{color:#18664f}}header small{{font-family:monospace}}.summary dl{{margin-bottom:12px}}
.audit-metrics{{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0}}.audit-metrics span{{background:#eef5f0;border-radius:9px;padding:7px 12px}}
.audit-finding{{border:1px solid #e7dfc8;background:#fffdf6;border-radius:12px;padding:15px 18px;margin:12px 0}}
.audit-finding h4{{margin:0 0 9px;font-size:16px}}.audit-diff{{background:#f7f9f7;border-radius:10px;padding:10px 13px;margin:6px 0 10px}}
.muted{{color:#71847d}}h3{{font-size:16px;margin:18px 0 6px}}
</style></head><body><main>
<header><strong>FrameSprout</strong><small>v{e(result["version"])}　/　REPO</small></header>
<div class="summary">{tag(result["status"])}<h1>{e(result.get("repo", ""))}</h1>
<p>快照 {rev}　·　每份模拟表 {result["rows"]} 行　·　Seed {result["seed"]}</p>
<dl>{stats}</dl>{details}</div>
<p class="notice">{note}模拟数据不代表真实结论。外部项目的 CSV 请按文本查看。</p>
{audit_html}{cards}<footer><a href="report.json">完整 JSON 报告</a><span>本地处理 · 不上传样本</span></footer></main></body></html>"""
