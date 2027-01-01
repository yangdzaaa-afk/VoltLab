"""Compare native external initial-potential holds to 21.02. No USB or file I/O except EXE."""

import struct
import sys
from pathlib import Path
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import native_adc, quiet
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.requests import packet

from .daily_native import Scan, forbid_serial
from .dummy import ECHO, OBJ
from .sample_voltage import VoltageHost


class WithQuiet:
    def __init__(self, exe):
        super().__init__(exe)
        for address in (0x70BA14, 0x70C064):
            self.em.hook_add(UC_HOOK_CODE, self.quiet_read, begin=address, end=address)

    def settings_boundary(self):
        super().settings_boundary()
        self.floats({0x1610: self.seconds})
        self.put(OBJ + 0x13B0, 1)  # monitor current during quiet time
        self.current = []
        self.codes = []

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 7:
            assert self.records[-1][0][2:] == quiet.CURRENT
            value = (32768 + len(self.codes) % 70 - 36) * 9999 + 7
            self.codes.append(value.to_bytes(4, "little"))
            self.rx += self.codes[-1]

    def quiet_read(self, em, addr, *_):
        if addr == 0x70BA14:
            self.current.append(
                struct.unpack("<f", em.mem_read(em.reg_read(UC_X86_REG_EBP) - 0x58, 4))[0]
            )
        elif self.abort:
            self.put(0xE175C0, 1)  # native abort branch during hold


class Timed(WithQuiet, VoltageHost):
    pass


class Sweep(WithQuiet, Scan):
    pass


def compare(host, source, native, seconds, target):
    host.seconds = seconds
    check = round((32768 - target * 32768 / 10) * 50000).to_bytes(4, "little")
    plan = quiet.prepare(native, seconds)
    # 21.02 uses the host clock. Compare every real loop iteration; never
    # infer the number of conversions or dashboard points from wall time.
    setup = list(plan.setup)
    at = 18 if native.timing.mode in (42, 44, 45, 46, 54) else 17
    setup.insert(at, (packet(2), 17))
    monitor = at + 6
    spec = SimpleNamespace(
        method=source.method,
        sensitivity=source.sensitivity,
        mode=14 if native.timing.mode == 54 else native.timing.mode,
        overflow_at=9.8,
        adc_zero=0.007,
        adc_gain=0.993,
    )
    for abort in (False, True):
        host.abort = abort
        host.replay(source, zero=spec.adc_zero, gain=spec.adc_gain, internal=False, check=check)
        assert not host.halted and host.cursor == len(host.rx)
        assert host.get(OBJ + 0x19A8) == int(abort)
        assert host.get(OBJ + 0x1340) == (0 if abort else native.timing.count)
        assert len(host.codes) == len(host.current) > 0
        assert [quiet.current(data, spec) for data in host.codes] == host.current
        expected = [*setup[:monitor], *[(quiet.CURRENT, 0)] * len(host.codes)]
        if not abort:
            expected += [*setup[monitor:], (plan.request, 0)]
        before_exit = len(expected)
        expected.extend(plan.finish)
        assert len(expected) == len(host.records)
        waits = []
        for index, ((tx, reply), (request, delay)) in enumerate(
            zip(host.records, expected, strict=True), 1
        ):
            assert tx == ECHO + request and reply == ECHO, (index, tx.hex(), request.hex())
            if delay:
                waits.append((index, delay))
            if index in (at, at + 1) or monitor <= index < monitor + len(host.codes):
                waits.append((index, 1))
            if index == before_exit:
                waits.extend([(index, 100)] * (1 if abort else 2))
        assert waits == host.waits, (source.method, seconds, len(waits), len(host.waits))
        assert host.tx == b"".join(
            tx + (bytes([27, 27]) if not abort and i == before_exit else b"")
            for i, (tx, _) in enumerate(host.records, 1)
        )


def verify(exe):
    forbid_serial()
    host = Timed(exe)
    host.ratio = single(1.00016)
    source = dummy.amperometry(5, 0.1, 10)
    cases = 0
    for voltage, seconds in ((0.12537, 2), (-0.02175, 0.017), (4.2, 0.25), (-4.25, 1.25)):
        host.voltage = voltage
        native = native_adc.timed_voltage(voltage, 100, 10, 4, ratio=host.ratio)
        compare(host, source, native, seconds, voltage)
        cases += 1
    host = Sweep(exe)
    for method in ("CV", "LSV"):
        for rate, code, auto in ((5, 3, True), (20, 4, False), (200, 9, False)):
            host.a = host.lo = -10
            host.hi, host.up, host.rate, host.legs = 10, True, rate, 2 if method == "CV" else 1
            native = native_adc.sweep(
                method, -10, -10, 10, host.legs, True, rate, 1, code, automatic=auto
            )
            src = dict(
                vars(dummy.sweep_check(method, 10, 20, True)),
                sensitivity=single(10.0**-code),
                range_code=code,
                timing=native.timing,
                step_mv=1,
            )
            compare(host, SimpleNamespace(**src), native, 2.0, -0.010)
            cases += 1
    return cases * 2


if __name__ == "__main__":
    print(verify(Path(sys.argv[1])), "native quiet setup, timing trace, main request and exit match")
