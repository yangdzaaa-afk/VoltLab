"""Observe finished BIN files. No instrument commands, acquisition timing or file deletion."""

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from voltlab.experiments.station import reference, value
from voltlab.formats.snapshot import Stamp, read_bin
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def scan(folder):
    """Unreachable directories must not be mistaken for empty ones."""
    found = {}
    with os.scandir(folder) as directory:
        for entry in directory:
            if not entry.name.lower().endswith(".bin") or entry.is_symlink():
                continue
            try:
                # On Windows DirEntry.stat() can report zero for both the file and device identifiers.
                info = os.stat(entry.path, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                # Sharing violations are transient. Preserve earlier knowledge of the file.
                found[entry.name] = None
                continue
            if stat.S_ISREG(info.st_mode):
                found[entry.name] = Stamp.of(info)
    return found


@dataclass
class Arrival:
    file: str
    items: list


class Monitor:
    """Debounce changes across polls. Never advance the accepted stamp on an I/O error."""

    def __init__(self, folder, archive="off", profile=None):
        self.folder = Path(folder)
        self.archive = archive
        self.profile = profile or {}
        self.known = scan(self.folder)
        self.pending = {}
        self.failures = {}
        self.blocked = set()

    def _failure(self, filename, reason):
        previous, n = self.failures.get(filename, (None, 0))
        attempts = n + 1 if reason == previous else 1
        self.failures[filename] = (reason, attempts)
        return attempts

    def poll(self):
        try:
            found = scan(self.folder)
        except OSError as exc:
            raise ValueError("监测目录暂时不可用，重新连接后将继续检查") from exc
        arrivals, errors = [], []
        present = set(found)
        self.blocked.intersection_update(present)
        for cache in (self.known, self.pending, self.failures):
            for old in cache.keys() - present:
                del cache[old]

        # Newest by modification time, even when alphabetical file order differs.
        def order(row):
            name, token = row
            return token.modified_ns if token else 0, name.casefold()

        for filename, token in sorted(found.items(), key=order):
            if token is None:
                self.pending.pop(filename, None)
                if filename not in self.blocked:
                    errors.append(filename + " · 暂不能读取文件信息，稍后重试")
                self.blocked.add(filename)
                continue
            self.blocked.discard(filename)
            if token == self.known.get(filename):
                self.pending.pop(filename, None)
                self.failures.pop(filename, None)
                continue
            if self.pending.get(filename) != token:
                self.pending[filename] = token
                self.failures.pop(filename, None)
                continue
            try:
                items = read_bin(self.folder / filename, token)
            except OSError:
                if self._failure(filename, "read") == 3:
                    errors.append(filename + " · 仍在写入或被占用，稍后重试")
                continue
            except (ValueError, ArithmeticError) as e:
                # A temporarily stalled writer can leave a valid prefix. Retry before reporting once.
                n = self._failure(filename, "decode")
                if n == 2:
                    errors.append(f"{filename} · {e}。文件更新后会再检查")
                if n < 2:
                    continue
            else:
                arrivals.append(Arrival(filename, items))
            self.known[filename] = token
            self.pending.pop(filename, None)
            self.failures.pop(filename, None)
        return arrivals, errors


def profile(options):
    """Only reusable quantities can accompany a new file, never a prior sample's fit or annotations."""
    basis = options.get("basis", "raw")
    current_sign = options.get("currentSign", "record")
    if basis not in ("raw", "rhe") or current_sign not in ("record", "anodic", "cathodic"):
        raise ValueError("请确认电位标度和原始电流方向")
    ref = options.get("ref", {})
    if basis == "raw":
        if not isinstance(ref, dict) or not ref.get("kind"):
            raise ValueError("请确认参比电极")
        reference(ref)
    area = options.get("area", "")
    if area != "" and value(options, "area") <= 0:
        raise ValueError("电极面积必须为正")
    keys = (
        "peakShape",
        "searchWidth",
        "peakSign",
        "minDuration",
        "maxDuration",
        "minCurrent",
        "timeSign",
    )
    peak = {key: options[key] for key in keys if key in options}
    return dict(basis=basis, currentSign=current_sign, ref=dict(ref), area=area, limit=100, **peak)


def archive(arrival, mode, options):
    """A single VLT needs compatible axes. Keep non-primary channels and both SSF axis types."""
    groups = {}
    for item in arrival.items:
        groups.setdefault(item[1][0], []).append(item)
    saved, errors = [], []
    for kind, items in groups.items():
        # The analysis view offers SSF peaks only for the time segments.
        available = kind == "t" or (kind == "E" and items[0][0].technique != "SSF")
        auto = mode == "autopeak" and available
        config = dict(options, mode="autopeak" if auto else "raw")
        seen = None
        try:
            if auto:
                try:
                    _, result, _ = prepare(items, config)
                except (ValueError, ArithmeticError) as e:
                    errors.append(f"{arrival.file} · 寻峰不可用，改存曲线 · {e}")
                    config = dict(options, mode="raw")
                else:
                    seen = len(result.metrics)
            if config["mode"] == "raw":
                prepare(items, config)
            run = sessions.Session(items, config, 1)
            record = run.save_analysis(source="monitor")
        except Exception as e:
            errors.append(f"{arrival.file} · {kind} · 已导入，未能写入历史 · {e}")
        else:
            saved.append(dict(record=record, kind=kind, channels=len(items), peaks=seen))
    return saved, errors
