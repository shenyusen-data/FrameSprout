import base64
import hashlib
import io
import json
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import pytest

from framesprout import history

CURRENT = "4" * 40
CHANGE = "3" * 40
BASE = "2" * 40
OLDER = "1" * 40
PASSWD = "a" * 40


def archive(files, sha):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.comment = sha.encode("ascii")
        for path, content in files.items():
            z.writestr(
                "repo/" + path,
                content.encode("utf-8") if isinstance(content, str) else content,
            )
    return buffer.getvalue()


def notebook(cells, **extra):
    return json.dumps(
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {"kernelspec": {"name": "python3"}},
            "cells": cells,
            **extra,
        },
        ensure_ascii=False,
    ).encode("utf-8")


class Reply:
    def __init__(self, body=b"", status=200, headers=None):
        self._stream = io.BytesIO(body)
        self.status = status
        self.headers = headers or {}

    def read(self, size=-1):
        return self._stream.read(size)

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def json_reply(payload, status=200):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return Reply(
        body,
        status=status,
        headers={"Content-Length": str(len(body)), "Content-Type": "application/json"},
    )


def content_reply(raw, path, encoding="base64"):
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    content = base64.b64encode(raw).decode("ascii") if encoding == "base64" else ""
    return json_reply(
        {
            "type": "file",
            "path": path,
            "sha": hashlib.sha1(f"blob {len(raw)}\0".encode("ascii") + raw).hexdigest(),
            "size": len(raw),
            "encoding": encoding,
            "content": content,
        }
    )


def http_error(request, code):
    return urllib.error.HTTPError(request.full_url, code, "test error", {}, io.BytesIO(b""))


def install_network(monkeypatch, handler):
    calls = []

    def open_url(_opener, request, timeout=None):
        call = {
            "url": request.full_url,
            "method": request.get_method(),
            "headers": {key.lower(): value for key, value in request.header_items()},
            "timeout": timeout,
        }
        calls.append(call)
        value = handler(request, call)
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_url)
    return calls


def serve(
    monkeypatch,
    *,
    commits=None,
    contents=None,
    archives=None,
    raw_contents=None,
    custom=None,
):
    commits = commits or {}
    contents = contents or {}
    archives = archives or {}
    raw_contents = raw_contents or {}

    def handler(request, call):
        if custom is not None:
            handled = custom(request, call)
            if handled is not None:
                return handled
        parsed = urllib.parse.urlsplit(request.full_url)
        segments = urllib.parse.unquote(parsed.path).strip("/").split("/")
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.hostname == "api.github.com":
            if len(segments) >= 4 and segments[3] == "commits":
                entry = query["path"][0]
                value = commits.get(entry)
                if isinstance(value, BaseException):
                    raise value
                if value is None:
                    raise http_error(request, 404)
                return value if isinstance(value, Reply) else json_reply(value)
            if len(segments) >= 5 and segments[3] == "contents":
                entry = "/".join(segments[4:])
                ref = query["ref"][0]
                accept = call["headers"].get("accept", "")
                if "vnd.github.raw" in accept and (entry, ref) in raw_contents:
                    raw = raw_contents[(entry, ref)]
                    if isinstance(raw, BaseException):
                        raise raw
                    return Reply(
                        raw if isinstance(raw, bytes) else raw.encode("utf-8"),
                        headers={"Content-Type": "application/octet-stream"},
                    )
                value = contents.get((entry, ref))
                if value is None:
                    raise http_error(request, 404)
                if isinstance(value, BaseException):
                    raise value
                if isinstance(value, Reply):
                    return value
                if isinstance(value, dict):
                    return json_reply(value)
                return content_reply(value, entry)
        if parsed.hostname == "codeload.github.com":
            sha = segments[-1]
            value = archives.get(sha)
            if isinstance(value, BaseException):
                raise value
            if value is None:
                raise http_error(request, 404)
            if isinstance(value, Reply):
                return value
            return Reply(
                value,
                headers={
                    "Content-Length": str(len(value)),
                    "Content-Type": "application/zip",
                },
            )
        raise AssertionError(f"unexpected URL {request.full_url}")

    return install_network(monkeypatch, handler)


