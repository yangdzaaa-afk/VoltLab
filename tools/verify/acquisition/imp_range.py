"""Run the 21.02 automatic FFT sweep in memory. No serial or vendor UI."""

import argparse
import struct
from dataclasses import replace
from pathlib import Path

import numpy as np
from unicorn.x86_const import UC_X86_REG_EBP

from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import OBJ, InternalHost
from tools.verify.acquisition.fft_adc import vector
from tools.verify.acquisition.frequency import SweepHost
from voltlab.acquisition.checks import frequency, imp_range
from voltlab.acquisition.decoders.adc import single


class MidHost(SweepHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x51CA20, 0x51CA60)
        self.map_pages(0xBA4EC0, 0xBA4ED0)
        self.em.mem_write(0xBA4EC0, bytes.fromhex("d9eddd442404d9f1c3"))  # CRT log via x87

    def settings_boundary(self):
        super().settings_boundary()
        for offset in range(0x13CC, 0x13E8, 4):
            self.put(OBJ + offset, 0)
        self.floats({0x1628: self.plan.amplitude_mv / 1000})

    def observe(self, em, addr, *args):
        InternalHost.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] not in (99, 100):
            return
        n = self.get(OBJ + 0x1B88)
        div = self.get(OBJ + 0x1B9C)
        sens = self.f(0x1E5C)
        interleaved = self.frames[-1][0] == 100
        assert n == (1024 if interleaved else 2048) and self.cursor == len(self.rx)
        assert len(self.blocks) <= self.plan.count + self.retry_limit and len(self.pilots) <= 7
        if self.inputs is not None:
            raw = next(self.inputs)
        elif callable(self.signal):
            # Read the actual voltage amplifier selected by the 21.02 parent
            # routine, independent of our requested range and DAC coding.
            bp = self.get(em.reg_read(UC_X86_REG_EBP))
            gain = struct.unpack("<f", em.mem_read(bp - 0xC4, 4))[0]
            raw = self.signal(self, n, div, sens, gain)
        else:
            current = self.signal[len(self.blocks) % len(self.signal)]
            if self.get(OBJ + 0x1B94):
                phase = 2 * np.pi * self.get(OBJ + 0x136C) * np.arange(n) / n
                i = -current / sens * np.sin(phase - 0.05)
                v = self.plan.amplitude_mv / 1000 * 100 * np.sin(phase)
                assert np.max(abs(i)) < 9
                data = vector((32768 + i * 32768 / 10) * div) + vector((32768 + v * 32768 / 10) * div)
                raw = np.frombuffer(data, np.uint8).reshape(2, n, 3).transpose(1, 0, 2).tobytes()
            else:
                delta = round(32768 / 10 * current / sens)
                raw = struct.pack("<HHI", 32768 + delta, 32768 - delta, 32768 * n)
        if self.get(OBJ + 0x1B94):
            assert div == self.plan.tones[len(self.original)].divider and len(raw) == n * 6
            self.blocks.append((sens, raw))
        else:
            assert div == (1 if interleaved else 2) and len(raw) == 8
            self.pilots.append(raw)
        self.rx += raw

    def compare(self, plan, spec, ratio, *, signal=None, inputs=None, check=None):
        self.retry_limit = sum(k - 1 for k in {imp_range.ceiling(t) for t in plan.tones})
        self.inputs = iter(inputs) if inputs is not None else None
        self.signal = signal
        self.original, self.pilots, self.blocks = [], [], []
        self.spec = spec
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        if check is None:
            check = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        # Same interleaved loop as fixed mode. Supply the original user floor,
        # then use the native epilogue at the host cutoff instead of running on.
        self.frames_in = range(plan.count)
        self.replay(
            plan, check=check, internal=False, partial=100 < plan.low < 1000, **spec.coefficients()[0]
        )
        assert self.cursor == len(self.rx)
        assert self.get(OBJ + 0x1340) == len(self.original) == plan.count
        assert self.inputs is None or next(self.inputs, None) is None
        expected = list(plan.setup(ratio))
        f = imp_range.Feedback(spec, spec.current_limit)
        for j, raw in enumerate(self.pilots, 1):
            expected.extend(imp_range.probe_steps(plan, f.code, ratio))
            assert f.probe(raw, j) == (j < len(self.pilots))
        expected.append((plan.tones[0].request(plan.amplitude_mv), 0))
        codes = []
        retry = False
        for j, (sens, raw) in enumerate(self.blocks):
            i = len(codes)
            active = replace(spec, code=f.code)
            assert active.sensitivity == sens
            point, _ = active.sample(raw, i + 1)
            if j:
                expected.extend(plan.steps(i, point.auxiliary[0], ratio, code=f.code, retry=retry))
                retry = f.repeat(point)
                if retry:
                    continue
                assert self.original[i] == (point.auxiliary[0], *point.values)
                codes.append(f.code)
            if len(codes) < plan.count:
                f.select(point, len(codes) + 1)
        assert len(codes) == plan.count
        expected.extend(plan.finish(plan.count))
        self.check_transactions(expected, 21)
        return len(self.pilots), codes


