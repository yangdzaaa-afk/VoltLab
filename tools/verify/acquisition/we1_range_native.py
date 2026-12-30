"""Offline comparison of passive WE1 volt-scale VLTs with the CHI 21.02 host."""

import argparse
import hashlib
from pathlib import Path

import numpy as np

from tools.verify.acquisition.daily_native import Scan, forbid_serial
from tools.verify.acquisition.dummy import InternalHost, X, Y
from voltlab.acquisition import we1_record
from voltlab.acquisition.checks import we1_range
from voltlab.workflow import sessions


def compare(exe, path):
    if not __debug__:
        raise RuntimeError("原厂逐字节核对不能关闭断言")
    [(name, (_, x, y, _))], options, state = sessions.load(path, single_input=True)
    trace = name.metadata["WE1 原始记录"]
    stopped = state == "stopped"
    record = we1_record.verify_stopped(trace) if stopped else we1_record.verify(trace)
    plan, spec = record.plan, record.spec
    if state not in ("complete", "stopped") or not we1_range.active(plan):
        raise ValueError("仅核对扩展量程 WE1 的完整记录或操作员停止前缀")
    if options["plannedDeviceCheck"]["loadLimits"] != we1_range.limits(plan):
        raise ValueError("桌面审核保护与原始记录不符")
    raw = b"".join(p.raw for p in record.samples)
    if plan.method == "i-t":
        host = InternalHost(exe)
    else:
        host = Scan(exe)
        host.a, host.lo, host.hi = plan.mv, plan.low_mv, plan.high_mv
        host.legs, host.up, host.rate = plan.segments, plan.up, plan.rate
    count = host.verify(
        plan,
        raw=raw,
        internal=False,
        partial=stopped,
        zero=spec.adc_zero,
        gain=spec.adc_gain,
        check=bytes.fromhex(trace["series"]["startup_raw_hex"]),
    )
    if (
        count != len(x)
        or not np.array_equal(x, host.series(X, count))
        or not np.array_equal(y, host.series(Y, count))
    ):
        raise ValueError("VLT 坐标或读数与原厂逐点复算不符")
    return plan.method, state, count, len(raw), hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    forbid_serial()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("vlt", nargs="+", type=Path)
    args = parser.parse_args()
    for path in args.vlt:
        print(*compare(args.exe, path))


if __name__ == "__main__":
    main()