def commit(sha, parent=None):
    parents = [] if parent is None else [{"sha": parent}]
    return {"sha": sha, "parents": parents}


def test_selects_latest_calculation_change_and_returns_parent_zip(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "must-not-leak")
    monkeypatch.setenv("GH_TOKEN", "must-not-leak")
    current = 'value = 1 + 3\nprint("finished")\n'
    parent = 'value = 1 + 1\nprint("done")\n'
    old_zip = archive({"main.py": parent}, BASE)
    calls = serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={("main.py", BASE): parent},
        archives={BASE: old_zip},
    )

    result, payload = history.find_base(
        "org/app",
        CURRENT,
        [("main.py", [("", current)])],
    )

    assert result == {
        "status": "selected",
        "reason": result["reason"],
        "base": BASE,
        "entry": "main.py",
        "change": CURRENT,
        "method": "history",
    }
    assert payload == old_zip
    assert "相关计算变更" in result["reason"] and "父提交" in result["reason"]
    assert len(calls) == 3
    assert {urllib.parse.urlsplit(call["url"]).hostname for call in calls} == {
        "api.github.com",
        "codeload.github.com",
    }
    assert all(call["method"] == "GET" and call["timeout"] > 0 for call in calls)
    for call in calls:
        assert "authorization" not in call["headers"]
        assert all("must-not-leak" not in value for value in call["headers"].values())

    list_call, content_call, zip_call = calls
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(list_call["url"]).query)
    assert query == {"sha": [CURRENT], "path": ["main.py"], "per_page": ["8"]}
    assert list_call["headers"]["accept"] == "application/vnd.github+json"
    assert list_call["headers"]["x-github-api-version"] == "2022-11-28"
    assert list_call["headers"]["user-agent"] == "FrameSprout/0.4"
    content_query = urllib.parse.parse_qs(urllib.parse.urlsplit(content_call["url"]).query)
    assert content_query == {"ref": [BASE]}
    assert content_call["url"].startswith("https://api.github.com/repos/org/app/contents/main.py?")
    assert zip_call["url"] == f"https://codeload.github.com/org/app/zip/{BASE}"
    assert zip_call["headers"]["accept"] == "application/zip"


