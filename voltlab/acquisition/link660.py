"""Direct CHI 660 link check. No experiment command or background polling."""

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


def exchange(port):
    if port.in_waiting:
        raise RuntimeError("串口有数据到达，取消握手")
    for token in (b"\x55", b"\xaa"):
        if port.write(token) != 1:
            raise IOError("写入失败")
        response = port.read(1)
        if response != token:
            raise IOError(
                f"等待 {token.hex().upper()} 回显失败，收到 {response.hex().upper() or '超时'}。已停止。"
            )
    return "收到 55、AA 回显。端口已关闭，回显不能证明型号或采集状态。"


def probe(p):
    if (
        p.get("confirmed") is not True
        or p.get("port") not in candidates()
        or p.get("baud") not in (19200, 115200)
    ):
        raise ValueError("请确认 CP210x 端口和波特率")
    port = serial.Serial(port=None, baudrate=p["baud"], timeout=0.110, write_timeout=0.110)
    port.dtr = False
    port.rts = False
    port.port = p["port"]
    with port:
        return exchange(port)
