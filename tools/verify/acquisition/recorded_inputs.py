"""Re-evaluate archived, unmodified CHI660E digital readings in the 21.02 host."""

import re

import numpy as np

from voltlab.acquisition import dummy, noise_input, ocpt_run
from voltlab.acquisition.decoders.adc import single

from .alternating import AlternatingHost
from .dummy import InternalHost
from .noise import NoiseHost
from .ocpt_run import OBJ, Host, X, Y
from .recorded_resistor import word


def raw_bytes(source, n, width):
    """Reassemble contiguous little-endian columns without using the plotted series."""
    parts = []
    for key, values in source.items():
        match = re.fullmatch(r"原码字节 (\d+)–(\d+) / LE", key)
        if match:
            first, last = map(int, match.groups())
            assert 1 <= first <= last <= width and len(values) == n
            parts.append((first, last, key))
    parts.sort()
    covered = 0
    for first, last, _ in parts:
        assert first == covered + 1
        covered = last
    assert covered == width
    return b"".join(word(source[key][i], b - a + 1) for i in range(n) for a, b, key in parts)


def native_values(vm, items, kind, n, parts, *, partial=False):
    assert len(items) == parts
    for j, (_, (k, x, y, _)) in enumerate(items):
        offset = vm.get(OBJ + 0x1348) * j // parts if partial else n * j
        assert k == kind and np.array_equal(vm.series(X, n), x)
        assert np.array_equal(vm.series(Y + offset * 4, n), y)


class InputChecks:
    def __init__(self, exe):
        self.exe = exe
        self.hosts = {}

    def host(self, cls):
        if cls not in self.hosts:
            self.hosts[cls] = cls(self.exe)
        return self.hosts[cls]

    def check(self, items):
        label, (_, x, _, _) = items[0]
        md, src = label.metadata, label.source
        m, dt, target, n = md["方法"], md["采样间隔 / s"], md["计划点数"], len(x)
        zero, gain = md["ADC 零点 / V"], md["ADC 增益"]
        coeff = dict(channel=1, span=10.0, zero=zero, gain=gain)
        if m == "OCPT":
            t = ocpt_run.plan(dt, target)
            assert not md.get("内置电阻") and md["采样模式"] == t.mode
            raw = raw_bytes(src, n, t.mode)
            vm = self.host(Host)
            # Use only the received length for the offline OCPT timebase.
            # No end marker or missing sample is added to a stopped record.
            vm.init(dt, n * dt, raw=raw, zero=zero, gain=gain)
            assert vm.used == len(raw) and vm.get(OBJ + 0x1340) == n
            native_values(vm, items, "V", n, 1)
            return n
        if m == "ECN":
            assert md.get("断夹电流输入") is True and not md.get("内置电阻")
            trial = noise_input.CurrentInput(dt, target)
            plan = noise_input.noise.build("I", dt, target, first=coeff)
            assert noise_input.recheck(md["启动检查"], trial.channel(coeff))["passed"]
            raw = raw_bytes(src, n, trial.mode)
            vm = self.host(NoiseHost)
            assert vm.compare(plan, 1.0, raw=raw, prefix=n if n < target else 0, connection=False) == n
            native_values(vm, items, "t", n, 1)
            assert np.array_equal(src["方向设置前电流 / A"], -items[0][1][2])
            charge = 0.0
            for i, value in enumerate(src["方向设置前电流 / A"]):
                charge = single(charge + value * plan.spec.interval)
                assert charge == src["接收累积电量 / C"][i]
            assert vm.f(0x1814) == charge
            return n

        p = dummy.resolve(md["检查设置"], dt, target)
        assert md["内置电阻"] is True and p.method == m
        check = word(md["启动检查"]["raw"], 4)
        assert md["启动检查"] == dummy.preflight(check, coeff, p.mv) and md["启动检查"]["passed"]
        spec = p.channel(coeff)
        data = raw_bytes(src, n, spec.size)
        kw = dict(raw=data, check=check, zero=zero, gain=gain, partial=n < target)
        alternating = m in ("ACV", "SHACV")
        if alternating:
            kw.update(ratio=md.get("设备参考系数", 1.0), cached=False)
        vm = self.host(AlternatingHost if alternating else InternalHost)
        assert vm.verify(p, **kw) == n
        kind = {"i-t": "t", "CA": "t", "CC": "C"}.get(m, "E")
        count = 3 if alternating or m == "SWV" else 1
        native_values(vm, items, kind, n, count, partial=n < target)
        if count > 1:
            names = ("幅值", "同相", "正交") if alternating else ("差值", "正向", "反向")
            for (channel, _), title in zip(items, names, strict=True):
                assert channel.metadata["通道"] == title
                assert raw_bytes(channel.source, n, spec.size) == data
        if "接收累积电量 / C" in src:
            assert vm.f(0x1814) == src["接收累积电量 / C"][-1]
        return n
