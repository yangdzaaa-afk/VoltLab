"""Replay approved sample impedance commands inside the CHI660E 21.02 emulator.

No hardware I/O. The five IMPT windows check packet sequencing only. Elapsed
time and point retention are independently verified by the timed replay.
"""

import struct
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from tests.acquisition.test_frequency import waveform
from tests.desktop.sample_impedance_peer import experiment
from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.frequency import SweepHost
from tools.verify.acquisition.spectral import OBJ, InternalHost, RangeHost
from voltlab.acquisition import sample_impedance as driver
from voltlab.acquisition.checks import frequency as fr
from voltlab.acquisition.checks import spectral as sp
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import compile_requests


class Trial(sp.Check):
    def channel(self, current, voltage):
        return driver.PotentialInput(
            self.method,
            self.count,
            self.frequency,
            current["zero"],
            current["gain"],
            voltage["zero"],
            voltage["gain"],
            external=True,
            code=self.range_code,
            voltage_gain=self.ac.gain,
            limits=driver.Limits(0.001, 1.0),
        )


class ManualTrial(fr.Sweep):
    def channel(self, *coeffs, external=False):
        spec = super().channel(*coeffs, external=True)
        return driver.SweepInput(**asdict(spec), limits=driver.Limits(0.03, 1.0))


def manual_one(exe, code, low, high, hz=50, ppd=5, cache=True):
    row = experiment(
        lineHz=str(hz), ppd=str(ppd), ei=".32", low=str(low), high=str(high), sens=f"1e-{code}"
    )
    plan, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["fixedRangeCode"] == plan.range_code == code
    assert program["sensitivityAV"] == preview["fixedSensitivityAV"] == 10.0**-code
    assert preview["frequencyHz"] == program["frequencyHz"]
    assert preview.get("integrationCycles") == program.get("integrationCycles")
    p = ManualTrial(**asdict(plan))
    adc = dict(zero=0.0, gain=1.0)
    # Use identical, in-scale ADC patterns. Changing current sensitivity
    # must change the measured impedance rather than the stimulus words.
    seed = p.channel(adc, adc, adc, adc)
    ref = replace(p, range_code=4).channel(adc, adc, adc, adc)
    frames = [waveform(seed if t.integrated else ref, i + 1) for i, t in enumerate(p.tones)]
    h = SweepHost(exe)
    n = h.verify(
        p,
        frames=frames,
        internal=False,
        cached=cache,
        check=round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little"),
        current=adc,
        voltage=adc,
        narrow_i=adc,
        narrow_v=adc,
    )
    assert n == p.count
    words = [tx[2:].hex() for tx, _ in h.records if tx[2] in (117, 120)]
    assert words[2:] == [x for pair in preview["rangeRequests"] for x in pair]
    return n, len(h.records)


def manual_ranges(exe):
    """Exercise six native gain selectors, both mains clocks and both waveform cache paths."""
    forbid_serial()
    cases = [(c, 1, 80000, 50) for c in range(1, 13)]
    cases += [(c, 0.1, 100, hz) for c in (1, 7, 8, 9, 10, 11, 12) for hz in (50, 60)]
    cases += [(8, 1, 1000, 60), (9, 1200, 8000, 50), (5, 100, 1000, 50)]
    counts = [manual_one(exe, *case, cache=(case != (8, 0.1, 100, 50))) for case in cases]
    return dict(sweeps=len(cases), points=sum(n for n, _ in counts), requests=sum(n for _, n in counts))


def check(exe, row):
    p, _, _ = sample_route.resolve(row)
    adc = dict(zero=0.0, gain=1.0)
    kwargs = dict(
        check=round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little"),
        current=adc,
        voltage=adc,
        internal=False,
    )
    if p.method == "IMP":
        host = SweepHost(exe)
        kwargs.update(narrow_i=adc, narrow_v=adc)
    else:
        host = RangeHost(exe)
        if p.method == "IMPT":
            p = sp.Check(
                "IMPT",
                p.frequency,
                5,
                0,
                True,
                start_mv=p.start_mv,
                amplitude_mv=p.amplitude_mv,
                range_code=p.range_code,
            )
        p = Trial(**asdict(p))
    nt = host.verify(p, **kwargs)
    assert nt == p.count
    return nt, len(host.records)


class Shift(RangeHost):
    """Have the third window change range after two accepted windows."""

    def observe(self, em, addr, *args):
        if (
            addr == 0x7CC592
            and self.frames[-1][0] == 99
            and len(self.original) == 2
            and self.spec.code == 4
        ):
            InternalHost.observe(self, em, addr, *args)
            assert self.cursor == len(self.rx) and not self.get(OBJ + 0x1B94)
            self.rx += struct.pack("<HHI", 32768 + 7373, 32768 - 7373, 32768 * sp.N)
            self.spec = replace(self.spec, code=3)
            return
        super().observe(em, addr, *args)

    def check_transactions(self, expected, route, tables=None):
        p = self.plan
        changed = replace(p, range_code=3)
        packets = list(p.setup(1.0))
        for i, x in enumerate(p.positions()):
            if i < 2:
                packets.extend(p.steps(i, x, 1.0))
            elif i == 2:
                initial = list(p.steps(i, x, 1.0))
                packets.extend(initial[: -len(list(p.capture_steps(x, 1.0, 4)))])
                packets.extend(changed.pilot_steps(x, 1.0, 3))
                packets.extend(changed.capture_steps(x, 1.0, 3))
            else:
                packets.extend(changed.steps(i, x, 1.0))
        packets.extend(p.finish())
        super().check_transactions(packets, route, tables)
        fixed = self.spec
        self.spec = SimpleNamespace(
            sample=lambda r, i: replace(fixed, code=4 if i < 3 else 3).sample(r, i)
        )


def verify(exe):
    forbid_serial()
    regular = [
        check(exe, row)
        for row in (
            experiment(ei="0.32"),
            experiment("impe", ei="0.28", ef="0.32", freq="2000"),
            experiment("impt", ei="0.32", freq="2000"),
            experiment("impe", ei="0.25", ef="0.55", amp="7.5", sens="1e-5"),
        )
    ]
    adaptive = 0
    for m in ("IMPE", "IMPT"):
        p = Trial(
            m, 2361, 5, 10 if m == "IMPE" else 0, True, amplitude_mv=5, automatic=True, start_mv=-20
        )
        adc = dict(zero=0.0, gain=1.0)
        adaptive += Shift(exe).verify(
            p,
            current=adc,
            voltage=adc,
            check=round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little"),
            internal=False,
        )
    return regular, adaptive


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--manual", action="store_true", help="Check manual IMP against native 21.02")
    args = parser.parse_args()
    print(manual_ranges(args.exe) if args.manual else verify(args.exe))