def test_skips_comment_docstring_and_pure_hint_changes_without_refetching(monkeypatch):
    current = '"new doc"\n# new comment\nx = 1 + 3\nprint("finished")\n'
    middle = '"old doc"\n# old comment\nx = 1 + 3\nprint("done")\n'
    older = "x = 1 + 2\n"
    old_zip = archive({"main.py": older}, BASE)
    calls = serve(
        monkeypatch,
        commits={
            "main.py": [
                commit(CURRENT, CHANGE),
                commit(CHANGE, BASE),
            ]
        },
        contents={
            ("main.py", CHANGE): middle,
            ("main.py", BASE): older,
        },
        archives={BASE: old_zip},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", current)])])

    assert result["status"] == "selected"
    assert result["change"] == CHANGE and result["base"] == BASE
    assert payload == old_zip
    assert "已跳过 1 次" in result["reason"]
    content_refs = [
        urllib.parse.parse_qs(urllib.parse.urlsplit(call["url"]).query)["ref"][0]
        for call in calls
        if "/contents/" in call["url"]
    ]
    assert content_refs == [CHANGE, BASE]
    assert len(calls) == 4


def test_notebook_markdown_outputs_comments_and_cell_layout_are_ignored(monkeypatch):
    def cell(kind, source, **extra):
        return {
            "cell_type": kind,
            "metadata": {},
            "source": source,
            **extra,
        }

    current_units = [
        ("cell 2", "x = 1 + 3  # latest wording\n"),
        ("cell 4", "print('finished')\n"),
    ]
    middle_bytes = notebook(
        [
            cell("markdown", "# old title"),
            cell(
                "code",
                ["# comment\n", "x = 1 + 3\n", "print('done')\n"],
                execution_count=7,
                outputs=[{"output_type": "stream", "text": "done"}],
            ),
        ]
    )
    older_bytes = notebook(
        [
            cell("code", "x = 1 + 2\nprint('done')\n"),
            cell("markdown", "# older title"),
        ]
    )
    old_zip = archive({"analysis.ipynb": older_bytes}, BASE)
    calls = serve(
        monkeypatch,
        commits={
            "analysis.ipynb": [
                commit(CURRENT, CHANGE),
                commit(CHANGE, BASE),
            ]
        },
        contents={
            ("analysis.ipynb", CHANGE): middle_bytes,
            ("analysis.ipynb", BASE): older_bytes,
        },
        archives={BASE: old_zip},
    )

    result, payload = history.find_base("org/app", CURRENT, [("analysis.ipynb", current_units)])

    assert result["status"] == "selected"
    assert result["base"] == BASE and result["change"] == CHANGE
    assert payload == old_zip
    assert len(calls) == 4


@pytest.mark.parametrize(
    "older,current,selected",
    [
        ('x = [1]\nprint("done")\n', 'x = [1]\nprint("finished")\n', False),
        ("x = [1]\nprint(x)\n", "x = [1]\nprint(len(x))\n", True),
        (
            'x = [1]\nplt.title("done")\nplt.xlabel("old")\n',
            'x = [1]\nplt.title("finished")\nplt.xlabel("new")\n',
            False,
        ),
        ("x = [1]\nplt.scatter(x)\n", "x = [1]\nplt.scatter(len(x))\n", True),
    ],
)
def test_display_text_is_ignored_but_displayed_calculation_is_kept(
    monkeypatch, older, current, selected
):
    old_zip = archive({"main.py": older}, BASE)
    archives = {BASE: old_zip} if selected else {}
    calls = serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={("main.py", BASE): older},
        archives=archives,
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", current)])])

    if selected:
        assert result["status"] == "selected" and payload == old_zip
    else:
        assert result["status"] == "unavailable" and payload is None
        assert "计算变更" in result["reason"]
        assert len(calls) == 2


def test_first_addition_is_skipped_then_next_entry_is_selected(monkeypatch):
    old_zip = archive({"main.py": "x = 1\n"}, BASE)
    calls = serve(
        monkeypatch,
        commits={
            "new.py": [commit(CURRENT, None)],
            "main.py": [commit(CHANGE, BASE)],
        },
        contents={("main.py", BASE): "x = 1\n"},
        archives={BASE: old_zip},
    )

    result, payload = history.find_base(
        "org/app",
        CURRENT,
        [
            ("new.py", [("", "x = 2\n")]),
            ("main.py", [("", "x = 2\n")]),
        ],
    )

    assert result["status"] == "selected"
    assert result["entry"] == "main.py"
    assert result["change"] == CHANGE and result["base"] == BASE
    assert payload == old_zip
    assert "首次新增" in result["reason"]
    assert len(calls) == 4


def test_parent_404_is_treated_as_no_comparable_old_version(monkeypatch):
    calls = serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x = 2\n")])])

    assert result["status"] == "unavailable" and payload is None
    assert "首次新增" in result["reason"] and "可比旧版" in result["reason"]
    assert len(calls) == 2
    assert all("codeload.github.com" not in call["url"] for call in calls)


def test_commit_not_touching_entry_is_ignored(monkeypatch):
    current = "x = 1 + 3\n"
    middle = "x = 1 + 3\n"
    older = "x = 1 + 2\n"
    old_zip = archive({"main.py": older}, BASE)
    serve(
        monkeypatch,
        commits={
            "main.py": [
                commit(CURRENT, CHANGE),  # simulated README-only commit
                commit(CHANGE, BASE),
            ]
        },
        contents={
            ("main.py", CHANGE): middle,
            ("main.py", BASE): older,
        },
        archives={BASE: old_zip},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", current)])])

    assert result["status"] == "selected"
    assert result["change"] == CHANGE and result["base"] == BASE
    assert payload == old_zip


def test_first_viable_priority_entry_wins(monkeypatch):
    old_zip = archive({"a.py": "x = 1\n"}, BASE)
    calls = serve(
        monkeypatch,
        commits={
            "a.py": [commit(CURRENT, BASE)],
            "b.py": [],
        },
        contents={("a.py", BASE): "x = 1\n"},
        archives={BASE: old_zip},
    )

    result, payload = history.find_base(
        "org/app",
        CURRENT,
        [("a.py", [("", "x = 2\n")]), ("b.py", [("", "x = 3\n")])],
    )

    assert result["status"] == "selected" and result["entry"] == "a.py"
    assert payload == old_zip
    queried_paths = [
        urllib.parse.parse_qs(urllib.parse.urlsplit(call["url"]).query)["path"][0]
        for call in calls
        if "/commits?" in call["url"]
    ]
    assert queried_paths == ["a.py"]


@pytest.mark.parametrize(
    "repo,commit_id,entries",
    [
        ("org/app?x=1", CURRENT, [("main.py", [("", "x=1")])]),
        ("org/../app", CURRENT, [("main.py", [("", "x=1")])]),
        ("org/app.git", CURRENT, [("main.py", [("", "x=1")])]),
        ("org/app", "a" * 39, [("main.py", [("", "x=1")])]),
        ("org/app", None, [("main.py", [("", "x=1")])]),
        ("org/app", "0" * 40, [("main.py", [("", "x=1")])]),
        ("org/app", CURRENT, [("../main.py", [("", "x=1")])]),
        ("org/app", CURRENT, [("/main.py", [("", "x=1")])]),
        ("org/app", CURRENT, [("README.md", [("", "text")])]),
        ("org/app", CURRENT, [("main?x.py", [("", "x=1")])]),
        ("org/app", CURRENT, [("main.py", [("", 123)])]),
        ("org/app", CURRENT, "not-a-list"),
    ],
)
def test_invalid_inputs_are_unavailable_without_network(monkeypatch, repo, commit_id, entries):
    calls = install_network(
        monkeypatch,
        lambda request, call: pytest.fail(f"must not request {request.full_url}"),
    )

    result, payload = history.find_base(repo, commit_id, entries)

    assert result["status"] == "unavailable"
    assert result["reason"]
    assert payload is None
    assert calls == []


def test_empty_entries_are_unavailable_without_network(monkeypatch):
    calls = install_network(
        monkeypatch,
        lambda request, call: pytest.fail(f"must not request {request.full_url}"),
    )

    result, payload = history.find_base("org/app", CURRENT, [])

    assert result["status"] == "unavailable" and payload is None
    assert "没有可查询" in result["reason"]
    assert calls == []


@pytest.mark.parametrize(
    "kind,needle",
    [
        ("403", "HTTP 403"),
        ("429", "HTTP 429"),
        ("500", "HTTP 500"),
        ("json", "格式无效"),
        ("dict", "格式无效"),
        ("timeout", "网络或超时"),
        ("url", "网络或超时"),
        ("runtime", "RuntimeError"),
    ],
)
def test_http_and_malformed_failures_never_break_main_analysis(monkeypatch, kind, needle):
    def handler(request, call):
        if kind.isdigit():
            raise http_error(request, int(kind))
        if kind == "json":
            return Reply(b"{bad", headers={"Content-Type": "application/json"})
        if kind == "dict":
            return json_reply({"message": "not a list"})
        if kind == "timeout":
            raise TimeoutError()
        if kind == "url":
            raise urllib.error.URLError("offline")
        raise RuntimeError("boom")

    install_network(monkeypatch, handler)
    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x=1")])])

    assert result["status"] == "unavailable" and payload is None
    assert needle in result["reason"]


def test_redirect_status_and_redirect_handler_are_rejected(monkeypatch):
    install_network(
        monkeypatch,
        lambda request, call: Reply(
            b"", status=302, headers={"Location": "https://example.org/elsewhere"}
        ),
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x=1")])])

    assert result["status"] == "unavailable" and payload is None
    assert "重定向" in result["reason"]
    with pytest.raises(history._Stop, match="重定向"):
        history._NoRedirect().redirect_request(
            None, None, None, None, None, "https://example.org/elsewhere"
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"not": "a list"},
        [{"sha": "bad", "parents": []}],
        [{"sha": CURRENT, "parents": "invalid"}],
        [{"sha": CURRENT, "parents": [{"sha": "bad"}]}],
        [{"sha": CURRENT, "parents": [{"sha": CURRENT}]}],
    ],
)
def test_malformed_commit_history_is_not_silently_ignored(monkeypatch, payload):
    serve(monkeypatch, commits={"main.py": payload})

    result, old_zip = history.find_base("org/app", CURRENT, [("main.py", [("", "x=1")])])

    assert result["status"] == "unavailable" and old_zip is None
    assert "格式无效" in result["reason"]


@pytest.mark.parametrize(
    "payload,needle",
    [
        (
            {
                "type": "file",
                "path": "other.py",
                "size": 1,
                "encoding": "base64",
                "content": "eA==",
            },
            "路径",
        ),
        (
            {"type": "file", "path": "main.py", "size": -1, "encoding": "base64", "content": ""},
            "大小",
        ),
        (
            {
                "type": "file",
                "path": "main.py",
                "size": 2 * 1024 * 1024 + 1,
                "encoding": "base64",
                "content": "",
            },
            "读取预算",
        ),
        (
            {"type": "file", "path": "main.py", "size": 1, "encoding": "utf-8", "content": "x"},
            "编码",
        ),
        (
            {"type": "file", "path": "main.py", "size": 1, "encoding": "base64", "content": "!!!"},
            "解码",
        ),
        (
            {"type": "file", "path": "main.py", "size": 2, "encoding": "base64", "content": "eA=="},
            "大小",
        ),
        (
            {
                "type": "file",
                "path": "main.py",
                "sha": "a" * 40,
                "size": 1,
                "encoding": "base64",
                "content": "eA==",
            },
            "哈希",
        ),
    ],
)
def test_invalid_content_metadata_is_rejected(monkeypatch, payload, needle):
    serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={("main.py", BASE): payload},
    )

    result, old_zip = history.find_base("org/app", CURRENT, [("main.py", [("", "x=2")])])

    assert result["status"] == "unavailable" and old_zip is None
    assert needle in result["reason"]


