"""Readiness checks run on the USB computer without opening the instrument."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab import __version__
from voltlab.acquisition import device_gate, link660
from voltlab.desktop.assets import validate_bridge
from voltlab.workflow import sessions

EDGE_RUNTIME = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def edge_runtime():
    if sys.platform != "win32":
        return None
    import winreg

    versions = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for mode in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, EDGE_RUNTIME, 0, winreg.KEY_READ | mode) as key:
                    version, _ = winreg.QueryValueEx(key, "pv")
                pieces = tuple(int(n) for n in version.split("."))
                if len(pieces) == 4 and all(n >= 0 for n in pieces) and any(pieces):
                    versions.append(pieces)
            except (AttributeError, OSError, ValueError):
                continue
    return ".".join(map(str, max(versions))) if versions else None


def _storage_roundtrip():
    home = sessions.home()
    home.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=home, prefix="local-check-") as new:
        probe = Path(new) / "write-check"
        contents = b"VoltLab local installation check\n"
        probe.write_bytes(contents)
        if probe.read_bytes() != contents:
            raise OSError("实验记录目录未能正确回读")


def inspect():
    """Report software readiness separately from enumerated USB devices."""
    issues = {}
    try:
        validate_bridge()
    except RuntimeError as exc:
        issues["bridge"] = str(exc)
    runtime = edge_runtime()
    if not runtime:
        issues["webview2"] = "未检测到已安装的 WebView2 运行时"
    try:
        _storage_roundtrip()
    except (KeyError, OSError):
        issues["storage"] = "当前 Windows 账户不能写入或回读默认实验记录目录"
    try:
        ports = [dict(port=p, blocked=device_gate.blocked(p)) for p in link660.candidates()]
    except (OSError, ValueError):
        ports = []
        issues["usb"] = "无法从 Windows 读取 USB 端口列表"
    try:
        link660.require_idle()
    except OSError as exc:
        issues["vendor"] = str(exc)
    return dict(
        version=__version__,
        connection="local-usb",
        webview2=runtime,
        storage_ready="storage" not in issues,
        ports=ports,
        device_opened=False,
        issues=issues,
    )


def check(report):
    if not report.is_absolute() or report.suffix.lower() != ".json":
        return 2
    try:
        # Reserve the report name before probing the filesystem. Existing
        # files are never changed and a typo cannot redirect a station check.
        with report.open("x", encoding="utf-8") as output:
            result = inspect()
            json.dump(result, output, ensure_ascii=False, indent=2)
            output.write("\n")
    except OSError:
        return 1
    return int(bool({"bridge", "webview2", "storage", "usb"} & result["issues"].keys()))
