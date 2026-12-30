"""Local presentation preference; English interface coverage remains partial."""

import json
import os
from uuid import uuid4

from voltlab.workflow import sessions

NAME = "ui-language.json"
# Persist the original preview identifier for existing installations.
MODES = ("zh-CN", "en-navigation-preview")


def _path():
    return sessions.home() / NAME


def _profile(language=MODES[0], warning=""):
    # The API coverage key remains stable; it does not claim complete translation.
    return dict(language=language, coverage="navigation-preview", warning=warning)


def read():
    path = _path()
    if not path.exists() and not path.is_symlink():
        return _profile()
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
            raise ValueError("Invalid preference file")
        data = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "language"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or data["language"] not in MODES
        ):
            raise ValueError("Invalid language preference")
        return _profile(data["language"])
    except (OSError, ValueError, TypeError):
        return _profile(warning="无法读取界面语言设置；暂用中文，原文件未修改。")


def confirm(data):
    if not isinstance(data, dict) or set(data) != {"language"} or data["language"] not in MODES:
        raise ValueError("请选择中文或部分英文界面预览")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("界面语言设置不能是链接")
    staging = path.with_name(path.stem + "-" + uuid4().hex + ".temp")
    try:
        with staging.open("x", encoding="utf-8") as handle:
            json.dump(dict(version=1, language=data["language"]), handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)
    return _profile(data["language"])
