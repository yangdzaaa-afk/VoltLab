"""Local default plot/data export choices, separate from record retention.

OPJU is a requested format, not a promise that an exporter exists. Only
registered production renderers are advertised as currently available.
"""

import json
import os
from uuid import uuid4

from voltlab.workflow import sessions

NAME = "export-preferences.json"
FORMATS = ("opju", "png", "svg", "pdf", "xlsx")
AVAILABLE = ("png", "svg", "pdf", "xlsx")
DEFAULT = ["opju"]
OPJU_UNAVAILABLE = "当前正式 OPJU 导出尚未接入并验收；不能将预览或模板冒充可编辑 Origin 工程。"


def _normalize(formats):
    if (
        not isinstance(formats, list)
        or not formats
        or len(formats) > len(FORMATS)
        or any(not isinstance(x, str) or x not in FORMATS for x in formats)
        or len(set(formats)) != len(formats)
    ):
        raise ValueError("请至少选择一种有效且不重复的默认导出格式")
    return [name for name in FORMATS if name in formats]


def _path():
    return sessions.home() / NAME


def _profile(formats, warning=""):
    return dict(
        formats=formats,
        available=list(AVAILABLE),
        unavailable={"opju": OPJU_UNAVAILABLE},
        warning=warning,
    )


def read():
    path = _path()
    if not path.exists() and not path.is_symlink():
        return _profile(list(DEFAULT))
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            raise ValueError("设置文件无效")
        obj = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(obj, dict)
            or set(obj) != {"version", "formats"}
            or type(obj["version"]) is not int
            or obj["version"] != 1
        ):
            raise ValueError("未知设置结构")
        return _profile(_normalize(obj["formats"]))
    except (OSError, ValueError, TypeError):
        # Never silently substitute PNG for the requested native project,
        # and do not overwrite a damaged file during startup/read.
        return _profile(list(DEFAULT), "无法读取默认导出设置；暂按 OPJU 默认选择显示，原文件未修改。")


def confirm(data):
    if not isinstance(data, dict) or set(data) != {"formats"}:
        raise ValueError("导出设置结构无效")
    formats = _normalize(data["formats"])
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("导出设置文件不允许是链接")
    staging = path.with_name(path.stem + "-" + uuid4().hex + ".temp")
    try:
        with staging.open("x", encoding="utf-8") as handle:
            json.dump(dict(version=1, formats=formats), handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)
    return _profile(formats)
