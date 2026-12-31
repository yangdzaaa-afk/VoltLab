"""Direct CHI 660 link check. No experiment command or background polling."""

import os
import subprocess
from datetime import date
from pathlib import Path
from time import perf_counter, sleep

import serial
from serial.tools import list_ports

from . import device_gate
from .calibration import check_prefix, converter_fields


def require_idle():
    """Check for the native Windows client, without querying or opening the port."""
    if os.name != "nt":
        return
    try:
        result = subprocess.run(
            [
                str(Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"),
                "/FO",
                "CSV",
                "/NH",
                "/FI",
                "IMAGENAME eq chi660*",
            ],
            capture_output=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise IOError("无法确认本机辰华软件已退出，未打开串口") from exc
    if result.returncode or not result.stdout.strip():
        raise IOError("无法确认本机辰华软件已退出，未打开串口")
    if any(row.strip().lower().startswith(b'"chi660') for row in result.stdout.splitlines()):
        raise IOError("本机辰华软件正在运行，请先退出再连接工作站")


def candidates():
    return [
        c.device
        for c in list_ports.comports()
        if c.vid == 0x10C4
        and c.pid in (0xEA60, 0xEA63, 0xEA70, 0xEA71)
        and c.device.startswith("COM")
        and c.device[3:].isdigit()
    ]


TIMEOUT = 0.110
# Both 21.02 host paths request only firmware information here. This constant
# deliberately cannot take arbitrary slot numbers, payloads or user bytes.
VERSION_QUERY = b"\x3e\x00\x00\x00"
ADC_PREFIX_QUERY = bytes((112, 0, 2, 0, 0, 0, 4, 0))
ADC_RECORD_QUERY = bytes((112, 0, 2, 0, 0, 0, 72, 0))


def firmware_fields(reply):
    """Keep version and revision date only. Do not log identifiers or trailing bytes."""
    if len(reply) != 26:
        raise ValueError("固件信息不完整或存在多余字节")
    version = int.from_bytes(reply[16:18], "big")
    digits = reply[18:24]
    if not 100 <= version <= 9999 or any(n > 9 for n in digits):
        raise ValueError("无法识别固件版本或日期")
    year, month, day = (10 * digits[i] + digits[i + 1] for i in (0, 2, 4))
    try:
        revised = date(2000 + year, month, day)
    except ValueError:
        raise ValueError("固件修订日期无效") from None
    return dict(version=f"{version // 100:02d}.{version % 100:02d}", revision=revised.isoformat())


def _firmware(port):
    started = perf_counter()
    if port.in_waiting:
        raise IOError("查询前有额外数据，已取消")
    if port.write(VERSION_QUERY) != len(VERSION_QUERY):
        raise IOError("固件查询写入不完整，未重试")
    reply = port.read(26)
    elapsed = perf_counter() - started
    if elapsed > TIMEOUT:
        raise TimeoutError("固件查询超时，未重试")
    fields = firmware_fields(reply)
    sleep(0.03)
    if port.in_waiting:
        raise IOError("版本数据之后还有字节，结果未采用")
    return dict(**fields, ms=round(elapsed * 1000, 3), received=len(reply))


def _adc_read(port, *, frames):
    # The only two fixed records selected by the 21.02 ADC loading branch.
    timing = []
    for request, size in ((ADC_PREFIX_QUERY, 4), (ADC_RECORD_QUERY, 72)):
        if port.in_waiting:
            raise IOError("标定读取前有额外数据，已停止")
        start = perf_counter()
        if port.write(request) != len(request):
            raise IOError("标定读取请求写入不完整，未重试")
        data = port.read(size)
        elapsed = perf_counter() - start
        if len(data) != size or elapsed > TIMEOUT:
            raise IOError("标定数据不完整或超时，已停止")
        timing.append(round(elapsed * 1000, 3))
        sleep(0.03)
        if port.in_waiting:
            raise IOError("标定数据之后仍有字节，已停止")
        if size == 4:
            check_prefix(data)
            prefix = data
            exchange(port, frames=frames)
    return dict(ms=timing, **converter_fields(prefix, data))


def exchange(port, *, frames=None, psa_monitor=False):
    for token in (b"\x55", b"\xaa"):
        if port.in_waiting:
            raise RuntimeError("串口已有额外数据，取消握手")
        start = perf_counter()
        if port.write(token) != 1:
            raise IOError("写入失败")
        response = port.read(1)
        # Native 21.02 (431D90) waits for AA until its original deadline.
        # Only a deposition poll can consume ONE repeated 55, never by
        # transmitting another token or accepting an absent/late AA.
        if psa_monitor and frames is not None and token == b"\xaa" and response == b"\x55":
            while perf_counter() - start < TIMEOUT:
                if port.in_waiting:
                    response += port.read(1)
                    break
                sleep(0.001)
        elapsed = perf_counter() - start
        if frames is not None:
            frames.append(
                dict(tx=token.hex().upper(), rx=response.hex().upper(), ms=round(elapsed * 1000, 3))
            )
        if response != token and not (
            psa_monitor and frames is not None and token == b"\xaa" and response == b"\x55\xaa"
        ):
            raise IOError(
                f"等待 {token.hex().upper()} 回显失败，收到 {response.hex().upper() or '超时'}。已停止。"
            )
        if elapsed > TIMEOUT:
            raise TimeoutError("回显超出 110 ms，已停止。")
    if port.in_waiting:
        raise RuntimeError("回显后有额外数据，无法确认握手。")
    return "收到 55、AA 回显。"


def probe(p, *, trace=None):
    if (
        p.get("confirmed") is not True
        or type(p.get("firmware", False)) is not bool
        or type(p.get("adc", False)) is not bool
        or (p.get("adc") and p.get("firmware"))
        or p.get("port") not in candidates()
        or p.get("baud") not in (19200, 115200)
    ):
        raise ValueError("请确认 CP210x 端口和波特率")
    require_idle()
    port = serial.Serial(port=None, baudrate=p["baud"], timeout=TIMEOUT, write_timeout=TIMEOUT)
    port.dtr = False
    port.rts = False
    port.port = p["port"]
    frames = [] if trace is not None else None
    receipt = {} if trace is None else trace
    with device_gate.hold(p["port"], receipt):
        try:
            with port:
                sleep(0.030)
                result = exchange(port, frames=frames)
                if p.get("firmware"):
                    info = _firmware(port)
                    if trace is not None:
                        trace["firmware"] = info
                    result += f"固件 {info['version']}，修订日期 {info['revision']}。"
                elif p.get("adc"):
                    adc = _adc_read(port, frames=frames)
                    if trace is not None:
                        trace["adc"] = adc
                    result = "已读取 ADC、交流输出和高速电量系数，未执行校准或写回。"
        finally:
            receipt["closed"] = not port.is_open
            if trace is not None:
                receipt["frames"] = frames
        if port.is_open:
            raise IOError("串口未正常关闭。")
    return result + "端口已关闭，回显不能证明型号或采集状态。"
