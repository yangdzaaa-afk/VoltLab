"""Run only the 21.02 mid-band automatic sweep in memory. No serial or vendor UI."""

import argparse
import struct
from dataclasses import replace
from pathlib import Path

import numpy as np

from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import OBJ, InternalHost
from tools.verify.acquisition.fft_adc import vector
from tools.verify.acquisition.frequency import SweepHost
from voltlab.acquisition.checks import frequency, imp_range, spectral
from voltlab.acquisition.decoders.adc import single


class MidHost(SweepHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x51CA20, 0x51CA60)
        self.map_pages(0xBA4EC0, 0xBA4ED0)
        self.em.mem_write(0xBA4EC0, bytes.fromhex("d9eddd442404d9f1c3"))  # CRT log via x87

    def settings_boundary(self):
        super().settings_boundary()
        for offset in range(0x13D0, 0x13E8, 4):
            self.put(OBJ + offset, 0)
        self.floats({0x1628: self.plan.amplitude_mv / 1000})

    def observe(self, em, addr, *args):
        InternalHost.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 100:
            return
        n = self.get(OBJ + 0x1B88)
        div = self.get(OBJ + 0x1B9C)
        sens = self.f(0x1E5C)
        assert n == 1024 and self.cursor == len(self.rx)
        assert len(self.blocks) <= self.plan.count and len(self.pilots) <= 7
        if self.inputs is not None:
            raw = next(self.inputs)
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
            assert div == 5 and len(raw) == n * 6
            self.blocks.append((sens, raw))
        else:
            assert div == 1 and len(raw) == 8
            self.pilots.append(raw)
        self.rx += raw

    def compare(self, plan, spec, ratio, *, signal=None, inputs=None, check=None):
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
        self.replay(plan, check=check, internal=False, partial=plan.low > 100, **spec.coefficients()[0])
        assert self.cursor == len(self.rx)
        assert self.get(OBJ + 0x1340) == len(self.original) == plan.count == len(self.blocks) - 1
        assert self.inputs is None or next(self.inputs, None) is None
        expected = list(plan.setup(ratio))
        code = imp_range.FIRST
        for j, raw in enumerate(self.pilots, 1):
            expected.extend(imp_range.probe_steps(plan, code, ratio))
            change = imp_range.advance(spec, code, raw, j, spectral.LIMIT)
            assert (change is None) == (j == len(self.pilots))
            if change is not None:
                code = change
        expected.append((plan.tones[0].request(plan.amplitude_mv), 0))
        codes = []
        for j, (sens, raw) in enumerate(self.blocks):
            active = replace(spec, code=code)
            assert active.sensitivity == sens
            point, _ = active.sample(raw, j or 1)
            if j:
                expected.extend(plan.steps(j - 1, point.auxiliary[0], ratio, code=code))
                assert self.original[j - 1] == (point.auxiliary[0], *point.values)
                codes.append(code)
            if j < plan.count:
                code = imp_range.next_code(point)
        expected.extend(plan.finish(plan.count))
        self.check_transactions(expected, 21)
        return len(self.pilots), codes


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
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    forbid_serial()
    if args.record:
        print(verify_record(args.exe, args.record))
    else:
        verify(args.exe)