@pytest.mark.parametrize("kind", ["comment", "content", "broken"])
def test_parent_zip_is_verified_before_selection(monkeypatch, kind):
    older = "x = 1\n"
    if kind == "comment":
        old_zip = archive({"main.py": older}, OLDER)
    elif kind == "content":
        old_zip = archive({"main.py": "x = 999\n"}, BASE)
    else:
        old_zip = b"not a zip archive"
    serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={("main.py", BASE): older},
        archives={BASE: old_zip},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x = 2\n")])])

    assert result["status"] == "unavailable" and payload is None
    if kind == "comment":
        assert "提交标记" in result["reason"]
    elif kind == "content":
        assert "内容不一致" in result["reason"]
    else:
        assert "ZIP" in result["reason"]


def test_raw_media_fallback_is_bounded_and_has_no_auth(monkeypatch):
    older = "x = 1\n"
    old_zip = archive({"main.py": older}, BASE)
    marker = {
        "type": "file",
        "path": "main.py",
        "size": len(older.encode("utf-8")),
        "encoding": "none",
        "content": "",
    }
    calls = serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={("main.py", BASE): marker},
        raw_contents={("main.py", BASE): older},
        archives={BASE: old_zip},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x = 2\n")])])

    assert result["status"] == "selected" and payload == old_zip
    raw_calls = [call for call in calls if "vnd.github.raw" in call["headers"]["accept"]]
    assert len(raw_calls) == 1
    assert "authorization" not in raw_calls[0]["headers"]


