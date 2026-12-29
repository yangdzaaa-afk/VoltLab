"""Compare FTACV requests, table caching, control transfers and ADC reads offline."""

import argparse
import random
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from voltlab.acquisition.checks.fourier import PERIODS, TOTALS, ftacv
from voltlab.acquisition.decoders.adc import single
from voltlab.formats.chi_archive import NUMBER

from .connection import FLAG
from .dummy import ECHO, FRAME, OBJ, Host, InternalHost

# Independent memory areas for up to 65,536 points per channel.
X, Y = 0x03400000, 0x03500000


class FourierHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x588BE0, 0x588C1F),
            (0x51C1F0, 0x51C27F),
            (0x431870, 0x431970),
            (0x72DDB0, 0x72ED00),
            (0x763E50, 0x7643C0),
            (0x7C6900, 0x7C8200),
        ):
            self.load(lo, hi)
        for base in (X, Y):
            self.map_pages(base, base + 0x40000)
        self.map_pages(0xBA3EC0, 0xBA3EC7)
        self.em.mem_write(0xBA3EC0, bytes.fromhex("dd442404d9fec3"))
        self.put(self.get(0x72E932), self.ui + 0x222)
        self.stub(self.ui + 0x222, 1)
        self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=0x7C9A80, end=0x7C9A80)
        self.em.hook_add(UC_HOOK_CODE, self.control, begin=0x431670, end=0x431670)

        self.em.hook_add(UC_HOOK_CODE, self.rejected, begin=0x703D82, end=0x703D82)

    def rejected(self, em, *_):
        # Native rejection before the first frame, not an interrupted stream.
        self.halted = "span under 10 mV"
        em.emu_stop()

    def run(self, entry, *args, **kwargs):
        if entry == 0x702570:
            kwargs["limit"] = max(12_000_000, len(self.raw) * 1200)
        return super().run(entry, *args, **kwargs)

    def control(self, em, *_):
        if self.cursor != len(self.rx):
            return
        slot = self.frames[-1][0]
        if slot == 67:
            self.rx += struct.pack("<H", self.cache)
        elif slot in (23, 63):
            self.rx += bytes(1)
        else:
            raise AssertionError(slot)

    def settings_boundary(self):
        p = self.plan
        self.selector(self.internal)
        self.put(OBJ + FLAG, int(self.check_external))
        index, sensitivity = self.range_pair(p.sensitivity)
        assert index + 1 == p.decade and sensitivity == p.sensitivity
        self.floats(
            {
                0x1608: sensitivity,
                0x15CC: p.start,
                0x15D8: p.end,
                0x1628: p.amplitude,
                0x162C: p.frequency,
                0x1620: p.points,
                0x16F4: p.count,
                0x15F4: p.segments,
            }
        )
        for off, value in {
            0xF68: 0,
            0x12FC: index,
            0xF18: self.direction,
            0xFF0: 0,
            0xFF4: 0,
            0x197C: X,
            0x1980: Y,
        }.items():
            self.put(OBJ + off, value)
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 21:
            assert not self.payload and self.cursor == len(self.rx)
            self.payload = True
            self.rx += self.raw

    def compare(
        self,
        p,
        raw,
        *,
        selector=1,
        cached=False,
        direction=0,
        check_external=True,
        zero=0.007,
        gain=0.993,
    ):
        self.check_external = check_external
        c = dict(zero=single(zero), gain=single(gain), span=10.0, channel=1)
        values = p.decode(raw, c)
        self.partial = len(values) < p.count
        self.payload = False
        self.internal = selector
        self.cache = p.key if cached else 0
        self.plan = p
        self.direction = direction
        # A synthetic connected electrode follows this trial's ADC calibration.
        raw_start = c["zero"] - p.start * c["gain"]
        self.check = int(50000 * 32768 * (1 + raw_start / 10)).to_bytes(4, "little")
        self.em.mem_write(0xD915E8, struct.pack("<f", p.ratio))
        self.em.mem_write(0xD915F0, struct.pack("<4f", *([p.calibration] * 4)))
        self.init(method=NUMBER[p.method], raw=raw, zero=c["zero"], gain=c["gain"])
        if abs(single(p.end - p.start)) < 0.01:
            assert self.halted == "span under 10 mV" and not self.frames and not self.payload
            return 0
        assert self.halted == ("end of recorded prefix" if self.partial else ""), self.halted
        assert self.payload and self.cursor == len(self.rx)
        expected = [*p.setup, (p.request, 0)]
        if not selector:
            expected.insert(21, (struct.pack("<HH", 2, 0), 17))
        if not cached:
            expected[19:19] = [(packet, 0) for packet, _ in p.tables]
        if not check_external:
            expected = [(packet, delay) for packet, delay in expected if packet[0] != 12]
        if not self.partial:
            expected.extend(p.finish)
        waits = []
        body = bytearray()
        for n, ((tx, echo), (packet, delay)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (n, tx.hex(), packet.hex())
            body.extend(tx)
            slot = packet[0]
            if slot == 23:
                body.extend(p.tables[n - 20 + int(not check_external)][1])
            if slot == 117:
                waits.extend((n, j) for j in (100, 5, 10))
            elif delay:
                waits.append((n, delay))
            if not selector and n + int(not check_external) in (
                21 + 2 * int(not cached),
                22 + 2 * int(not cached),
            ):
                waits.append((n, 1))
            if slot == 21 and not self.partial:
                waits.extend([(n, 100)] * 2)
                body.extend(b"\x1b\x1b")
        assert self.waits == waits, (self.waits, waits)
        assert body == self.tx, [(j, x, y) for j, (x, y) in enumerate(zip(body, self.tx)) if x != y][:5]
        assert self.get(OBJ + 0x1B88) == p.count and self.f(0x1E3C) == 1.0
        assert self.f(0x1890) == p.unit and self.get(OBJ + 0x1340) == len(values)
        assert self.get(OBJ + 0x197C) == X and self.get(OBJ + 0x1980) == Y
        assert bool(self.get(OBJ + 0x19AC)) == any(q.overflow for _, q in values)
        for (a, q), x, y in zip(
            values, self.series(X, len(values)), self.series(Y, len(values)), strict=True
        ):
            assert a == x and q.values[0] == y, (q.index, a, x, q.values[0], y)
        return len(values)


def plans():
    rng = random.Random(660)
    for i in range(420):
        step = 1 if i % 2 else -1
        start = rng.randint(-750, 750) / 100
        end = start + step * rng.randint(1, 99) / 100
        amp = rng.choice(
            [
                0.001,
                0.0089,
                0.00891,
                0.01,
                0.044,
                0.0445,
                0.045,
                0.05,
                0.089,
                0.2,
                0.5,
                rng.uniform(0.001, 0.5),
            ]
        )
        hz = rng.choice([0.1, 0.999, 1, 1.001, 2, 5, 9.99, 10, 10.01, 30, 50, rng.uniform(0.1, 50)])
        yield ftacv(
            start,
            end,
            amp,
            hz,
            PERIODS[i % 7],
            TOTALS[i % 4],
            1 + (i // 2) % 2,
            decade=1 + i % 12,
            ratio=single(rng.choice([0.985, 1.0, 1.013])),
            calibration=single(rng.choice([0.98, 1.0, 1.02])),
            native_gap=True,
        )


def fixture(rng, n):
    return struct.pack(f"<{n}H", *[rng.randrange(65536) for _ in range(n)])


def verify(exe):
    vm = FourierHost(exe)
    rng = random.Random(102)
    full = partial = route = hits = gap = alerts = rejected = 0
    for i, p in enumerate(plans(), 1):
        cached = i % 3 == 1
        selector = int(i % 5 != 1)
        data = fixture(rng, rng.randint(2, 64))
        accepted = vm.compare(p, data, selector=selector, cached=cached, direction=i % 2)
        if not accepted:
            rejected += 1
            continue
        partial += accepted
        route += int(not selector)
        hits += int(cached)
        gap += int(p.band == 1)
        alerts += int(bool(vm.get(OBJ + 0x19AC)))
    for j, n in enumerate(TOTALS):
        p = ftacv(0.015, -0.625, 0.005, 0.1 if j == 0 else 50, PERIODS[-1 - j], n, 1 + j % 2)
        full += vm.compare(p, fixture(rng, n), cached=j % 2 == 1, direction=j % 2)
    print(
        f"FTACV prefixes={i - rejected} rejected={rejected} full={full} partial={partial} cached={hits} route={route} gap={gap} alerts={alerts}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
