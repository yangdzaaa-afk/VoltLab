"""Execute the native CP common entry and slot 28 with synthetic tagged traces."""

import argparse
import struct
from itertools import product
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_ESP

from voltlab.acquisition.checks import chronopotentiometry as cp
from voltlab.acquisition.decoders.adc import single
from voltlab.formats.chi_archive import NUMBER

from .current_ramp import calibration
from .dummy import ECHO, FRAME, OBJ, Host, InternalHost, X, Y


def decimal_power(em, *_):
    stack = em.reg_read(UC_X86_REG_ESP)
    x, y = struct.unpack("<dd", em.mem_read(stack + 4, 16))
    assert x == 10 and y.is_integer() and abs(y) <= 12
    em.mem_write(stack + 4, struct.pack("<d", x**y))


class TaggedHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x74F610, 0x754E70)
        self.map_pages(0xBA4730, 0xBA4740)
        self.em.mem_write(0xBA4730, bytes.fromhex("dd442404c3"))
        self.em.hook_add(UC_HOOK_CODE, decimal_power, begin=0xBA4730, end=0xBA4730)
        self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=0x7C99F0, end=0x7C99F0)
        self.put(0xBF83EC, self.ui + 0x210)
        self.stub(self.ui + 0x210, 2)

    def settings_boundary(self):
        p = self.plan
        self.selector(self.internal)
        self.floats(
            {
                0x1608: 0.0001,
                0x15CC: 0,
                0x1610: 0,
                0x1690: p.cathodic / 1000,
                0x1694: -p.anodic / 1000,
                0x15F0: int(p.first == "a"),
                0x15F4: p.segments,
                0x1604: p.sample_us / 1e6,
                0x15DC: p.high,
                0x15E0: p.low,
                **{0x1728 + 4 * i: v for i, v in enumerate(p.times)},
            }
        )
        for off, val in {
            0xF68: 0,
            0x12FC: 3,
            0xF18: int(p.positive != "anodic"),
            0xF3C: int(p.shared),
            0x1348: self.capacity,
            0x1354: int(p.timed),
        }.items():
            self.put(OBJ + off, val)
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 28:
            assert not self.payload and self.cursor == len(self.rx)
            assert self.f(0x15FC) == self.plan.timing.interval
            assert (self.f(0x18A0), self.f(0x1820), self.f(0x1828)) == (
                self.coeff["span"],
                self.coeff["zero"],
                self.coeff["gain"],
            )
            self.payload = True
            self.rx += self.raw

    def compare(self, p, raw, selector=1, *, capacity=4000):
        self.coeff = c = dict(calibration(p), hold_gain=single(1.02564))
        out = p.decode(raw, c, capacity=capacity)
        self.capacity = capacity
        self.plan = p
        self.internal = selector
        self.partial = not out.complete
        self.payload = False
        self.init(method=NUMBER[p.method], raw=raw)
        assert self.halted == ("end of recorded prefix" if self.partial else "")
        assert self.payload and self.cursor == len(self.rx)
        expected = [*p.setup, (p.request(c), 0)]
        if out.complete:
            expected.extend(p.finish)
        waits = [(i, d) for i, (_, d) in enumerate(expected, 1) if d]
        waits.insert(waits.index((21, 5)), (21, 5))
        body = b"".join(ECHO + tx for tx, _ in expected)
        for i, ((tx, echo), (packet, _)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (
                i,
                [(j, a, b) for j, (a, b) in enumerate(zip(tx[2:], packet, strict=True)) if a != b],
            )
        assert self.waits == waits and self.tx == body, (self.waits, waits)
        assert not any(s in (2, 12) for s, _ in self.frames)
        assert self.get(OBJ + 0x1348) == capacity
        for i, series in enumerate((out.voltage, out.current)):
            n = len(series.points)
            assert self.get(OBJ + 0x1340 + i * 4) == n, (i, n, self.get(OBJ + 0x1340 + i * 4))
            if not n:
                continue
            assert self.f(0x15FC + i * 4) == p.timing.interval * series.factor
            off = 0 if i == 0 else 2 * capacity if self.partial else 4 * len(out.voltage.points)
            for (t, v), x, y in zip(
                series.points, self.series(X + off, n), self.series(Y + off, n), strict=True
            ):
                assert (t, v) == (x, y), (i, t, v, x, y, n, off)
        return len(out.points)


class PairedHost(TaggedHost):
    """Exercise native dual CP dispatch using synthetic input only."""

    def __init__(self, exe):
        super().__init__(exe)
        for address in (0x7C9A80, 0x7C9B30):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=address, end=address)

    def settings_boundary(self):
        super().settings_boundary()
        # 713/204 writes form +0x40, 713/205 writes +0x10 (0x6D09D6).
        # 0x4E64E9..0x4E6501 transfers these to two separate run flags.
        self.put(OBJ + 0x19B4, int(not self.plan.control_current))
        self.put(OBJ + 0x1008, int(self.plan.control_current))

    def paired(self, p):
        from voltlab.acquisition.sample_current import parameters

        self.capacity, self.plan, self.internal = 4000, p, 0
        self.partial = self.payload = False
        self.coeff = calibration(p)
        second = dict(channel=2, span=10.0, zero=single(0.008), gain=single(0.994))
        spec, hold, request, _ = parameters(p, [self.coeff, second], 1.0, {})
        assert hold is None
        width = max(2, spec.mode)
        frames = []
        for j in range(p.segments):
            tag = int(p.first == "a") ^ (j % 2)
            for i in range(p.counts[tag]):
                head = bytes([tag]) + (bytes([i % 256]) if spec.mode == 1 else b"")
                body = b"".join(
                    ((code + i % 100) * spec.divider + i % spec.divider).to_bytes(width, "little")
                    for code in (32787, 34800)
                )
                frames.append(head + body)
        self.init(method=NUMBER["CP"], raw=b"".join(frames) + b"\x63")
        assert not self.halted and self.payload and self.cursor == len(self.rx)
        expected = (*p.setup, (request, 0), *p.finish)
        assert all(
            tx == ECHO + packet and reply == ECHO
            for (tx, reply), (packet, _) in zip(self.records, expected, strict=True)
        )
        assert self.tx == b"".join(ECHO + packet for packet, _ in expected)
        assert self.waits == [(i, d) for i, (_, d) in enumerate(expected, 1) if d]
        assert self.f(0x1824) == spec.aux_zero and self.f(0x182C) == spec.aux_gain
        n = len(frames)
        assert self.get(OBJ + 0x1340) == n and self.get(OBJ + 0x1344) == 0
        t = self.series(X, n)
        v = self.series(Y, n)
        aux = self.series(Y + 2 * self.get(OBJ + 0x1348), n)
        for i, frame in enumerate(frames):
            pt = spec.sample(frame, i + 1, 0)
            assert t[i] == single((i + 1) * spec.interval), (i, t[i], spec.interval)
            assert (v[i], aux[i]) == pt.values, (i, v[i], aux[i], pt.values)
        return n


