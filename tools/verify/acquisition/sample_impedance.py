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
from tools.verify.acquisition.frequency import NativeMidHost, SweepHost
from tools.verify.acquisition.sample_quiet import WithQuiet
from tools.verify.acquisition.spectral import OBJ, InternalHost, RangeHost
from voltlab.acquisition import sample_impedance as driver
from voltlab.acquisition.checks import frequency as fr
from voltlab.acquisition.checks import quiet
from voltlab.acquisition.checks import spectral as sp
from voltlab.acquisition.decoders.adc import single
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
            # A synthetic 20 mV ADC signal represents 2 mA at 0.1 A/V.
            limits=driver.Limits(0.003 if self.range_code == 1 else 0.001, 1.0),
        )


class ManualTrial(fr.Sweep):
    def channel(self, *coeffs, external=False):
        spec = super().channel(*coeffs, external=True)
        return driver.SweepInput(**asdict(spec), limits=driver.Limits(0.03, 1.0))


def manual_one(exe, code, low, high, hz=50, ppd=5, cache=True, *, amplitude=5, **settings):
    row = experiment(
        amp=str(amplitude),
        lineHz=str(hz),
        ppd=str(ppd),
        ei=".32",
        low=str(low),
        high=str(high),
        sens=",".join(f"1e-{c}" for c in code) if isinstance(code, tuple) else f"1e-{code}",
        **settings,
    )
    plan, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    if isinstance(code, tuple):
        assert preview["fixedRangeCodes"] == list(plan.range_code) == list(code)
        assert program["sensitivityAV"] is None
    else:
        assert preview["fixedRangeCode"] == plan.range_code == code
        assert program["sensitivityAV"] == preview["fixedSensitivityAV"] == 10.0**-code
    assert preview["frequencyHz"] == program["frequencyHz"]
    assert preview.get("integrationCycles") == program.get("integrationCycles")
    assert preview.get("averaging") == program.get("averaging")
    assert preview.get("bandSettings") == program.get("bandSettings")
    p = ManualTrial(**asdict(plan))
    adc = dict(zero=0.0, gain=1.0)
    # Use identical, in-scale ADC patterns. Changing current sensitivity
    # must change the measured impedance rather than the stimulus words.
    seed = p.channel(adc, adc, adc, adc)
    ref = replace(p, range_code=4).channel(adc, adc, adc, adc)
    frames = [waveform(seed if t.integrated else ref, i + 1) for i, t in enumerate(p.tones)]
    h = NativeMidHost(exe) if 100 < p.low < 1000 else SweepHost(exe)
    if isinstance(h, NativeMidHost):
        # Reuse the native epilogue at the requested interior cutoff.
        h.requested_low = p.low
        full = replace(p, low=100)
        assert full.tones[: p.count] == p.tones and full.finish(p.count) == p.finish()
    else:
        full = p
    n = h.verify(
        full,
        frames=frames,
        internal=False,
        cached=cache,
        dac_factors=(0.987, 1.012, 0.996, 1.017),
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


class Monitored:
    def check_transactions(self, expected, route, tables=None):
        setup = driver.monitored_setup(sp.relay_setup(self.source, 1.0))
        assert setup[route][0] == bytes.fromhex("02000000")
        steps = []
        pause = None
        for index, pair in enumerate(setup):
            if index == route:
                continue  # SpectralHost inserts the relay and checks both waits.
            if pair[0] == quiet.CURRENT:
                steps.extend([pair] * len(self.codes))
                if self.abort:
                    offset, ms = sp.quiet_exit(self.source)
                    pause = (len(steps) + 1 + offset, ms)
                    steps.extend(self.source.finish(0))
                    break
            else:
                steps.append(pair)
        if not self.abort:
            steps.extend(expected[len(self.plan.setup(1.0)) :])
        super().check_transactions(steps, route, tables, pause=pause)


class HeldSweep(WithQuiet, Monitored, SweepHost):
    pass


class HeldFixed(WithQuiet, Monitored, RangeHost):
    pass


def monitored(exe):
    """Check the original filters, monitor current, holds and early exits."""
    forbid_serial()
    adc = dict(zero=single(0.0013), gain=single(1.03))
    results = []
    for tech, settings in (
        ("eis", {}),
        ("eis", dict(high="100", low="1")),
        ("impe", dict(sens="1e-6")),
        ("impt", dict(sens="1e-5")),
    ):
        source, program, audit = sample_route.resolve(experiment(tech, qt="0.08", **settings))
        assert compile_requests(audit)["quietMonitor"] == quiet.CURRENT.hex()
        check = round((32768 - source.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        kwargs = dict(check=check, current=adc, voltage=adc, internal=False)
        if tech == "eis":
            plan = ManualTrial(**asdict(source))
            kwargs.update(narrow_i=adc, narrow_v=adc)
        elif tech == "impt":
            plan = Trial(
                "IMPT",
                source.frequency,
                5,
                0,
                True,
                start_mv=source.start_mv,
                amplitude_mv=source.amplitude_mv,
                range_code=source.range_code,
            )
        else:
            plan = Trial(**asdict(source))
        for abort in (False, True):
            h = HeldSweep(exe) if tech == "eis" else HeldFixed(exe)
            h.source = source
            h.seconds = program["quietSeconds"]
            h.abort = abort
            if abort:
                h.simulate = h.cached = True
                h.frames_in = []
                h.original = []
                h.voltage = adc
                h.spec = plan.channel(adc, adc, adc, adc) if tech == "eis" else plan.channel(adc, adc)
                h.em.mem_write(0xD915E8, struct.pack("<f", 1.0))
                h.replay(plan, check=check, internal=False, partial=False, **adc)
                assert not h.halted and h.cursor == len(h.rx)
                assert not h.original and not h.frames_in and not h.get(OBJ + 0x1340)
                h.check_transactions([], (24 if plan.low < 100 else 21) if tech == "eis" else 19)
            else:
                assert h.verify(plan, **kwargs) == plan.count
            assert h.get(OBJ + 0x19A8) == int(abort)
            hold = driver.Hold(source.method, adc["zero"], adc["gain"])
            assert len(h.codes) == (1 if abort else 4)
            assert [quiet.current(code, hold) for code in h.codes] == h.current
            results.append((source.method, abort, len(h.codes), len(h.original), len(h.records)))
    return results


def manual_ranges(exe):
    """Exercise six native gain selectors, both mains clocks and both waveform cache paths."""
    forbid_serial()
    cases = [(c, 1, 80000, 50) for c in range(1, 13)]
    cases += [(c, 0.1, 100, hz) for c in (1, 7, 8, 9, 10, 11, 12) for hz in (50, 60)]
    cases += [(8, 1, 1000, 60), (9, 1200, 8000, 50), (5, 100, 1000, 50)]
    counts = [manual_one(exe, *case, cache=(case != (8, 0.1, 100, 50))) for case in cases]
    return dict(sweeps=len(cases), points=sum(n for n, _ in counts), requests=sum(n for _, n in counts))


def sweep_grids(exe):
    """Verify native clocks, raw ADC conversions, route and exit across decades."""
    if not __debug__:
        raise SystemExit("核对工具需要启用断言")
    forbid_serial()
    cases = (
        (4, 0.1, 100000, 50, 12),  # both split FFT bands, interleaved, and phase
        (4, 0.25, 620, 50, 7),  # lower endpoint falls between phase windows
        (4, 0.15, 5.8, 50, 11),  # binary32 timer boundary
        (4, 0.1, 50, 50, 38),  # more than 101 frequency points
        (8, 0.25, 8, 60, 10),  # line retuning changes the endpoint
        (4, 200, 1740, 50, 6),  # cross into the interleaved user cutoff
        (4, 8000, 100000, 50, 3),  # switch receiver but omit its first point
        (4, 10000, 90000, 50, 3),  # exhaust the high-frequency receiver
        (4, 1000, 10000, 50, 3),
    )
    results = [manual_one(exe, *args) for args in cases]
    return len(results), sum(n for n, _ in results), sum(k for _, k in results)


def slow_sweeps(exe):
    """Low-frequency slot, settle, acquisition, receiver and complex output comparisons."""
    from .imp_tracking import case

    forbid_serial()
    for code, hz, high in ((4, 50, 1), (7, 50, 0.1), (11, 60, 0.01), (12, 50, 0.0001)):
        compared = manual_one(exe, code, 1e-5, high, hz, 5, n1="2", n2="3", n3="4", n4="5", n5="2")
        print("Manual phase", high, code, hz, compared)
    print("Short sub-mHz band", manual_one(exe, 4, 0.0008, 0.001, 50, 30, n4="25"))
    for top, hz, loads, peaks in (
        (1, 50, [1e3], ()),
        (0.001, 60, [1e6], [(130, 126)] * 2 + [(133, 123)]),
        (0.0001, 50, [1e6], [(133, 123)]),
    ):
        print("Auto phase", top, hz, case(exe, 1e-5, top, 4, loads, peaks, hz, n4="4", n5="3"))


def fast_sweeps(exe):
    """Exercise both sides of 100 kHz and a range retry, using original ADC paths."""
    from tests.desktop.sample_impedance_peer import ROWS

    from .imp_range import MidHost, _stimulus
    from .imp_tracking import case

    forbid_serial()
    for code, high, low, density, amp in (
        (3, 100001, 10000, 4, 1),  # adjacent bins in different receivers
        (4, 1000000, 100000, 3, 5),
        (6, 900000, 10000, 4, 20),
        (12, 1000000, 100000, 5, 150),
    ):
        print(
            "Manual IMP",
            high,
            low,
            manual_one(exe, code, low, high, 60, density, amplitude=amp, avgHigh="0.55"),
        )
    envelope = dict(minPotentialV=-1.2, maxPotentialV=1.2, maxCurrentA=0.03)
    for load, probes, peaks, want in (
        (1000, [0.2], {1: 2.15}, [3, 3, 3, 4, 4, 4, 4]),
        (100000, [0.01, 0.02], {}, [4, 4, 4, 5, 5, 6, 6]),
    ):
        p, program, _ = sample_route.resolve(
            experiment(amp="7.5", auto="on", high="1000000", low="1000", ppd="2")
        )
        spec, _, _ = driver.parameters(p, program, ROWS, 1.0, envelope)
        host = MidHost(exe)
        n, codes = host.compare(p, spec, 1.0, signal=_stimulus([(0, v) for v in probes], peaks, [load]))
        assert len(host.blocks) == len(want) + 1 + len(peaks)
        assert codes == want and n == len(probes)
        print("Auto IMP", load, n, codes, len(host.records))
    print("To phase receiver", case(exe, 1, 1000000, 2, [1000]))


def segmented_sweeps(exe):
    """External 21.02, native windows and transitions including omitted receivers."""
    from .imp_tracking import case

    forbid_serial()
    cases = [
        (0.00001, 1000000, "2,3,2,4,3,2,4,3,2,4,3", "2,3,4"),
        (0.00001, 80000, "3,3,0,3,3,0,3,0,3,0,3", "1,1,1"),
        (0.1, 80000, "3,2,0,4,0,3,2,0,0,0,0", "1.75,2.2,3.5"),
        (0.1, 800000, "3,0,0,0,0,0,4,0,0,0,0", "1,1,1"),
        (0.1, 80000, "3,0,0,0,5,2,3,0,0,0,0", "2.5,1.01,2.1"),
        (100, 80000, "2,3,0,0,3,3,0,0,0,0,0", "1,2,3"),
        (100, 800000, "2,0,4,0,0,3,0,0,0,0,0", "1,1,1"),
    ]
    for low, high, counts, middle in cases:
        print(
            "Manual bands",
            low,
            high,
            manual_one(exe, 4, low, high, ppd=counts, avgLow=middle, avgHigh="0.5"),
        )
    # In the manual 21.02 receiver, the first factor is used even in
    # subsequent split FFT bands. Use equivalent single-band windows as
    # the references for independent settings. Do not claim whole-sweep
    # equality when that legacy program ignores the other two fields.
    from voltlab.data.impedance_bands import parse

    config = "0.5,0.25,0.75"
    for index, (lo, hi) in enumerate(((100000, 800000), (12000, 80000), (1200, 8000))):
        value = config.split(",")[index]
        separate = fr.Sweep(lo, hi, 5, averaging=fr.Averaging(parse("avgHigh", config)))
        flat = fr.Sweep(lo, hi, 5, averaging=fr.Averaging(float(value)))
        assert separate.tones == flat.tones
        print("Independent split", index, manual_one(exe, 4, lo, hi, ppd=5, avgHigh=value))
    gains = (4, 3, 4, 5, 8, 5, 9, 4, 10, 7, 8)
    for hz in (50, 60):
        print("Independent gains", hz, manual_one(exe, gains, 1e-5, 1e6, hz, 2))
    print("Skipped gains", manual_one(exe, gains, 0.01, 1200, ppd="0,0,3,0,2,2,3,0,0,0,0"))
    print("Automatic bands", case(exe, 0.1, 8000, "2,3,2,4,3,2,4,3,2,4,3", [1000], avgLow="1.75,2.2,3.5"))


def average_sweeps(exe):
    from .imp_tracking import case

    forbid_serial()
    for code, hz, ppd, hi, lo, cycles in (
        (4, 50, 2, 0.5, 3, 4),
        (8, 60, 3, 0.1, 7, 25),
        (5, 50, 2, 4, 256, 25),
        (10, 50, 5, 0.97, 1, 3),
    ):
        settings = dict(avgHigh=str(hi), avgLow=str(lo), n1=str(cycles))
        print("Manual IMP", hi, lo, cycles, manual_one(exe, code, 0.1, 100000, hz, ppd, **settings))
    for lower, upper, ppd, loads, hi, lo, n in (
        (0.1, 100000, 2, [1000], 0.25, 4, 3),
        (0.1, 50, 3, [1e6], 1, 256, 25),
        (1, 800, 3, [1e3], 1, 7, 1),
    ):
        print(
            "Auto IMP",
            hi,
            lo,
            n,
            case(exe, lower, upper, ppd, loads, avgHigh=str(hi), avgLow=str(lo), n1=str(n)),
        )


def amplitude_sweeps(exe):
    """Compare RMS, gain, non-unit DAC tables and every frame through the native epilogue."""
    forbid_serial()
    cases = [
        (100, 1000, 0.018),
        (100, 1000, 0.1),
        (100, 80000, 0.3),
        (100, 80000, 7.5),
        (100, 80000, 25),
        (100, 80000, 99.999),
        (100, 80000, 100),
        (100, 1000, 700),
        (0.1, 100, 0.01),
        (1, 80000, 1.05),
        (0.1, 100, 5),
        (0.1, 100, 25),
        (1, 1000, 31.2),
        (1, 80000, 38.5),
        (1, 1000, 135),
        (0.1, 100, 700),
    ]
    counts = [manual_one(exe, 4, lo, hi, cache=False, amplitude=mv) for lo, hi, mv in cases]
    counts.append(manual_one(exe, 8, 0.1, 100, hz=60, cache=False, amplitude=7.5))
    return dict(sweeps=len(counts), points=sum(n for n, _ in counts), requests=sum(n for _, n in counts))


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


def fixed_scales(exe):
    """Replay the original manual-selector and filter words on both fixed FFT paths."""
    forbid_serial()
    counts = []
    for method in ("impe", "impt"):
        for code in range(1, 13):
            row = experiment(
                method,
                sens=f"1e-{code}",
                amp="0.1" if method == "impt" else "1.125",
                freq="2361" if code % 2 else "8192",
            )
            plan, program, audit = sample_route.resolve(row)
            native = compile_requests(audit)
            assert plan.range_code == code == native["initialRangeCode"] == program["initialRangeCode"]
            assert native["rangeRequests"] == [tx.hex() for tx, _ in sp.imp_range.upper_band(code)]
            assert native["filterRequest"] == sp.range_filter(code).hex()
            counts.append(check(exe, row))
    return dict(runs=len(counts), windows=sum(n for n, _ in counts), requests=sum(n for _, n in counts))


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


def verify_modes(exe):
    """Follow dialog 826's radio group through the document into method dispatch."""
    from tools.verify.acquisition.routes import STACK, Routes

    forbid_serial()
    r = Routes(exe)
    # Relocate just the document field into this host's scratch page.
    bp, doc = STACK - 0x2000, OBJ + 0x400 - 0x8008A0
    parts = ((0x4A7520, 0x4A752A), (0x6CFFDB, 0x6CFFED), (0x4E4A29, 0x4E4A3B), (0x4E6A5A, 0x4E6A66))
    for start, end in parts:
        r.load(start, end)
    r.run(parts[0][0], obj=doc, end=parts[0][1])
    assert r.get(doc + 0x8008A0) == 1
    for radio, last, entry in ((0, 1, 0x7B2FA0), (1, 1, 0x792080), (1, 99, 0x7A2430), (2, 1, 0x7BD050)):
        # DDX_Radio(201) at 55A41D binds dialog+E8. The caller passes
        # parameter storage at -2B4 and constructs the instrument at -325C.
        r.put(bp - 0x16DC + 0xE8, radio)
        r.put(bp - 0x25D8, bp - 0x2B4)
        r.put(bp - 0x444, doc)
        for start, end in parts[1:]:
            r.run(start, obj=doc, end=end)
        mode = r.get(bp - 0x325C + 0x1368)
        assert mode == radio
        assert r.dispatch("IMP", {0x1368: mode, 0x1398: last}) == entry


def verify(exe):
    verify_modes(exe)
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--amplitude", action="store_true", help="Check IMP drive and receiver across bands"
    )
    mode.add_argument(
        "--grid", action="store_true", help="Check sample IMP grids and receiver boundaries"
    )
    mode.add_argument(
        "--averaging",
        action="store_true",
        help="Check all IMP averaging controls and feedback with synthetic signals",
    )
    mode.add_argument(
        "--bands", action="store_true", help="Check per-decade sampling and skipped receiver transitions"
    )
    mode.add_argument("--fast", action="store_true", help="Compare the MHz IMP receiver")
    mode.add_argument("--slow", action="store_true", help="Compare IMP below 0.1 Hz")
    mode.add_argument("--quiet", action="store_true", help="Check impedance holds and stops")
    mode.add_argument("--fixed", action="store_true", help="Check manual IMPE/IMPT selectors")
    mode.add_argument("--manual", action="store_true", help="Check manual IMP against native 21.02")
    args = parser.parse_args()
    replay = amplitude_sweeps if args.amplitude else manual_ranges if args.manual else verify
    if args.bands:
        segmented_sweeps(args.exe)
        raise SystemExit(0)
    if args.fast:
        fast_sweeps(args.exe)
        raise SystemExit(0)
    if args.slow:
        slow_sweeps(args.exe)
        raise SystemExit(0)
    if args.averaging:
        average_sweeps(args.exe)
        raise SystemExit(0)
    if args.quiet:
        replay = monitored
    elif args.grid:
        replay = sweep_grids
    print(fixed_scales(args.exe) if args.fixed else replay(args.exe))
