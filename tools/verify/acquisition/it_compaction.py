"""Memory-only CHI 21.02 probe for long i-t counts and host history compaction.

Only synthetic conversions enter the emulator. No serial connection, original
project, or device calibration is needed. The prefix probe compares the count
separately from every other command byte.
"""

import argparse
from pathlib import Path
from struct import unpack_from
from types import SimpleNamespace

from tools.verify.acquisition import it_history as hist
from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.dummy import ECHO, OBJ, Host
from voltlab.acquisition.checks import native_adc
from voltlab.acquisition.checks.common import RANGE, SENSITIVITY
from voltlab.acquisition.decoders.adc import ExtendedChannel, single
from voltlab.acquisition.ocpt_run import _packet


class FullHistory(hist.History):
    """Verify every conversion and every surviving display row on the host."""

    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 26:
            return super().observe(em, addr, *args)
        Host.observe(self, em, addr, *args)
        assert self.cursor == len(self.rx) and not self.payload
        t = self.program.timing
        n = self.get(OBJ + 0x1B88)
        width = self.get(OBJ + 0x1B94)
        divider = int(self.f(0x1E3C))
        assert (n, width, divider, self.f(0x15FC)) == (
            t.count,
            t.mode,
            t.low + 65536 * t.high,
            t.interval,
        )
        self.spec = ExtendedChannel(
            "i-t",
            width,
            n,
            10.0,
            self.f(0x1820),
            self.f(0x1828),
            single(9.8),
            t.interval,
            sensitivity=SENSITIVITY,
            positive="anodic",
            divider=divider,
        )
        self.begin = self.cursor
        self.raw = b"".join(
            (divider * (32760 + i % 40) + i % 137).to_bytes(width, "little") for i in range(n)
        )
        self.payload = True
        self.rx += self.raw

    def wide(self, n, ms):
        self.capacity, self.threshold = hist.INITIAL
        self.accesses = set()
        self.charge = 0.0
        self.trip = None
        self.program = p = native_adc.timed(5, ms, n, RANGE)
        plan = SimpleNamespace(
            method="i-t", range_code=RANGE, sensitivity=SENSITIVITY, mv=5, interval=ms / 1000, count=n
        )
        try:
            self.replay(plan, internal=False)
        finally:
            self.active = False

        assert not self.halted and self.payload and self.cursor == len(self.rx)
        commands = [x for x, _ in p.setup]
        commands.insert(17, _packet(2))
        commands += [p.request] + [x for x, _ in p.finish]
        assert self.records == [(ECHO + x, ECHO) for x in commands]
        assert self.cursor - self.begin - 2 * len(p.finish) == len(self.raw)
        assert self.tx == b"".join(
            tx + (b"\x1b\x1b" if i == 20 else b"") for i, (tx, _) in enumerate(self.records)
        )
        y, group, q = hist.retained(self.spec, self.raw, self.capacity)
        assert self.get(OBJ + 0x1340) == len(y)
        assert self.f(0x1814) == q, (self.f(0x1814), q)
        assert self.series(hist.X, len(y)) == tuple((i + 1) * group * ms / 1000 for i in range(len(y)))
        y0 = self.series(hist.Y, len(y))
        assert y0 == y, next((i, a, b) for i, (a, b) in enumerate(zip(y0, y)) if a != b)
        assert self.f(0x15FC) == ms * group / 1000
        return dict(points=n, bytes=len(self.raw), mode=self.spec.mode, rows=len(y), group=group)


class Prefix(FullHistory):
    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 26:
            return super().observe(em, addr, *args)
        Host.observe(self, em, addr, *args)
        assert self.cursor == len(self.rx) and not self.payload
        width = self.get(OBJ + 0x1B94)
        self.raw = (int(self.f(0x1E3C)) * 32780).to_bytes(width, "little") * 2
        self.payload = True
        self.rx += self.raw

    def compare(self, n, ms):
        self.capacity, self.threshold = hist.INITIAL
        self.accesses = set()
        self.charge = 0.0
        self.trip = None
        plan = SimpleNamespace(
            method="i-t", range_code=RANGE, sensitivity=SENSITIVITY, mv=5, interval=ms / 1000, count=n
        )
        try:
            self.replay(plan, internal=False, partial=True)
        finally:
            self.active = False
        assert self.halted == "end of recorded prefix" and self.get(OBJ + 0x1340) == 2
        p = native_adc.timed(5, ms, n, RANGE)
        storage = native_adc.timed_storage(p.timing, n * ms / 1000).get("timedStorage", {})
        host_count = storage.get("hostRequestPoints", n)
        body = self.records[20][0][2:]
        assert len(body) == len(p.request)
        assert unpack_from("<I", body, 34)[0] == self.get(OBJ + 0x1B88) == host_count
        assert unpack_from("<I", p.request, 34)[0] == n
        assert body[:34] + body[38:] == p.request[:34] + p.request[38:]
        assert self.get(OBJ + 0x1B94) == p.timing.mode
        return n - host_count


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument(
        "--full", action="store_true", help="Decode full streams across compaction boundaries"
    )
    args = parser.parse_args()
    forbid_serial()
    if args.full:
        history = FullHistory(args.exe)
        for n, ms in ((262144, 250), (524288, 125)):
            print(history.wide(n, ms), flush=True)
    else:
        host = Prefix(args.exe)
        checks = []
        for ms in (
            11,
            12,
            17,
            20,
            25,
            33,
            64,
            99,
            100,
            101,
            117,
            120,
            121,
            125,
            130,
            140,
            150,
            200,
            250,
            271,
            300,
            333,
            500,
            750,
            999,
            1000,
            1234,
            1900,
            2000,
            2517,
            10000,
            50000,
        ):
            for n in sorted({60001, 256000, 256001, 262121, 864000, min(5000000, 500000000 // ms)}):
                if n * ms <= 500000000:
                    checks.append(host.compare(n, ms))
        assert set(checks) == {0, 1}
        print("Original request prefixes", len(checks), "single-cycle differences", sum(checks))


if __name__ == "__main__":
    main()
