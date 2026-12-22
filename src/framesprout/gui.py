"""Paste a public repository URL, or select a repository ZIP for offline use."""

from __future__ import annotations

import os
import queue
import threading
from pathlib import Path

from . import __version__
from .cli import parser
from .model import Problem
from .repository import open_report, run_repository
from .snapshot import github_url

DEMO = "https://github.com/shenyusen-data/FrameSprout"
BG = "#f3f6f2"
INK = "#153831"
GREEN = "#146b53"
MUTED = "#526d64"
WHITE = "#ffffff"
BORDER = "#dce6df"
SOFT = "#e8f1eb"
ERROR = "#944727"
WARN = "#8e511e"

HISTORY_LABELS = {
    "skipped": "已跳过",
    "skip": "已跳过",
    "disabled": "已跳过",
    "selected": "已选定对照旧版",
    "compared": "已找到旧版并比较",
    "found": "已找到旧版",
    "matched": "已找到旧版",
    "ok": "已找到旧版",
    "same": "已找到旧版",
    "different": "已找到旧版",
    "not_found": "未找到可对照的旧版",
    "missing": "未找到可对照的旧版",
    "none": "未找到可对照的旧版",
    "empty": "未找到可对照的旧版",
    "ambiguous": "旧版候选不唯一，未自动比较",
    "error": "未完成",
    "failed": "未完成",
    "unavailable": "未进行自动历史对照",
    "timeout": "超时",
}


def arguments(
    address="",
    archive="",
    *,
    base_archive="",
    ref="",
    base_ref="",
    no_history=False,
):
    """Build repository arguments while preserving the original single-input API."""
    address = str(address or "").strip()
    archive = str(archive or "").strip()
    base_archive = str(base_archive or "").strip()
    ref = str(ref or "").strip()
    base_ref = str(base_ref or "").strip()

    if archive:
        if ref:
            raise Problem("本地 ZIP 无需指定当前 ref。")
        if base_ref:
            raise Problem("两份本地 ZIP 对照请选择旧版 ZIP，而不是填写旧版 ref。")
        argv = ["repo", "--archive", archive]
        if base_archive:
            argv += ["--base-archive", base_archive]
        return parser().parse_args(argv)

    if base_archive:
        raise Problem("使用 --base-archive 时请同时选择当前版本 ZIP。")

    github_url(address)
    argv = ["repo", address]
    if ref:
        github_url(address, ref)
        argv += ["--ref", ref]
    if base_ref:
        github_url(address, base_ref)
        argv += ["--base-ref", base_ref]
    elif no_history:
        argv.append("--no-history")
    return parser().parse_args(argv)


def _comparison_status(row):
    if isinstance(row, dict):
        row = row.get("status", "")
    if not isinstance(row, str):
        return ""
    return row.strip().lower()


def audit_summary(result):
    """Return display counts for a repository result audit, or None for legacy results."""
    if not isinstance(result, dict):
        return None
    audit = result.get("audit")
    if not isinstance(audit, dict):
        return None
    findings = audit.get("findings")
    comparisons = audit.get("comparisons")
    findings = findings if isinstance(findings, list) else []
    comparisons = comparisons if isinstance(comparisons, list) else []
    version_rows = []
    for row in comparisons:
        role = _scalar_text(row.get("role")) if isinstance(row, dict) else ""
        if not role or role.lower() == "version":
            version_rows.append(row)
    counts = {"same": 0, "different": 0, "unverified": 0, "other": 0}
    for row in version_rows:
        status = _comparison_status(row)
        counts[status if status in counts else "other"] += 1
    changed = 0
    raw_changes = audit.get("changes", 0)
    if isinstance(raw_changes, int) and not isinstance(raw_changes, bool) and raw_changes > 0:
        changed = raw_changes
    elif isinstance(audit.get("checks"), list):
        for row in audit["checks"]:
            value = row.get("changed", 0) if isinstance(row, dict) else 0
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                changed += value
    history = audit.get("history")
    return {
        "findings": len(findings),
        "changes": changed,
        "comparisons": len(version_rows),
        "compared": bool(version_rows),
        "history": history if isinstance(history, dict) else {},
        "reason": _scalar_text(audit.get("reason")),
        **counts,
    }


