"""Differential 21.02 current-bias checks, in memory and with serial I/O forbidden."""

import argparse
from dataclasses import asdict
from pathlib import Path

from tests.desktop.sample_impedance_peer import experiment
from voltlab.acquisition.checks import impedance_bias as bias
from voltlab.acquisition.checks import spectral
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import compile_requests

from .daily_native import forbid_serial
from .dummy import OBJ
from .fixed_fft import Host as FixedFFT
from .fixed_phase import Host as Phase
from .frequency import SweepHost
from .sample_impedance import ManualTrial, Trial

ADC = dict(zero=0.0, gain=1.0)
ROWS = [dict(channel=1, span=span, **ADC) for span in (10.0, 2.5)]


class Reference:
    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x139C, bias.MODES.index(self.program["currentBiasMode"]))
        self.put(OBJ + 0x135C, self.program["biasLineHz"])
        self.background = []

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 7:
            return
        # Synthetic asymmetric, alternating residuals. Derive the ADC
        # response from the native count, not the plan under test.
        n = len(self.background)
        assert n < 100
        divisor = self.get(OBJ + 0x1B80)
        assert divisor in (9999, 8333)
        delta = (181, -72, 413, -2, -382)[n % 5]
        raw = ((32768 + delta) * divisor + (n * 157 + 11) % divisor).to_bytes(4, "little")
        self.background.append((raw, self.f(0x18A0), self.get(OBJ + 0x1A70)))
        self.rx += raw

    def reference_bias(self, expected):
        events = iter(self.background)
        monitor = bias.Monitor(self.plan, self.program, self.ratio, ROWS, 1.0)
        previous = 0
        result = []
        ordinal = 0
        for command, delay in expected:
            slot = command[0]
            if bias.position(monitor.phase_or_sweep, previous, slot):
                ordinal += 1
                if monitor.first and ordinal >= monitor.first:
                    raw, span, relay = next(events)
                    assert (span, relay) == (monitor.adc["span"], monitor.relay)
                    mux, ms = result[-1]
                    assert mux[0] == 123 and ms in (5, 105, 1005)
                    result[-1] = (mux, 5)
                    result.extend([(monitor.request, 0), (monitor.update(raw), 12 + ms - 5)])
            monitor.observe(command)
            result.append((command, delay))
            previous = slot
        assert next(events, None) is None
        return result


class Integrated(Reference, Phase):
    pass


class Fixed(Reference, FixedFFT):
    pass


class Sweep(Reference, SweepHost):
    pass


def check(exe, tech, hz, mode, code, line, *, auto=False):
    args = dict(low=str(hz[0]), high=str(hz[1]), ppd="2") if tech == "eis" else dict(freq=str(hz))
    row = experiment(
        tech, **args, lineHz=str(line), bias=mode, sens=f"1e-{code}", auto="on" if auto else "off"
    )
    plan, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert all(
        program[k] == preview[k]
        for k in ("currentBiasMode", "firstBiasPoint", "biasRequest", "biasLineHz")
    )
    if tech == "impt":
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
    if tech == "eis":
        h = Sweep(exe)
        plan = ManualTrial(**asdict(plan))
    elif plan.phase:
        h = Integrated(exe)
    else:
        h = Fixed(exe, [0.01, 0.02, 0.6] if auto else [])
        plan = Trial(**asdict(plan))
    h.program = program
    h.ratio = 1.0
    if isinstance(h, Integrated):
        h.verify_plan(plan, [(129, 127)] * 2 + [(170, 119)] if auto else [(138, 118)], cache=True)
    else:
        kw = dict(narrow_i=ADC, narrow_v=ADC) if tech == "eis" else {}
        startup = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000)
        h.verify(
            plan, internal=False, check=startup.to_bytes(4, "little"), current=ADC, voltage=ADC, **kw
        )
    return len(h.original), len(h.background)


def verify(exe):
    forbid_serial()
    results = []
    for tech in ("impe", "impt"):
        for hz, mode, code, line, auto in (
            (0.01, "below001", 10, 50, False),
            (0.11, "below001", 4, 60, False),
            (1, "below1", 8, 60, False),
            (25, "on", 4, 50, True),
            (100, "below100", 4, 50, False),
            (100.1, "below100", 4, 60, False),
            (487.75, "on", 4, 60, True),
            (2361, "on", 4, 50, False),
            (17000, "on", 8, 60, False),
        ):
            results.append(check(exe, tech, hz, mode, code, line, auto=auto))
    for bounds, mode, code, line in (
        ((100, 1000000), "on", 4, 60),
        ((1, 1000), "below100", 4, 50),
        ((0.001, 100), "below1", 4, 60),
        ((0.00001, 0.1), "below001", 8, 50),
    ):
        results.append(check(exe, "eis", bounds, mode, code, line))
    return len(results), sum(n for n, _ in results), sum(k for _, k in results)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请勿禁用断言")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("exe", type=Path)
    print("Matched %d plans, %d windows and %d bias reads" % verify(cli.parse_args().exe))
