"""Read only Windows PnP metadata. Never open a device handle."""

import json
import os
import re
import subprocess
from pathlib import Path


def describe(rows):
    lines = []
    unknown = False
    for device in rows:
        name = device.get("FriendlyName") or ""
        if not device["InstanceId"].upper().startswith("USB\\"):
            continue
        if device["InstanceId"].upper().startswith("USB\\VID_0000&PID_0002\\") and device.get("Status") == "Error":
            # The failed descriptor cannot identify a particular manufacturer.
            unknown = True
            continue
        if re.search(r"CP210|silicon labs", name, re.I):
            tag = "CP210x 候选"
        elif device.get("Class") == "Ports" or re.search(r"\bCOM\d+\b", name, re.I):
            tag = "其他 USB 串口"
        elif device["InstanceId"].upper().startswith("USB\\VID_10C4&"):
            tag = "Silicon Labs 设备，需核对驱动"
        else:
            continue
        lines.append(f"{tag} · {name or '未命名'} · {device.get('Status') or '未知状态'}")
    if not lines:
        lines.append("本机未发现 USB 串口或 Silicon Labs 候选设备。")
    if unknown:
        lines.append("Windows 有 USB 设备描述符读取失败，无法判断是否为工作站。请核对线缆与直连端口。")
    return "\n".join(lines)


def port_report():
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$items=@(Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\*' } |
    Select-Object FriendlyName,Class,Status,InstanceId)
ConvertTo-Json -InputObject $items -Compress
"""
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
            check=True,
            timeout=20,
        )
        return describe(json.loads(result.stdout.decode("utf-8-sig")))
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise RuntimeError("无法读取本机设备列表，请在设备管理器中查看端口。" + type(e).__name__) from e