def comparison_text(summary):
    if not summary.get("compared"):
        return "未比较到两版"
    parts = [
        f"一致 {summary['same']} 项",
        f"不同 {summary['different']} 项",
        f"无法核验 {summary['unverified']} 项",
    ]
    if summary.get("other"):
        parts.append(f"其他 {summary['other']} 项")
    return "已比较两版：" + " · ".join(parts)


def _scalar_text(value):
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def _short_base(value):
    if len(value) >= 40 and all(char in "0123456789abcdefABCDEF" for char in value):
        return value[:12]
    return value


def history_text(history):
    if not isinstance(history, dict) or not history:
        return ""
    raw_status = _scalar_text(history.get("status"))
    status = raw_status.lower()
    if status == "selected":
        method = _scalar_text(history.get("method")).lower()
        if method == "history":
            label = "已自动选中旧版"
        elif method == "explicit":
            label = "已按指定版本对照"
        else:
            label = HISTORY_LABELS[status]
    else:
        label = HISTORY_LABELS.get(status, raw_status)
    entry = _scalar_text(history.get("entry"))
    base = _short_base(_scalar_text(history.get("base")))
    reason = _scalar_text(history.get("reason"))
    details = []
    if entry:
        details.append(f"入口 {entry}")
    if base:
        details.append(f"旧版 {base}")
    if reason:
        details.append(reason)
    prefix = f"历史查找：{label}" if label else "历史查找"
    return prefix + (" · " + " · ".join(details) if details else "")


def _sentence(text):
    return text if text.endswith(("。", "！", "？")) else text + "。"


def result_text(result):
    if result.get("error"):
        return result["error"]
    n = len(result.get("entries", []))
    passed = result.get("counts", {}).get("replayed", 0)
    partial = result.get("counts", {}).get("partial", 0)
    deferred = result.get("inventory", {}).get("deferred", 0)
    scope = f"另有 {deferred} 个候选未处理。" if deferred else ""
    base = (
        f"共处理 {n} 个入口，回放通过 {passed} 个，部分完成 {partial} 个。{scope}"
        f"发现 {result['missing']} 份缺失输入，生成 {result['generated']} 份样本。"
    )
    summary = audit_summary(result)
    if summary is None:
        return base
    audit = f"待复核 {summary['findings']} 处。{comparison_text(summary)}。"
    if not summary["findings"] and summary["changes"]:
        audit = f"待复核 0 处。观察到 {summary['changes']} 次单输入扰动改变了数值结果。" + (
            f"{comparison_text(summary)}。"
        )
    history = history_text(summary["history"])
    if history:
        audit += _sentence(history)
    elif summary["reason"]:
        audit += _sentence("对照说明：" + summary["reason"])
    return base + audit


