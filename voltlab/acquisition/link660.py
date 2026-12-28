"""Direct CHI 660 link check. No experiment command or background polling."""

from time import perf_counter, sleep

import serial
from serial.tools import list_ports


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


def exchange(port, *, frames=None):
    for token in (b"\x55", b"\xaa"):
        if port.in_waiting:
            raise RuntimeError("串口已有额外数据，取消握手")
        start = perf_counter()
        if port.write(token) != 1:
            raise IOError("写入失败")
        response = port.read(1)
        elapsed = perf_counter() - start
        if frames is not None:
            frames.append(
                dict(tx=token.hex().upper(), rx=response.hex().upper(), ms=round(elapsed * 1000, 3))
            )
        if response != token:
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
        or p.get("port") not in candidates()
        or p.get("baud") not in (19200, 115200)
    ):
        raise ValueError("请确认 CP210x 端口和波特率")
    port = serial.Serial(port=None, baudrate=p["baud"], timeout=TIMEOUT, write_timeout=TIMEOUT)
    port.dtr = False
    port.rts = False
    port.port = p["port"]
    frames = [] if trace is not None else None
    try:
        with port:
            sleep(0.030)
            result = exchange(port, frames=frames)
    finally:
        if trace is not None:
            trace.update(frames=frames, closed=not port.is_open)
    if port.is_open:
        raise IOError("串口未正常关闭。")
    return result + "端口已关闭，回显不能证明型号或采集状态。"
