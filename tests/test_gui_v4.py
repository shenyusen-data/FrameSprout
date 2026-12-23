import argparse
from types import SimpleNamespace

import pytest

from framesprout import gui
from framesprout.model import Problem

try:
    import tkinter as tk
except ImportError:
    tk = None

URL = "https://github.com/org/repo"


def future_parser():
    """Standalone model of the v0.4 CLI so GUI tests do not depend on rollout order."""
    parser = argparse.ArgumentParser(prog="framesprout")
    sub = parser.add_subparsers(dest="action", required=True)
    repo = sub.add_parser("repo")
    repo.add_argument("address", nargs="?")
    repo.add_argument("--archive")
    repo.add_argument("--base-archive")
    repo.add_argument("--ref")
    repo.add_argument("--base-ref")
    repo.add_argument("--no-history", action="store_true")
    return parser


def sample_result(**changes):
    result = {
        "entries": [{}, {}],
        "counts": {"replayed": 1, "partial": 1},
        "inventory": {"deferred": 3},
        "missing": 4,
        "generated": 5,
    }
    result.update(changes)
    return result


def legacy_text(result):
    return (
        f"共处理 {len(result['entries'])} 个入口，回放通过 {result['counts'].get('replayed', 0)} 个，"
        f"部分完成 {result['counts'].get('partial', 0)} 个。另有 {result['inventory']['deferred']} 个候选未处理。"
        f"发现 {result['missing']} 份缺失输入，生成 {result['generated']} 份样本。"
    )


def test_legacy_arguments_and_result_text_remain_compatible(tmp_path):
    snapshot = tmp_path / "snapshot.zip"
    snapshot.write_bytes(b"PK")
    archive_args = gui.arguments(archive=str(snapshot))
    assert archive_args.action == "repo"
    assert archive_args.archive == str(snapshot)
    assert archive_args.address is None

    url_args = gui.arguments(URL)
    assert url_args.action == "repo"
    assert url_args.address == URL
    assert getattr(url_args, "base_ref", None) is None

    with pytest.raises(Problem):
        gui.arguments("file:///tmp/archive.zip")
    with pytest.raises(Problem):
        gui.arguments(URL, ref="x/../y")

    result = sample_result()
    assert gui.result_text(result) == legacy_text(result)
    assert gui.audit_summary(result) is None


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (
            {"archive": "new.zip", "base_archive": "old.zip"},
            ["repo", "--archive", "new.zip", "--base-archive", "old.zip"],
        ),
        (
            {"address": URL, "ref": "v2", "base_ref": "v0.3.0"},
            ["repo", URL, "--ref", "v2", "--base-ref", "v0.3.0"],
        ),
        (
            {"address": URL, "ref": "v2", "base_ref": "v0.3.0", "no_history": True},
            ["repo", URL, "--ref", "v2", "--base-ref", "v0.3.0"],
        ),
        (
            {"address": URL, "no_history": True},
            ["repo", URL, "--no-history"],
        ),
        (
            {
                "address": f"  {URL}  ",
                "ref": " main ",
                "base_ref": " v0.3.0 ",
            },
            ["repo", URL, "--ref", "main", "--base-ref", "v0.3.0"],
        ),
    ],
)
def test_arguments_build_exact_v4_flags(monkeypatch, tmp_path, kwargs, expected):
    monkeypatch.chdir(tmp_path)
    if kwargs.get("archive"):
        (tmp_path / kwargs["archive"]).write_bytes(b"PK")
    if kwargs.get("base_archive"):
        (tmp_path / kwargs["base_archive"]).write_bytes(b"PK")
    calls = []

    class Recorder:
        def parse_args(self, argv):
            calls.append(list(argv))
            return SimpleNamespace(argv=list(argv))

    monkeypatch.setattr(gui, "parser", Recorder)
    assert gui.arguments(**kwargs).argv == expected
    assert calls == [expected]


def test_arguments_are_accepted_by_future_cli_shape(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "new.zip").write_bytes(b"PK")
    (tmp_path / "old.zip").write_bytes(b"PK")
    monkeypatch.setattr(gui, "parser", future_parser)

    archived = gui.arguments(archive="new.zip", base_archive="old.zip")
    assert (archived.archive, archived.base_archive) == ("new.zip", "old.zip")
    assert archived.no_history is False

    compared = gui.arguments(URL, ref="v2", base_ref="v0.3.0", no_history=True)
    assert (compared.address, compared.ref, compared.base_ref) == (URL, "v2", "v0.3.0")
    assert compared.no_history is False

    skipped = gui.arguments(URL, no_history=True)
    assert skipped.no_history is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"archive": "new.zip", "ref": "v2"},
        {"archive": "new.zip", "base_ref": "v0.3.0"},
        {"base_archive": "old.zip"},
        {"address": URL, "base_archive": "old.zip"},
        {"address": URL, "base_ref": "x/../bad"},
    ],
)
def test_arguments_reject_conflicting_v4_inputs(monkeypatch, tmp_path, kwargs):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "new.zip").write_bytes(b"PK")
    (tmp_path / "old.zip").write_bytes(b"PK")
    monkeypatch.setattr(gui, "parser", future_parser)
    with pytest.raises(Problem):
        gui.arguments(**kwargs)


