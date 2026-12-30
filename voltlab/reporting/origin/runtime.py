"""Capability and isolated source-mode Orglab worker. No live Origin session access."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab.reporting.origin import multicolumn, multicolumn_runtime, sheets, transfer


def unavailable():
    if sys.platform != "win32":
        return "OPJU 导出需要 Windows 和独立 Orglab 组件；不会自动换成其他格式。"
    if getattr(sys, "frozen", False):
        return "独立打包版的 OPJU 工作进程尚未实机验收，请使用源码版。"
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


def validate(spec):
    """Check the complete data-only worksheet contract before asking for a path.

    No worker, disk output or user script is involved. encode() independently
    maps the same frozen spec again at its trust boundary; neither step redraws.
    """
    _workbook(spec)


def _workbook(spec):
    if multicolumn.requested(spec):
        workbook = multicolumn.workbook(spec)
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
        data = path.read_bytes()
        if len(data) < 1024 or not data.startswith(b"CPYUA "):
            raise ValueError("生成结果不是受支持的原生 OPJU 文件。")
        return data
