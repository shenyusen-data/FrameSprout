"""Read selected members of a bounded public GitHub ZIP. Never extract a repository."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import stat
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import PurePosixPath
from urllib.parse import quote

from .model import Problem, check_cancelled, relpath, require

MIB = 1024 * 1024
MAX_BYTES = 40 * MIB
SLUG = re.compile(r"(?:https://github\.com/)?([a-zA-Z0-9][a-zA-Z0-9-]{0,38})/([a-zA-Z0-9_.-]{1,100})/?")
IGNORE = {"venv", "node_modules", "__pycache__", "site-packages", "vendor", "dist", "build"}
READERS = ("read_csv", "read_excel", "read_parquet", "read_json", "read_table", "read_sql")


def github_url(address, ref=None):
    m = SLUG.fullmatch(address.strip())
    require(
        m, "请粘贴公开仓库首页地址，例如 https://github.com/owner/repo 。不接受凭据、子页面或其他站点。"
    )
    owner, name = m.groups()
    name = name.removesuffix(".git")
    require(name and name not in (".", ".."), "仓库名无效。")
    ref = "HEAD" if ref is None else ref
    require(
        isinstance(ref, str)
        and re.fullmatch(r"[A-Za-z0-9_.-][A-Za-z0-9_./-]{0,159}", ref)
        and not any(s in ("", ".", "..") for s in ref.split("/")),
        "分支、标签或提交号无效。",
    )
    return f"{owner}/{name}", f"https://codeload.github.com/{owner}/{name}/zip/{quote(ref)}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Problem("仓库地址发生跳转，请使用 GitHub 上最新的仓库地址。")


def download(url, cancel=None):
    check_cancelled(cancel)
    opener = urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(
        url, headers={"User-Agent": "FrameSprout/0.4", "Accept": "application/zip"}
    )
    end = time.monotonic() + 60
    try:
        with opener.open(request, timeout=5 if cancel is not None else 18) as response:
            size = response.headers.get("Content-Length")
            require(not size or int(size) <= MAX_BYTES, "仓库快照超过 40 MiB，请选用精简仓库。")
            data = bytearray()
            while True:
                check_cancelled(cancel)
                require(time.monotonic() < end, "仓库下载超过 60 秒。")
                block = response.read(65536)
                check_cancelled(cancel)
                if not block:
                    break
                data.extend(block)
                require(len(data) <= MAX_BYTES, "仓库快照超过 40 MiB。")
            return bytes(data)
    except urllib.error.HTTPError as exc:
        check_cancelled(cancel)
        if exc.code == 404:
            raise Problem(
                "未找到公开仓库或该版本。请检查仓库名和分支，私有仓库可改用本地 ZIP。"
            ) from exc
        raise Problem(f"GitHub 返回 HTTP {exc.code}，可稍后重试或选择本地 ZIP。") from exc
    except (OSError, ValueError) as exc:
        check_cancelled(cancel)
        raise Problem("无法从 codeload.github.com 下载仓库，请检查网络或改用本地 ZIP。") from exc


def units_from(data, name):
    text = data.decode("utf-8-sig")
    if name.lower().endswith(".py"):
        return [("", text)]
    doc = json.loads(text)
    require(isinstance(doc, dict) and isinstance(doc.get("cells"), list), "Notebook 格式无效。")
    units = []
    for i, cell in enumerate(doc["cells"], 1):
        require(isinstance(cell, dict), "Notebook 单元格格式无效。")
        if cell.get("cell_type") != "code":
            continue
        s = cell.get("source", "")
        if isinstance(s, list) and all(isinstance(line, str) for line in s):
            s = "".join(s)
        require(isinstance(s, str), "Notebook 源码格式无效。")
        units.append((f"cell {i}", s))
    return units


def readers(units):
    found = set()
    aliases = {}
    for _, source in units:
        if not aliases and not any(r in source for r in READERS):
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            found.update(r for r in READERS if r in source)
            continue
        for call in ast.walk(tree):
            if isinstance(call, ast.ImportFrom) and call.module == "pandas":
                aliases.update({a.asname or a.name: a.name for a in call.names if a.name in READERS})
            if isinstance(call, ast.Call):
                name = getattr(call.func, "attr", getattr(call.func, "id", ""))
                name = aliases.get(name, name)
                if name not in READERS:
                    continue
                arg = (
                    call.args[0]
                    if call.args
                    else next((k.value for k in call.keywords if k.arg == "filepath_or_buffer"), None)
                )
                if isinstance(arg, ast.Call) and getattr(
                    arg.func, "attr", getattr(arg.func, "id", "")
                ) in ("BytesIO", "StringIO"):
                    continue
                found.add(name)
    return sorted(found)


def priority(name):
    p = PurePosixPath(name)
    return (
        any(part in {"test", "tests"} for part in p.parts) or p.name.startswith("test_"),
        p.stem not in {"main", "app", "analysis", "report", "train", "run"},
        len(p.parts),
        name,
    )


class Snapshot:
    def __init__(self, data):
        require(0 < len(data) <= MAX_BYTES, "只支持不超过 40 MiB 的非空 ZIP。")
        self.digest = hashlib.sha256(data).hexdigest()
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        comment = self.zip.comment
        self.commit = comment.decode("ascii") if re.fullmatch(rb"[0-9a-f]{40}", comment) else None
        require(len(self.zip.infolist()) <= 12000, "仓库包含超过 12000 个条目。")
        paths = {}
        self.skipped = 0
        for item in self.zip.infolist():
            if item.is_dir():
                continue
            raw = item.orig_filename
            require(
                "\\" not in raw
                and "\0" not in raw
                and not raw.startswith("/")
                and not any(re.match(r"^[A-Za-z]:", part) for part in raw.split("/"))
                and all(c not in ("", ".", "..") for c in raw.split("/")),
                "ZIP 含不安全路径。",
            )
            if stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                self.skipped += 1
                continue
            require(raw not in paths, "ZIP 含重名文件。")
            paths[raw] = item
        roots = {n.split("/", 1)[0] for n in paths}
        strip = len(roots) == 1 and all("/" in n for n in paths)
        self.files = {}
        seen = set()
        for n, item in paths.items():
            key = n.split("/", 1)[1] if strip else n
            if not key.lower().endswith((".csv", ".py", ".ipynb")):
                continue
            try:
                require(key == relpath(key) and len(key) <= 350, "路径不合规。")
            except Problem:
                self.skipped += 1
                continue
            if any(p.startswith(".") or p in IGNORE for p in key.split("/")):
                self.skipped += 1
                continue
            require(key.casefold() not in seen, "ZIP 中的路径仅大小写不同，无法可靠区分。")
            seen.add(key.casefold())
            self.files[key] = item
        self.remaining = 24 * MIB
        self.modules = {}
        self.entries = sorted(
            (k for k in self.files if k.lower().endswith((".py", ".ipynb"))), key=priority
        )

    def read(self, name, limit):
        item = self.files[name]
        require(
            item.file_size <= limit and item.file_size <= self.remaining, "文件过大或超出本次读取预算。"
        )
        require(
            item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "ZIP 压缩格式不支持。"
        )
        with self.zip.open(item) as member:
            data = member.read(limit + 1)
        require(len(data) == item.file_size, "ZIP 文件不完整。")
        self.remaining -= len(data)
        return data

    def discover(self, entry, limit):
        if entry:
            require(entry in self.entries, "指定入口不存在或已被忽略。请使用相对仓库根目录的文件名。")
        names = [entry] if entry else self.entries
        info = {
            "files": len(self.entries),
            "inspected": 0,
            "skipped": self.skipped,
            "unreadable": [],
            "other_readers": {},
            "candidates": 0,
        }
        found = []
        scanned = {}
        direct = set()
        for name in names[:400]:
            try:
                units = units_from(
                    self.read(name, 2 * MIB if name.lower().endswith(".ipynb") else 512 * 1024), name
                )
                ops = readers(units)
                scanned[name] = units
                if "read_csv" in ops:
                    direct.add(name)
                info["inspected"] += 1
                if ops and ops != ["read_csv"]:
                    info["other_readers"][name] = [op for op in ops if op != "read_csv"]
                if entry or "read_csv" in ops:
                    info["candidates"] += 1
                    if len(found) < limit:
                        found.append((name, units))
            except (Problem, ValueError, UnicodeError, RecursionError, zipfile.BadZipFile):
                info["unreadable"].append(name)
        # Only follow explicit top-level sibling imports. No Python import,
        # sys.path lookup, package initialization or recursive module loading.
        for name, units in scanned.items():
            if name.lower().endswith(".ipynb") or "import " not in units[0][1]:
                continue
            try:
                tree = ast.parse(units[0][1])
            except (SyntaxError, ValueError, RecursionError):
                continue
            deps = {}
            for node in tree.body:
                if (
                    not isinstance(node, ast.ImportFrom)
                    or not node.module
                    or node.level > 1
                    or "." in node.module
                ):
                    continue
                sibling = str(PurePosixPath(name).with_name(node.module + ".py"))
                if sibling == name or sibling not in self.files:
                    continue
                if entry and sibling not in scanned:
                    try:
                        helper = units_from(self.read(sibling, 512 * 1024), sibling)
                        if "read_csv" in readers(helper):
                            deps[node.module] = (sibling, helper)
                    except (Problem, ValueError, UnicodeError, RecursionError, zipfile.BadZipFile):
                        info["unreadable"].append(sibling)
                elif sibling in direct:
                    deps[node.module] = (sibling, scanned[sibling])
            if deps:
                self.modules[name] = deps
                if not entry and name not in direct:
                    info["candidates"] += 1
                    if len(found) < limit:
                        found.append((name, units))
        if self.modules:
            info["indirect"] = {k: [item[0] for item in v.values()] for k, v in self.modules.items()}
        info["unscanned"] = max(0, len(names) - 400)
        info["deferred"] = info["candidates"] - len(found)
        return info, found