def test_result_text_and_history_summaries_cover_audit_states():
    result = sample_result(
        audit={
            "findings": [{"id": "one"}, {"id": "two"}],
            "comparisons": [
                {"status": "same"},
                {"status": "different"},
                {"status": "unverified"},
                {"status": "other"},
                {"role": "shared", "status": "same"},
            ],
            "history": {
                "status": "found",
                "entry": "main.py",
                "base": "v0.3.0",
                "reason": "可对照",
            },
        }
    )
    summary = gui.audit_summary(result)
    assert summary["findings"] == 2
    assert summary["compared"] is True
    assert (summary["same"], summary["different"], summary["unverified"], summary["other"]) == (
        1,
        1,
        1,
        1,
    )
    text = gui.result_text(result)
    assert text.startswith(legacy_text(result))
    assert "待复核 2 处。" in text
    assert "已比较两版：一致 1 项 · 不同 1 项 · 无法核验 1 项 · 其他 1 项。" in text
    assert "历史查找：已找到旧版 · 入口 main.py · 旧版 v0.3.0 · 可对照。" in text

    selected = sample_result(
        audit={
            "findings": [],
            "comparisons": [
                {"role": "shared", "status": "same"},
                {"role": "version", "status": "same"},
            ],
            "history": {
                "status": "selected",
                "method": "explicit",
                "base": "b" * 40,
                "reason": "作者指定的对照版本。",
            },
        }
    )
    assert gui.audit_summary(selected)["same"] == 1
    assert gui.audit_summary(selected)["compared"] is True
    selected_text = gui.result_text(selected)
    assert "已比较两版：一致 1 项 · 不同 0 项 · 无法核验 0 项。" in selected_text
    assert "历史查找：已按指定版本对照 · 旧版 bbbbbbbbbbbb · 作者指定的对照版本。" in selected_text

    shared_only = sample_result(
        audit={
            "findings": [],
            "comparisons": [{"role": "shared", "status": "same"}],
            "history": {
                "status": "unavailable",
                "reason": "没有指定旧版，当前为离线或仅检查本版。",
            },
        }
    )
    shared_text = gui.result_text(shared_only)
    assert "未比较到两版。" in shared_text
    assert "历史查找：未进行自动历史对照" in shared_text

    no_compare = sample_result(
        audit={
            "findings": [],
            "comparisons": [],
            "history": {"status": "skipped", "reason": "按设置跳过"},
        }
    )
    text = gui.result_text(no_compare)
    assert "待复核 0 处。未比较到两版。" in text
    assert "历史查找：已跳过 · 按设置跳过。" in text
    changed = sample_result(
        audit={
            "status": "changed",
            "findings": [],
            "changes": 3,
            "comparisons": [],
            "history": {"status": "skipped", "reason": "按设置跳过"},
        }
    )
    changed_text = gui.result_text(changed)
    assert gui.audit_summary(changed)["changes"] == 3
    assert "观察到 3 次单输入扰动改变了数值结果。" in changed_text
    assert "待复核 0 处。" in changed_text

    assert gui.result_text({"error": "坏 ZIP", "audit": {"findings": [1]}}) == "坏 ZIP"
    malformed = sample_result(audit={"findings": None, "comparisons": "bad", "history": []})
    assert "待复核 0 处。未比较到两版。" in gui.result_text(malformed)
    fallback = sample_result(audit={"findings": [], "comparisons": [], "reason": "对照超时"})
    assert "对照说明：对照超时。" in gui.result_text(fallback)
    assert gui.history_text(None) == ""
    assert "历史查找：未完成 · 网络不可用" in gui.history_text(
        {"status": "error", "reason": "网络不可用"}
    )
    assert gui.history_text({"status": "已跳过"}) == "历史查找：已跳过"


@pytest.fixture
def root():
    if tk is None:
        pytest.skip("Tk/Tcl is unavailable")
    try:
        widget = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display is unavailable: {exc}")
    widget.withdraw()
    yield widget
    try:
        widget.destroy()
    except tk.TclError:
        pass