def test_request_budget_stops_with_explicit_reason(monkeypatch):
    monkeypatch.setattr(history, "MAX_REQUESTS", 2)
    calls = serve(
        monkeypatch,
        commits={
            "main.py": [
                commit(CURRENT, CHANGE),
                commit(CHANGE, BASE),
            ]
        },
        contents={
            ("main.py", CHANGE): "x = 2\n",
            ("main.py", BASE): "x = 2\n",
        },
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x = 2\n")])])

    assert result["status"] == "unavailable" and payload is None
    assert "请求预算" in result["reason"]
    assert len(calls) == 2


def test_time_budget_stops_with_explicit_reason(monkeypatch):
    monkeypatch.setattr(history, "TOTAL_SECONDS", 0)
    calls = install_network(
        monkeypatch,
        lambda request, call: pytest.fail("time budget should stop before a request"),
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x=1")])])

    assert result["status"] == "unavailable" and payload is None
    assert "时间预算" in result["reason"]
    assert calls == []


def test_commit_scan_limit_is_explicit(monkeypatch):
    monkeypatch.setattr(history, "MAX_COMMITS", 2)
    calls = serve(
        monkeypatch,
        commits={
            "main.py": [
                commit(CURRENT, CHANGE),
                commit(CHANGE, BASE),
            ]
        },
        contents={
            ("main.py", CHANGE): "x = 2\n",
            ("main.py", BASE): "x = 2\n",
        },
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x = 2\n")])])

    assert result["status"] == "unavailable" and payload is None
    assert "最多 2 条提交的预算" in result["reason"]
    assert len(calls) == 3


def test_response_and_file_budgets_stop_downloads(monkeypatch):
    monkeypatch.setattr(history, "API_RESPONSE_BYTES", 8)
    serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x=1")])])

    assert result["status"] == "unavailable" and payload is None
    assert "下载预算" in result["reason"]


def test_current_entry_code_budget_is_explicit(monkeypatch):
    monkeypatch.setattr(history, "ENTRY_CODE_BYTES", 4)
    calls = install_network(
        monkeypatch,
        lambda request, call: pytest.fail("code budget should stop before a request"),
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "x = 123\n")])])

    assert result["status"] == "unavailable" and payload is None
    assert "读取预算" in result["reason"]
    assert calls == []


