"""Separate product gate for the native single-graph multi-column template."""

import hashlib
from pathlib import Path

TEMPLATE = Path(__file__).with_name("multicolumn.opju")
EVENT_SHA256 = "a8e4e86fcc8c61adaf46118ce28c9ec1a3f684e4812fe16760a3796a8c873595"
# Only pin the exact retained binary after the actual single-view desktop path
# and isolated Origin reopening pass, not merely after candidate verification.
TEMPLATE_SHA256 = "4239622c92d83c2208eee79daae98803b04ed7adbdec9ac5853473095fd8cab7"


def template_bytes():
    if TEMPLATE_SHA256 is None:
        raise ValueError("多栏图例 OPJU 模板尚未正式验收并内置，当前不可用。")
    if TEMPLATE.is_symlink() or not TEMPLATE.is_file():
        raise ValueError("多栏图例 OPJU 模板缺失，当前不可用。")
    data = TEMPLATE.read_bytes()
    if hashlib.sha256(data).hexdigest() != TEMPLATE_SHA256 or not data.startswith(b"CPYUA "):
        raise ValueError("多栏图例 OPJU 模板校验失败，当前不可用。")
    return data