def _stimulus(pilots, peaks, resistances):
    """Synthetic ADC, keyed by physical windows, including the scout and any repeats."""

    def block(host, n, div, sens, gain):
        span = host.f(0x18A0)
        if div in (1, 2):
            center, peak = pilots[len(host.pilots)]
            mid = 32768 + center * 32768 / span
            high, low = round(mid + peak * 32768 / span), round(mid - peak * 32768 / span)
            return struct.pack("<HHI", high, low, round(mid * n))
        j = len(host.blocks)
        load = resistances[min(j, len(resistances) - 1)]
        phase = 2 * np.pi * host.get(OBJ + 0x136C) * np.arange(n) / n
        peak = peaks.get(j, min(0.2, 0.38 / (sens * load * gain)))
        voltage = 0.25 if j in peaks else peak * sens * load * gain
        adc_i = vector((32768 - peak * np.sin(phase) * 32768 / span) * div)
        adc_v = vector((32768 + voltage * np.sin(phase) * 32768 / span) * div)
        if n == 2048:
            return adc_i + adc_v
        return np.frombuffer(adc_i + adc_v, np.uint8).reshape(2, n, 3).transpose(1, 0, 2).tobytes()

    return block


def verify_sample(exe):
    from tests.desktop.sample_impedance_peer import ROWS, experiment
    from voltlab.acquisition import sample_impedance
    from voltlab.experiments import sample_route

    envelope = dict(minPotentialV=-1.2, maxPotentialV=1.2, maxCurrentA=0.03)
    normal = [(0, 0.2)]
    for amp, pilots, peaks, loads, want in (
        (0.1, normal, {}, [1000], [5] * 6),
        (7.5, normal, {2: 8.25}, [1000], [5] + [4] * 5),
        (25, normal, {3: 8.7, 4: 8.5}, [1000], [5, 5] + [3] * 4),
        (149.999, normal, {}, [1000], [5] * 6),
        (150, normal, {}, [1000], [4] * 6),
        (700, normal, {}, [1000], [4] * 6),
        (5, [(0, 0.004), (0, 0.02), (0, 1.0), (0, 0.09)], {}, [1000], [4] * 6),
        (5, [(0, 1.0), (0, 0.11)], {}, [300, 4, 0.2, 4, 300, 10], [2, 2] + [1] * 4),
        (5, [(0, 5.0), (0, 0.11)], {}, [300], [4] * 6),
    ):
        row = experiment(ei="0.30", amp=str(amp), auto="on")
        plan, program, _ = sample_route.resolve(row)
        spec, _, _ = sample_impedance.parameters(plan, program, ROWS, 1.0, envelope)
        host = MidHost(exe)
        count, codes = host.compare(plan, spec, 1.0, signal=_stimulus(pilots, peaks, loads))
        assert codes == want and count == len(pilots)
        assert len(host.blocks) == len(want) + 1 + len(peaks)
        print("IMP auto", amp, count, codes, "repeated", len(peaks), "requests", len(host.records))


