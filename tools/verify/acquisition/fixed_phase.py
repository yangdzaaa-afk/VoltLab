"""Compare isolated IMPE/IMPT integrations to 21.02 without a serial device."""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from tests.desktop.sample_impedance_peer import experiment
from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import OBJ, InternalHost
from tools.verify.acquisition.frequency import SweepHost
from tools.verify.acquisition.spectral import SpectralHost, X, Y
from voltlab.acquisition.checks import fixed_phase, lockin, spectral
from voltlab.acquisition.sample_impedance import Limits, PhaseInput
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import compile_requests


class Host(SpectralHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x7A2220, 0x7A2430)
        self.load(0x7B2600, 0x7B2D9A)
        self.load(0x4318F0, 0x431989)
        self.em.hook_add(UC_HOOK_CODE, self.control, begin=0x431670, end=0x431670)
        self.em.hook_add(UC_HOOK_CODE, self.charge, begin=0x7C9E40, end=0x7C9E40)
        for site in (0x76171B, 0x762A75):
            self.em.hook_add(UC_HOOK_CODE, self.output, begin=site, end=site)

    observe = InternalHost.observe
    control = SweepHost.control

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x1994, 0x3140000)
        self.put(OBJ + 0x135C, self.plan.phase.line_hz)
        self.floats({0x1668: self.plan.phase.cycles})

    def charge(self, em, *_):
        if self.cursor < len(self.rx):
            return
        assert self.frames[-1][0] == 53
        # Seed eight quadrant sums from the original runtime's timer
        # and conversion count, independently of the proposed encoder.
        divisor = struct.unpack("<f", em.mem_read(em.reg_read(UC_X86_REG_EBP) + 16, 4))[0]
        size = self.get(OBJ + 0x1B8C)
        cycles = self.get(OBJ + 0x1B9C)
        assert size == 1024 and self.get(OBJ + 0x1B88) == 4096
        j = len(self.inputs)
        assert j < 100
        centers = (-124, 21, 150, -19, 1510, 53, -1542, -7)
        data = b"".join(
            (int((32768 + k) * divisor * cycles * size) + i * 127 + j).to_bytes(6, "little")
            for i, k in enumerate(centers)
        ) + bytes(self.levels[min(j, len(self.levels) - 1)])
        self.inputs.append((self.f(0x162C), divisor, cycles, self.f(0x1E5C), data))
        self.rx += data

    def verify_plan(self, plan, levels, *, cache):
        self.voltage = dict(zero=0.0, gain=1.0)
        self.original, self.inputs = [], []
        self.levels, self.cached = levels, cache
        self.em.mem_write(0xD915E8, struct.pack("<f", 1.0))
        self.em.mem_write(0xD915F0, struct.pack("<4f", 1.0, 1.0, 1.0, 1.0))
        initial = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000)
        self.replay(plan, check=initial.to_bytes(4, "little"), internal=False, zero=0.0, gain=1.0)
        assert self.cursor == len(self.rx)
        assert self.get(OBJ + 0x1340) == plan.count == len(self.original)
        expected = list(plan.setup(1.0))
        tables = {}
        if not cache:
            factor = 1.0 if plan.ac.band != 1 else None
            tables = dict(lockin.waveform(plan.amplitude_mv, factor, fixed=True).tables)
            at = next(j for j, (packet, _) in enumerate(expected) if packet == lockin.WAVE_QUERY)
            expected[at + 1 : at + 1] = [(header, 0) for header in tables]
        spec = PhaseInput(
            plan.method,
            plan.count,
            plan.frequency,
            0.0,
            1.0,
            0.0,
            1.0,
            plan.range_code,
            plan.range_code,
            plan.ac.gain,
            plan.phase,
            Limits(1.0, 5.0),
        )
        selection = fixed_phase.Selection(plan, spec)
        inputs = iter(self.inputs)
        for i, x in enumerate(plan.positions()):
            selection.begin(i + 1)
            for packet, wait in selection.commands(x, 1.0):
                expected.append((packet, wait))
                if packet[0] != 53:
                    continue
                hz, divider, cycles, scale, data = next(inputs)
                active = selection.spec
                rx = active.receiver
                assert (hz, divider, cycles, scale) == (
                    rx.frequency,
                    rx.divider,
                    rx.cycles,
                    active.sensitivity,
                )
                if selection.changed(data):
                    continue
                pt, _ = active.sample(data, i + 1)
                assert self.original[i] == (*pt.values, pt.auxiliary[14])
                for col, val in enumerate(pt.values):
                    assert self.series(Y + 4 * (col * plan.count + i), 1)[0] == val
        assert next(inputs, None) is None
        expected.extend(plan.finish())
        self.check_transactions(expected, 21 + len(tables), tables)
        axis = tuple(plan.positions()) if plan.method == "IMPE" else tuple(range(1, plan.count + 1))
        assert self.series(X, plan.count) == axis
        return len(self.inputs)


def verify(exe):
    forbid_serial()
    host = Host(exe)
    stable = [(138, 118)]
    rise = [(129, 127)] * 5 + [(170, 119), (147, 105)]
    for tech in ("impe", "impt"):
        for hz, code, cycles, line, amplitude, levels, cache in (
            (100, 4, 1, 50, 5, stable, True),
            (25.7, 8, 1, 50, 100, stable, False),
            (23.3, 4, 1, 60, 5, rise, True),
            (10, 4, 7, 50, 1, stable, True),
            (7.3, 4, 3, 60, 5, rise, False),
            (5, 8, 2, 50, 5, stable, True),
            (0.11, 4, 4, 50, 5, rise, True),
            (0.0125, 12, 1, 60, 5, stable, True),
            (0.001, 7, 1, 50, 1500, stable, False),
        ):
            row = experiment(
                tech,
                freq=str(hz),
                sens=f"1e-{code}",
                zcycles=str(cycles),
                lineHz=str(line),
                amp=str(amplitude),
                auto="on" if levels is rise else "off",
            )
            plan, program, audit = sample_route.resolve(row)
            preview = compile_requests(audit)
            assert (
                preview["primarySlots"] == [53] and preview["windowBytes"] == program["windowBytes"] == 50
            )
            assert preview["synthesizedFrequencyHz"] == program["synthesizedHz"][0]
            if tech == "impt":
                # The receiver comparison uses five controlled 1 s completion
                # ticks. Separate storage-clock tests cover irregular arrivals.
                plan = spectral.Check(
                    "IMPT",
                    plan.frequency,
                    5,
                    0,
                    True,
                    start_mv=plan.start_mv,
                    range_code=plan.range_code,
                    amplitude_mv=plan.amplitude_mv,
                    automatic=plan.automatic,
                    phase=plan.phase,
                )
            assert plan.count == 5
            print(tech, hz, host.verify_plan(plan, levels, cache=cache))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
