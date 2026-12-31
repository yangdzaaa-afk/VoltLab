"""Load a reviewed local sample profile only from an explicit host launch.

The one-time technician registration pins reviewed bytes in current-user
Windows registry. The digest is *not* a signature or proof of hardware
acceptance. Never search CWD, projects, browser or application folders.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import stat
import sys
from pathlib import Path

from voltlab import __version__
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile

SCHEMA = "voltlab.sample-local-profile/1"
MAX_BYTES = 64 * 1024
REG_KEY = r"Software\VoltLab"
REG_VALUE = "ReviewedSampleProfile"
REG_SCHEMA = "voltlab.sample-registration/1"


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("样品配置包含重复字段")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("样品配置不允许非有限值")


def _fields(obj, names):
    if type(obj) is not dict or obj.keys() != names:
        raise ValueError("样品配置字段不完整或版本不兼容")
    return obj


def _registry():
    if sys.platform != "win32":
        raise ValueError("本机样品配置仅在 Windows 实验电脑使用")
    import winreg

    return winreg


def _read_profile(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("样品配置必须由宿主明确指定绝对路径")
    with path.open("rb") as fp:
        if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode):
            raise ValueError("样品配置必须是普通文件")
        return fp.read(MAX_BYTES + 1)


def _decode(data, digest):
    if type(digest) is not str or re.fullmatch(r"[a-fA-F0-9]{64}", digest) is None:
        raise ValueError("必须提供独立核准的样品配置 SHA-256")
    if len(data) > MAX_BYTES:
        raise ValueError("样品配置超过大小限制")
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest.lower()):
        raise ValueError("样品配置 SHA-256 与核准资料不符")
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    _fields(obj, {"schema", "softwareVersion", "firmware", "device", "approval"})
    if obj["schema"] != SCHEMA or obj["softwareVersion"] != __version__:
        raise ValueError("样品配置与当前 VoltLab 版本不符，需重新核准")
    fw = _fields(obj["firmware"], {"version", "revision", "configuration"})
    if (
        fw["version"] != "22.02"
        or fw["revision"] != "2022-10-11"
        or type(fw["configuration"]) is not int
        or fw["configuration"] != 0
    ):
        raise ValueError("样品配置不匹配已核对的固件及 ADC 配置")
    device = _fields(obj["device"], {"port", "vid", "pid", "serialNumber"})
    if (
        type(device["vid"]) is not int
        or type(device["pid"]) is not int
        or (device["vid"], device["pid"]) != (0x10C4, 0xEA60)
    ):
        raise ValueError("样品配置不匹配支持的 USB 设备")
    approval = _fields(
        obj["approval"],
        {"connection", "evidence", "maxCurrentA", "minPotentialV", "maxPotentialV", "startupToleranceV"},
    )
    return LocalBinding(
        LocalProfile(
            port=device["port"],
            usb_serial=device["serialNumber"],
            connection=approval["connection"],
            evidence=approval["evidence"],
            max_current=approval["maxCurrentA"],
            min_potential=approval["minPotentialV"],
            max_potential=approval["maxPotentialV"],
            startup_tolerance=approval["startupToleranceV"],
        )
    )


def register(path, digest):
    """One-time technician action. No instrument enumeration or connection."""
    winreg = _registry()
    data = _read_profile(path)
    _decode(data, digest)
    # One registry value makes bytes and their pin one coherent registration.
    # The pin verifies consistency; the technician's reviewed evidence is the
    # trust source. No project, browser or adjacent config can write this.
    registration = json.dumps(
        dict(schema=REG_SCHEMA, sha256=digest.lower(), document=base64.b64encode(data).decode("ascii")),
        allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, REG_VALUE, 0, winreg.REG_BINARY, registration)
        winreg.FlushKey(key)


def clear():
    winreg = _registry()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, REG_VALUE)
            winreg.FlushKey(key)
    except FileNotFoundError:
        pass


def configured():
    """Ordinary Windows launch: read only explicitly registered host state."""
    if sys.platform != "win32":
        return None
    winreg = _registry()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_QUERY_VALUE) as key:
            value, kind = winreg.QueryValueEx(key, REG_VALUE)
    except FileNotFoundError:
        return None
    if kind != winreg.REG_BINARY or type(value) is not bytes or len(value) > 2 * MAX_BYTES:
        raise ValueError("已注册的样品配置损坏，请重新核准并注册")
    registration = json.loads(value.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    _fields(registration, {"schema", "sha256", "document"})
    if registration["schema"] != REG_SCHEMA or type(registration["document"]) is not str:
        raise ValueError("已注册的样品配置版本不匹配")
    data = base64.b64decode(registration["document"], validate=True)
    return _decode(data, registration["sha256"])
