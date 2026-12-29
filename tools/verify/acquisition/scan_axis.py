"""Replay the 21.02 acquisition loops with varied steps and in-memory ADC replies."""

import argparse
import struct
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition import dummy
from voltlab.acquisition.decoders.adc import Channel, sweep
from voltlab.acquisition.decoders.scan_axis import PULSED, intervals, staircase
from voltlab.acquisition.framing import coordinates

from .alternating import AlternatingHost, ac
from .dummy import OBJ, Host, InternalHost, X


class Parameters:
    def settings_boundary(self):
        super().settings_boundary()
        a, b = self.start, self.stop
        self.floats(
            {
                0x15CC: a,
                0x15D8: b,
                0x15DC: max(a, b),
                0x15E0: min(a, b),
                0x15EC: self.step,
                0x15FC: self.step,
                0x1604: self.step,
                0x15F4: self.legs,
                0x15F8: self.legs,
                0x15F0: int(b > a),
                0x15E8: 0.005,
            }
        )

    def measure(self, method, start, stop, increment, legs):
        self.start, self.stop, self.step, self.legs = start / 1000, stop / 1000, increment / 1000, legs
        up = stop > start
        if method in dummy.SWEEPS:
            plan = dummy.sweep_check(method, 10, 20, up)
        elif method in ("ACV", "SHACV"):
            plan = ac.alternating_check(method, 10, 100, up)
            self.em.mem_write(0xD915E8, struct.pack("<f", 1))
            self.current, self.profile = ac.identifier(plan), 0
        else:
            plan = dummy.pulses.pulse_check(method, 10, 200, up)
        self.replay(plan, zero=0, gain=1, partial=True)
        n = self.get(OBJ + 0x1340)
        assert n and not self.halted and self.cursor == len(self.rx)
        return self.series(X, n)


class SweepHost(Parameters, InternalHost):
    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] not in (13, 19, 20, 22, 72):
            return
        n = self.get(OBJ + 0x1B88)
        size = self.get(OBJ + 0x1B94)
        div = int(self.f(0x1E3C))
        k = self.plan.method
        if k == "DNPV":
            div = struct.unpack_from("<H", self.records[-1][0], 54)[0]
        if k == "SCV":
            n *= self.legs
        elif k in ("CV", "LSV"):
            n *= round(self.step * 1000)
        elif k in ("DPV", "SWV", "DNPV"):
            n *= 2
        assert 0 < n <= 6000 and div > 0 and size in (4, 5) and self.cursor == len(self.rx)
        self.payload = True
        self.rx += b"".join((div * (32768 + i % 13)).to_bytes(size, "little") for i in range(n))


class SineHost(Parameters, AlternatingHost):
    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 24:
            return
        n = self.get(OBJ + 0x1B88)
        d = int(self.f(0x1E3C)) * (self.get(OBJ + 0x1C08) >> 2)
        assert 0 < n <= 6000 and d > 0 and self.cursor == len(self.rx)
        self.payload = True
        self.rx += ((d * 32768).to_bytes(5, "little") * 4 + struct.pack("<HH", 33291, 31817)) * n


def compare(host, k, start, stop, step, legs):
    x = host.measure(k, start, stop, step, legs)
    a, b, inc = host.start, host.stop, host.step
    if k in ("CV", "LSV", "TAFEL"):
        # TAFEL loop 0x71de52 uses the 1 mV count even when it writes a larger
        # coordinate increment at 0x71e3a4. Keep this as a negative control.
        n = abs(stop - start) if k == "TAFEL" else abs(stop - start) * legs // step
        length = n * legs if k == "TAFEL" else n
        opts = {} if k == "TAFEL" else dict(rate=0.005, step=inc)
        spec = Channel(k, 5, length, 10, 0, 1, 9.8, inc / 0.005, 1e-4, "anodic", **opts)
        if k == "TAFEL":
            delta = inc if b > a else -inc
            rows = [[a, delta, n], [b, -delta, n]][:legs]
            axis = coordinates(spec, dict(segments=rows))
            if step > 1:
                assert max(abs(v) for v in x) > max(abs(a), abs(b)) + 0.001
        else:
            axis = sweep(spec, a, min(a, b), max(a, b), b > a)
    else:
        length = intervals(k, a, b, inc) * legs
        spec = SimpleNamespace(method=k, length=length)
        axis = staircase(spec, dict(start=a, stop=b, increment=inc, legs=legs))
    assert length == len(x), (k, start, stop, step, legs, length, len(x))
    for i, (u, v) in enumerate(zip(x, axis, strict=True)):
        assert u == v, (k, start, stop, step, legs, i, u, v)
    return len(x)


def verify(exe):
    regular, sine = SweepHost(exe), SineHost(exe)
    groups = points = negative = 0
    for k in ("CV", "LSV", "TAFEL", "SCV", *PULSED):
        h = sine if k in ("ACV", "SHACV") else regular
        steps = (1, 2, 3, 4, 5, 7) if k in ("CV", "LSV", "TAFEL") else (1, 1.5, 2, 2.1, 3, 4, 5, 7)
        leg_options = {"CV": (1, 2, 3), "TAFEL": (1, 2), "SCV": (1, 2, 3, 6)}.get(k, (1,))
        for start, stop in ((-10, 10), (10, -10), (-13, 17), (17, -13)):
            for step in steps:
                for legs in leg_options:
                    points += compare(h, k, start, stop, step, legs)
                    groups += 1
                    negative += k == "TAFEL" and step > 1
    return groups, points, negative


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请使用启用断言的解释器")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "扫描坐标 %d 组、%d 点，包括 Tafel 越界负对照 %d 组。未连接仪器。"
        % verify(parser.parse_args().exe)
    )
