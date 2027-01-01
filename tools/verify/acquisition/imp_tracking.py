"""In-memory IMP range, mains clock and phase cutoff comparison with 21.02."""

import argparse
import struct
from pathlib import Path

from unicorn.x86_const import UC_X86_REG_EBP

from tests.desktop.sample_impedance_peer import ROWS, experiment
from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import OBJ
from tools.verify.acquisition.imp_range import MidHost, _stimulus
from tools.verify.acquisition.transport import HANDSHAKE, NativeTransport
from voltlab.acquisition import sample_impedance
from voltlab.acquisition.checks import imp_range, lockin
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route


class PhaseHost(MidHost):
    def settings_boundary(self):
        super().settings_boundary()
        for offset in range(0x13E8, 0x13F8, 4):
            self.put(OBJ + offset, 0)

    def charge(self, em, *_):
        if self.cursor < len(self.rx):
            return
        assert self.cursor == len(self.rx) and self.frames[-1][0] == 53
        size = self.get(OBJ + 0x1B8C)
        divider = struct.unpack("<f", em.mem_read(em.reg_read(UC_X86_REG_EBP) + 16, 4))[0]
        cycles = int.from_bytes(self.records[-1][0][10:12], "little")
        sensitivity = self.f(0x1E5C)
        load = self.loads[min(len(self.original), len(self.loads) - 1)]
        current = min(0.35, 0.005 / load / sensitivity)
        voltage = current * sensitivity * load * lockin.excitation(self.plan.amplitude_mv).gain

        def quarters(v):
            return b"".join(
                round((32768 + x * 32768 / 10) * divider * cycles * size).to_bytes(6, "little")
                for x in (v, v, -v, -v)
            )

        raw = quarters(-current) + quarters(voltage) + bytes(next(self.edges, (130, 126)))
        self.rx += raw
        self.blocks.append((sensitivity, raw))

    def run_phase(self, plan, spec, loads, edges=()):
        self.cached = True
        self.loads = loads
        self.edges = iter(edges)
        self.signal = _stimulus([(0, 0.2)], {}, loads)
        self.inputs = None
        self.spec = spec
        self.original, self.pilots, self.blocks = [], [], []
        self.retry_limit = 0
        self.em.mem_write(0xD915F0, struct.pack("<4f", 1.0, 1.0, 1.0, 1.0))
        self.em.mem_write(0xD915E8, struct.pack("<f", 1.0))
        check = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        self.replay(plan, check=check, internal=False, partial=False, **spec.coefficients()[0])
        assert not self.halted and self.cursor == len(self.rx)

    def compare_phase(self, plan, spec, loads, edges=()):
        self.run_phase(plan, spec, loads, edges)
        n = len(self.original)
        assert self.get(OBJ + 0x1340) == n and 2 <= n <= plan.count
        expected = list(plan.setup(1.0))
        feedback = imp_range.Feedback(spec, spec.current_limit)
        probes = self.pilots
        if plan.tones[0].integrated:
            assert not probes
            probes = [raw for _, raw in self.blocks[:-n]]
        else:
            assert len(self.blocks) == n + 1
        for i, raw in enumerate(probes, 1):
            expected.extend(imp_range.probe_steps(plan, feedback.code, 1.0))
            assert feedback.probe(raw, i) == (i < len(probes)), (i, len(probes))
        if not plan.tones[0].integrated:
            expected.append((plan.tones[0].request(plan.amplitude_mv), 0))
        sens, scout = self.blocks[-n - 1]
        assert feedback.active().sensitivity == sens
        point, _ = feedback.active().sample(scout, 1)
        codes = []
        for i, (sens, raw) in enumerate(self.blocks[-n:]):
            if i and feedback.tone.integrated:
                assert feedback.tone.frequency >= single(plan.low), "unexpected window below cutoff"
            feedback.select(point, i + 1)
            active = feedback.active()
            assert active.sensitivity == sens, (i, active.code, sens)
            point, _ = active.sample(raw, i + 1)
            expected.extend(feedback.commands(plan, i, point.auxiliary[0], 1.0))
            assert not feedback.repeat(point)
            assert self.original[i] == (point.auxiliary[0], *point.values), (
                i,
                self.original[i],
                point.auxiliary[0],
                point.values,
            )
            codes.append(active.code)
        assert n == plan.count or feedback.tone.frequency < single(plan.low)
        expected.extend(plan.finish(n))
        self.check_transactions(expected, 24)
        return len(probes), codes, len(self.records)


