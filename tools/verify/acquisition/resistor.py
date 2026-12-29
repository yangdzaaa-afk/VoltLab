"""Compare three bounded resistor programs to both native load choices, offline.

Use the external selection only as a negative control. This tool does not open
a port or expose a command generator. Primary-program bytes and numbers are
compared separately from the added pre-run physical checks in VoltLab.
"""

import argparse
from pathlib import Path

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import resistor

from . import integrated, multistep, sweep_step
from .connection import FLAG
from .dummy import ECHO, OBJ, InternalHost, X, Y


class Selection:
    check_external = False
    skip_probe = False

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + FLAG, int(self.check_external))

    def measurement(self, p, raw=None, *, zero=0.007, gain=0.993, count=None):
        assert resistor.supported(p)
        self.check_external = False
        count = p.count if count is None else count
        assert 0 < count <= p.count
        partial = count < p.count
        self.replay(p, raw=raw, zero=zero, gain=gain, internal=True, partial=partial)
        if partial:
            assert self.halted == "end of recorded prefix"
        else:
            assert not self.halted
        assert self.cursor == len(self.rx) and self.get(OBJ + 0x1340) == count
        expected = [(pkt, d) for pkt, d in p.setup if pkt != dummy.CHECK] + [(p.request, 0)]
        if not partial:
            expected.extend(p.finish)
        assert self.records == [(ECHO + packet, ECHO) for packet, d in expected]
        assert all(slot not in (2, 12) for slot, _ in self.frames)
        assert self.tx == b"".join(
            r[0] + (b"\x1b\x1b" if not partial and pkt == p.request and p.method == "IPAD" else b"")
            for r, (pkt, _) in zip(self.records, expected, strict=True)
        )
        spec = p.channel(dict(zero=self.f(0x1820), gain=self.f(0x1828)))
        decoder = dummy.Decoder(spec)
        axis = None if p.method == "SSF" else dummy.coordinates(p, spec)
        cursor = 0
        for index, (x, y) in enumerate(zip(self.series(X, count), self.series(Y, count), strict=True)):
            width = spec.at(index)[0].size if axis is None else spec.size
            target = p.positions[index].native_x if axis is None else next(axis)
            value = decoder(self.raw[cursor : cursor + width], index).value
            assert (x, y) == (target, value), (index, x, y, target, value)
            cursor += width
        assert cursor == len(self.raw)
        return self.raw

    def compare_choices(self, p, raw=None):
        data = self.measurement(p, raw)
        ref = self.records.copy()
        scalar = self.series(X, p.count), self.series(Y, p.count)
        delays = self.waits.copy()
        for internal, enabled in [(True, True), (False, False), (False, True)]:
            self.check_external = enabled
            self.replay(p, raw=data, internal=internal)
            assert not self.halted and self.get(OBJ + 0x1340) == p.count and self.cursor == len(self.rx)
            slots = [int.from_bytes(tx[2:4], "little") for tx, rx in self.records]
            assert slots.count(2) == int(not internal) and slots.count(12) == int(enabled)
            if enabled and not internal:
                assert slots.index(12) < slots.index(2)
            assert [r for r, s in zip(self.records, slots, strict=True) if s not in (2, 12)] == ref
            assert scalar == (self.series(X, p.count), self.series(Y, p.count))
            if internal:
                assert delays == [(i - int(i > slots.index(12) + 1), d) for i, d in self.waits]


class Step(Selection, InternalHost):
    pass


class Integrated(Selection, integrated.Host):
    pass


class Sweep(Selection, sweep_step.Host):
    pass


def verify(exe):
    count = points = 0
    for cls, gen in (
        (Step, multistep.trials),
        (Integrated, integrated.trials),
        (Sweep, sweep_step.trials),
    ):
        host = cls(exe)
        for p in gen():
            raw = b"".join(sweep_step.sample(p)) if cls is Sweep else None
            host.compare_choices(p, raw)
            count += 1
            points += p.count
    return count, points


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "STEP、IPAD、SSF 对照 %d 组，每组四种组合，共 %d 个内阻点。未连接设备。"
        % verify(parser.parse_args().exe)
    )
