"""Compare 21.02 ECN stabilization, reference offset, channels and time in isolation."""

import argparse
import struct
from pathlib import Path

from voltlab.acquisition.checks import noise as m
from voltlab.acquisition.checks.common import CHECK
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.noise_input import DURATIONS, INTERVALS, CurrentInput

from .dummy import DEFAULT_CHECK, ECHO, FRAME, OBJ, InternalHost, X, Y


class NoiseHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x756E80, 0x758D10)

    def settings_boundary(self):
        self.selector(self.internal)
        self.put(OBJ + 0xF98, int(self.connection))
        c = self.plan.spec
        self.put(OBJ + 0xF68, 0)
        index, sensitivity = self.range_pair(m.range_base(self.plan.range_code))
        assert index + 1 == self.plan.range_code
        self.put(OBJ + 0x12FC, index)
        if c.channel == "IU":
            self.em.mem_write(0xE177AC, struct.pack("<f", c.second_zero))
            self.em.mem_write(0xD9161C, struct.pack("<f", c.second_gain))
        self.put(OBJ + 0x1304, m.CHANNELS.index(c.channel))
        self.put(OBJ + 0x13B4, m.GAINS.index(c.amplification))
        self.put(OBJ + 0xF18, int(c.positive == "cathodic"))
        self.floats({0x1608: sensitivity, 0x15CC: 0, 0x1610: self.plan.quiet})
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592:
            return
        slot = self.frames[-1][0]
        if slot == 7:
            assert self.cursor == len(self.rx)
            self.rx += next(self.baselines).to_bytes(4, "little")
        if slot != 30:
            return
        c = self.plan.spec
        assert self.cursor == len(self.rx) and self.get(OBJ + 0x1B88) == 1
        assert self.get(OBJ + 0x1B94) == 5 and self.f(0x1E3C) == c.divider
        if self.plan.baseline is not None:
            assert self.f(0x15E4) == self.plan.baseline and next(self.baselines, None) is None
        self.payload = True
        self.rx += self.raw

    def compare(self, p, ratio, *, selector=1, prefix=0, connection=True, raw=None):
        self.connection = connection
        spec = p.spec
        n = prefix or spec.length
        self.partial, self.payload = bool(prefix), False
        self.internal, self.check, self.plan = selector, DEFAULT_CHECK, p
        self.baselines = iter(p.reference)
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        if raw is None:
            raw = b"".join(
                ((32755 + i % 26) * spec.divider + i).to_bytes(5, "little")
                for i in range(n * len(spec.channel))
            )
        assert len(raw) == n * spec.size
        self.init(
            spec.interval,
            p.seconds if p.seconds is not None else spec.interval * spec.length,
            37,
            raw=raw,
            zero=spec.adc_zero,
            gain=spec.adc_gain,
        )
        assert self.get(OBJ + 0x1340) == n and self.cursor == len(self.rx)
        setup = p.setup
        if not connection:
            plan = CurrentInput(
                spec.interval if spec.interval in INTERVALS else round(spec.interval, 3), spec.length
            )
            setup, request, finish = plan.sequence(
                dict(channel=1, span=10.0, zero=spec.adc_zero, gain=spec.adc_gain)
            )
            assert setup == tuple((tx, ms) for tx, ms in p.setup if tx != CHECK)
            assert p.request == request and p.finish == finish
        expected = [*setup, (p.request, 0)]
        if prefix:
            assert self.halted == "end of recorded prefix"
        else:
            assert not self.halted
            expected.extend(p.finish)
        tx = b""
        waits = []
        for i, ((sent, echo), (body, wait)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert sent == ECHO + body and echo == ECHO, (i, sent.hex(), body.hex())
            tx += sent
            if wait:
                waits.append((i, wait))
            if p.quiet and body == m._packet(5, 32768, 0):
                # Each fake GetTickCount and each Sleep advances one millisecond.
                waits.extend([(i, 1)] * ((int(single(p.quiet) * 1000) + 1) // 2))
            if not prefix and i == len(setup) + 1:
                tx += bytes((27, 27))
                waits.extend([(i, 100)] * 2)
        assert tx == self.tx and waits == self.waits, (waits, self.waits)
        charge = 0
        times = iter(p.times())
        for i, (x, y) in enumerate(zip(self.series(X, n), self.series(Y, n), strict=True)):
            point = spec.sample(raw[spec.size * i : spec.size * (i + 1)], i + 1, charge)
            assert x == next(times) and y == point.values[0], (i, x, y, point.values)
            charge = point.charge or 0
            if spec.channel == "IU":
                offset = self.get(OBJ + 0x1348) // 2 if prefix else n
                assert self.series(Y + 4 * (offset + i), 1)[0] == point.values[1]
        assert self.f(0x1814) == charge
        return n


def trials():
    j = 0
    for channel in m.CHANNELS:
        for gain in m.GAINS if "U" in channel else (1,):
            for dt in m.INTERVALS:
                for sign in ("anodic", "cathodic") if "I" in channel else ("anodic",):
                    j += 1
                    zero = (0, 0.007, -0.004)[j % 3]
                    first = dict(channel=1, span=10.0, zero=zero, gain=0.993)
                    second = dict(channel=2, span=10.0, zero=0.008, gain=0.994)
                    ratio = single((0.984, 1.0, 1.017)[(j // 3) % 3])
                    mid = 50000 * 32768
                    ref = (
                        ([mid] if zero == 0 else [mid, mid + 130000, mid + 130001])
                        if "U" in channel
                        else []
                    )
                    yield (
                        m.build(
                            channel,
                            dt,
                            max(3, round(12 / dt)),
                            first=first,
                            second=second if channel == "IU" else None,
                            reference=ref,
                            amplification=gain,
                            positive=sign,
                            ratio=ratio,
                        ),
                        ratio,
                    )
    for channel in ("U", "IU"):
        for value in (0.01, -0.01, 1.5, -1.3):
            for gain in m.GAINS:
                x = round((32768 + value * 32768 / 10) * 50000)
                yield (
                    m.build(
                        channel,
                        0.25,
                        40,
                        first=dict(channel=1, span=10, zero=0.0, gain=1.0),
                        second=second if channel == "IU" else None,
                        reference=[x, x],
                        amplification=gain,
                    ),
                    1.0,
                )


def verify_sample(exe):
    """Exercise each range on each input and stop early on large designs."""
    h = NoiseHost(exe)
    samples = large = 0
    ratio = single(0.998)
    for ch in m.CHANNELS:

        def case(code, dt, seconds):
            return m.build(
                ch,
                dt,
                m.point_count(seconds, dt),
                first=dict(channel=1, span=10.0, zero=0.0024, gain=0.995),
                second=dict(channel=2, span=10.0, zero=-0.0027, gain=1.015) if ch == "IU" else None,
                reference=(33000 * 50000,) * 2 if "U" in ch else (),
                amplification=1 if ch == "I" else m.GAINS[code % 4],
                code=code,
                quiet=0.035,
                ratio=ratio,
                seconds=seconds,
            )

        for code in range(1, 10):
            plan = case(code, 0.137, 11.645)
            samples += h.compare(plan, ratio, selector=0)
        for code, dt in ((1, 0.01), (8, 0.0125), (9, 0.0999)):
            samples += h.compare(case(code, dt, 10.0), ratio, selector=0)
        for dt, duration in ((0.5, 86400), (0.1, 100000), (0.02, 100000)):
            plan = case(3, dt, duration)
            assert plan.spec.length == round(duration / dt)
            large += h.compare(plan, ratio, selector=0, prefix=5)
    return samples, large


def verify_detached(exe):
    host = NoiseHost(exe)
    count = points = stopped = 0
    for dt in INTERVALS:
        for d in DURATIONS:
            p = m.build(
                "I",
                dt,
                round(d / dt),
                first=dict(channel=1, span=10.0, zero=single(0.001), gain=single(0.996)),
            )
            for switch in (0, 1):
                count += 1
                points += host.compare(p, 1.0, connection=False, selector=switch)
                assert not any(k in (2, 7, 12, 50, 51) for k, _ in host.frames)
                stopped += host.compare(p, 1.0, connection=False, selector=switch, prefix=5)
    return count, points, stopped


def verify(exe):
    h = NoiseHost(exe)
    count = points = stopped = 0
    for plan, ratio in trials():
        count += 1
        points += h.compare(plan, ratio)
        assert h.compare(plan, ratio, selector=0) == plan.spec.length
        stopped += h.compare(plan, ratio, prefix=min(4, plan.spec.length - 1))
    return count, points, stopped


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument(
        "--sample-only", action="store_true", help="Only variable ECN ranges and long request prefixes"
    )
    parser_args = parser.parse_args()
    print(
        "ECN 样品三通道与九档对照 %d 点，长方案仅读前缀 %d 点。未连接仪器。"
        % verify_sample(parser_args.exe)
    )
    if parser_args.sample_only:
        raise SystemExit(0)
    print("ECN 断夹电流输入 %d 组，完整 %d 点，提前停止 %d 点。" % verify_detached(parser_args.exe))
    print("ECN 三种通道对照 %d 组，完整 %d 点，提前停止 %d 点。未连接仪器。" % verify(parser_args.exe))
