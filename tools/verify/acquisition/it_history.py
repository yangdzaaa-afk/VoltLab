"""Replay 21.02 i-t from settings through the native receive and termination loops.

In-memory execution with synthetic five-byte words only. No port, firmware or
native GUI. The displayed history can shrink independently of the ADC count.
"""

import argparse
import json
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_EIP

from tools.verify.acquisition.dummy import ECHO, OBJ, Host, InternalHost
from voltlab.acquisition.checks.common import RANGE, SENSITIVITY, _finish
from voltlab.acquisition.decoders.adc import Channel, single
from voltlab.data import TraceName
from voltlab.experiments.long_it_evidence import OBSERVED
from voltlab.workflow import sessions
from voltlab.workflow.storage.channels import describe_items, encode, iter_blocks

# The small fixture's original pointers are just 4096 points apart. Reserve
# nonoverlapping arrays big enough for the real constructor's 256000 rows.
X, Y = 0x3500000, 0x3700000
INITIAL = (256000, 262120)
SMALL = (4000, 60000)


def retained(spec, raw, capacity):
    """Rebuild host buffer compaction while integrating *every* actual conversion."""
    if capacity < 2 or capacity % 2 or spec.size not in (4, 5) or len(raw) % spec.size:
        raise ValueError("Need an even capacity and whole stream words")
    charge, total, group = 0.0, 0.0, 1
    out = []
    width = spec.size
    for n in range(1, len(raw) // width + 1):
        point = spec.sample(raw[width * (n - 1) : width * n], n, charge)
        charge = point.charge
        total = single(total + point.value)
        if n % group == 0:
            out.append(single(total / group))
            total = 0.0
            if len(out) == capacity:
                # 0x734AE9. Old history keeps the second member of each
                # pair. Only subsequent samples use the doubled mean width.
                out = out[1::2]
                group *= 2
    return tuple(out), group, charge


def replay_record(spec, raw, *, interrupted=False):
    """Persist every conversion, including a cutoff word omitted from the native count."""
    if not raw or len(raw) % 5 or spec.size != 5:
        raise ValueError("Need complete five-byte words")
    n = len(raw) // 5
    x = np.arange(1, n + 1, dtype=float) * spec.interval
    y, code, q = np.empty((3, n))
    charge = 0.0
    for i in range(n):
        block = raw[i * 5 : i * 5 + 5]
        sample = spec.sample(block, i + 1, charge)
        charge = sample.charge
        # point.adc has already been rounded by native binary32 arithmetic.
        # A 40-bit raw code is exact as a float64 but not as a float32.
        y[i], code[i], q[i] = sample.value, int.from_bytes(block, "little"), charge
    label = TraceName("Simulated i-t mode 5")
    label.technique = "i-t"
    label.source = {"ADC raw / LE": code, "Q / C": q}
    items = [(label, ("t", x, y, None))]
    with TemporaryDirectory(prefix="voltlab-mode5-") as folder:
        path = Path(folder) / "test.vlt"
        meta = describe_items(items, planned=spec.length if interrupted else n)
        with closing(sessions.Recorder(path, meta, encode(dict(mode="raw")), "replay")) as writer:
            for at in range(0, n, 4096):
                end = min(at + 4096, n)
                writer.write(
                    iter_blocks(items, [at], [end]),
                    state="complete" if end == n and not interrupted else None,
                )
        saved, _, state = sessions.load(path)
        assert state == ("incomplete" if interrupted else "complete")
        ((title, (kind, t, current, _)),) = saved
        assert kind == "t" and np.array_equal(t, x) and np.array_equal(current, y)
        assert np.array_equal(title.source["Q / C"], q)
        codes = title.source["ADC raw / LE"]
        assert np.array_equal(codes, code)
        assert b"".join(int(c).to_bytes(5, "little") for c in codes) == raw
    return n


class History(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.map_pages(0, 4096)  # emulated x86 exception-chain head at FS:[0]
        # Restore the real value-filter routine stubbed by the short OCPT
        # fixture, including the two ESC writes and its non-dialog branch.
        self.load(0x70C840, 0x70CB60)
        for ptr in (X, Y):
            self.map_pages(ptr, ptr + 0x100000)
        self.em.hook_add(UC_HOOK_CODE, self.cutoff, begin=0x70CA24, end=0x70CA24)
        self.em.hook_add(UC_HOOK_MEM_READ, self.capacity_read, begin=OBJ + 0x1348, end=OBJ + 0x134F)
        self.active = False

    def capacity_read(self, em, access, address, size, value, data):
        if self.active:
            self.accesses.add((address - OBJ, em.reg_read(UC_X86_REG_EIP)))

    def run(self, entry, *args, **kw):
        if entry == 0x702570:
            kw["limit"] = 600_000_000
        result = super().run(entry, *args, **kw)
        if entry == 0x54C670:
            # Observe this *before* ocpt_run.Host.init writes test capacities.
            self.initial = (self.get(OBJ + 0x1348), self.get(OBJ + 0x134C))
            assert self.initial == INITIAL
        return result

    def settings_boundary(self):
        super().settings_boundary()
        assert (self.get(OBJ + 0x1348), self.get(OBJ + 0x134C)) == SMALL
        self.put(OBJ + 0x1348, self.capacity)
        self.put(OBJ + 0x134C, self.threshold)
        self.put(OBJ + 0x197C, X)
        self.put(OBJ + 0x1980, Y)
        self.put(0xE17614, 1)  # skip Windows notification on a reached limit
        self.put(OBJ + 0x13AC, 4 if self.charge else 0)
        self.floats({0x17F8: self.charge})
        self.active = True

    def cutoff(self, em, *_):
        assert self.charge and self.payload and self.trip is None
        self.trip = self.cursor - self.begin
        assert self.trip % 5 == 0
        # Once the host reaches its stop routine no further synthetic data
        # is offered. This does not simulate any hardware stop tail.
        self.rx = self.rx[: self.cursor]

    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 26:
            return super().observe(em, addr, *args)
        # Bypass only the short fixture's n<=3000 synthetic input generator.
        Host.observe(self, em, addr, *args)
        assert not self.payload and self.cursor == len(self.rx)
        self.begin = self.cursor
        count, _, _, _, divider, digest = OBSERVED[self.dt]
        assert self.get(OBJ + 0x1B88) == count and self.get(OBJ + 0x1B94) == 5
        assert self.f(0x1E3C) == divider and self.f(0x15FC) == self.dt
        assert sha256(self.records[-1][0][2:]).hexdigest() == digest
        self.spec = Channel(
            "i-t",
            5,
            count,
            10.0,
            self.f(0x1820),
            self.f(0x1828),
            single(9.8),
            self.dt,
            sensitivity=SENSITIVITY,
            positive="anodic",
            divider=divider,
        )
        self.raw = b"".join(
            (divider * (32760 + i % 30 + self.offset) + i).to_bytes(5, "little")
            for i in range(self.limit)
        )
        self.payload = True
        self.rx += self.raw

    def verify_run(self, dt, fields=INITIAL, *, prefix=None, charge=0.0, offset=0):
        count = OBSERVED[dt][0]
        self.dt = dt
        self.capacity, self.threshold = fields
        self.accesses = set()
        self.charge = single(charge)
        self.offset = offset
        self.trip = None
        self.limit = count if prefix is None else prefix
        assert 0 < self.limit <= count and self.capacity <= INITIAL[0]
        plan = SimpleNamespace(
            method="i-t", range_code=RANGE, sensitivity=SENSITIVITY, mv=5, interval=dt, count=count
        )
        try:
            self.replay(plan, internal=False, partial=self.limit < count)
        finally:
            self.active = False
        assert self.cursor == len(self.rx) and self.payload
        assert [i for i, (slot, _) in enumerate(self.frames) if slot == 2] == [17]
        assert self.records[17] == (ECHO + bytes.fromhex("02000000"), ECHO)
        assert self.frames[20][0] == 26 and all(echo == ECHO for _, echo in self.records)
        assert all(address != 0x134C for address, _ in self.accesses)
        assert self.get(OBJ + 0x19A8) == int(self.trip is not None)
        if self.partial and self.trip is None:
            assert self.halted == "end of recorded prefix" and len(self.records) == 21
            assert self.cursor - self.begin == len(self.raw)
        else:
            assert not self.halted
            assert self.records[21:] == [(ECHO + p, ECHO) for p, _ in _finish()]
            assert self.tx == b"".join(
                tx + (b"\x1b\x1b" if i == 20 else b"") for i, (tx, _) in enumerate(self.records)
            )
            assert self.cursor - self.begin - 2 * len(_finish()) == (self.trip or len(self.raw))
        data = self.raw[: self.trip]
        y, group, q = retained(self.spec, data, self.capacity)
        used = len(data) // 5
        assert q == self.f(0x1814), (q, self.f(0x1814))
        # At cutoff the host already wrote X/Y for the triggering window
        # but branched out before incrementing the visible counter.
        rows = self.get(OBJ + 0x1340)
        assert rows + int(self.trip is not None) == len(y), (rows, len(y), used)
        assert self.series(X, len(y)) == tuple((i + 1) * group * dt for i in range(len(y)))
        assert self.series(Y, len(y)) == y
        assert self.f(0x15FC) == dt * group
        if self.trip:
            charges = []
            current = 0.0
            for i in range(used):
                current = self.spec.sample(data[5 * i : 5 * i + 5], i + 1, current).charge
                charges.append(abs(current))
            assert charges[-1] >= self.charge and max(charges[:-1], default=0) < self.charge
        return dict(
            dt=dt,
            fields=list(fields),
            payloadBytes=len(data),
            conversions=used,
            rows=rows,
            group=group,
            chargeC=q,
            tripC=self.charge,
            thresholdReads=sum(address == 0x134C for address, _ in self.accesses),
            replayRows=replay_record(self.spec, data, interrupted=self.partial and self.trip is None),
            termination="charge" if self.trip else "prefix" if self.partial else "duration",
            rawSha256=sha256(data).hexdigest(),
        )


def verify(exe):
    host = History(exe)
    for dt in (10, 2, 1, 0.5):
        yield host.verify_run(dt)
    yield host.verify_run(1, SMALL)
    for n in (15, 16, 17, 31, 32, 33, 36):
        yield host.verify_run(1, (16, 60000), prefix=n)
    for offset in (0, 64):
        exact = abs(host.verify_run(1, prefix=6, offset=offset)["chargeC"])
        for threshold in (exact, single(exact * 1.01)):
            result = host.verify_run(1, prefix=20, charge=threshold, offset=offset)
            assert result["conversions"] == (6 if threshold == exact else 7)
            yield result


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    for row in verify(parser.parse_args().exe):
        print(json.dumps(row), flush=True)
