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


def arguments(address="", archive=""):
    if archive:
        return parser().parse_args(["repo", "--archive", archive])
    github_url(address)
    return parser().parse_args(["repo", address.strip()])


def result_text(result):
    if result.get("error"):
        return result["error"]
    n = len(result.get("entries", []))
    passed = result.get("counts", {}).get("replayed", 0)
    return (
        f"共处理 {n} 个入口，回放通过 {passed} 个。"
        f"发现 {result['missing']} 份缺失输入，生成 {result['generated']} 份样本。"
    )


class Window:
    def __init__(self, root, workspace):
        import tkinter as tk
        from tkinter import ttk

        self.root = root
        self.workspace = workspace
        self.events = queue.Queue()
        self.report = None
        self.running = False
        root.title("FrameSprout  ·  GitHub 仓库试跑")
        root.configure(bg=BG)
        root.resizable(True, False)
        font = "Microsoft YaHei UI" if os.name == "nt" else "TkDefaultFont"

        def label(frame, text, sz, fg=INK, bold=False, **kw):
            return tk.Label(
                frame,
                text=text,
                fg=fg,
                bg=frame.cget("bg"),
                anchor="w",
                justify="left",
                font=(font, sz, "bold" if bold else "normal"),
                **kw,
            )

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

        outer = tk.Frame(root, bg=BG, padx=30, pady=23)
        outer.pack(fill="both", expand=True)
        top = tk.Frame(outer, bg=BG)
        top.pack(fill="x")
        label(top, "FrameSprout", 16, GREEN, True).pack(side="left")
        label(top, f"本地处理    /    v{__version__}", 10, MUTED).pack(side="right")
        label(outer, "给缺少数据的仓库试跑一次", 21, bold=True).pack(fill="x", pady=(18, 3))
        label(outer, "查找 pandas 脚本和 Notebook，补齐缺失的 CSV，再检查计算结果。", 10, MUTED).pack(
            fill="x"
        )
        box = tk.Frame(
            outer, bg=WHITE, padx=22, pady=21, highlightthickness=1, highlightbackground="#dce6df"
        )
        box.pack(fill="x", pady=(20, 14))
        label(box, "公开 GitHub 仓库地址", 11, bold=True).pack(fill="x")
        self.url = tk.StringVar()
        self.entry = tk.Entry(
            box,
            textvariable=self.url,
            relief="flat",
            font=("Consolas", 12),
            width=58,
            highlightthickness=1,
            highlightbackground="#b9cec2",
            highlightcolor=GREEN,
            fg=INK,
            bg="#fafcfb",
            insertbackground=INK,
        )
        self.entry.pack(fill="x", pady=(8, 5), ipady=9)
        self.entry.bind("<Return>", lambda _event: self.start())
        self.entry.bind("<Control-a>", self.select_all)
        label(box, "例如  " + DEMO, 9, MUTED).pack(fill="x")
        actions = tk.Frame(box, bg=WHITE)
        actions.pack(fill="x", pady=(17, 0))
        self.go = button(actions, "开始试跑  →", self.start, True)
        self.go.pack(side="right")
        self.example = button(actions, "试跑示例", self.demo)
        self.example.pack(side="left", padx=(0, 10))
        self.local = button(actions, "选择本地 ZIP", self.choose)
        self.local.pack(side="left")
        self.info = label(outer, "等待输入仓库地址", 10, wraplength=580)
        self.info.pack(fill="x", pady=(0, 7))
        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 14))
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
            "仅读取仓库快照并回放支持的 pandas 操作。不会运行陌生 Python 代码或安装仓库依赖。",
            9,
            MUTED,
            wraplength=585,
        ).pack(fill="x", pady=(16, 0))
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
        self.entry.focus_set()

    def select_all(self, event):
        self.entry.selection_range(0, "end")
        return "break"

    def demo(self):
        self.url.set(DEMO)
        self.start()

    def choose(self):
        from tkinter.filedialog import askopenfilename

        path = askopenfilename(title="选择仓库 ZIP", filetypes=[("ZIP 快照", "*.zip")])
        if path:
            self.start(path)

    def start(self, archive=""):
        if self.running:
            return
        try:
            args = arguments(self.url.get(), archive)
        except Problem as exc:
            self.info.configure(text=str(exc), fg="#944727")
            return
        self.running = True
        self.report = None
        for widget in (self.entry, self.go, self.example, self.local, self.files, self.view):
            widget.configure(state="disabled")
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
            self.info.configure(text=result_text(result), fg=GREEN if not code else "#8e511e")
            for widget in (self.entry, self.go, self.example, self.local):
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