def verify_pairs(exe):
    from .daily_native import forbid_serial

    forbid_serial()
    host = PairedHost(exe)
    count = points = 0
    for us in (
        500,
        515,
        516,
        600,
        666,
        667,
        999,
        1001,
        5999,
        6000,
        6001,
        6173,
        15007,
        20000,
        262941,
        263002,
        500000000,
    ):
        for first in ("a", "c"):
            for timed, monitor in product((True, False), repeat=2):
                dt = us / 1e6
                plan = cp.cp(
                    0.005,
                    -0.095,
                    12 * dt,
                    10 * dt,
                    3,
                    us,
                    first=first,
                    low=-0.78,
                    high=0.83,
                    shared=us < 667 or first == "c",
                    timed=timed,
                    auxiliary=not monitor,
                    control_current=monitor,
                )
                points += host.paired(plan)
                count += 1
    return count, points


def sample(p, cycles=1):
    t = p.timing
    divider = t.low if t.mode > 2 else 1
    tags = []
    for j in range(min(10, p.segments)):
        polarity = (int(p.first == "a") + j) % 2
        tags.extend([polarity] * min(5, p.counts[polarity]))
        tags.extend([2 + polarity] * min(4, p.counts[polarity + 2]))
    rows = []
    for i, tag in enumerate(tags * cycles):
        n = (32702 + i * 23 % 120) * divider + i % divider
        aux = bytes([i % 256]) if t.mode == 1 else b""
        rows.append(bytes([tag]) + aux + n.to_bytes(max(2, t.mode), "little"))
    return b"".join(rows) + b"\x63"


