"""Separate product gate for the native single-graph multi-column template."""

import hashlib
from pathlib import Path

TEMPLATE = Path(__file__).with_name("multicolumn.opju")
EVENT_SHA256 = "8ce67225346bccdf41d824c3a1547eb61f12a22ba451594e395865c0395aefae"
# Only pin the exact retained binary after the actual single-view desktop path
# and isolated Origin reopening pass, not merely after candidate verification.
TEMPLATE_SHA256 = "16491cd63dd2fc71fc88f0155811b4a5a69abf1e081a5b452512fc2bbb5a5356"


def template_bytes():
    if TEMPLATE_SHA256 is None:
        raise ValueError("多栏图例 OPJU 模板尚未正式验收并内置，当前不可用。")
    if TEMPLATE.is_symlink() or not TEMPLATE.is_file():
        raise ValueError("多栏图例 OPJU 模板缺失，当前不可用。")
    data = TEMPLATE.read_bytes()
    if hashlib.sha256(data).hexdigest() != TEMPLATE_SHA256 or not data.startswith(b"CPYUA "):
        raise ValueError("多栏图例 OPJU 模板校验失败，当前不可用。")
    return data
