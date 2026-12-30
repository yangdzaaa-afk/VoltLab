"""Offline comparison of passive WE1 volt-scale VLTs with the CHI 21.02 host."""

import argparse
import hashlib
from pathlib import Path

import numpy as np

from tools.verify.acquisition.daily_native import Scan, forbid_serial
from tools.verify.acquisition.dummy import OBJ, InternalHost, X, Y
from voltlab.acquisition import we1_record
from voltlab.acquisition.checks import we1_range
from voltlab.workflow import sessions


class TimedHost(InternalHost):
    """Use the actual constructor's display capacity and disjoint X/Y arrays."""

    def __init__(self, exe):
        super().__init__(exe)
        from tools.verify.acquisition import it_history as history

        self.history = history
        for ptr in (history.X, history.Y):
            self.map_pages(ptr, ptr + 0x100000)

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x1348, self.history.INITIAL[0])
        self.put(OBJ + 0x134C, self.history.INITIAL[1])
        self.put(OBJ + 0x197C, self.history.X)
        self.put(OBJ + 0x1980, self.history.Y)

    def run(self, entry, *args, **kwargs):
        if entry == 0x702570:
            kwargs["limit"] = 600_000_000
        return super().run(entry, *args, **kwargs)

    def series(self, address, count):
        return super().series({X: self.history.X, Y: self.history.Y}[address], count)


class ScanHost(TimedHost, Scan):
    """Use the constructor's independent X/Y arrays and the actual scan form."""


def timer_boundary(count, ms):
    """21.02 adds dt in binary32, then compares to duration + 0.5 dt before reading."""
    dt = np.float32(ms / 1000)
    times = np.cumsum(np.full(count + 1, dt, dtype=np.float32))
    limit = float(np.float32(count * float(dt))) + float(dt) / 2
    return int(np.searchsorted(times.astype(float), limit, side="right")), times


class TimerAudit(TimedHost):
    """Observe the real ESC branch. Keep any unread input for a separate ADC-only audit."""

    def __init__(self, exe, spec, ms):
        from unicorn import UC_HOOK_CODE

        super().__init__(exe)
        self.spec = spec
        self.boundary, self.times = timer_boundary(spec.length, ms)
        self.unread = None
        self.em.hook_add(UC_HOOK_CODE, self.before_esc, begin=0x7343A9, end=0x7343A9)

    def before_esc(self, em, *_):
        # Only the timer branch may separate the original host prefix from
        # the remaining device data. A short read anywhere else still fails.
        n = self.get(OBJ + 0x1340)
        assert self.unread is None and self.payload and not self.partial
        assert n == self.boundary and 0 < n < self.spec.length
        assert self.get(OBJ + 0x1B88) == self.spec.length
        self.unread = bytes(self.rx[self.cursor :])
        assert self.unread == self.raw[n * self.spec.size :]
        # Isolate the unread suffix from simulated exit echoes. The parent
        # verifies the original full-count request, exact prefix and shutdown.
        self.rx = self.rx[: self.cursor]
        self.raw = self.raw[: n * self.spec.size]

    def audit_tail(self, exe, raw, name, y):
        from tools.verify.acquisition.adc import Numerical

        if not self.unread or self.raw + self.unread != raw:
            raise ValueError("原厂未触发预期的时钟提前退出，不能拆分核对")
        charge = self.f(0x1814)
        q = name.source["接收累积电量 / C"]
        adc = Numerical(exe)
        assert np.array_equal(name.source["原厂累加时间 / s"], self.times[:-1])
        assert charge == q[self.boundary - 1]
        for i in range(self.boundary, len(y)):
            word = raw[i * self.spec.size : (i + 1) * self.spec.size]
            result = adc.one(self.spec, word, charge)
            assert result == (y[i], False, q[i], self.spec.sensitivity), (i + 1, result)
            charge = result[2]
        return dict(
            nativeReads=self.boundary,
            adcOnly=len(y) - self.boundary,
            unreadBytes=len(self.unread),
            nativeLastS=float(self.times[self.boundary - 1]),
            nextS=float(self.times[self.boundary]),
        )


def compare(exe, path, *, audit_timer=False):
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
    if audit_timer:
        if (
            plan.method != "i-t"
            or stopped
            or "time_axis" not in trace
            or len(record.samples) != plan.count
            or spec.length != plan.count
        ):
            raise ValueError("仅对收齐计划点数的新版 i-t 记录区分原厂提前退出和独立换算")
        host = TimerAudit(exe, spec, trace["configuration"]["profile"]["ms"])
    elif plan.method == "i-t":
        host = TimedHost(exe)
    else:
        host = ScanHost(exe) if plan.count > 4000 else Scan(exe)
        host.a, host.lo, host.hi = plan.mv, plan.low_mv, plan.high_mv
        host.legs, host.up, host.rate = plan.segments, plan.up, plan.rate
    count = host.verify(
        plan,
        raw=raw,
        internal=False,
        # A host charge endpoint is a complete VLT but only a prefix of
        # the bounded ADC command. verify(trace) checked the actual cutoff.
        partial=stopped or (plan.method == "i-t" and len(record.samples) < plan.count),
        zero=spec.adc_zero,
        gain=spec.adc_gain,
        check=bytes.fromhex(trace["series"]["startup_raw_hex"]),
    )
    # New records preserve both time axes. Verify the corrected nominal
    # timeline independently and compare the legacy column to CHI.
    if plan.method == "i-t" and "time_axis" in trace:
        ms = trace["configuration"]["profile"]["ms"]
        if not np.array_equal(x, np.arange(1, len(x) + 1) * ms / 1000):
            raise ValueError("VLT 时间坐标与设定采样间隔不符")
        x = name.source["原厂累加时间 / s"]
    if (
        count != (host.boundary if audit_timer else len(x))
        or not np.array_equal(x[:count], host.series(X, count))
        or not np.array_equal(y[:count], host.series(Y, count))
    ):
        raise ValueError("VLT 坐标或读数与原厂逐点复算不符")
    if audit_timer:
        return (
            plan.method,
            state,
            host.audit_tail(exe, raw, name, y),
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    return plan.method, state, count, len(raw), hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    forbid_serial()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("vlt", nargs="+", type=Path)
    parser.add_argument(
        "--audit-timer", action="store_true", help="单独核对原厂时钟提前退出及未读尾段，默认要求全部读完"
    )
    args = parser.parse_args()
    for path in args.vlt:
        print(*compare(args.exe, path, audit_timer=args.audit_timer))


if __name__ == "__main__":
    main()
