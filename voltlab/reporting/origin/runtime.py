"""Capability and isolated source-mode Orglab worker. No live Origin session access."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab.reporting.origin import multicolumn, multicolumn_runtime, sheets, standalone_route, transfer


def unavailable():
    if sys.platform != "win32":
        return "Orglab OPJU 路线需要 Windows 和独立 Orglab 组件；不会自动换成其他格式。"
    if getattr(sys, "frozen", False):
        return "独立打包版的 Orglab OPJU 工作进程尚未实机验收，请使用源码版。"
    try:
        import importlib.util
        import winreg

        if importlib.util.find_spec("pythoncom") is None or importlib.util.find_spec("win32com") is None:
            return "缺少 pywin32，无法调用独立 Orglab 组件。"
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, transfer.PROGID + r"\CLSID") as key:
            clsid = winreg.QueryValueEx(key, "")[0]
        if not isinstance(clsid, str) or not clsid.strip():
            return "缺少已注册的独立 Orglab 组件。"
        # The worker requests an in-process server in this Python's registry
        # view. An orphaned ProgID (or LocalServer32 alone) is not capability.
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, "CLSID\\" + clsid.strip() + r"\InprocServer32"
        ) as key:
            server = winreg.QueryValueEx(key, "")[0]
        if not isinstance(server, str) or not server.strip():
            return "独立 Orglab 组件缺少进程内服务器。"
        dll = os.path.expandvars(server.strip().strip('"'))
        if dll.startswith(("\\", "//")):
            return "Orglab 组件不是本地进程内服务器。"
        dll_path = Path(dll)
        if not dll_path.is_absolute() or not dll_path.is_file():
            return "独立 Orglab 组件文件不存在，请检查安装。"
        if hashlib.sha256(transfer.TEMPLATE.read_bytes()).hexdigest() != transfer.TEMPLATE_HASH:
            return "OPJU 模板缺失或校验失败。"
    except (OSError, ImportError, ValueError):
        return "未发现可用的独立 Orglab 组件或工程模板。"
    return ""


def export_capability():
    """Discover current-figure support only; not a promise for any one schema.

    The live-stage and related-figure routes have separate discovery and
    exact-schema gates. Never infer their support from this result.
    """
    return standalone_route.export_capability(unavailable())


def export_unavailable():
    return export_capability()[0]


def stage_export_capability():
    return standalone_route.export_capability(unavailable(), ("stage",))


def prepare_stage(spec):
    """Select independent stage support; ordinary templates never imply it."""
    reason = unavailable()
    if not reason:
        validate(spec)
        return None
    if not spec["metadata"].get("partial") or multicolumn.requested(spec):
        raise ValueError("独立阶段 OPJU 当前仅支持已验收的不完整单列图例阶段图。")
    workbook, _module = _workbook(spec, check_com_template=False)
    return standalone_route.prepare(workbook, "stage", reason)


def prepare_export(spec):
    """Select a backend and freeze an exact standalone workbook before the picker.

    None means the established Orglab route. encode(spec) never falls back after
    its worker starts (or loses capability while the picker is open).
    """
    reason = unavailable()
    if not reason:
        validate(spec)
        return None
    is_multi = multicolumn.requested(spec)
    # A saved VLT/CSV prefix used in normal analysis is still a partial
    # acquisition. It must use the separately approved stage carrier and
    # preserve the partial provenance, never an ordinary complete-record pin.
    if spec["metadata"].get("partial"):
        if is_multi:
            raise ValueError("独立阶段 OPJU 当前尚未验收多栏图例。")
        kind = "stage"
    else:
        kind = "multicolumn" if is_multi else "single"
    workbook, _module = _workbook(spec, check_com_template=False)
    return standalone_route.prepare(workbook, kind, reason)


def encode_prepared(plan):
    """Encode the exact backend/workbook selected before the destination picker."""
    data = standalone_route.encode(plan)
    return _checked_bytes(data)


def validate(spec):
    """Check the complete data-only worksheet contract before asking for a path.

    No worker, disk output or user script is involved. encode() independently
    maps the same frozen spec again at its trust boundary; neither step redraws.
    """
    _workbook(spec)


def _workbook(spec, *, check_com_template=True):
    if multicolumn.requested(spec):
        workbook = multicolumn.workbook(spec)
        if check_com_template:
            multicolumn_runtime.template_bytes()
        return workbook, "voltlab.reporting.origin.multicolumn_worker"
    return sheets.sheets(spec), "voltlab.reporting.origin.worker"


def encode(spec):
    if reason := unavailable():
        raise ValueError(reason)
    return _encode_workbook(*_workbook(spec))


def _encode_workbook(workbook, worker_module):
    """Shared isolated subprocess and output checks for pinned native templates."""
    with TemporaryDirectory(prefix="voltlab-opju-") as tmp:
        folder = Path(tmp)
        transfer.write(folder, workbook)
        try:
            completed = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", worker_module, tmp],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                # Resolve -m in the package actually loaded by the workbench,
                # not whichever folder the application happened to start in.
                cwd=Path(__file__).resolve().parents[3],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("OPJU 写入超时，未保存输出文件。") from exc
        if completed.returncode:
            raise ValueError("OPJU 写入或回读失败：" + (completed.stderr.strip()[-500:] or "未知错误"))
        path = folder / "figure.opju"
        if path.is_symlink() or not path.is_file():
            raise ValueError("Orglab 未返回有效的 OPJU 文件。")
        return _checked_bytes(path.read_bytes())


def _checked_bytes(data):
    # Both production backends must first perform a complete independent
    # readback; this common outer check is deliberately only a sanity check.
    if not isinstance(data, bytes) or len(data) < 1024 or not data.startswith(b"CPYUA "):
        raise ValueError("生成结果不是受支持的原生 OPJU 文件。")
    return data
