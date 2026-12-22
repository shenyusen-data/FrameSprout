"""Purely lexical paths in the snapshot namespace. Never query the host filesystem."""

from pathlib import PurePosixPath, PureWindowsPath

from .model import Problem, relpath, require


class SnapshotFile(PurePosixPath):
    """A lexical path already relative to the archive root, e.g. from __file__."""


def join_path(args):
    cls = SnapshotFile if args and isinstance(args[0], SnapshotFile) else PurePosixPath
    return cls(*args)


class SnapshotPaths:
    def __init__(self, entry, files, modules=None):
        self.entry = entry
        self.parent = PurePosixPath(entry).parent
        self.files = files
        self.lookups = {}
        self.notes = {}
        self.guards = {}
        self.modules = modules or {}

    def _parts(self, raw, *, reading):
        require(isinstance(raw, (str, PurePosixPath)), "Expected a static snapshot path.")
        anchored = isinstance(raw, SnapshotFile)
        raw = str(raw)
        require(0 < len(raw) < 1024, "Invalid snapshot path.")
        path = PurePosixPath(raw.replace("\\", "/"))
        if path.is_absolute() or PureWindowsPath(raw).anchor:
            # Common cloud-notebook upload locations are virtual input names only.
            # Never interpret arbitrary drive names, host directories or shares.
            require(
                reading
                and raw.startswith("/")
                and not raw.startswith("//")
                and "\\" not in raw
                and ".." not in path.parts
                and "." not in raw.split("/")
                and (
                    (len(path.parts) == 2 and self.entry.lower().endswith(".ipynb"))
                    or path.parts[:3] == ("/", "kaggle", "input")
                    or path.parts[:2] == ("/", "content")
                ),
                "绝对路径不属于可回放的仓库输入。",
            )
            key = relpath("/".join(path.parts[1:]))
            return key, (key,), "仅作为 Notebook 虚拟输入，在快照内匹配，不访问主机绝对路径。"
        if anchored or ".." in path.parts:
            parts = [] if anchored else list(self.parent.parts)
            for part in path.parts:
                if part == "..":
                    require(parts, "路径超出仓库快照边界，已阻止访问。")
                    parts.pop()
                else:
                    parts.append(relpath(part))
            key = relpath("/".join(parts))
            return key, (key,), "按入口目录解析相对路径，结果位于仓库快照内。"
        key = relpath(raw)
        local = (self.parent / key).as_posix()
        return key, tuple(dict.fromkeys((local, key))), ""

    def csv(self, raw, *, reading=True):
        key, locations, note = self._parts(raw, reading=reading)
        key = relpath(key, (".csv",))
        require(len(key) <= 350, "CSV 路径过长。")
        if key in self.lookups and self.lookups[key] != locations:
            old = [k for k in self.lookups[key] if k in self.files]
            new = [k for k in locations if k in self.files]
            require(old == new, "相同 CSV 名称指向不同的快照文件，需要复核。")
        self.lookups[key] = locations
        if note:
            self.notes[key] = note
        return key

    def exists(self, raw, extra=(), *, kind="exists"):
        try:
            key, locations, _ = self._parts(raw, reading=True)
        except Problem:
            # An external location is absent from the snapshot, even when present on the host.
            return False
        if kind != "isdir" and (key in extra or any(p in self.files for p in locations)):
            return True
        return kind not in ("isfile", "is_file") and any(
            p.startswith(loc + "/") for p in self.files for loc in locations
        )