def trials():
    for us in (
        10,
        17,
        18,
        29,
        30,
        33,
        34,
        65,
        66,
        99,
        100,
        129,
        130,
        257,
        258,
        299,
        300,
        333,
        334,
        350,
        500,
        810,
        811,
        900,
        1000,
        2000,
        3000,
        5000,
        30000,
        50000,
        100000,
        131470,
        299932,
        1000000,
        10000000,
        32000000,
        100000000,
        299931015,
        299931016,
        500000000,
    ):
        dt = us / 1e6
        for shared in (False, True):
            for j, (a, b) in enumerate(
                (
                    (0.1, -1),
                    (20, -0.02),
                    (0.0, 0.0),
                    (-0.01, 0.00003),
                    (0.01, 20.1),
                    (150, -0.5),
                    (1, -270),
                )
            ):
                for hold in (0, 1):
                    limit = (0.08, 0.16, 0.5, 0.95, 1.0, 2.2, 3.2)[j]
                    yield cp.cp(
                        a,
                        b,
                        max(0.005, dt * 5),
                        max(0.005, dt * 4),
                        j + 1,
                        us,
                        low=-limit,
                        high=0.9 * limit,
                        low_hold=3 * dt * hold,
                        high_hold=2 * dt * hold,
                        first="a" if j % 2 else "c",
                        timed=j % 3 != 1,
                        shared=shared,
                        positive="anodic" if j % 3 else "cathodic",
                    )
    for first in ("a", "c"):
        for times in (
            (0.251, 0.426, 0.17, 0.042),
            (3600, 0.1, 0, 0),
            (0.2, 3600, 0, 0),
            (0.2, 0.2, 3600, 0),
            (0.2, 0.2, 0, 3600),
        ):
            yield cp.cp(
                0.05, -0.3, *times[:2], 3, 1000, first=first, low_hold=times[2], high_hold=times[3]
            )


def verify(exe):
    host = TaggedHost(exe)
    n = full = prefix = controls = compressed = 0
    for p in trials():
        raw = sample(p)
        size = p.channel(calibration(p)).size
        try:
            full += host.compare(p, raw)
            if n % 4 == 0:
                host.compare(p, raw, selector=0)
                controls += 1
            prefix += host.compare(p, raw[: size * (n % ((len(raw) - 1) // size + 1))])
            if n % 7 == 0:
                host.compare(p, sample(p, 4), capacity=16)
                compressed += 1
        except Exception:
            print(
                n,
                p.cathodic,
                p.anodic,
                p.times,
                p.first,
                p.segments,
                p.sample_us,
                p.shared,
                p.timed,
                p.positive,
            )
            raise
        n += 1
    return n, full, prefix, controls, compressed


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--auxiliary", action="store_true")
    args = parser.parse_args()
    if args.auxiliary:
        print("CP dual input, runs and matched pairs (offline)", verify_pairs(args.exe))
        raise SystemExit()
    print("CP %d 组 %d 点，截断 %d 点，选择对照 %d 组，抽点 %d 组。未连接仪器。" % verify(args.exe))
