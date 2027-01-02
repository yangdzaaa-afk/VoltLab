"""Read selected, operator-attributed validation folders without opening a port.

Never infer real hardware, an attached cell, an idle relay or permission to
resume from a VLT. These records may also come from a simulator. Only the
operator can identify the provenance of the input directories.
"""

import json
import os
import re
import stat
from collections import Counter
from dataclasses import dataclass, field
from hashlib import file_digest
from pathlib import Path

from voltlab.experiments.methods import METHODS
from voltlab.workflow import sequence_receipt, sessions


@dataclass
class Evidence:
    rows: dict = field(default_factory=dict)
    ignored: int = 0
    duplicate: int = 0

    def add(self, method, status):
        self.rows.setdefault(method, Counter())[status] += 1


def _link(path):
    if not path.exists():
        return path.is_symlink()
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _regular(path):
    return not _link(path) and path.is_file()


def _compare(path, metadata, tag):
    """Check saved bytes against the *original* group, never a reconstructed one."""
    key = tag.get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        return "unpaired"
    folder = path.parent / "Sequences"
    paired = folder / (key + ".json")
    if _link(folder) or not _regular(paired):
        return "unpaired"
    group = json.loads(paired.read_text(encoding="utf-8-sig"))
    if group["key"] != key:
        return "invalid"
    [step] = [s for s in group["steps"] if s["ordinal"] == tag["step"]]
    if step["scope"] != "sample" or Path(step.get("file", "")).name != path.name:
        return "invalid"
    # Do not use a path stored in an untrusted file. A historical file with
    # missing command bodies is readable but cannot justify a restart.
    try:
        items, _, state = sequence_receipt.inspect(group, step, path)
    except ValueError as exc:
        if "缺少逐条请求" in str(exc) and not any(
            "request_hex" in item for item in metadata.get("steps", ())
        ):
            return "missing"
        raise
    if not items or state not in ("complete", "stopped"):
        return "invalid"
    return state if state == step["state"] else "mismatch"


def inspect(path):
    items, settings, state = sessions.load(path, single_input=True, raw_sample_channels=True)
    label = items[0][0].metadata
    trace = label.get("样品采集核查", {})
    method = label.get("实验方案", {}).get("tech")
    tag = settings.get("deviceSequence") or {}
    if (
        method not in METHODS
        or trace.get("source") != "sample-usb"
        or settings.get("capture", {}).get("origin") != "sample-usb"
    ):
        return None
    if state == "incomplete":
        return method, "incomplete"
    if (
        state not in ("complete", "stopped")
        or not trace.get("closed")
        or trace.get("exit_sequence") != "sent"
    ):
        return method, "invalid"
    if tag.get("scope") != "sample":
        return method, "unpaired"
    try:
        return method, _compare(path, trace, tag)
    except (ValueError, KeyError, IndexError, TypeError, ArithmeticError, OSError):
        return method, "invalid"


def collect(folders):
    """No file names, paths, device IDs, commands, samples or raw traces in output."""
    result = Evidence()
    seen = set()
    for folder in folders:
        if not folder.is_dir() or _link(folder):
            raise ValueError("请选择独立的验收目录，不能使用链接")
        for parent, dirs, files in os.walk(folder):
            base = Path(parent)
            dirs[:] = [d for d in dirs if not _link(base / d)]
            for name in files:
                path = base / name
                if path.suffix.lower() != ".vlt" or not _regular(path):
                    continue
                try:
                    with path.open("rb") as f:
                        fingerprint = file_digest(f, "sha256").digest()
                    if fingerprint in seen:
                        result.duplicate += 1
                        continue
                    row = inspect(path)
                except Exception:
                    # A broken VLT must not hide the remaining records.
                    result.ignored += 1
                    continue
                if row is None:
                    result.ignored += 1
                    continue
                seen.add(fingerprint)
                result.add(*row)
    return result
