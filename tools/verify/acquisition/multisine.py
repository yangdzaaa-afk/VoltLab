"""Replay the 21.02 IMP FT entry and synthetic 32-bit windows in Unicorn."""

import argparse
import struct
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from unicorn import UC_HOOK_CODE

from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import OBJ
from tools.verify.acquisition.frequency import SweepHost
from voltlab.acquisition.checks import multisine as ft
from voltlab.acquisition.checks.frequency import Sweep
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.sample_multisine import Plan

FACTORS = (0.987, 1.012, 0.996, 1.017)


class Editor(Sweep):
    # Reuse the common parameter transfer only. Do not build sequential tones.
    mode = "multisine"

    @property
    def count(self):
        return sum(len(s.frequencies) for s in self.bands)

    @property
    def bands(self):
        return ft.segments(
            self.low, self.high, self.density, self.range_code, self.amplitude_mv, mode=self.mode
        )


class Host(SweepHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x7B2FA0, 0x7BCF88)
        self.load(0x431870, 0x431970)
        self.em.hook_add(UC_HOOK_CODE, self.adc, begin=0x7C9BE0, end=0x7C9BE0)
        self.em.hook_add(UC_HOOK_CODE, self.dispatch, begin=0x70820A, end=0x70820A)
        # Suppress only the high-band formatted debug print after slot 52.
        self.stub(0x49F860, 0)
        self.em.hook_add(UC_HOOK_CODE, self.low_read, begin=0x7C9D00, end=0x7C9D00)
        self.low_cut = False
        self.automatic_probe = None
        self.extreme_pilot = False

    def low_read(self, em, *_):
        if self.low_cut:
            self.halted = "low receiver"
            em.emu_stop()

    def dispatch(self, em, *_):
        self.entered = True

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x1368, 0)
        self.put(0xE175C0, 0)
        if self.automatic_probe is not None:
            self.put(OBJ + 0x13CC + 4 * self.plan.bands[0].band, 0)
        if self.low_cut:
            self.floats({0x1644: 10.0, 0x1648: 100.0, 0x162C: 100.0})
        self.put(OBJ + 0x199C, 0x3141000)
        self.put(OBJ + 0x19A0, 0x3142000)

    def control(self, em, *args):
        if self.cursor < len(self.rx):
            return
        slot = self.frames[-1][0]
        if slot == 67:
            self.rx += b"\xff\xff"
        elif slot == 52:
            assert self.automatic_probe is not None and len(self.probes) < 7
            self.probes.append(self.f(0x1E5C))
            x = self.automatic_probe
            self.rx += struct.pack("<HH", 32768 + x, 32768 - x)
        elif slot == 55 and self.extreme_pilot:
            self.rx += bytes(20) + struct.pack("<HH", 65535, 0)
        elif slot == 55:
            self.rx += b"".join(
                (v * 320 * 100).to_bytes(5, "little") for v in (33008, 33010, 32526, 32528)
            )
            self.rx += struct.pack("<HH", 32768, 32768)
        elif slot == 63:
            self.rx += b"\0"
        else:
            super().control(em, *args)

    def adc(self, em, *_):
        if self.cursor < len(self.rx):
            return
        assert self.frames[-1][0] == 56
        if self.automatic_probe is not None:
            self.halted = "automatic probe complete"
            self.em.emu_stop()
            return
        if self.stop and self.blocks and len(self.blocks[-1]) == 4:
            # Let the native receiver issue both escapes and set 19A8.
            self.put(0xE175C0, 1)
            return
        n = self.get(OBJ + 0x1B8C)
        div = self.f(0x1E3C)
        segment = self.plan.bands[len(self.blocks) // 2]
        assert self.f(0x1E5C) == ft.imp_range.manual_sensitivity(segment.code)
        self.divs.append(div)
        values = self.rng.integers(31768, 33769, n) * int(div)
        data = values.astype("<u4").tobytes()
        if (
            self.stop
            and len(self.original) == 24
            and len(self.blocks) == (4 if self.stop == 0x7B7146 else 5)
        ):
            data = data[:4]
        self.blocks.append(data)
        self.rx += data

    def check_tail(self, j, stopped):
        tail = ft.finish(stopped=stopped)
        assert len(self.records) == j + len(tail)
        for request, waits, _ in tail:
            assert self.records[j][0][2:] == request
            j += 1
            assert tuple(ms for i, ms in self.waits if i == j) == waits

    def compare(self, p, stop=None):
        self.entered = False
        self.probes = []
        self.stop = stop
        self.original = []
        self.blocks = []
        self.divs = []
        self.rng = np.random.default_rng(21)
        self.spec = SimpleNamespace(
            narrow_i_zero=0,
            second_zero=0,
            narrow_v_zero=0,
            narrow_i_gain=1,
            second_gain=1,
            narrow_v_gain=1,
        )
        self.em.mem_write(0xD915F0, struct.pack("<4f", *FACTORS))
        self.em.mem_write(0xD915E8, struct.pack("<f", 1))
        check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        gain = single(0.993)
        self.replay(p, check=check, internal=False, zero=0, gain=gain)
        if self.automatic_probe is not None:
            assert self.entered and self.halted == "automatic probe complete"
            assert self.frames[-1][0] == 56 and self.cursor == len(self.rx)
            return
        assert self.entered and self.cursor == len(self.rx)
        slots = [s for s, _ in self.frames]
        start = slots.index(23)
        for i, (head, data) in enumerate(ft.tables(p.amplitude_mv, FACTORS), start):
            a, b = self.frames[i][1], self.frames[i + 1][1]
            assert self.tx[a:b] == b"\x55\xaa" + head + data
        plan = Plan(p.low, p.high, p.density, p.range_code, p.amplitude_mv, p.mv, p.mode)
        j = 0
        for request, waits, _ in plan.setup(1.0):
            assert self.records[j][0][2:] == request, (j, self.records[j][0][2:].hex(), request.hex())
            j += 1
            assert tuple(ms for k, ms in self.waits if k == j) == waits, (j, waits)
            if request[0] == 67:
                j += 4
                assert (j, 100) in self.waits
        if self.low_cut:
            assert self.halted == "low receiver" and slots[-1] == 55
            assert slots.count(55) == 2 and 56 not in slots
            assert self.records[slots.index(55)][0] != self.records[-1][0]
            return
        assert j == slots.index(63) + 1 and slots.count(55) == 1 and 52 not in slots
        count = 0
        for i, s in enumerate(p.bands):
            for request, waits, size in s.steps(p.mv, 1.0):
                actual = self.records[j][0][2:]
                assert actual == request, (j, actual.hex(), request.hex())
                aborted = size and len(self.blocks[count]) != size
                expected_waits = (100, 100) if aborted else waits
                assert tuple(ms for k, ms in self.waits if k == j + 1) == expected_waits
                if aborted:
                    end = self.frames[j + 1][1]
                    assert self.tx[end - 2 : end] == b"\x1b\x1b"
                j += 1
                if size:
                    block = self.blocks[count]
                    assert self.divs[count] == s.divisors[count % 2]
                    count += 1
                    if len(block) != size:
                        assert stop and len(block) == 4
                        points, pending = ft.replay(p.bands, self.blocks, gain, stopped=True)
                        np.testing.assert_array_equal(points, self.original)
                        assert pending == tuple(self.blocks[2 * i :])
                        self.check_tail(j, True)
                        assert len(self.original) == self.get(OBJ + 0x1340) == 12 * i
                        assert self.get(OBJ + 0x19A8) == 1
                        return
        points, pending = ft.replay(p.bands, self.blocks, gain, stopped=False)
        assert not pending
        np.testing.assert_array_equal(points, self.original)
        assert not stop and len(self.blocks) == count
        assert len(self.original) == self.get(OBJ + 0x1340) == p.count
        self.check_tail(j, False)


def verify(exe):
    forbid_serial()
    host = Host(exe)
    for code in range(1, 13):
        p = Editor(
            100,
            80000,
            1 + (code - 1) % 10,
            mv=20,
            range_code=code,
            amplitude_mv=(1, 1.06, 1.061, 2, 3.8, 4.1, 5, 10)[code % 8],
        )
        host.compare(p)
    host.compare(Editor(100, 80000, (5, 2, 4, 8) + (5,) * 7, mv=-25, range_code=(4, 3, 7, 9) + (4,) * 7))
    for low, high in ((100, 500), (250, 3000), (1000, 10000), (10000, 80000), (100, 10000)):
        host.compare(Editor(low, high, 5, mv=20))
    # Native fixed mode makes no range retry even on a saturated pilot.
    # The product rejects this before closing the relay.
    host.extreme_pilot = True
    host.compare(Editor(100, 1000, 5, mv=0))
    host.extreme_pilot = False
    for address in (0x7B7146, 0x7B74F2):
        host.compare(Editor(100, 80000, 5, mv=20), address)
    host.low_cut = True
    host.compare(Editor(100, 1000, 5, mv=20))
    host.low_cut = False
    for b, high in enumerate((80000, 10000, 1000), 1):
        for x, codes in ((100, range(3, 8 if b == 3 else 7)), (12000, [3])):
            host.automatic_probe = x
            host.compare(Editor(100, high, 5, mv=20))
            assert host.probes == [ft.imp_range.manual_sensitivity(c) for c in codes]
            probes = [tx[2:] for tx, _ in host.records if tx[2] == 52]
            assert probes == [ft.Segment(b, 5, c, 5).probe(20, 1.0) for c in codes]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
    print("IMP FT multisine replay passed")
