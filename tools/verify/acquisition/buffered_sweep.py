"""21.02 slot 13 mode 1. Synthetic words and cancellation in memory only."""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EIP

from tests.desktop.test_sample_scan import scan
from voltlab.experiments.buffered_sweep import decode

from .daily_native import forbid_serial
from .dummy import OBJ, X, Y
from .ocpt import HANDSHAKE
from .sample_sweep import Receiver, compare
from .transport import STOP


class BufferedHost(Receiver):
    fault = None

    waiting = False

    def __init__(self, exe):
        super().__init__(exe)
        # Same MessageBeep stub as TurnReceiver. Only skip the UI text for
        # "Overflow!", leaving the flag write, conversion and loop intact.
        self.put(0xBF8730, self.ui + 0x300)
        self.stub(self.ui + 0x300, 1)
        self.em.hook_add(UC_HOOK_CODE, self.overflow, begin=0x716D21, end=0x716D21)

    def overflow(self, em, *_):
        self.alerts.append(self.cursor - self.start)
        em.reg_write(UC_X86_REG_EIP, 0x716D79)

    def _windows(self, em, address, *args):
        if self.waiting:
            api = self.api[address]
            if api == b"ClearCommError":
                self.polls += 1
                assert self.polls <= 8 and self.cursor == self.start
                assert not self.get(OBJ + 0x1340) and bytes(self.tx) == self.launched
                if self.polls == 6:
                    self.waiting = False
                    if self.fault[0] == "waiting-stop":
                        self.put(STOP, 1)
                    else:
                        self.rx += self.raw
            else:
                assert api in (b"Sleep", b"GetTickCount"), api
        super()._windows(em, address, *args)

    def observe(self, em, addr, *args):
        if addr == HANDSHAKE and self.payload and self.cursor < len(self.rx):
            self.halted = "unread before exit"
            em.emu_stop()
            return
        super().observe(em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 13:
            return
        self.launch = len(self.records)
        self.start, self.alerts = self.cursor, []
        if self.fault is None:
            return
        kind, cut = self.fault
        if kind in ("waiting-stop", "upload", "overload"):
            self.partial = False
            self.polls, self.waiting, self.launched = 0, True, bytes(self.tx)
            self.rx = self.rx[: self.start]
            if kind == "overload":
                self.raw = bytes.fromhex("0000ffff") + self.raw[4:]
            return
        self.cancel_at = self.cursor + cut
        if not cut:
            self.put(STOP, 1)
        if kind == "error":
            self.error_at = self.cancel_at
        elif kind == "silent":
            self.rx = self.rx[: self.cancel_at]
            self.partial = False

    def readback(self, row, data):
        coeff = dict(zero=self.f(0x1820), gain=self.f(0x1828), ratio=self.ratio)
        return decode(
            row,
            coeff,
            self.records[self.launch - 1][0][2:],
            data,
            exit_frames=self.records[self.launch :],
        )


def interruptions(h, row):
    normal = h.records.copy()
    prefix = b"".join(tx for tx, _ in normal[: h.launch])
    ending = b"".join(tx for tx, _ in normal[h.launch :])
    for kind, cut in (("silent", 0), ("silent", 8), ("silent", 7), ("error", 7), ("queued", 7)):
        h.fault = kind, cut
        h.replay(h.plan, internal=False, partial=True, check=h.check)
        received = cut + int(kind == "queued")
        assert h.get(OBJ + 0x1340) == received // 2
        result = h.readback(row, h.raw[:received])
        assert result.state == "partial" and len(result.points) == received // 2
        assert result.remainder == h.raw[received // 2 * 2 : received]
        if kind == "silent" and not cut % 2:
            assert not h.halted and h.records == normal and result.exit_frames_match
            assert h.tx == prefix + b"\x1b\x1b" + ending
            assert [ms for n, ms in h.waits if n == h.launch] == [100] * 3
        else:
            assert not result.exit_frames_match
            if kind == "queued":
                assert h.tx == prefix + b"\x1b\x1b" and h.halted == "unread before exit"
            else:
                assert h.tx == prefix
                assert h.halted == ("read-error-limit" if kind == "error" else "queue-poll-limit")
    for kind in ("waiting-stop", "upload", "overload"):
        h.fault = kind, 0
        h.replay(h.plan, internal=False, partial=True, check=h.check)
        assert not h.halted and h.polls == 6 and h.cursor == len(h.rx) and h.records == normal
        waits = [ms for n, ms in h.waits if n == h.launch]
        if kind == "waiting-stop":
            assert not h.get(OBJ + 0x1340) and h.tx == prefix + bytes([27, 27]) + ending
            assert waits == [1] * 6 + [100] * 3
        else:
            assert h.tx == prefix + ending and waits == [1] * 5
            result = h.readback(row, h.raw)
            assert len(result.points) == h.get(OBJ + 0x1340) == len(h.raw) // 2
            assert tuple(p.value for p in result.points) == tuple(h.series(Y, len(result.points)))
            assert result.overloads == ((1, 2) if kind == "overload" else ())
            assert h.alerts == [2 * n for n in result.overloads]
            assert bool(h.get(OBJ + 0x19AC)) == bool(result.overloads)
    h.fault = None


def verify(exe):
    if not __debug__:
        raise RuntimeError("需要启用断言")
    forbid_serial()
    h = BufferedHost(exe)
    runs = points = 0
    rates = (
        3000.7,
        6000.01,
        12500,
        15000.002,
        24999,
        25000,
        25099,
        25100,
        30000,
        50115.277,
        50115.28,
        70000,
        99999,
        100000,
        100000.1,
        100230.55,
        100230.56,
        123456,
        200000,
        333334,
        480000,
        500000,
    )
    for tech in ("cv", "lsv"):
        for i, rate in enumerate(rates):
            for sign in (-1, 1):
                step = (1, 2, 4, 5, 8)[i] if i < 5 else (1, 2, 5, 10, 64)[i % 5]
                row = scan(tech)
                f = row["fields"]
                f.update(v=str(rate), si=str(step), sens=f"1e-{1 + i % 12}")
                if tech == "cv":
                    f.update(
                        pn="p" if sign > 0 else "n",
                        cl=str(1 + i % 4),
                        eh=str((250 + 16 * step) / 1000),
                        el=str((250 - 18 * step) / 1000),
                        endE=str((250 + sign * (-1) ** (i % 4) * 4 * step) / 1000),
                    )
                else:
                    f.update(ef=str((250 + sign * 16 * step) / 1000))
                if i >= 6 and sign < 0 and i % 2:
                    f.update(si="50")
                    if tech == "cv":
                        f.update(eh="3.55", el="-3.05", endE=".45")
                    else:
                        f.update(ei="3.55", ef="-3.05")
                n, size = compare(h, row, buffered=True)
                result = h.readback(row, h.raw)
                assert size == 2 * n and result.exit_frames_match and result.state == "payload"
                assert result.potentials == tuple(h.series(X, n))
                assert tuple(p.value for p in result.points) == tuple(h.series(Y, n))
                assert result.points[-1].charge == h.f(0x1814)
                assert abs(result.interval_s * h.f(0x15E8) / h.f(0x15FC) - 1) < 1e-6
                runs += 1
                points += n
        interruptions(h, row)
        for rate in (58999, 59000):
            row = scan(tech)
            row["fields"].update(v=str(rate), sens="1e-8")
            n, _ = compare(h, row, buffered=True)
            points += n
            runs += 1
    row = scan("cv")
    row["ref"]["offset"] = "0"
    row["fields"].update(ei="0", el="0", eh="1.024", cl="64", si="1", v="50000")
    n, size = compare(h, row, buffered=True)
    assert n == 65536 and size == 131072
    points += n
    runs += 1
    return runs, points, 2 * points, 16


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("21.02 CV/LSV runs, points, bytes, stop/delay/overload cases", verify(parser.parse_args().exe))
