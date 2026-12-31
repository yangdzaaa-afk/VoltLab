"""Exercise the 21.02 SSF host with bounded synthetic bytes, without a serial device."""

import argparse
import random
import struct
from pathlib import Path

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import sweep_step as m

from .dummy import ECHO, OBJ, InternalHost, X, Y


class Host(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x747B80, 0x749FCB)
        self.load(0x74C9F0, 0x74CD80)
        # PurgeComm after the last region. The in-memory queue has no OS buffering.
        self.put(0xBF83EC, self.ui + 0x210)
        self.stub(self.ui + 0x210, 2)

    def settings_boundary(self):
        super().settings_boundary()
        p = self.plan
        self.floats({0x1604: p.increment / 1000, 0x1620: p.sample_ms / 1000, 0x1610: 0})
        for i in range(6):
            start, end, rate, hold, ms = p.pairs[i] if i < len(p.pairs) else (0, 0, 20, 0, 0)
            if getattr(self, "skip_probe", False) and i == 1:
                start, end, ms = -5, 5, 2 * p.sample_ms
            for j, z in enumerate((hold, ms, start, end, rate)):
                self.floats({0x16F8 + 48 * j + i * 4: z / 1000})

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 81:
            assert not self.payload and self.cursor == len(self.rx)
            if self.skip_probe:
                w = struct.unpack_from("<152H", self.records[-1][0], 6)
                # A skipped sweep can still have a nonzero count in the request.
                assert w[98:100] == w[50:52] == (0, 0) and w[74:76] == (10, 0)
            else:
                assert self.records[-1] == (ECHO + self.plan.request, ECHO), [
                    (i, x, y)
                    for i, (x, y) in enumerate(
                        zip(self.records[-1][0][2:], self.plan.request, strict=True)
                    )
                    if x != y
                ]
            self.payload = True
            self.rx += self.raw

    def compare(self, p, raw, n, *, internal=True, skip_probe=False):
        partial = n != p.count
        self.skip_probe = skip_probe
        self.replay(p, raw=raw, partial=partial, internal=internal)
        assert self.get(OBJ + 0x1340) == n and self.cursor == len(self.rx)
        assert self.halted == ("end of recorded prefix" if partial else "")
        assert [s for s, _ in self.frames].count(2) == int(not internal)
        expected = [*p.setup, (p.request, 0)]
        if not partial:
            expected.extend(p.finish)
        if not skip_probe:
            assert [(tx, echo) for tx, echo in self.records if tx[2:4] != b"\x02\0"] == [
                (ECHO + tx, ECHO) for tx, _ in expected
            ]
        if not internal:
            assert self.records[19][0] == ECHO + b"\x02\0\0\0"
            expected.insert(19, (b"\x02\0\0\0", 17))
        waits = []
        for i, (_, delay) in enumerate(expected, 1):
            if delay:
                waits.append((i, delay))
            if not internal and i in (19, 20):
                waits.append((i, 1))
        assert self.waits == waits, (self.waits, waits)
        assert self.tx == b"".join(tx for tx, _ in self.records)
        assert (
            self.start_V
            == dummy.preflight(
                self.check, dict(channel=1, span=10.0, zero=self.f(0x1820), gain=self.f(0x1828)), p.mv
            )["potential_V"]
        )
        spec = p.channel(dict(zero=self.f(0x1820), gain=self.f(0x1828)))
        decoder = dummy.Decoder(spec)
        for i, (x, y) in enumerate(zip(self.series(X, n), self.series(Y, n), strict=True)):
            pos = p.positions[i]
            frame = spec.at(i)[0]
            point = decoder(raw[: frame.size], i)
            raw = raw[frame.size :]
            assert x == pos.native_x and y == point.value, (i, pos, x, point.value, y)
        assert not raw
        if point.charge is not None and (not partial or p.positions[n].segment == pos.segment):
            assert point.charge == self.f(0x1814), (point.charge, self.f(0x1814))
        return n


def trials():
    yield m.build([[-10, 10, 20, 5, 150], [10, -6, 10, 0, 200]], 50, 1)
    yield m.build([[0, 0, 20, -5, 6000]], 10, 1)
    yield m.build([[-10, 10, 10, 5, 500]] * 6, 100, 2)
    yield m.build([[10, -10, 200, 0, 0]], 10, 10)
    rng = random.Random(660)
    for step in m.INCREMENTS:
        for ms in m.INTERVALS_MS:
            for rate in m.RATES:
                pairs = []
                for i in range(rng.randint(1, 6)):
                    width = rng.choice([n for n in range(11, 21) if n % step == 0])
                    start = rng.randint(-10, 10 - width)
                    end = start + width
                    if rng.randrange(2):
                        start, end = end, start
                    if i and not rng.randrange(4):
                        end = start
                    duration = ms * rng.choice([0, 3, 4, 5, 6])
                    pairs.append(
                        [
                            start,
                            end,
                            rate if i == 0 else rng.choice(m.RATES),
                            rng.randint(-10, 10),
                            duration,
                        ]
                    )
                yield m.build(pairs, ms, step)


def sample(p):
    return [
        b"".join(
            struct.pack("<I", pos.divider * (32650 + (j * 103 + i * 37) % 233) + i + j)
            for j in range(pos.reads)
        )
        for i, pos in enumerate(p.positions)
    ]


def verify(exe):
    h = Host(exe)
    count = points = interrupted = external = 0
    for p in trials():
        raw = sample(p)
        try:
            points += h.compare(p, b"".join(raw), p.count)
            # Include a prefix ending precisely on a segment boundary.
            stop = (
                next((i for i, x in enumerate(p.positions) if i and x.step == 1), p.count // 2)
                if count % 2
                else 1 + count % (p.count - 1)
            )
            interrupted += h.compare(p, b"".join(raw[:stop]), stop)
            if count % 8 == 0:
                h.compare(p, b"".join(raw), p.count, internal=False)
                external += 1
        except Exception:
            print(p.settings())
            raise
        count += 1
    p = m.build([[-10, 10, 20, 5, 150]], 50, 1)
    h.compare(p, b"".join(sample(p)), p.count, skip_probe=True)
    return count, points, interrupted, external


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请使用启用断言的解释器")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "SSF 完整 %d 组 %d 点，提前停止 %d 点，外接选择负对照 %d 组。未连接仪器。"
        % verify(parser.parse_args().exe)
    )
