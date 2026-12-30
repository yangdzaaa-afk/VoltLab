"""Window-scoped, read-only browsing of a user-selected VLT directory."""

from pathlib import Path
from uuid import uuid4

from voltlab.workflow import sessions


def identity(path):
    stat = path.stat()
    # A WAL or hot rollback journal can change the readable snapshot even
    # when the primary database bytes and timestamps have not changed.
    sidecars = []
    for suffix in ("-wal", "-journal"):
        try:
            side = path.with_name(path.name + suffix).lstat()
            if side.st_size:
                sidecars.append((suffix, side.st_dev, side.st_ino, side.st_size, side.st_mtime_ns))
        except FileNotFoundError:
            pass
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, tuple(sidecars)


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def root_id(path):
    if not path.is_dir() or linked(path) or path.resolve(strict=True) != path:
        raise ValueError("记录目录已移动，请重新选择")
    stat = path.stat()
    return stat.st_dev, stat.st_ino


def source_files(root, children):
    for path in root.iterdir():
        if linked(path):
            continue
        if children and path.is_dir():
            yield from source_files(path, False)
        elif path.suffix.lower() == ".vlt" and path.is_file():
            yield path


class Directory:
    def __init__(self):
        self.root = None
        self.identity = None
        self.entries = {}

    def scan(self, opened, *, folder=None, children=False):
        root = Path(folder).resolve(strict=True) if folder is not None else self.root
        if root is None:
            raise ValueError("请先选择一个记录目录")
        selected = root_id(root)
        if folder is None and selected != self.identity:
            raise ValueError("原目录已替换，请重新选择记录目录")
        existing = {entry: key for key, entry in self.entries.items()}
        existing.update({entry: key for key, entry in opened.items()})
        rows = []
        entries = {}
        for path in source_files(root, children):
            group = path.parent.name if path.parent != root else ""
            try:
                if path.resolve(strict=True) != path:
                    continue
                info = (path, identity(path))
                row = sessions.describe(path)
                if identity(path) != info[1]:
                    raise ValueError("读取时发生变化")
                key = existing.get(info) or uuid4().hex
                rows.append(dict(row, opened=key, inFolder=True, subfolder=group))
                entries[key] = info
            except Exception:
                rows.append(dict(file=path.name, state="unavailable", inFolder=True, subfolder=group))
        if selected != root_id(root):
            raise ValueError("目录在读取时已发生变化，请重新选择")
        self.root, self.identity, self.entries = root, selected, entries
        rows.sort(
            key=lambda row: (row.get("started") or row["file"], row["file"], row["subfolder"]),
            reverse=True,
        )
        return dict(directory=root.name or str(root), children=children, records=rows)

    def lookup(self, key):
        entry = self.entries.get(key)
        if entry:
            path, _ = entry
            if (
                root_id(self.root) != self.identity
                or linked(path)
                or linked(path.parent)
                or path.resolve(strict=True) != path
            ):
                raise ValueError("原记录已移动，请刷新记录目录")
        return entry
