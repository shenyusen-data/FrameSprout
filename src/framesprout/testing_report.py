"""Script-free local reports for value tests. Never put source HTML into the page."""

from pathlib import Path
from urllib.parse import quote

from .report import e

KINDS = {
    "normal": "正常输入",
    "duplicate": "重复记录",
    "null": "空值",
    "unmatched": "无法关联",
    "boundary": "筛选边界",
    "near": "边界附近",
    "outlier": "范围外的值",
    "reviewed": "指定样例",
}
STATES = {
    "unverified": "未验证",
    "ready": "可供确认",
    "excluded": "未纳入候选（未通过业务行数约束）",
    "failed": "测试失败",
    "passed": "通过",
    "stable": "两次结果一致",
    "same": "本次未见差异",
    "different": "待复核",
    "partial": "部分完成",
}


def badge(status):
    tone = "good" if status in ("passed", "stable") else "stop" if status == "failed" else "pending"
    return f'<span class="tag {tone}">{e(STATES.get(status, status))}</span>'


def title_for(change):
    label = KINDS.get(change.get("kind"), "模拟输入")
    if change.get("file"):
        label += " · " + change["file"] + " 第 1 行"
        if change.get("column"):
            label += " · " + change["column"]
        if change.get("value") is not None:
            label += " = " + str(change["value"])
    return e(label)


def display(v):
    if v is None:
        return "<i>空值</i>"
    if isinstance(v, float):
        return e(format(v, ".12g"))
    return e(v)


def table(headers, rows):
    head = "".join("<th>" + e(col) + "</th>" for col in headers)
    cells = "".join(
        "<tr>" + "".join("<td>" + display(val) + "</td>" for val in row) + "</tr>" for row in rows
    )
    return (
        f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{cells}</tbody></table></div>'
    )


def difference(diff):
    if diff.get("reason"):
        return f'<p class="message">{e(diff["reason"])}</p>'
    if diff["status"] == "same":
        return "<p>本次核对的值一致。</p>"
    rows = []
    for item in diff["changes"]:
        group = " · ".join(str(k) + "=" + str(v) for k, v in item["key"].items()) or "全部"
        column = (
            item.get("column")
            if item["kind"] == "value"
            else {"added": "新增分组 · 行数", "missing": "缺少分组 · 行数", "multiplicity": "重复次数"}[
                item["kind"]
            ]
        )
        rows.append((group, column, item["before"], item["after"]))
    more = (
        f"<small>共 {diff['count']} 处差异，列出前 {len(rows)} 处。</small>"
        if diff["count"] > len(rows)
        else ""
    )
    return table(["分组", "变化项", "对照", "当前"], rows) + more


def links(sub, files):
    return "　".join(
        f'<a href="{quote(sub + "/" + name)}" download>{e(name)}</a>' for name in sorted(files)
    )


def trusted_report(report):
    recording = report["action"] == "record"
    heading = "确认测试样例" if recording else "核对已保存的结果"
    css = Path(__file__).with_name("review.css").read_text("utf8")
    label = e(report.get("entry", "本地项目"))
    out = [
        f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{heading} · FrameSprout</title><style>{css}</style></head><body><main>
<header><strong>FrameSprout</strong><small>v{e(report["version"])}　/　LOCAL</small></header>
<div class="summary">{badge(report["status"])}<h1>{heading}</h1>
<p>{label}　·　可信原程序　·　{len(report["cases"])} 组输入　·　绝对误差上限 {e(report.get("atol", 0))}</p>"""
    ]
    if report.get("memory_budget", {}).get("status") == "not_enforced":
        out.append("<p>可信本地执行设有运行超时，但不强制限制内存。</p>")
    if "error" in report:
        out.append(f'<p class="message">{e(report["error"])}</p>')
    if (
        "baseline_source" in report
        and "source" in report
        and report["source"] != report["baseline_source"]
    ):
        out.append('<p class="notice">当前源码与记录时不同。复测检查输出，源文件指纹见下方。</p>')
    if report["status"] == "ready":
        out.append(
            f'<p>先核对下方的模拟表与输出。确认这些结果符合业务规则后，在项目目录保存。</p><code>framesprout pin {e(report["run"])}</code><p>只保存一组可追加 <code>--case case-01</code>。之后执行 <code>framesprout verify --trusted</code>。</p><a href="candidate.json">查看完整候选样例</a>'
        )
    if report.get("environment"):
        out.append("<details><summary>执行环境与源文件指纹</summary>")
        for key, title in (
            ("environment", "本次环境"),
            ("baseline_environment", "记录环境"),
            ("source", "本次源码"),
            ("baseline_source", "记录源码"),
        ):
            if key in report:
                out.append(table([title, "版本或 SHA-256"], report[key].items()))
        out.append("</details>")
    out.append(
        '</div><p class="notice">每组样例使用两份独立工作副本检查稳定性。请仅对信任的代码执行。模拟数据无法验证真实研究结论。</p>'
    )
    for item in report["cases"]:
        cid = item["id"]
        out.append(f"<section><h2>{e(cid)}　{title_for(item['change'])} {badge(item['status'])}</h2>")
        if item.get("reason"):
            out.append(f'<p class="message">{e(item["reason"])}</p>')
        if item.get("merge_rows"):
            out.append(f"<p>合并后的行数　{e(' → '.join(map(str, item['merge_rows'])))}</p>")
        for name, diff in item.get("results", {}).items():
            out.append(f"<b>{e(name)}</b>" + difference(diff))
        for name, view in item.get("preview", {}).items():
            out.append(f"<b>{e(name)}</b>　<small>共 {view['total']} 行，预览最多 6 行</small>")
            out.append(table(view["columns"], view["rows"]))
        out.append(f"<p>模拟输入　{links(cid + '/samples', item['sha256'])}</p></section>")
    out.append(
        '<footer><a href="report.json">完整 JSON 记录</a><span>结果保存在本机</span></footer></main></body></html>'
    )
    return "".join(out)
