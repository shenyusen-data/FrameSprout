"""Find a bounded public-history baseline without executing repository code."""

from __future__ import annotations

import ast
import base64
import binascii
import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from urllib.parse import quote, urlencode, urlsplit

from .model import Problem, relpath
from .snapshot import MAX_BYTES, MIB, Snapshot

API_ROOT = "https://api.github.com"
CODELOAD_ROOT = "https://codeload.github.com"
USER_AGENT = "FrameSprout/0.4"
API_VERSION = "2022-11-28"

MAX_REQUESTS = 12
MAX_ENTRIES = 8
MAX_COMMITS = 8
TOTAL_SECONDS = 15.0
REQUEST_SECONDS = 6.0
API_RESPONSE_BYTES = 4 * MIB
CONTENT_BYTES = 2 * MIB
ENTRY_CODE_BYTES = 2 * MIB
TOTAL_CODE_BYTES = 16 * MIB

SHA = re.compile(r"[0-9a-fA-F]{40}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
DISPLAY_MARKER = "__framesprout_history_display__"
DISPLAY_CALLS = {
    "print",
    "builtins.print",
    "display",
    "pprint",
    "pprint.pprint",
    "IPython.display.display",
}
WRITE_CALLS = {"sys.stdout.write", "sys.stderr.write"}
DISPLAY_METHODS = {
    "annotate",
    "bar",
    "barh",
    "boxplot",
    "colorbar",
    "figure",
    "grid",
    "heatmap",
    "hist",
    "legend",
    "plot",
    "savefig",
    "scatter",
    "set_style",
    "set_theme",
    "set_title",
    "set_xlabel",
    "set_ylabel",
    "set_xticks",
    "set_yticks",
    "show",
    "subplots",
    "subtitle",
    "suptitle",
    "text",
    "tight_layout",
    "title",
    "xlabel",
    "xlim",
    "xticks",
    "ylabel",
    "ylim",
    "yticks",
}


class _Stop(Exception):
    """A bounded history lookup cannot safely produce a baseline."""


class _EntryUnknown(Exception):
    """A specific entry cannot be compared reliably; try the next priority entry."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise _Stop("GitHub 返回了重定向，已按只读官方端点限制停止历史查询。")


class _Normalizer(ast.NodeTransformer):
    """Remove comments, docstrings and presentation-only hints from syntax trees."""

    def _docless(self, node):
        node.body = list(node.body)
        if node.body and _is_docstring(node.body[0]):
            node.body = node.body[1:]
        return self.generic_visit(node)

    def visit_Module(self, node):
        return self._docless(node)

    def visit_ClassDef(self, node):
        return self._docless(node)

    def visit_FunctionDef(self, node):
        return self._docless(node)

    def visit_AsyncFunctionDef(self, node):
        return self._docless(node)

    def visit_If(self, node):
        node = self.generic_visit(node)
        if not node.body and not node.orelse and _harmless_guard(node.test):
            return None
        return node

    def visit_Expr(self, node):
        call = node.value
        if isinstance(call, ast.Call) and _is_display_call(call):
            kept = _display_parts(call)
            if not kept:
                return None
            replacement = ast.Expr(
                value=ast.Call(
                    func=ast.Name(id=DISPLAY_MARKER, ctx=ast.Load()),
                    args=kept,
                    keywords=[],
                )
            )
            return ast.copy_location(replacement, node)
        return self.generic_visit(node)


@dataclass(frozen=True)
class _Content:
    raw: bytes | None
    fingerprint: tuple[str, ...] | None


class _Budget:
    def __init__(self):
        self.requests = 0
        self.deadline = time.monotonic() + TOTAL_SECONDS
        self.opener = None

    def remaining(self):
        return self.deadline - time.monotonic()

    def take(self):
        if self.requests >= MAX_REQUESTS:
            raise _Stop(f"历史对照超出请求预算（最多 {MAX_REQUESTS} 次只读请求），已停止。")
        remaining = self.remaining()
        if remaining <= 0:
            raise _Stop(f"历史对照超过 {TOTAL_SECONDS:g} 秒时间预算，已停止。")
        self.requests += 1
        return remaining

    def check(self):
        if self.remaining() <= 0:
            raise _Stop(f"历史对照超过 {TOTAL_SECONDS:g} 秒时间预算，已停止。")

    def open(self, request):
        self.take()
        if self.opener is None:
            self.opener = urllib.request.build_opener(_NoRedirect())
        self.check()
        timeout = min(REQUEST_SECONDS, self.remaining())
        return self.opener.open(request, timeout=timeout)


def _is_docstring(node):
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted(node.value)
        return f"{prefix}.{node.attr}" if prefix else ""
    return ""


def _harmless_guard(test):
    if isinstance(test, ast.Constant):
        return True
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def _display_name(call):
    name = _dotted(call.func)
    if name in DISPLAY_CALLS or name in WRITE_CALLS:
        return True
    if not isinstance(call.func, ast.Attribute):
        return False
    if call.func.attr not in DISPLAY_METHODS:
        return False
    owner = _dotted(call.func.value)
    if call.func.attr == "show":
        return not call.args and not call.keywords
    # Keep data-bearing arguments through _display_parts. This only recognizes
    # presentation calls whose constant labels, style and layout do not alter
    # the computed tables.
    return bool(owner)


def _is_display_call(call):
    return _display_name(call)


def _constant_expr(node):
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.JoinedStr):
        return all(
            isinstance(part, ast.Constant)
            or (
                isinstance(part, ast.FormattedValue)
                and _constant_expr(part.value)
                and (part.format_spec is None or _constant_expr(part.format_spec))
            )
            for part in node.values
        )
    return False


def _computation_part(node):
    """Keep expressions whose values can affect computation, ignore static labels."""
    if _constant_expr(node):
        return None
    if isinstance(node, ast.JoinedStr):
        values = [
            part.value
            for part in node.values
            if isinstance(part, ast.FormattedValue) and not _constant_expr(part.value)
        ]
        if not values:
            return None
        if len(values) == 1:
            return values[0]
        return ast.Tuple(elts=values, ctx=ast.Load())
    return node


def _display_parts(call):
    """Return only values that could carry calculation or display state."""
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "show"
        and _dotted(call.func.value) in {"plt", "pyplot", "matplotlib.pyplot"}
    ):
        return []
    kept = []
    for arg in call.args:
        part = _computation_part(arg)
        if part is not None:
            kept.append(part)
    for keyword in call.keywords:
        if keyword.arg in {"sep", "end", "file", "flush"}:
            continue
        part = _computation_part(keyword.value)
        if part is not None:
            kept.append(ast.keyword(arg=keyword.arg, value=part))
    return kept


def _sources_fingerprint(sources):
    try:
        normalizer = _Normalizer()
        result = []
        for source in sources:
            tree = ast.parse(source)
            tree = normalizer.visit(tree)
            if not isinstance(tree, ast.Module):
                return None
            result.extend(ast.dump(statement, include_attributes=False) for statement in tree.body)
        return tuple(result)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return None


def _units_sources(units):
    if not isinstance(units, (list, tuple)):
        return None
    sources = []
    total = 0
    for item in units:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or not isinstance(item[0], str)
            or not isinstance(item[1], str)
        ):
            return None
        try:
            size = len(item[1].encode("utf-8"))
        except UnicodeError:
            return None
        if size > ENTRY_CODE_BYTES:
            raise _Stop("当前入口代码超出历史对照读取预算，已跳过。")
        total += size
        if total > TOTAL_CODE_BYTES:
            raise _Stop("当前入口代码总量超出历史对照读取预算，已跳过。")
        sources.append(item[1])
    if not sources:
        return []
    return sources


def _bytes_sources(raw, path):
    try:
        if path.lower().endswith(".py"):
            return [raw.decode("utf-8-sig")]
        doc = json.loads(
            raw.decode("utf-8-sig"),
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        if not isinstance(doc, dict) or not isinstance(doc.get("cells"), list):
            return None
        sources = []
        for cell in doc["cells"]:
            if not isinstance(cell, dict):
                return None
            if cell.get("cell_type") != "code":
                continue
            source = cell.get("source", "")
            if isinstance(source, list) and all(isinstance(line, str) for line in source):
                source = "".join(source)
            if not isinstance(source, str):
                return None
            sources.append(source)
        return sources
    except (UnicodeError, ValueError, TypeError, RecursionError):
        return None


def _bytes_fingerprint(raw, path):
    sources = _bytes_sources(raw, path)
    if sources is None:
        return None
    return _sources_fingerprint(sources)


def _valid_sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        return None
    value = value.lower()
    return None if value == "0" * 40 else value


def _valid_repo(repo):
    if not isinstance(repo, str) or not REPO.fullmatch(repo):
        return False
    name = repo.split("/", 1)[1]
    return name not in {".", ".."} and not name.endswith(".git")


def _official(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return False
    if parsed.hostname == "api.github.com":
        return parsed.port is None and parsed.path.startswith("/repos/")
    if parsed.hostname == "codeload.github.com":
        return parsed.port is None and parsed.path.startswith("/") and "/zip/" in parsed.path
    return False


def _request(url, headers, limit, budget):
    if not _official(url):
        raise _Stop("历史查询拒绝了非 GitHub 官方地址。")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with budget.open(request) as response:
            status = getattr(response, "status", None)
            if status is None and hasattr(response, "getcode"):
                status = response.getcode()
            if isinstance(status, int) and 300 <= status < 400:
                raise _Stop("GitHub 返回了重定向，已按只读官方端点限制停止历史查询。")
            headers_obj = getattr(response, "headers", {})
            declared = headers_obj.get("Content-Length") if headers_obj else None
            if declared is not None:
                try:
                    length = int(declared)
                except (TypeError, ValueError) as exc:
                    raise _Stop("GitHub 响应长度无效，已停止历史对照。") from exc
                if length < 0:
                    raise _Stop("GitHub 响应长度无效，已停止历史对照。")
                if length > limit:
                    raise _Stop("GitHub 响应超过历史对照下载预算，已停止。")
            data = bytearray()
            while True:
                budget.check()
                block = response.read(64 * 1024)
                if not block:
                    break
                if not isinstance(block, (bytes, bytearray, memoryview)):
                    raise _Stop("GitHub 返回了无法识别的响应内容。")
                data.extend(block)
                if len(data) > limit:
                    raise _Stop("GitHub 响应超过历史对照下载预算，已停止。")
            return bytes(data)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 404:
            raise _Stop("GitHub API 返回 HTTP 404，未找到公开提交历史或版本。") from exc
        if code in {403, 429}:
            raise _Stop(f"GitHub API 返回 HTTP {code}，可能触发只读访问限流，已跳过历史对照。") from exc
        raise _Stop(f"GitHub API 返回 HTTP {code}，已跳过历史对照。") from exc
    except _Stop:
        raise
    except (TimeoutError, urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise _Stop("无法连接 GitHub 官方只读接口（网络或超时），已跳过历史对照。") from exc


def _api_json(url, budget):
    raw = _request(
        url,
        {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        },
        API_RESPONSE_BYTES,
        budget,
    )
    try:
        return json.loads(
            raw.decode("utf-8"),
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise _Stop("GitHub 历史接口返回格式无效，已跳过历史对照。") from exc


def _list_commits(repo, commit, entry, budget):
    query = urlencode({"sha": commit, "path": entry, "per_page": MAX_COMMITS})
    url = f"{API_ROOT}/repos/{quote(repo, safe='/')}/commits?{query}"
    payload = _api_json(url, budget)
    if not isinstance(payload, list):
        raise _Stop("GitHub 提交历史响应格式无效，已跳过历史对照。")
    commits = []
    for item in payload[:MAX_COMMITS]:
        if not isinstance(item, dict):
            raise _Stop("GitHub 提交历史响应格式无效，已跳过历史对照。")
        change = _valid_sha(item.get("sha"))
        parents = item.get("parents")
        if change is None or not isinstance(parents, list):
            raise _Stop("GitHub 提交历史响应格式无效，已跳过历史对照。")
        base = None
        if parents:
            first = parents[0]
            if not isinstance(first, dict):
                raise _Stop("GitHub 提交历史响应格式无效，已跳过历史对照。")
            base = _valid_sha(first.get("sha"))
            if base is None or base == change:
                raise _Stop("GitHub 提交历史响应格式无效，已跳过历史对照。")
        commits.append((change, base))
    return commits


def _decode_content(payload, path):
    if not isinstance(payload, dict):
        raise _Stop("GitHub 文件内容响应格式无效，已跳过历史对照。")
    if "path" in payload and payload["path"] != path:
        raise _Stop("GitHub 返回的文件路径与请求不一致，已跳过历史对照。")
    if payload.get("type") != "file":
        return None
    size = payload.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise _Stop("GitHub 文件内容响应缺少有效大小，已跳过历史对照。")
    if size > CONTENT_BYTES:
        raise _Stop("历史入口文件超过读取预算，已跳过历史对照。")
    encoding = payload.get("encoding")
    content = payload.get("content")
    if encoding == "none" and content == "":
        return None
    if encoding != "base64" or not isinstance(content, str):
        raise _Stop("GitHub 文件内容编码无效，已跳过历史对照。")
    if len(content) > (CONTENT_BYTES * 2):
        raise _Stop("历史入口文件超过读取预算，已跳过历史对照。")
    compact = "".join(content.split())
    try:
        raw = base64.b64decode(compact, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise _Stop("GitHub 文件内容无法解码，已跳过历史对照。") from exc
    if len(raw) != size:
        raise _Stop("GitHub 文件内容大小与声明不一致，已跳过历史对照。")
    return raw


def _check_blob_sha(payload, raw):
    if "sha" not in payload:
        return
    claimed = _valid_sha(payload.get("sha"))
    if claimed is None:
        raise _Stop("GitHub 文件内容响应哈希无效，已跳过历史对照。")
    actual = hashlib.sha1(f"blob {len(raw)}\0".encode("ascii") + raw).hexdigest()
    if claimed != actual:
        raise _Stop("GitHub 文件内容与声明哈希不一致，已跳过历史对照。")


def _content(repo, commit, entry, budget):
    url = (
        f"{API_ROOT}/repos/{quote(repo, safe='/')}/contents/"
        f"{quote(entry, safe='/')}?ref={quote(commit)}"
    )
    try:
        payload = _api_json(url, budget)
    except _Stop as exc:
        if "HTTP 404" in str(exc):
            return None
        raise
    if isinstance(payload, dict) and payload.get("encoding") == "none":
        if payload.get("path") not in (None, entry) or payload.get("type") != "file":
            raise _Stop("GitHub 返回的文件路径或类型无效，已跳过历史对照。")
        size = payload.get("size")
        if isinstance(size, int) and not isinstance(size, bool):
            if size > CONTENT_BYTES:
                raise _Stop("历史入口文件超过读取预算，已跳过历史对照。")
        raw = _request(
            url,
            {
                "Accept": "application/vnd.github.raw+json",
                "X-GitHub-Api-Version": API_VERSION,
            },
            CONTENT_BYTES,
            budget,
        )
        _check_blob_sha(payload, raw)
    else:
        raw = _decode_content(payload, entry)
        if raw is None:
            return None
        _check_blob_sha(payload, raw)
    return _Content(raw=raw, fingerprint=_bytes_fingerprint(raw, entry))


def _download_archive(repo, base, budget):
    url = f"{CODELOAD_ROOT}/{quote(repo, safe='/')}/zip/{quote(base)}"
    data = _request(
        url,
        {"Accept": "application/zip"},
        MAX_BYTES,
        budget,
    )
    if not data:
        raise _Stop("旧版本 ZIP 为空，已跳过历史对照。")
    return data


def _verify_archive(data, base, entry, expected_raw):
    try:
        snap = Snapshot(data)
        if snap.commit != base:
            raise _Stop("旧版本 ZIP 的提交标记与父提交不一致，已停止历史对照。")
        if entry not in snap.entries:
            raise _Stop("旧版本 ZIP 中不存在已选入口，已停止历史对照。")
        limit = 2 * MIB if entry.lower().endswith(".ipynb") else 512 * 1024
        raw = snap.read(entry, limit)
    except _Stop:
        raise
    except (Problem, OSError, ValueError, UnicodeError, RecursionError, zipfile.BadZipFile) as exc:
        raise _Stop("旧版本 ZIP 损坏、路径不安全或超出读取预算，已停止历史对照。") from exc
    if expected_raw is not None and raw != expected_raw:
        raise _Stop("旧版本 ZIP 中的入口与父提交内容不一致，已停止历史对照。")


def _prepare_entries(entries):
    if not isinstance(entries, (list, tuple)):
        raise _Stop("入口列表格式无效，已跳过历史对照。")
    prepared = []
    seen = set()
    for item in entries:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise _Stop("入口列表格式无效，已跳过历史对照。")
        raw_path, units = item
        try:
            path = relpath(raw_path, (".py", ".ipynb"))
        except Problem as exc:
            raise _Stop("入口路径无效：仅接受仓库内的 .py 或 .ipynb 相对路径。") from exc
        folded = path.casefold()
        if folded in seen:
            if any(existing == path for existing, _ in prepared):
                continue
            raise _Stop("入口路径仅大小写不同，无法可靠核对提交历史。")
        seen.add(folded)
        sources = _units_sources(units)
        if sources is None:
            raise _Stop("入口代码格式无效，已跳过历史对照。")
        prepared.append((path, sources))
    return prepared


def _find_for_entry(repo, current, path, current_fp, budget, counts):
    commits = _list_commits(repo, current, path, budget)
    if len(commits) >= MAX_COMMITS:
        counts["commit_limit"] += 1
    if not commits:
        counts["empty"] += 1
        return None
    cache = {}
    after = _Content(raw=None, fingerprint=current_fp)
    cached_ref = None
    newest = True
    seen_commits = set()
    for change, base in commits:
        if change in seen_commits:
            continue
        seen_commits.add(change)
        if change not in cache:
            if newest or cached_ref == change:
                cache[change] = after
            else:
                fetched = _content(repo, change, path, budget)
                if fetched is None:
                    raise _Stop("GitHub 返回的提交内容缺失，已跳过历史对照。")
                cache[change] = fetched
        newest = False
        if base is None:
            counts["initial"] += 1
            cached_ref = None
            break
        after = cache[change]
        if after.fingerprint is None:
            raise _EntryUnknown
        if base in cache:
            fetched_before = cache[base]
        else:
            fetched_before = _content(repo, base, path, budget)
        if fetched_before is None:
            counts["initial"] += 1
            cached_ref = None
            break
        cache[base] = fetched_before
        if fetched_before.fingerprint is None:
            raise _EntryUnknown
        if after.fingerprint != fetched_before.fingerprint:
            return {
                "entry": path,
                "change": change,
                "base": base,
                "expected_raw": fetched_before.raw,
            }
        counts["irrelevant"] += 1
        cached_ref = base
        after = fetched_before
    return None


def find_base(
    repo: str,
    commit: str | None,
    entries: list[tuple[str, list[tuple[str, str]]]],
) -> tuple[dict, bytes | None]:
    """Return the parent snapshot of the latest calculation change, or unavailable."""
    try:
        if not _valid_repo(repo):
            return {
                "status": "unavailable",
                "reason": "仓库标识无效，已跳过历史对照。",
            }, None
        current = _valid_sha(commit)
        if current is None:
            return {
                "status": "unavailable",
                "reason": "当前快照没有可核对的 40 位 Git 提交号，已跳过历史对照。",
            }, None
        prepared = _prepare_entries(entries)
        if not prepared:
            return {
                "status": "unavailable",
                "reason": "没有可查询历史对照的入口，未生成旧版快照。",
            }, None
        budget = _Budget()
        counts = {
            "empty": 0,
            "initial": 0,
            "irrelevant": 0,
            "unknown": 0,
            "commit_limit": 0,
        }
        limited = len(prepared) > MAX_ENTRIES
        for path, sources in prepared[:MAX_ENTRIES]:
            fingerprint = _sources_fingerprint(sources)
            if fingerprint is None:
                counts["unknown"] += 1
                continue
            try:
                found = _find_for_entry(repo, current, path, fingerprint, budget, counts)
            except _EntryUnknown:
                counts["unknown"] += 1
                continue
            if found is None:
                continue
            data = _download_archive(repo, found["base"], budget)
            _verify_archive(data, found["base"], found["entry"], found["expected_raw"])
            skipped = counts["irrelevant"] + counts["initial"]
            reason = (
                f"找到最近一次相关计算变更 {found['change'][:12]}，"
                f"使用父提交 {found['base'][:12]} 的旧版快照作对照。"
            )
            if skipped:
                reason += f" 已跳过 {skipped} 次仅说明文档、注释、展示提示或首次新增提交。"
            return {
                "status": "selected",
                "reason": reason,
                "base": found["base"],
                "entry": found["entry"],
                "change": found["change"],
                "method": "history",
            }, data
        if counts["unknown"] and not any(counts[key] for key in ("empty", "initial", "irrelevant")):
            reason = "入口代码或其历史版本无法可靠解析，已跳过历史对照。"
        elif counts["irrelevant"] and not any(counts[key] for key in ("empty", "initial")):
            reason = "在已检查的提交中只发现说明文档、注释或展示提示变化，未找到相关计算变更。"
        elif counts["initial"] and not any(counts[key] for key in ("empty", "irrelevant")):
            reason = "所选入口历史只包含首次新增等无可比旧版的提交，未生成历史对照。"
        else:
            reason = "所选入口暂无可用的相关计算历史，未生成历史对照。"
        if limited:
            reason += f" 仅检查了优先级最高的 {MAX_ENTRIES} 个入口。"
        if counts["commit_limit"]:
            reason += f" 提交历史扫描达到每次最多 {MAX_COMMITS} 条提交的预算。"
        return {"status": "unavailable", "reason": reason}, None
    except _Stop as exc:
        return {"status": "unavailable", "reason": str(exc)}, None
    except Exception as exc:  # Never let optional history break the main analysis.
        return {
            "status": "unavailable",
            "reason": f"历史对照查询失败（{type(exc).__name__}），已跳过。",
        }, None
