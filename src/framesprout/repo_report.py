"""Offline, script-free repository view."""

from pathlib import Path
from urllib.parse import quote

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
    preview = row.get("preview")
    if preview and preview["columns"]:
        out.append('<div class="scroll"><table><thead><tr>')
        out.extend(f"<th>{e(name)}</th>" for name in preview["columns"])
        out.append("</tr></thead><tbody>")
        for data in preview["rows"]:
            out.append("<tr>" + "".join(f"<td>{e(cell)}</td>" for cell in data) + "</tr>")
        out.append('</tbody></table></div><p class="caption">模拟结果预览 · 最多 5 行、8 列</p>')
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
    for name in row.get("exports", []):
        out.append(
            f'<p><a download href="{sub}/outputs/{quote(name)}">下载回放输出　{e(name)} ↓</a></p>'
        )
    if row.get("aligned"):
        out.append("<p>关联时临时使用已有表的键。下载样本保留虚构键，未保存原表键值。</p>")
    if row.get("existing"):
        out.append("<p>已有表只在内存中处理，含已有数据的结果不导出。</p>")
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


def html_report(result):
    inv = result.get("inventory", {})
    css = Path(__file__).with_name("review.css").read_text("utf8")
    trusted = result["mode"] == "trusted"
    note = (
        "已选择真实执行指定入口。工作副本没有安全沙箱能力。"
        if trusted
        else "受限模式仅处理支持的 pandas 操作，未直接运行仓库程序或安装其依赖。"
    )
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
    if inv:
        details += f"<p>发现 {inv['candidates']} 个候选，处理 {len(result['entries'])} 个。缺失输入和模拟样本按入口分别计数。</p>"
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
    rev = e((result.get("commit") or result.get("snapshot_sha256", ""))[:12])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>FrameSprout · 仓库报告</title><style>{css}
h2{{flex-wrap:wrap}} .fields{{white-space:normal;min-width:155px}} .links{{margin:18px 0 0}}
.caption{{font-size:12px;margin:7px 0 18px}}.scroll{{margin-top:10px}}
.check{{padding:8px 12px;background:#edf6f0;border-radius:8px}}h1{{margin-bottom:5px}}
header strong{{color:#18664f}}header small{{font-family:monospace}}.summary dl{{margin-bottom:12px}}
</style></head><body><main>
<header><strong>FrameSprout</strong><small>v{e(result["version"])}　/　REPO</small></header>
<div class="summary">{tag(result["status"])}<h1>{e(result.get("repo", ""))}</h1>
<p>快照 {rev}　·　每份模拟表 {result["rows"]} 行　·　Seed {result["seed"]}</p>
<dl>{stats}</dl>{details}</div>
<p class="notice">{note}模拟数据不代表真实结论。外部项目的 CSV 请按文本查看。</p>
{cards}<footer><a href="report.json">完整 JSON 报告</a><span>本地处理 · 不上传样本</span></footer></main></body></html>"""