class ImmediateThread:
    def __init__(self, target, args=(), kwargs=None, daemon=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon

    def start(self):
        self.target(*self.args, **self.kwargs)


def install_sync_thread(monkeypatch):
    monkeypatch.setattr(gui.threading, "Thread", ImmediateThread)


def all_widget_text(widget):
    found = []
    try:
        text = widget.cget("text")
    except tk.TclError:
        text = ""
    if text:
        found.append(str(text))
    for child in widget.winfo_children():
        found.extend(all_widget_text(child))
    return found


def test_window_layout_controls_and_resize(root, tmp_path, monkeypatch):
    window = gui.Window(root, tmp_path / "workspace")
    assert all(root.resizable())
    assert window.entry.pack_info()["fill"] == "x"
    assert window.ref_entry.grid_info()["sticky"] == "ew"
    assert window.audit_panel.winfo_manager() == ""

    texts = all_widget_text(root)
    for expected in (
        "开始试跑  →",
        "试跑示例",
        "选择本地 ZIP",
        "打开报告",
        "查看样本目录",
        "当前 ref（可选）",
        "旧版 ref（可选）",
        "跳过历史查找",
        "对比两份本地 ZIP…",
    ):
        assert expected in texts
    assert not any("trusted" in text.lower() or "真实执行" in text for text in texts)
    assert not any(
        child.winfo_class() == "Button"
        and any(word in str(child.cget("text")).lower() for word in ("trusted", "真实执行"))
        for child in root.winfo_children()
    )

    try:
        root.attributes("-alpha", 0.0)
    except tk.TclError:
        pass
    root.deiconify()
    root.update()
    narrow_entry = window.entry.winfo_width()
    root.geometry("900x820")
    root.update()
    assert window.entry.winfo_width() > narrow_entry
    assert window.ref_entry.winfo_width() > 200
    root.withdraw()


def test_single_url_runs_legacy_flow_and_opens_report(root, tmp_path, monkeypatch):
    install_sync_thread(monkeypatch)
    opened = []
    captured = []

    def fake_run(args, workspace, progress, cancel=None):
        captured.append(args)
        progress("正在检查仓库")
        run_dir = workspace / "runs" / "demo"
        run_dir.mkdir(parents=True)
        report = run_dir / "report.html"
        report.write_text("<html></html>", encoding="utf-8")
        return sample_result(run="runs/demo"), 0

    monkeypatch.setattr(gui, "run_repository", fake_run)
    monkeypatch.setattr(gui, "open_report", opened.append)
    window = gui.Window(root, tmp_path / "workspace")
    window.url.set(URL)
    window.start()
    assert window.running is True
    assert str(window.entry["state"]) == "disabled"
    assert str(window.go["state"]) == "disabled"

    window.poll()
    assert window.running is False
    assert captured[0].address == URL
    assert getattr(captured[0], "base_ref", None) is None
    assert str(window.entry["state"]) == "normal"
    assert str(window.ref_entry["state"]) == "normal"
    assert str(window.compare_zip["state"]) == "normal"
    assert window.report == tmp_path / "workspace" / "runs" / "demo" / "report.html"
    assert str(window.view["state"]) == "normal"
    assert str(window.files["state"]) == "normal"
    assert opened == [window.report]
    assert window.info.cget("text") == legacy_text(sample_result())
    assert window.audit_panel.winfo_manager() == ""


def test_demo_and_single_zip_keep_old_entrypoints(root, tmp_path, monkeypatch):
    install_sync_thread(monkeypatch)
    monkeypatch.setattr(gui, "parser", future_parser)
    captured = []

    def fake_run(args, workspace, progress, cancel=None):
        captured.append(args)
        return sample_result(), 0

    monkeypatch.setattr(gui, "run_repository", fake_run)
    window = gui.Window(root, tmp_path / "workspace")
    window.ref_var.set("main")
    window.base_ref_var.set("v0.3.0")
    window.no_history_var.set(True)
    window.demo()
    window.poll()
    assert window.url.get() == gui.DEMO
    assert window.ref_var.get() == ""
    assert window.base_ref_var.get() == ""
    assert window.no_history_var.get() is False
    assert captured[-1].address == gui.DEMO
    assert captured[-1].ref is None and captured[-1].base_ref is None
    assert captured[-1].no_history is False

    archive = tmp_path / "snapshot.zip"
    archive.write_bytes(b"PK")
    monkeypatch.setattr("tkinter.filedialog.askopenfilename", lambda **kwargs: str(archive))
    window.choose()
    window.poll()
    assert captured[-1].archive == str(archive)
    assert captured[-1].base_archive is None


def test_url_refs_and_skip_history_update_arguments_and_audit_panel(root, tmp_path, monkeypatch):
    install_sync_thread(monkeypatch)
    monkeypatch.setattr(gui, "parser", future_parser)
    captured = []
    result = sample_result(
        audit={
            "findings": [{}, {}],
            "comparisons": [
                {"role": "shared", "status": "same"},
                {"status": "same"},
                {"status": "different"},
                {"status": "unverified"},
            ],
            "history": {
                "status": "selected",
                "method": "history",
                "entry": "main.py",
                "base": "b" * 40,
                "reason": "自动找到旧版。",
            },
        }
    )

    def fake_run(args, workspace, progress, cancel=None):
        captured.append(args)
        return result, 0

    monkeypatch.setattr(gui, "run_repository", fake_run)
    window = gui.Window(root, tmp_path / "workspace")
    window.url.set(URL)
    window.ref_var.set("v2")
    window.base_ref_var.set("v0.3.0")
    window.no_history_var.set(True)
    window.start()
    window.poll()
    assert captured[-1].ref == "v2"
    assert captured[-1].base_ref == "v0.3.0"
    assert captured[-1].no_history is False
    assert window.audit_panel.winfo_manager() == "pack"
    assert window.audit_title.cget("text") == "待复核 2 处"
    assert window.audit_compare.cget("text") == "已比较两版：一致 1 项 · 不同 1 项 · 无法核验 1 项"
    assert "历史查找：已自动选中旧版" in window.audit_history.cget("text")
    assert "待复核 2 处" in window.info.cget("text")
    assert "已比较两版" in window.info.cget("text")

    window.base_ref_var.set("")
    window.ref_var.set("")
    window.no_history_var.set(True)
    result["audit"] = {
        "findings": [],
        "comparisons": [],
        "history": {"status": "skipped", "reason": "按设置跳过"},
    }
    window.start()
    window.poll()
    assert captured[-1].base_ref is None
    assert captured[-1].no_history is True
    assert window.audit_title.cget("text") == "待复核 0 处"
    assert window.audit_compare.cget("text") == "未比较到两版"
    assert "已跳过" in window.audit_history.cget("text")


def test_compare_two_local_zips_and_cancel(root, tmp_path, monkeypatch):
    install_sync_thread(monkeypatch)
    monkeypatch.setattr(gui, "parser", future_parser)
    captured = []

    def fake_run(args, workspace, progress, cancel=None):
        captured.append(args)
        return sample_result(), 0

    monkeypatch.setattr(gui, "run_repository", fake_run)
    old = tmp_path / "old.zip"
    new = tmp_path / "new.zip"
    old.write_bytes(b"PK-old")
    new.write_bytes(b"PK-new")
    titles = []
    picks = iter([str(old), str(new)])

    def ask(**kwargs):
        titles.append(kwargs["title"])
        return next(picks)

    monkeypatch.setattr("tkinter.filedialog.askopenfilename", ask)
    window = gui.Window(root, tmp_path / "workspace")
    window.compare_zips()
    window.poll()
    assert len(titles) == 2
    assert "旧版" in titles[0] and "当前" in titles[1]
    assert captured[-1].archive == str(new)
    assert captured[-1].base_archive == str(old)
    assert captured[-1].no_history is False

    picks = iter([str(old), ""])
    count = len(captured)
    window.compare_zips()
    assert len(captured) == count
    assert window.running is False


def test_invalid_input_and_worker_failure_are_explained(root, tmp_path, monkeypatch):
    install_sync_thread(monkeypatch)
    calls = []

    def fail_if_called(*args):
        calls.append(args)
        raise AssertionError("should not run")

    monkeypatch.setattr(gui, "run_repository", fail_if_called)
    window = gui.Window(root, tmp_path / "workspace")
    window.url.set("https://example.org/not-github")
    window.start()
    assert not calls
    assert window.running is False
    assert "github" not in window.info.cget("text").lower() or "公开" in window.info.cget("text")

    def broken(*args):
        raise OSError("disk")

    monkeypatch.setattr(gui, "run_repository", broken)
    window.url.set(URL)
    window.start()
    assert window.running is True
    window.poll()
    assert window.running is False
    assert "无法完成处理（OSError）" in window.info.cget("text")
    assert str(window.entry["state"]) == "normal"
    assert str(window.compare_zip["state"]) == "normal"
    assert window.audit_panel.winfo_manager() == ""
