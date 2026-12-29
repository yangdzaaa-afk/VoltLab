"""Read-only converter inspection. Never starts a sweep, trims or writes calibration."""

from voltlab import __version__

from ..calibration import charge_comparison, checked_record
from ..link660 import probe


def _verified(phase, reply, port):
    if (
        not isinstance(reply, dict)
        or reply.get("version") != __version__
        or reply.get("port") != port
        or reply.get("baud") != 115200
    ):
        raise ValueError("标定检查程序或端口不符")
    if reply.get("ok") is not True or reply.get("closed") is not True:
        raise IOError("标定读取失败或串口尚未确认关闭")
    echo = ["55", "AA"] * (2 if phase == "adc" else 1)
    frames = reply.get("frames")
    if (
        not isinstance(frames, list)
        or len(frames) != len(echo)
        or any(
            not isinstance(r, dict) or r.get("tx") != s or r.get("rx") != s for r, s in zip(frames, echo)
        )
    ):
        raise ValueError("标定读取的回显不符")
    return reply.get(phase)


def inspect(port, *, confirmed, read=None):
    if confirmed is not True:
        raise ValueError("请先核对端口及工作站状态")

    def local(phase):
        trace = dict(version=__version__, port=port, baud=115200)
        probe(dict(port=port, baud=115200, confirmed=True, **{phase: True}), trace=trace)
        return dict(trace, ok=True)

    request = read if read is not None else local
    fw = _verified("firmware", request("firmware"), port)
    if (
        not isinstance(fw, dict)
        or fw.get("version") != "22.02"
        or fw.get("revision") != "2022-10-11"
        or fw.get("received") != 26
    ):
        raise ValueError("固件版本不符，未继续读取标定")
    record = checked_record(_verified("adc", request("adc"), port))
    return dict(
        firmware=fw["version"],
        revision=fw["revision"],
        closed=True,
        converters=record,
        comparison=charge_comparison(record),
    )
