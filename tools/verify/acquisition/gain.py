"""Offline hardware-test sensitivity and gain replay for 21.02, profile 0.

All signals, including high levels, are restricted to simulated byte streams.
The isolated two-point check is compared to the common prefix separately.
"""

import argparse
import struct
from pathlib import Path
from random import Random

from unicorn.x86_const import UC_X86_REG_EFLAGS

from voltlab.acquisition.checks import gain, offsets
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.ocpt_run import _packet

from .ocpt import ECHO, FRAME
from .offsets import OffsetHost
from .transport import OBJ

PAIR_FIELDS = (0x7DC, 0x7F0, 0x18, 0x7E8, 0x7EC, 0x1C, 0x10, 0x7E4, 0x14)


def expected_pairs(dac, retries):
    """Independent offline audit. Higher voltage pairs never enter the driver."""
    out = [(_packet(6, 2, 0, 2), 0), (_packet(0, 6), 18), (_packet(74, 3), 5)]

    def pair(a, b, band=1):
        span = {
            1: single(0.0001),
            2: single(single(dac[0] * single(0.65535)) / 32768),
            3: single(single(dac[1] * single(0.1)) / 32768),
        }[band]
        for level in (a, b):
            code = int(single(level) / span + 32768 + single(0.00001))
            out.extend(
                [(_packet(3, code), 202 if band == 3 else 102), (offsets.INPUT, 10), (offsets.CURRENT, 0)]
            )

    for a, b in ((-0.0081, -0.0001), (-0.004, 0.004), (0.0001, 0.0081))[: 1 + retries]:
        pair(a, b, 3)
    out.extend([(_packet(0, 5), 18), (_packet(74, 2), 5)])
    pair(0.0001, 0.0801, 2)
    out.extend([(_packet(0, 4), 18), (_packet(74, 1), 5)])
    pair(0.0001, 0.8001)
    out.append((_packet(0, 3), 18))
    pair(0, 2)
    out.append((_packet(0, 2), 18))
    pair(0, 3)
    out.extend([(_packet(8, 0, 1, 1), 5), (_packet(0, 1), 18)])
    pair(0, 3)
    out.extend([(_packet(8, 1, 0, 0), 5), (_packet(0, 3), 18)])
    pair(0.001, 0.501)
    out.append((_packet(8, 0, 1, 0), 5))
    pair(0.001, 0.201)
    out.append((_packet(8, 0, 0, 1), 5))
    pair(0.001, 0.501)
    out.append((_packet(8, 0, 0, 0), 15))
    return [*out, *offsets.RESTORE]


class GainHost(OffsetHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x832D64, 0x833B2F)
        self.load(0x7D5C08, 0x7D5EE0)

    def floats(self, address, count=1):
        return struct.unpack("<%df" % count, self.em.mem_read(address, count * 4))

    def sensitivity(self, factors):
        self.put(FRAME - 0x5C, OBJ)
        self.em.mem_write(OBJ + 0xC4, struct.pack("<6f", *reversed(factors[:6])))
        self.run(0x7D5C08, end=0x7D5CCE)
        errors = self.floats(FRAME - 0x4C, 6)
        limits = self.floats(FRAME - 0x30, 6)
        results = []
        for i in range(5, -1, -1):
            self.put(FRAME - 0x14, i)
            self.run(0x7D5CED, end=0x7D5D0E)
            results.append((errors[i], limits[i], bool(self.em.reg_read(UC_X86_REG_EFLAGS) & 4)))
        self.em.mem_write(OBJ + 0x114, struct.pack("<3f", *factors[6:]))
        for i in range(3):
            off = i * 0x7B
            self.run(0x7D5DA8 + off, end=0x7D5DE0 + off)
            results.append(
                (self.floats(FRAME - 0x34)[0], 3.0, not bool(self.em.reg_read(UC_X86_REG_EFLAGS) & 64))
            )
        return results

    def compare_gain(self, zeros, numbers, coeff, dac):
        self.prepare(zeros + numbers, coeff)
        self.em.mem_write(0xD915F0, struct.pack("<4f", *dac))
        self.run(0x83277A, end=0x832817)
        self.run(0x83282A, end=0x833B8C)
        assert not self.data and self.cursor == len(self.rx)
        factors = [self.floats(FRAME - j)[0] for j in PAIR_FIELDS]
        result = gain.summarize(numbers, coeff)
        rows = result["readings"]
        assert factors == [r["factor"] for r in rows], (factors, [r["factor"] for r in rows])
        assert self.sensitivity(factors) == [(r["error_pct"], r["limit_pct"], r["within"]) for r in rows]
        assert len(self.frames) == 117 + 6 * len(result["skipped"])
        assert [int.from_bytes(buf[2:4], "little") for buf, r in self.frames].count(2) == 0
        expected = [(_packet(6, 2, 0, 2), 0), (_packet(0, 6), 18), (_packet(74, 3), 5)]
        for code in gain.low_codes(dac[1]):
            expected.extend([(_packet(3, code), 202), (offsets.INPUT, 10), (offsets.CURRENT, 0)])
        assert [
            (packet[2:], delay) for (packet, _), delay in zip(self.frames[42:51], self.waits[42:51])
        ] == expected
        actual = [(p[2:], d) for (p, _), d in zip(self.frames[42:], self.waits[42:], strict=True)]
        assert actual == expected_pairs(dac, len(result["skipped"]))
        assert all(buf.startswith(ECHO) for buf, r in self.frames)
        assert (
            tuple((p[2:], d) for (p, _), d in zip(self.frames[-5:], self.waits[-5:])) == offsets.RESTORE
        )
        return result


def verify(exe):
    host = GainHost(exe)
    rng = Random(2202660)
    cases = points = frames = 0
    for zero, gain0 in ((0, 1), (0.00767, 0.9934), (-0.0132, 1.016)):
        coeff = dict(channel=1, span=10.0, zero=single(zero), gain=single(gain0))

        def raw(v):
            return round(32768 * 50000 * (1 + (coeff["zero"] + v * coeff["gain"]) / 10))

        zeros = [raw(0)] * 7
        for j in range(48):
            dac = tuple(single(rng.uniform(0.91, 1.09)) for _ in range(4))
            numbers = []
            for attempt in range(j % 3):
                pair = [raw(0), raw(9.57 * (-1) ** (j + attempt))]
                if ((j // 3) + attempt) % 2:
                    pair.reverse()
                numbers.extend(pair)
            for k, check in enumerate(gain.CHECKS):
                sign = rng.choice([-1, 1])
                offset = rng.uniform(-0.25, 0.25)
                error = rng.uniform(-0.13, 0.13)
                if j < 24:
                    error = (-1) ** j * (check.limit_pct / 100 + (j // 2 - 6) * 1.0e-7)
                delta = sign * check.expected * (1 + error)
                numbers.extend([raw(offset), raw(offset + delta)])
            if j == 47:
                numbers[4:6] = [raw(9.5), raw(1.5)]
            result = host.compare_gain(zeros, numbers, coeff, dac)
            assert len(result["skipped"]) == j % 3
            if j == 47:
                row = result["readings"][0]
                assert row["within"] and row["clipped"] and not row["passed"]
            cases += 1
            points += len(numbers)
            frames += len(host.frames)
    return cases, points, frames


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "灵敏度和增益对照 %d 组、%d 个读数、%d 次模拟请求，未连接设备。" % verify(parser.parse_args().exe)
    )