class Window:
    def __init__(self, root, workspace):
        import tkinter as tk
        from tkinter import ttk

        self.root = root
        self.workspace = workspace
        self.events = queue.Queue()
        self.report = None
        self.running = False
        self._wrap_labels = []
        self._wrap_width = None
        root.title("FrameSprout  ·  GitHub 仓库试跑")
        root.configure(bg=BG)
        root.resizable(True, True)
        font = "Microsoft YaHei UI" if os.name == "nt" else "TkDefaultFont"

        def label(frame, text, sz, fg=INK, bold=False, wrap=False, **kw):
            widget = tk.Label(
                frame,
                text=text,
                fg=fg,
                bg=frame.cget("bg"),
                anchor="w",
                justify="left",
                font=(font, sz, "bold" if bold else "normal"),
                **kw,
            )
            if wrap:
                self._wrap_labels.append((widget, 40))
            return widget

        def button(frame, text, func, primary=False):
            bg = GREEN if primary else "#e6f0e9"
            fg = WHITE if primary else GREEN
            return tk.Button(
                frame,
                text=text,
                command=func,
                font=(font, 10, "bold"),
                relief="flat",
                bd=0,
                padx=16,
                pady=8,
                fg=fg,
                bg=bg,
                activeforeground=fg,
                activebackground="#0d5946" if primary else "#d5e6dd",
                cursor="hand2",
            )

        def entry_widget(frame, variable):
            widget = tk.Entry(
                frame,
                textvariable=variable,
                relief="flat",
                font=("Consolas", 11),
                highlightthickness=1,
                highlightbackground="#b9cec2",
                highlightcolor=GREEN,
                fg=INK,
                bg="#fafcfb",
                insertbackground=INK,
            )
            widget.bind("<Return>", lambda _event: self.start())
            widget.bind("<Control-a>", self.select_all)
            return widget

        outer = tk.Frame(root, bg=BG, padx=30, pady=20)
        outer.pack(fill="both", expand=True)
        top = tk.Frame(outer, bg=BG)
        top.pack(fill="x")
        label(top, "FrameSprout", 16, GREEN, True).pack(side="left")
        label(top, f"本地处理    /    v{__version__}", 10, MUTED).pack(side="right")
        label(outer, "给缺少数据的仓库试跑一次", 21, bold=True).pack(fill="x", pady=(12, 3))
        label(
            outer,
            "查找 pandas 脚本和 Notebook，补齐缺失的 CSV，再检查计算结果。",
            10,
            MUTED,
            wrap=True,
        ).pack(fill="x")

        box = tk.Frame(
            outer, bg=WHITE, padx=22, pady=18, highlightthickness=1, highlightbackground=BORDER
        )
        box.pack(fill="x", pady=(14, 10))
        label(box, "公开 GitHub 仓库地址", 11, bold=True).pack(fill="x")
        self.url = tk.StringVar()
        self.entry = entry_widget(box, self.url)
        self.entry.configure(font=("Consolas", 12), width=58)
        self.entry.pack(fill="x", pady=(7, 4), ipady=8)
        label(box, "粘贴后按回车即可开始。例如  " + DEMO, 9, MUTED, wrap=True).pack(fill="x")
        actions = tk.Frame(box, bg=WHITE)
        actions.pack(fill="x", pady=(13, 0))
        self.go = button(actions, "开始试跑  →", self.start, True)
        self.go.pack(side="right")
        self.example = button(actions, "试跑示例", self.demo)
        self.example.pack(side="left", padx=(0, 10))
        self.local = button(actions, "选择本地 ZIP", self.choose)
        self.local.pack(side="left")

        compare_box = tk.Frame(
            outer, bg=WHITE, padx=22, pady=14, highlightthickness=1, highlightbackground=BORDER
        )
        compare_box.pack(fill="x", pady=(0, 12))
        label(compare_box, "双版对照（可选）", 11, bold=True).pack(fill="x")
        label(
            compare_box,
            "留空时只检查当前版本。填写旧版 ref 后会自动对照指定版本，无需再查找历史。",
            9,
            MUTED,
            wrap=True,
        ).pack(fill="x", pady=(3, 8))
        fields = tk.Frame(compare_box, bg=WHITE)
        fields.pack(fill="x")
        fields.columnconfigure(0, weight=1, uniform="ref")
        fields.columnconfigure(1, weight=1, uniform="ref")
        label(fields, "当前 ref（可选）", 9, MUTED).grid(row=0, column=0, sticky="w", padx=(0, 7))
        label(fields, "旧版 ref（可选）", 9, MUTED).grid(row=0, column=1, sticky="w", padx=(7, 0))
        self.ref_var = tk.StringVar()
        self.base_ref_var = tk.StringVar()
        self.no_history_var = tk.BooleanVar(value=False)
        self.ref_entry = entry_widget(fields, self.ref_var)
        self.ref_entry.grid(row=1, column=0, sticky="ew", padx=(0, 7), pady=(3, 0), ipady=5)
        self.base_ref_entry = entry_widget(fields, self.base_ref_var)
        self.base_ref_entry.grid(row=1, column=1, sticky="ew", padx=(7, 0), pady=(3, 0), ipady=5)
        label(
            compare_box,
            "当前 ref 留空使用 HEAD。ref 可填分支、标签或提交号。",
            9,
            MUTED,
            wrap=True,
        ).pack(fill="x", pady=(4, 8))
        compare_actions = tk.Frame(compare_box, bg=WHITE)
        compare_actions.pack(fill="x")
        self.no_history = tk.Checkbutton(
            compare_actions,
            text="跳过历史查找",
            variable=self.no_history_var,
            bg=WHITE,
            activebackground=WHITE,
            fg=INK,
            activeforeground=INK,
            selectcolor=WHITE,
            highlightthickness=0,
            bd=0,
            padx=0,
            font=(font, 10),
            cursor="hand2",
            anchor="w",
        )
        self.no_history.pack(side="left")
        self.compare_zip = button(compare_actions, "对比两份本地 ZIP…", self.compare_zips)
        self.compare_zip.pack(side="right")

        self.info = label(outer, "等待输入仓库地址", 10, wrap=True)
        self.info.pack(fill="x", pady=(0, 7))
        self.audit_panel = tk.Frame(
            outer,
            bg=SOFT,
            padx=14,
            pady=9,
            highlightthickness=1,
            highlightbackground="#cfe0d6",
        )
        self.audit_title = label(self.audit_panel, "", 11, GREEN, True, wrap=True)
        self.audit_title.pack(fill="x")
        self.audit_compare = label(self.audit_panel, "", 10, INK, wrap=True)
        self.audit_compare.pack(fill="x", pady=(2, 0))
        self.audit_history = label(self.audit_panel, "", 9, MUTED, wrap=True)
        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 11))
        row = tk.Frame(outer, bg=BG)
        row.pack(fill="x")
        self.view = button(row, "打开报告", self.view_report)
        self.view.pack(side="left", padx=(0, 10))
        self.files = button(row, "查看样本目录", self.open_files)
        self.files.pack(side="left")
        self.files.configure(state="disabled")
        self.view.configure(state="disabled")
        label(
            outer,
            "只读仓库快照，回放支持的数据操作。仅用模拟数据建模，不运行仓库 Python 或安装仓库依赖。",
            9,
            MUTED,
            wrap=True,
        ).pack(fill="x", pady=(14, 0))
        self._inputs = [
            self.entry,
            self.ref_entry,
            self.base_ref_entry,
            self.no_history,
            self.go,
            self.example,
            self.local,
            self.compare_zip,
        ]
        root.bind("<Configure>", self._resize_wraps, add="+")
        root.update_idletasks()
        self._resize_wraps()
        root.minsize(min(root.winfo_reqwidth(), 640), min(root.winfo_reqheight(), 600))
        self.entry.focus_set()

    def _resize_wraps(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        width = event.width if event is not None else self.root.winfo_width()
        wrap = max(240, width - 96)
        if wrap == self._wrap_width:
            return
        self._wrap_width = wrap
        for widget, padding in self._wrap_labels:
            widget.configure(wraplength=max(180, wrap - padding))

    def select_all(self, event):
        widget = getattr(event, "widget", self.entry)
        widget.selection_range(0, "end")
        widget.icursor("end")
        return "break"

    def demo(self):
        self.ref_var.set("")
        self.base_ref_var.set("")
        self.no_history_var.set(False)
        self.url.set(DEMO)
        self.start()

    def choose(self):
        from tkinter.filedialog import askopenfilename

        path = askopenfilename(title="选择仓库 ZIP", filetypes=[("ZIP 快照", "*.zip")])
        if path:
            self.start(path)

    def compare_zips(self):
        if self.running:
            return
        from tkinter.filedialog import askopenfilename

        old = askopenfilename(title="先选择旧版仓库 ZIP（对照基准）", filetypes=[("ZIP 快照", "*.zip")])
        if not old:
            return
        new = askopenfilename(title="再选择当前仓库 ZIP（待检查）", filetypes=[("ZIP 快照", "*.zip")])
        if new:
            self.start(new, base_archive=old)

    def start(self, archive="", base_archive=""):
        if self.running:
            return
        try:
            if archive:
                args = arguments(archive=archive, base_archive=base_archive)
            else:
                args = arguments(
                    self.url.get(),
                    ref=self.ref_var.get(),
                    base_ref=self.base_ref_var.get(),
                    no_history=self.no_history_var.get(),
                )
        except Problem as exc:
            self.info.configure(text=str(exc), fg=ERROR)
            return
        self.running = True
        self.report = None
        self._clear_audit()
        for widget in self._inputs:
            widget.configure(state="disabled")
        self.view.configure(state="disabled")
        self.files.configure(state="disabled")
        self.info.configure(text="正在准备…", fg=GREEN)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        threading.Thread(target=self.work, args=(args,), daemon=True).start()
        self.root.after(120, self.poll)

    def work(self, args):
        try:
            self.workspace.mkdir(exist_ok=True, parents=True)
            result, code = run_repository(args, self.workspace, self.events.put)
            self.events.put((result, code))
        except Exception as exc:
            self.events.put(({"error": f"无法完成处理（{type(exc).__name__}），请检查磁盘和网络。"}, 2))

    def _clear_audit(self):
        if self.audit_panel.winfo_manager():
            self.audit_panel.pack_forget()
        self.audit_title.configure(text="")
        self.audit_compare.configure(text="")
        self.audit_history.configure(text="")

    def _show_audit(self, result):
        summary = None if result.get("error") else audit_summary(result)
        if summary is None:
            self._clear_audit()
            return
        title = f"待复核 {summary['findings']} 处"
        if not summary["findings"] and summary["changes"]:
            title = f"观察到 {summary['changes']} 次数值变化"
        self.audit_title.configure(text=title)
        self.audit_compare.configure(text=comparison_text(summary))
        history = history_text(summary["history"])
        if not history and summary["reason"]:
            history = "对照说明：" + summary["reason"]
        if history:
            self.audit_history.configure(text=history)
            if not self.audit_history.winfo_manager():
                self.audit_history.pack(fill="x", pady=(3, 0))
        else:
            if self.audit_history.winfo_manager():
                self.audit_history.pack_forget()
            self.audit_history.configure(text="")
        if not self.audit_panel.winfo_manager():
            self.audit_panel.pack(fill="x", pady=(0, 10), after=self.info)

    def poll(self):
        while not self.events.empty():
            ev = self.events.get()
            if isinstance(ev, str):
                self.info.configure(text=ev)
                continue
            result, code = ev
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100 if not code else 0)
            self.running = False
            self.info.configure(text=result_text(result), fg=GREEN if not code else WARN)
            self._show_audit(result)
            for widget in self._inputs:
                widget.configure(state="normal")
            if result.get("run"):
                self.report = self.workspace / result["run"] / "report.html"
                if self.report.is_file():
                    self.view.configure(state="normal")
                    self.files.configure(state="normal")
                    self.view_report()
            return
        self.root.after(120, self.poll)

    def view_report(self):
        try:
            open_report(self.report)
        except OSError:
            self.info.configure(text="无法自动打开报告，可点击“查看样本目录”。")

    def open_files(self):
        try:
            open_report(self.report.parent)
        except OSError:
            self.info.configure(text=str(self.report.parent))


def main():
    import tkinter as tk

    root = tk.Tk()
    Window(root, Path.home() / "FrameSprout")
    root.mainloop()


if __name__ == "__main__":
    main()
