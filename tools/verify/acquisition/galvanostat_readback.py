"""Replay the model-dependent 660 self-test suffix in memory only.

Generate analog words offline. No live port is opened, and the desktop
low-amplitude check does not execute this path.
"""

import argparse
import struct
from pathlib import Path
from random import Random

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EIP

from voltlab.acquisition.checks import gain, offsets
from voltlab.acquisition.checks import galvanostat_readback as gal
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.ocpt_run import _packet

from .dummy import VIEW
from .gain import FRAME, OBJ, GainHost, expected_pairs
from .transport import RETURN


class GalvanostatHost(GainHost):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x4A0560, 0x4A0580),
            (0x4E5742, 0x4E57A8),
            (0xD918C0, 0xD918C4),
            (0x82F400, 0x82F600),
            (0x836624, 0x836800),
            (0x833C09, 0x833CCD),
            (0x7D5F5C, 0x7D602B),
            (0x7D66F6, 0x7D67C6),
        ):
            self.load(lo, hi)
        self.map_pages(VIEW + 0x800000, VIEW + 0x803000)
        for addr in (0x7D5FB9, 0x7D5FED, 0x7D6753, 0x7D6788):
            self.em.hook_add(UC_HOOK_CODE, self.branch, begin=addr, end=addr)

    def branch(self, em, addr, *_):
        self.accepted = addr in (0x7D5FED, 0x7D6788)
        em.reg_write(UC_X86_REG_EIP, RETURN)

    def model(self):
        # The view initializes both fields, then copies them to the test dialog.
        self.put(FRAME - 0x41B4, VIEW)
        self.put(FRAME - 0x5A0, VIEW)
        self.run(0x4A0560, end=0x4A0580)
        self.run(0x4E5742, end=0x4E57A8)
        view = FRAME - 0x59C
        for off, result in ((0x9C, 660), (0x148, 1), (0x14C, 0)):
            value = self.get(view + off)
            assert value == result
            self.put(OBJ + off, value)
        # Check both native model tables independently of the menu's default.
        for model, expected in ((610, 0), (660, 1)):
            self.put(OBJ + 0x9C, model)
            self.put(OBJ + 0x148, 1 - expected)
            self.run(0x82F400)
            assert self.get(OBJ + 0x148) == expected
            self.put(OBJ + 0x148, 0)
            self.put(FRAME - 4, OBJ)
            self.run(0x836624, end=0x8366BE)
            assert self.get(OBJ + 0x148) == expected

    def compare(self, zeros, numbers, pair, coeff, ratio, dac):
        self.prepare(zeros + numbers + pair, coeff)
        self.model()
        self.em.mem_write(0xD915E8, struct.pack("<6f", ratio, 0, *dac))
        self.run(0x83277A, end=0x832817)
        self.run(0x83282A, end=0x833B8C)
        assert not self.data and self.cursor == len(self.rx)
        result = gal.analyze(numbers, pair, coeff)
        current = result["galvanostat"]
        assert self.floats(FRAME - 0x800) == (current["volts"][0],)
        assert self.floats(OBJ + 0x3CC) == (current["volts"][1],)
        assert self.floats(FRAME - 0x28) == (current["delta_V"],)

        # The output code here belongs to the native hardware test only.
        # Verify the exact frames, not just the presence of two slot 7 reads.
        intervals = expected_pairs(dac, len(result["skipped"]))[: -len(offsets.RESTORE)]
        final_code = int(32768 + 2 * 32767 / 10 / single(ratio * single(1.02564)))
        tail = [
            (_packet(40, 3), 0),
            (_packet(0, 3), 18),
            (_packet(8, 0, 0, 0), 5),
            (_packet(3, 32768), 2),
            (_packet(4, 32768), 2),
            (offsets.INPUT, 10),
            (offsets.CURRENT, 0),
            (_packet(4, final_code), 2),
            (offsets.INPUT, 10),
            (offsets.CURRENT, 0),
            (_packet(41), 0),
            *offsets.RESTORE,
        ]
        actual = [(p[2:], d) for (p, _), d in zip(self.frames[42:], self.waits[42:], strict=True)]
        assert actual == intervals + tail, actual[-len(tail) :]
        assert len(self.frames) == 128 + 6 * len(result["skipped"])

        # Object layout for both result windows; stop at the message branches.
        self.run(0x833C09, end=0x833CCD)
        obj = FRAME - 0x7D4
        assert self.get(obj + 0x78) == 1 and self.floats(obj + 0x154) == (current["delta_V"],)
        self.put(FRAME - 0x5C, obj)
        for entry in (0x7D5F5C, 0x7D66F6):
            self.accepted = None
            self.run(entry, limit=500)
            assert self.accepted is current["within"], (current, self.accepted)
        return result


def verify(exe):
    m = GalvanostatHost(exe)
    rng = Random(2102660)
    cases = frames = within = clipped = 0
    for zero, gain0 in [(0.0, 1.0), (0.00767, 0.9934), (-0.0132, 1.016)]:
        coeff = dict(channel=1, span=10.0, zero=single(zero), gain=single(gain0))

        def raw(v):
            return round(32768 * 50000 * (1 + (coeff["zero"] + v * coeff["gain"]) / 10))

        for direction in [-1, 1]:
            probes = [
                (0.0, v)
                for v in (0, 1.75, 1.8, 1.8000003, 1.8000008, 2.0, 2.1999992, 2.1999997, 2.2, 2.25)
            ]
            probes.extend([(7.5, 9.5), (9.5, 7.5)])
            for _ in range(24):
                ref = rng.uniform(-1, 1)
                probes.append((ref, ref + rng.uniform(1.6, 2.4)))
            for j, (a, b) in enumerate(probes):
                dac = tuple(single(rng.uniform(0.91, 1.09)) for _ in range(4))
                numbers = [raw(9.6), raw(1.6)] * (j % 3)
                for test in gain.CHECKS:
                    numbers.extend([raw(0), raw(test.expected)])
                result = m.compare(
                    [raw(0)] * 7,
                    numbers,
                    [raw(direction * a), raw(direction * b)],
                    coeff,
                    single(rng.uniform(0.97, 1.03)),
                    dac,
                )
                assert len(result["skipped"]) == j % 3
                cases += 1
                frames += len(m.frames)
                current = result["galvanostat"]
                within += int(current["within"])
                clipped += int(current["within"] and not current["passed"])
    return cases, frames, within, clipped


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "660 恒流自检 %d 组，%d 次模拟请求，%d 组差值在限内，其中 %d 组另有饱和。"
        % verify(parser.parse_args().exe)
    )
