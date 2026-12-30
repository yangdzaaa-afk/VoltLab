"""Product gate for a separately pinned native two-graph template.

The ordinary single-view runtime/template are unchanged. The pair must use
the same binary that passed the isolated native host check, never a template
from a user path or a self-declared checksum beside it.
"""

import hashlib
from pathlib import Path

from voltlab.reporting.origin import pair, runtime, standalone_route

TEMPLATE = Path(__file__).with_name("pair.opju")
# Canonical ASCII/LF hash of the fixed candidate event source; recorded by the
# exact native generation and verification tool. Not an executable input.
EVENT_SHA256 = "8b1e3ec9b835d68bab086f22a4788d1ef29814cf06bde282ff140691efd303ec"
# Only update this reviewed source constant once the identical retained
# template binary has passed the Windows native verification, including Cdl.
TEMPLATE_SHA256 = "c1996e43790b435b6fdbb95c74f82751e2ccd5a89b078b3ece6d3e35a7d7b3f6"
SCHEMA = pair.SHEETS
MODES = pair.MODES


def template_bytes():
    if TEMPLATE_SHA256 is None:
        raise ValueError("关联原图 OPJU 模板尚未正式验收并内置，当前不可用。")
    if TEMPLATE.is_symlink() or not TEMPLATE.is_file():
        raise ValueError("关联原图 OPJU 模板缺失，当前不可用。")
    data = TEMPLATE.read_bytes()
    if hashlib.sha256(data).hexdigest() != TEMPLATE_SHA256 or not data.startswith(b"CPYUA "):
        raise ValueError("关联原图 OPJU 模板校验失败，当前不可用。")
    return data


def unavailable():
    try:
        template_bytes()
    except (OSError, ValueError) as error:
        return str(error)
    return runtime.unavailable()


def export_capability():
    """Related figures need a distinct approved standalone pair carrier."""
    return standalone_route.export_capability(unavailable(), ("pair",))


def prepare_workbook(workbook):
    """Preflight the exact frozen related workbook before any destination."""
    if tuple(workbook) != SCHEMA:
        raise ValueError("关联原图 OPJU 工作表架构无效。")
    if reason := unavailable():
        return standalone_route.prepare(workbook, "pair", reason)
    return None


def validate(specs):
    return pair.workbook(*specs)


def encode(workbook):
    if tuple(workbook) != SCHEMA:
        raise ValueError("关联原图 OPJU 工作表架构无效。")
    if reason := unavailable():
        raise ValueError(reason)
    return runtime._encode_workbook(workbook, "voltlab.reporting.origin.pair_worker")
