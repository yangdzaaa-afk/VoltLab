"""Instrument diagnostics stay separate from sample and open-circuit records."""

import json
from datetime import datetime
from uuid import uuid4

from voltlab import __version__
from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import converters, offsets, sensitivity

from . import sessions


def zero_report(port, *, confirmed, remote=None, low_pair=False):
    if type(low_pair) is not bool:
        raise ValueError("灵敏度检查选项无效")
    if confirmed is not True:
        raise ValueError("请确认电极夹已脱离电解池")
    start = datetime.now().astimezone()
    trace = {}
    driver = remote.check_offsets if remote else offsets.check
    try:
        extra = dict(low_pair=True) if low_pair else {}
        data = driver(port, confirmed=confirmed, trace=trace, **extra)
        if trace.get("exit_sequence") != "sent" or trace.get("closed") is not True:
            raise IOError("未确认工作站退出和串口关闭")
    except (ValueError, RuntimeError, OSError) as exc:
        if trace.get("exit_sequence") == "pending":
            raise ValueError(f"{exc}。退出未确认，请保持断开并现场核实仪器状态") from exc
        raise
    info = dict(
        version=__version__,
        time=start.isoformat(timespec="milliseconds"),
        port=port,
        location="实验电脑 USB" if remote else "本机 USB",
        test="首档灵敏度检查" if low_pair else "零偏检查",
        firmware=trace["firmware"]["version"],
        revision=trace["firmware"]["revision"],
        exit_sequence=trace["exit_sequence"],
        closed=True,
        offsets=data,
    )
    if low_pair:
        pair = trace["sensitivity"]
        sensitivity.verify_steps(trace["steps"], len(pair["samples"]))
        info.update(sensitivity=pair, converters=trace["converters"], steps=trace["steps"])
        return _save(info, start, "sensitivity")
    return _save(info, start, "offsets")


def calibration_report(port, *, confirmed, remote=None):
    if confirmed is not True:
        raise ValueError("请确认端口及工作站状态")
    start = datetime.now().astimezone()
    driver = remote.inspect_calibration if remote else converters.inspect
    result = driver(port, confirmed=confirmed)
    info = dict(
        version=__version__,
        time=start.isoformat(timespec="milliseconds"),
        port=port,
        location="实验电脑 USB" if remote else "本机 USB",
        test="标定记录只读核对",
        **result,
    )
    return _save(info, start, "calibration")


def we1_recovery(port):
    """This path sends only the fixed idle sequence, never a measurement."""
    start = datetime.now().astimezone()
    trace = dict(opened=False)
    error = ""
    try:
        we1_check.recover(port, trace=trace)
        if trace.get("exit_sequence") != "sent" or trace.get("closed") is not True:
            raise IOError("未确认退出序列和端口关闭")
    except (OSError, ValueError, RuntimeError) as exc:
        error = str(exc) or type(exc).__name__
    return _save(
        dict(
            version=__version__,
            time=start.isoformat(timespec="milliseconds"),
            port=port,
            test="WE1 恢复空闲",
            ok=not error,
            error=error,
            trace=trace,
        ),
        start,
        "we1-idle",
    )


def resistor_idle(port, serial, *, resistor_only, power_cycled=False, reconnect=None):
    """Same fixed idle action as the bench recovery, never select a cell or measurement."""
    from voltlab.acquisition import chi660, device_gate
    from voltlab.acquisition.checks import galvanostatic

    soft = type(reconnect) is device_gate.Reconnect and reconnect.port == port
    if (
        (not soft and (reconnect is not None or power_cycled is not True))
        or (soft and power_cycled is not False)
        or resistor_only is not True
        or not isinstance(serial, str)
        or not serial.strip()
        or not device_gate.blocked(port)
    ):
        raise ValueError("请核对无源电阻、原端口联锁及本次恢复方式")
    start = datetime.now().astimezone()
    trace = dict(opened=False, verifying_idle=soft)
    error = ""
    try:
        with chi660._local_link(
            port, trace=trace, recover=reconnect if soft else True, expected_usb_serial=serial
        ) as link:
            if soft:
                link.verify_idle(port)
            else:
                trace.update(opened=True, exit_sequence="pending")
                for packet, delay in galvanostatic.finish():
                    link.request(packet, wait_ms=delay)
                trace["exit_sequence"] = "sent"
        if trace.get("closed") is not True or device_gate.blocked(port):
            raise IOError("串口关闭或恢复空闲未确认")
    except (OSError, ValueError, RuntimeError) as exc:
        error = str(exc) or type(exc).__name__
    return _save(
        dict(
            version=__version__,
            time=start.isoformat(timespec="milliseconds"),
            port=port,
            test="无源电阻恢复空闲",
            powerCycled=None if soft else True,
            recovery="reconnect" if soft else "after-power-cycle",
            resistorOnly=True,
            ok=not error,
            error=error,
            trace=trace,
        ),
        start,
        "resistor-idle",
    )


def _save(info, start, kind):
    path = sessions.home() / "诊断" / f"{start:%Y%m%d-%H%M%S}-{uuid4().hex[:10]}.{kind}.json"
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("x", encoding="utf-8") as fp:
            json.dump(info, fp, ensure_ascii=False, allow_nan=False, indent=2)
    except (OSError, ValueError, TypeError):
        return dict(info, path="")
    return dict(info, path=str(path))
