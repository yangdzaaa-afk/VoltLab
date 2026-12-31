"""Offline 21.02 PSA comparison, from the method flags to both data phases."""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from voltlab.acquisition.checks import stripping as ps
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.ocpt_run import _packet
from voltlab.formats.chi_archive import NUMBER

from .chronopotentiometry import TaggedHost
from .current_ramp import calibration
from .dummy import ECHO, FRAME, OBJ, SOURCE, VIEW, Host, X, Y


class StrippingHost(TaggedHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x755F40, 0x756E80)
        for lo, hi in ((0x4FB6D8, 0x4FB707), (0x4E6F97, 0x4E6FBB), (0x4E75B0, 0x4E75E6)):
            self.load(lo, hi)
        self.em.hook_add(UC_HOOK_CODE, self.deposited, begin=0x70AE6C, end=0x70AE6C)

    def settings_boundary(self):
        p = self.plan
        self.selector(self.internal)
        self.put(VIEW + 0x800610, 0)
        self.put(VIEW + 0x800614, 0)
        self.put(VIEW + 0x800868, NUMBER[p.method])
        self.put(FRAME - 0xC0, VIEW)
        self.run(0x4FB6D8, end=0x4FB707)
        self.put(FRAME - 0x6630, VIEW)
        self.em.mem_write(VIEW + 0x800BBC, struct.pack("<3f", p.dep, 0, p.duration))
        self.run(0x4E6F97, end=0x4E6FBB)
        self.run(0x4E75B0, end=0x4E75E6)
        for off in (0xF48, 0xF4C, 0x1680, 0x1688):
            self.put(OBJ + off, self.get(SOURCE + off))
        assert self.get(OBJ + 0xF48) == self.get(OBJ + 0xF4C) == 1
        assert self.f(0x1680) == p.dep and self.f(0x1688) == p.duration
        self.floats(
            {
                0x1608: 0.0001,
                0x15CC: 0.0,
                0x1610: p.quiet,
                0x1690: p.ma / 1000,
                0x15D8: p.end,
                0x1604: p.sample_us / 1e6,
            }
        )
        for off, val in {
            0xF68: 0,
            0x12FC: 3,
            0xF18: int(p.positive != "anodic"),
            0x1348: self.capacity,
        }.items():
            self.put(OBJ + off, val)
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def poll_word(self, i):
        return struct.pack("<I", (32730 + i * 11) * 9999 + i)

    def observe(self, em, addr, *args):
        Host.observe(self, em, addr, *args)
        if addr != 0x7CC592:
            return
        slot = self.frames[-1][0]
        if slot == 7:
            # The emulated clock may deliver more than 50 slot-7 reads
            # during an ordinary two-second deposition. Still bound the
            # loop by the requested time and the synthetic ADC range.
            assert not self.payload and self.cursor == len(self.rx)
            assert len(self.monitor) < min(2048, int(self.plan.duration * 1000) + 1)
            i = len(self.monitor)
            data = self.poll_word(i)
            self.monitor.append(data)
            self.rx += data
        if slot == 28:
            assert not self.payload and self.cursor == len(self.rx)
            self.payload = True
            self.rx += self.raw
            assert self.f(0x15FC) == self.plan.timing.interval
            assert (self.f(0x18A0), self.f(0x1820), self.f(0x1828)) == (
                self.coeff["span"],
                self.coeff["zero"],
                self.coeff["gain"],
            )

    def deposited(self, em, addr, *_):
        frame = em.reg_read(UC_X86_REG_EBP)
        elapsed = self.get(frame - 0x10) - self.get(frame - 0x20)
        current = struct.unpack("<f", em.mem_read(frame - 4, 4))[0]
        self.values.append((elapsed, current, self.f(0x1814)))
        assert self.get(OBJ + 0x1340) == 0

    def compare(self, p, raw, selector=1, *, capacity=4000, voltage=None, current=None):
        self.coeff = c = voltage or dict(calibration(p), hold_gain=single(1.02564))
        out = p.decode(raw, c, capacity=capacity)
        self.capacity = capacity
        self.plan = p
        self.internal = selector
        self.partial = not out.complete
        self.payload = False
        self.monitor = []
        self.values = []
        self.init(method=NUMBER[p.method], raw=raw)
        assert self.halted == ("end of recorded prefix" if self.partial else "")
        assert self.payload and self.cursor == len(self.rx)
        monitor = p.monitor(
            zip((v[0] for v in self.values), self.monitor, strict=True),
            current or dict(channel=1, span=10.0, zero=single(0.007), gain=single(0.993)),
        )
        for row, (ms, i, q) in zip(monitor, self.values, strict=True):
            assert (row.elapsed_ms, row.current, row.native_charge) == (ms, i, q), (row, i, q)
        expected = [*p.setup(c, len(monitor)), (p.request(c), 0)]
        inserted = not selector and p.depositing
        if inserted:
            expected.insert(16, (_packet(2), 17))
        cut = len(expected)
        if out.complete:
            expected.extend(p.finish)
        waits = []
        for j, (tx, delay) in enumerate(expected, 1):
            k = int.from_bytes(tx[:2], "little")
            if delay:
                waits.append((j, delay))
            if inserted and j in (16, 17):
                waits.append((j, 1))
            if j < cut and k == 9 and j > 5:
                waits.append((j, 5))
            if j < cut and expected[j][0][:2] == b"\x07\x00":
                waits.append((j, 1))
            if p.quiet and j < cut and k in (5, 84) and expected[j][0] == _packet(6, 1, 0, 1):
                waits.extend([(j, 1)] * ((int(p.quiet * 1000) + 1) // 2))
        body = b"".join(ECHO + tx for tx, _ in expected)
        for j, ((tx, echo), (packet, _)) in enumerate(zip(self.records, expected, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (
                j,
                [(k, a, b) for k, (a, b) in enumerate(zip(tx[2:], packet, strict=True)) if a != b],
            )
        assert self.waits == waits and self.tx == body, (self.waits, waits)
        assert not any(s == 12 for s, _ in self.frames)
        n = len(out.voltage.points)
        assert self.get(OBJ + 0x1340) == n, (self.get(OBJ + 0x1340), n)
        assert self.f(0x15FC) == p.timing.interval * out.voltage.factor
        for (t, v), x, y in zip(out.voltage.points, self.series(X, n), self.series(Y, n), strict=True):
            assert (t, v) == (x, y), (t, v, x, y)
        return len(out.points), len(monitor)


def sample(p, n):
    t = p.timing
    out = []
    for i in range(n):
        raw = (32705 + i * 23 % 127) * t.low + i % t.low
        tag = int(p.dep < p.end)
        out.append(
            (bytes([tag, 99]) if t.mode == 1 else bytes([tag])) + raw.to_bytes(max(2, t.mode), "little")
        )
    return b"".join(out) + b"\x63"


def trials():
    currents = (
        0,
        1e-8,
        1.1e-8,
        1e-7,
        1e-6,
        1e-5,
        0.0001,
        0.001,
        0.005,
        0.01,
        0.1,
        1.0,
        10.0,
        20.0,
        20.01,
        100.0,
        320.0,
    )
    for us in (
        100,
        250,
        333,
        334,
        350,
        500,
        810,
        811,
        900,
        1000,
        3000,
        10000,
        50000,
        200000,
        1000000,
        30000000,
        50000000,
    ):
        for j, e in enumerate((0.05, 0.095, 0.11, 0.22, 0.5, 0.95, 1.0, 2.2, 3.2767, 3.2768, 5.0, 10.0)):
            for k, (duration, quiet) in enumerate(((0, 0), (0.01, 0.01), (0.1, 0), (0.2, 0.017))):
                start = e if (j + k) % 2 else -e
                yield ps.psa(
                    start,
                    -start * 0.75,
                    currents[(j + 3 * k + us % 11) % len(currents)],
                    duration,
                    quiet,
                    us,
                    positive="cathodic" if (k + j) % 3 else "anodic",
                )


def verify(exe):
    host = StrippingHost(exe)
    n = full = dep = prefix = controls = compressed = 0
    for p in trials():
        data = sample(p, 13 + n % 20)
        size = p.channel(calibration(p)).size
        try:
            count, reads = host.compare(p, data)
            full += count
            dep += reads
            if n % 5 == 0:
                host.compare(p, data, selector=0)
                controls += 1
            prefix += host.compare(p, data[: size * (n % 13)])[0]
            if n % 7 == 0:
                host.compare(p, data, capacity=8)
                compressed += 1
        except Exception:
            print(n, p.dep, p.end, p.ma, p.duration, p.quiet, p.sample_us, p.positive)
            raise
        n += 1
    return n, full, dep, prefix, controls, compressed


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "PSA %d 组，溶出 %d 点，沉积 %d 点，截断 %d 点，选择对照 %d 组，抽点 %d 组。未连接仪器。"
        % verify(parser.parse_args().exe)
    )