def case(exe, low, high, ppd, loads, edges=(), hz=50, **fields):
    row = experiment(low=str(low), high=str(high), ppd=str(ppd), auto="on", lineHz=str(hz), **fields)
    p, program, _ = sample_route.resolve(row)
    env = dict(minPotentialV=-0.4, maxPotentialV=0.4, maxCurrentA=0.03)
    spec, _, _ = sample_impedance.parameters(p, program, ROWS, 1.0, env)
    return PhaseHost(exe).compare_phase(p, spec, loads, edges)


class PendingHost(PhaseHost):
    """Exercise the native 7C9E40 wait loop with no next ADC byte."""

    def charge(self, em, *_):
        if self.cursor < len(self.rx) or len(self.original) < self.after:
            return super().charge(em)
        assert self.frames[-1][0] == 53 and not hasattr(self, "boundary")
        self.boundary = len(self.records), len(self.tx), len(self.waits)
        self.put(0xE175C0, 1)

    def compare_stop(self, plan, spec, after):
        self.after = after
        self.run_phase(plan, spec, [1000])
        assert self.get(OBJ + 0x19A8) == 1 and len(self.original) == after
        record, offset, pause = self.boundary
        echo = b"\x55\xaa"
        assert self.records[record - 1][0].startswith(echo + b"\x35\x00")
        tail = plan.finish(after + 1)
        assert self.tx[offset:] == b"\x1b\x1b" + b"".join(echo + pkt for pkt, _ in tail)
        assert self.records[record:] == [(echo + pkt, echo) for pkt, _ in tail]
        waits = [(0, 100), (0, 100)]
        for i, (_, ms) in enumerate(tail, 1):
            if ms:
                waits.append((i, ms))
            if i == 2:
                waits.append((i, 100))
        assert [(i - record, ms) for i, ms in self.waits[pause:]] == waits
        return len(tail)


def verify_stop(exe):
    forbid_serial()
    link = NativeTransport(exe)
    for first in (b"\x55", b"\xe0" * 5 + b"\x55"):
        for reply, accepted in ((first + b"\xaa", 1), (first, 0), (first[:-1] + b"\xaa", 0)):
            link.reset(reply)
            assert link.run(HANDSHAKE, obj=OBJ + 8) == accepted
            assert link.cursor == len(reply)
            if accepted:
                assert link.tx == b"\x55\xaa"
    for high, after, setting in ((50, 0, "on"), (50, 3, "on"), (10000, 7, "on"), (50, 6, "off")):
        row = experiment(low=".1", high=str(high), ppd="3", auto=setting)
        plan, program, _ = sample_route.resolve(row)
        env = dict(minPotentialV=-0.4, maxPotentialV=0.4, maxCurrentA=0.03)
        spec, _, _ = sample_impedance.parameters(plan, program, ROWS, 1.0, env)
        n = PendingHost(exe).compare_stop(plan, spec, after)
        print("IMP phase stop", high, after, setting, n)


def verify(exe):
    forbid_serial()
    for args in (
        (0.1, 100000, 2, [1000]),
        (2.1, 50, 3, [1000]),
        (2.1, 50, 3, [1e6]),
        (0.2155, 50, 3, [1e6]),
        (0.1, 50, 3, [1e6], [(128, 128)] * 2, 60),
        (0.1, 50, 2, [1000], [(143, 113)]),
        (0.1, 1, 2, [1000]),
        (0.1, 20, 3, [1e6, 1e3, 1e3, 1e6]),
    ):
        print("IMP auto phase", args[:3], case(exe, *args))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Verification requires assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--stop", action="store_true")
    args = parser.parse_args()
    (verify_stop if args.stop else verify)(args.exe)