def verify_bands(exe):
    from tests.desktop.sample_impedance_peer import ROWS, experiment
    from voltlab.acquisition import sample_impedance
    from voltlab.experiments import sample_route

    forbid_serial()
    envelope = dict(minPotentialV=-1.2, maxPotentialV=1.2, maxCurrentA=0.03)
    # Trigger one repeat on the first bin of each receiver. After a
    # handoff only the magnitude carries over, never the lower gain cap.
    for high, amp, load, pilots, peaks, want in (
        (100000, 7.5, 1000, [0.2], {1: 2.15, 5: 8.1, 8: 8.2}, [3, 3, 3, 3, 3, 4, 4]),
        (100000, 150, 100000, [0.01, 0.02, 0.2], {}, [5, 5, 5, 5, 5, 6, 6]),
        (10000, 5, 100000, [0.01] * 4, {}, [6, 6, 6, 7, 7]),
        (50000, 5, 1000, [1.1, 0.09], {}, [2, 2, 4, 4, 5, 5]),
    ):
        row = experiment(ei=".30", amp=str(amp), auto="on", high=str(high), ppd="2")
        plan, program, _ = sample_route.resolve(row)
        spec, _, _ = sample_impedance.parameters(plan, program, ROWS, 1.0, envelope)
        host = MidHost(exe)
        count, codes = host.compare(
            plan, spec, 1.0, signal=_stimulus([(0, v) for v in pilots], peaks, [load])
        )
        assert codes == want and count == len(pilots)
        assert len(host.blocks) == len(want) + 1 + len(peaks)
        print("IMP FFT", high, count, codes, "repeated", len(peaks), "requests", len(host.records))


def verify_record(exe, path):
    from voltlab.acquisition import external_impedance
    from voltlab.workflow import sessions

    [(name, _)], _, state = sessions.load(path, single_input=True)
    md = name.metadata
    plan = external_impedance.resolve(md["检查设置"])
    if state != "complete" or not isinstance(plan, frequency.Sweep) or not plan.automatic:
        raise ValueError("请提供正常完成的外接 IMP 自动量程 VLT")
    pairs = [
        dict(zero=md[a + " 档零点 / V"], gain=md[a + " 档增益"])
        for a in ("第一通道 10 V", "第二通道 10 V", "第一通道 2.5 V", "第二通道 2.5 V")
    ]
    spec = plan.channel(*pairs, external=True)
    evidence = md["自动量程预读"]
    inputs = [bytes.fromhex(x) for x in [*evidence["pilots"], evidence["scout"]]] + list(name.frames)
    return MidHost(exe).compare(
        plan, spec, md["设备参考系数"], inputs=inputs, check=md["启动检查"]["raw"].to_bytes(4, "little")
    )


def verify(exe):
    coeff = dict(zero=0.0, gain=1.0)
    for low, high, amp, density, microamps in (
        (100, 1000, 2, 5, [20]),
        (100, 1000, 2, 10, [20, 4, 1, 0.4, 1, 4, 20]),
        (100, 1000, 5, 5, [10]),
        (100, 1000, 5, 10, [3, 1, 0.5, 0.2, 0.05, 0.02, 0.05, 0.2, 0.5, 1, 3, 4]),
        (125, 620, 2, 9, [20, 4, 1, 0.4, 1, 4, 20]),
        (100, 401, 5, 11, [3, 1, 0.5, 0.2, 0.05, 0.02, 0.05, 0.2, 0.5, 1]),
        (200, 700, 2, 7, [20]),
    ):
        plan = frequency.Sweep(low, high, density, mv=6, amplitude_mv=amp, automatic=True)
        spec = plan.channel(*[coeff] * 4, external=True)
        print(
            low,
            high,
            amp,
            density,
            MidHost(exe).compare(plan, spec, single(1.005), signal=[x * 1e-6 for x in microamps]),
            flush=True,
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record", type=Path)
    mode.add_argument("--sample", action="store_true")
    mode.add_argument("--bands", action="store_true", help="Check calibrated FFT receiver handoffs")
    args = parser.parse_args()
    forbid_serial()
    if args.sample:
        verify_sample(args.exe)
    elif args.bands:
        verify_bands(args.exe)
    elif args.record:
        print(verify_record(args.exe, args.record))
    else:
        verify(args.exe)
