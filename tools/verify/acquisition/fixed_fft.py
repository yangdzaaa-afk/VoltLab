"""Replay IMPE/IMPT FFT settings against the 21.02 image with synthetic signals.

No physical port. The original computes the three results and all selector
words. Virtual one-second completions exercise transfer only, not USB timing.
"""

import argparse
import struct
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from unicorn import UC_HOOK_CODE

from tests.desktop.sample_impedance_peer import experiment
from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import OBJ, InternalHost
from tools.verify.acquisition.fft_adc import vector
from tools.verify.acquisition.sample_impedance import Trial
from tools.verify.acquisition.spectral import RangeHost
from voltlab.acquisition.checks import spectral as sp
from voltlab.acquisition.decoders.fft_adc import target
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import compile_requests


class Host(RangeHost):
    def __init__(self, exe, levels):
        super().__init__(exe)
        self.levels = levels
        self.probes = []
        self.codes = []
        for site in (0x75CBF1, 0x75DF20, 0x760615):
            self.em.hook_add(UC_HOOK_CODE, self.output, begin=site, end=site)

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x1994, 0x3140000)
        for addr, value in ((0xE177A8, 0.0), (0xD91618, 1.0)):
            self.em.mem_write(addr, struct.pack("<3f", value, value, value))

    def observe(self, em, addr, *args):
        InternalHost.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] not in (99, 100):
            return
        assert self.cursor == len(self.rx)
        n, span = self.get(OBJ + 0x1B88), self.f(0x18A0)
        div, center = self.get(OBJ + 0x1B9C), self.get(OBJ + 0x136C)
        code = round(-np.log10(self.f(0x1E5C)))
        state = self.spec.receiver
        assert (n, self.f(0x162C), span, self.f(0x18A4)) == (
            state.n,
            state.frequency,
            state.span,
            state.span,
        )
        assert center == target(self.plan.method, n, state.frequency, state.period)[0]
        if not self.get(OBJ + 0x1B94):
            assert len(self.probes) < self.plan.count * 12
            delta = self.levels[len(self.probes)] if len(self.probes) < len(self.levels) else 0.22
            step = round(delta * 32768 / span)
            raw = struct.pack("<HHI", 32768 + step, 32768 - step, 32768 * n)
            self.probes.append((len(self.original), code, raw))
            self.rx += raw
            return
        assert len(self.codes) == len(self.original) and div == state.divider
        self.codes.append(code)
        phase = 2 * np.pi * center * np.arange(n) / n
        current = -0.12 * np.sin(phase + 0.11)
        voltage = 0.16 * np.sin(phase + 0.13)
        signal = (
            np.column_stack([current, voltage]).ravel()
            if n == 1024
            else np.concatenate((current, voltage))
        )
        data = vector((32768 + signal * 32768 / span) * div)
        self.rx += data
        self.frames_in.append(self.probes[-1][2] + data)

    def check_transactions(self, expected, route, tables=None):
        plan, spec = self.plan, self.spec
        if plan.automatic:
            active = sp.FixedRange(spec)
            probes = iter(self.probes)
            expected = list(plan.setup(1.0))
            for i, x in enumerate(plan.positions()):
                for packet, wait in plan.steps(i, x, 1.0, selection=active):
                    expected.append((packet, wait))
                    if packet[0] in (99, 100):
                        if packet[4 + 2 * (12 if packet[0] == 99 else 8)] == 0:
                            j, code, raw = next(probes)
                            assert i == j and active.code == code
                            active.changed(i + 1, raw)
                        else:
                            assert active.code == self.codes[i]
            assert next(probes, None) is None
            expected.extend(plan.finish())
        super().check_transactions(expected, route, tables)
        self.spec = SimpleNamespace(
            sample=lambda raw, i: replace(spec, code=self.codes[i - 1]).sample(raw, i)
        )


def check(exe, method, hz, code=4, amplitude=5, levels=None):
    row = experiment(
        method,
        freq=str(hz),
        amp=str(amplitude),
        sens=f"1e-{code}",
        auto="on" if levels is not None else "off",
    )
    source, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["windowBytes"] == program["windowBytes"]
    assert preview["synthesizedFrequencyHz"] == program["synthesizedHz"][0]
    assert preview["voltageGain"] == program["voltageGain"]
    if method == "impt":
        source = sp.Check(
            "IMPT",
            source.frequency,
            5,
            0,
            True,
            start_mv=source.start_mv,
            range_code=source.range_code,
            amplitude_mv=source.amplitude_mv,
            automatic=source.automatic,
        )
    plan = Trial(**asdict(source))
    host = Host(exe, levels or [])
    adc = dict(zero=0.0, gain=1.0)
    count = host.verify(
        plan,
        internal=False,
        current=adc,
        voltage=adc,
        check=round((32768 - plan.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little"),
    )
    return count, len(host.probes), host.codes


def verify(exe):
    forbid_serial()
    for method in ("impe", "impt"):
        for hz, code, amplitude in (
            (120, 4, 5),
            (487.75, 5, 15),
            (1000, 7, 4),
            (10000, 4, 5),
            (10001, 4, 5),
            (12500.5, 6, 1),
            (100000, 5, 20),
        ):
            print(method, hz, check(exe, method, hz, code, amplitude))
        print(
            method, "variable", check(exe, method, 12345, levels=[0.01, 0.01, 0.22, 0.6, 0.1, 0.01, 0.22])
        )
    for hz in (100001, 230000, 800000, 1000000):
        print("impt", hz, check(exe, "impt", hz, levels=[0.01, 0.22, 0.6, 0.1]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