def test_entry_limit_is_reported(monkeypatch):
    monkeypatch.setattr(history, "MAX_ENTRIES", 1)
    serve(
        monkeypatch,
        commits={"a.py": [], "b.py": []},
    )

    result, payload = history.find_base(
        "org/app",
        CURRENT,
        [("a.py", [("", "x=1")]), ("b.py", [("", "x=2")])],
    )

    assert result["status"] == "unavailable" and payload is None
    assert "仅检查了优先级最高的 1 个入口" in result["reason"]


def test_downloaded_code_is_parsed_never_executed(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    older = 'from pathlib import Path\nPath("executed.txt").write_text("bad")\nx = 1\n'
    current = 'from pathlib import Path\nPath("executed.txt").write_text("bad")\nx = 2\n'
    old_zip = archive({"main.py": older}, BASE)
    serve(
        monkeypatch,
        commits={"main.py": [commit(CURRENT, BASE)]},
        contents={("main.py", BASE): older},
        archives={BASE: old_zip},
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", current)])])

    assert result["status"] == "selected" and payload == old_zip
    assert not (tmp_path / "executed.txt").exists()


def test_invalid_current_syntax_is_unavailable_without_network(monkeypatch):
    calls = install_network(
        monkeypatch,
        lambda request, call: pytest.fail("invalid current syntax should stop locally"),
    )

    result, payload = history.find_base("org/app", CURRENT, [("main.py", [("", "def broken(:\n")])])

    assert result["status"] == "unavailable" and payload is None
    assert "无法可靠解析" in result["reason"]
    assert calls == []
