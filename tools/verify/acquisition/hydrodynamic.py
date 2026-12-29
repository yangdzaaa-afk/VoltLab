"""Emulated HMV timing, speed table, request, status and receive checks, no device I/O."""

import argparse
import math
import random
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from voltlab.acquisition.checks.hydrodynamic import hmv
from voltlab.acquisition.decoders.adc import single
from voltlab.formats.chi_archive import NUMBER

from .dummy import ECHO, FRAME, OBJ, Host, InternalHost, X, Y


class HydrodynamicHost(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x7316F0, 0x731E58)
        for x, data in ((0xBA3EC0, "dd442404d9fec3"), (0xBA4004, "dd442404d9fac3")):
            self.map_pages(x, x + 8)
            self.em.mem_write(x, bytes.fromhex(data))
        # The overflow event normally plays a sound.
        self.put(self.get(0x731BD2), self.ui + 0x222)
        self.stub(self.ui + 0x222, 1)
        self.em.hook_add(UC_HOOK_CODE, self.control, begin=0x431670, end=0x431670)

    def control(self, em, *_):
        if self.cursor == len(self.rx) and self.frames[-1][0] == 50:
            assert not self.ack
            self.ack = True
            self.rx += bytes([self.response])

    def settings_boundary(self):
        p = self.plan
        self.selector(self.internal)
        self.put(OBJ + 0xF98, int(self.connection))
        index, sensitivity = self.range_pair(p.sensitivity)
        assert index + 1 == p.decade and sensitivity == p.sensitivity
        self.floats(
            {
                0x1608: sensitivity,
                0x15CC: p.start,
                0x15D8: p.end,
                0x15EC: abs(p.increment),
                0x168C: p.rpm,
                0x1628: p.modulation,
                0x162C: p.frequency,
                0x15F4: p.cycles,
            }
        )
        for off, value in {0xF68: 0, 0x12FC: index, 0xF18: int(p.positive == "cathodic")}.items():
            self.put(OBJ + off, value)
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr == 0x7CC592 and self.frames[-1][0] == 51:
            assert self.ack and not self.payload and self.cursor == len(self.rx)
            self.payload = True
            self.rx += self.raw

    def compare(self, p, raw, selector=1, response=0, *, connection=True, zero=0.0, gain=1.0, check=None):
        self.connection = connection
        values = p.decode(raw)
        self.partial = len(values) < p.count
        self.ack = self.payload = False
        self.internal = selector
        self.response = response
        self.plan = p
        self.check = (
            check if check is not None else int(50000 * 32768 * (1 - p.start / 10)).to_bytes(4, "little")
        )
        self.em.mem_write(0xD915E8, struct.pack("<f", p.ratio))
        self.init(method=NUMBER[p.method], raw=raw, zero=zero, gain=gain)
        assert self.halted == ("end of recorded prefix" if self.partial else ""), self.halted
        assert self.ack and self.payload and self.cursor == len(self.rx)
        expected = [*p.setup, (p.request, 0)]
        if not selector:
            expected.insert(18, (struct.pack("<HH", 2, 0), 17))
        if not connection:
            assert expected[12][0][:2] == b"\x0c\0"
            del expected[12]
        table_at = 18 if connection else 17
        if not self.partial:
            expected.extend(p.finish)
        waits = []
        body = bytearray()
        for n, ((tx, echo), (packet, delay)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (n, tx.hex(), packet.hex())
            body.extend(tx)
            if delay:
                waits.append((n, delay))
            if n == table_at:
                body.extend(p.table)
            if not selector and n in (table_at, table_at + 1):
                waits.append((n, 1))
        assert self.waits == waits, (self.waits, waits)
        assert body == self.tx, [(j, x, y) for j, (x, y) in enumerate(zip(body, self.tx)) if x != y][:5]
        assert self.get(OBJ + 0x1B88) == p.count and self.f(0x1E3C) == p.divider
        assert self.get(OBJ + 0x1340) == len(values)
        assert bool(self.get(OBJ + 0x19AC)) == any(q.overflow for _, q in values)
        for (a, q), x, y in zip(
            values, self.series(X, len(values)), self.series(Y, len(values)), strict=True
        ):
            assert a == x and q.values[0] == y, (a, x, q.values[0], y)
        return len(values)


def plans():
    yield hmv(0.015, 0.055, 0.005, 1600, 100, 2, 1)
    yield hmv(0.05, 0.0000001, 0.005, 0, 0, 1, 10)
    yield hmv(0, 0.0499998, 0.005, 2500, 2500, 5, 1)
    rng = random.Random(660)
    for j in range(384):
        step = rng.randint(1, 20) / 1000
        start = rng.randint(-850, 850) / 100
        end = start + (1 if j % 2 else -1) * step * (
            rng.randint(10, 60) + rng.choice([0, 0.001, -0.0001, 0.51])
        )
        amp = rng.randint(0, 1500)
        rpm = rng.randint(amp, math.floor((100 - math.sqrt(amp)) ** 2))
        hz = rng.choice([1, 1.25, 2, 2.5, 3, 4, 4.75, 5, rng.uniform(1, 5)])
        yield hmv(
            start,
            end,
            step,
            rpm,
            amp,
            hz,
            rng.randint(1, 10),
            decade=j % 12 + 1,
            positive="anodic" if (j // 2) % 2 else "cathodic",
            ratio=single(rng.choice([0.985, 0.999, 1.0, 1.013])),
        )


def verify(exe):
    vm = HydrodynamicHost(exe)
    rng = random.Random(660)
    full = partial = other = alerts = 0
    for i, p in enumerate(plans(), 1):
        data = bytearray()
        for j in range(p.count):
            for _ in range(2):
                data.extend(rng.randrange(65535 * p.divider).to_bytes(5, "little"))
            data.append(rng.choice([1, 128, 255]) if i % 3 == 0 and j == p.count // 2 else 0)
        raw = bytes(data)
        full += vm.compare(p, raw, response=i % 256)
        alerts += int(bool(vm.get(OBJ + 0x19AC)))
        partial += vm.compare(p, raw[: 11 * rng.randint(1, p.count - 1)])
        if i % 4 == 1:
            vm.compare(p, raw, 0)
            other += 1
    print(
        f"HMV cases={i} full={full} partial={partial} route={other} flags={alerts} table_words={i * 200}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
