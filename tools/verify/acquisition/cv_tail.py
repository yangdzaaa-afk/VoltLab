"""Replay a rejected fixed-range CV and its real queue snapshots in CHI 21.02.

This is a consumer-side audit. Queue depths describe observations, not the
instant a conversion left the firmware. Never repair or reclassify the VLT.
"""

import argparse
from pathlib import Path

import numpy as np
from unicorn.x86_const import UC_X86_REG_ESP

from voltlab.acquisition import trailer, we1_record
from voltlab.workflow import sessions

from .daily_native import forbid_serial
from .dummy import OBJ, X, Y
from .transport import HANDSHAKE
from .we1_range_native import ScanHost


class TailHost(ScanHost):
    def observe(self, em, addr, *args):
        if addr == HANDSHAKE and self.phase == 2:
            # Suppress the ordinary simulated 55/AA echo for this handshake
            # only. Both bytes must actually come from the recorded stream.
            self.phase = 3
            self.boundary = len(self.frames) - 1
            return
        super().observe(em, addr, *args)
        if addr == 0x7CC592 and self.payload and self.phase == -1:
            self.phase = 0
            self.reads = [0] * 6
            self.start = self.cursor
            self.rx += self.parts[0]

    def _windows(self, em, address, size, data):
        api = self.api[address]
        if 0 <= self.phase <= 5:
            if api == b"ReadFile":
                self.reads[self.phase] += 1
            elif api == b"WriteFile":
                sp = em.reg_read(UC_X86_REG_ESP)
                value = bytes(em.mem_read(self.get(sp + 8), 1))
                if self.phase <= 1:
                    assert value == b"\x1b"
                    assert self.cursor - self.start == len(self.raw)
                    assert self.get(OBJ + 0x1340) == self.plan.count
                elif self.phase in (3, 4):
                    assert value == (b"\x55" if self.phase == 3 else b"\xaa")
                else:
                    assert self.phase == 5 and self.cursor == len(self.rx)
                self.phase += 1
                if self.phase < 6:
                    self.rx += self.parts[self.phase]
        super()._windows(em, address, size, data)


def compare(exe, path):
    if not __debug__:
        raise RuntimeError("核对不能关闭断言")
    forbid_serial()
    [(title, (_, x, y, _))], _, state = sessions.load(path, single_input=True)
    trace = title.metadata["WE1 原始记录"]
    cfg, series, stop = (trace[k] for k in ("configuration", "series", "stop"))
    assert state == "incomplete" and cfg["method"] == "CV"
    assert trace["closed"] is True and trace["exit_sequence"] == "sent"
    plan, _, spec = we1_record.physical(
        "CV",
        cfg["reverse"],
        cfg["cp_segments"],
        trace["ratio"],
        trace["calibration"],
        profile=cfg["profile"],
    )
    assert spec.mode == 4 and series["request_hex"] == plan.request.hex()
    raw = b"".join(bytes.fromhex(r["raw_hex"]) for r in series["readings"])
    assert len(x) == len(y) == series["received"] == spec.length == plan.count
    assert len(raw) == plan.count * spec.size
    receipt = trailer.inspect(stop)
    assert receipt.marker and not receipt.interrupted and not receipt.missing and receipt.excess
    before = stop["before_esc"]
    mid, end = stop["after_esc"]
    assert 0 <= before <= mid == receipt.excess < end == len(receipt.tail)
    head, rest = bytes.fromhex(stop["replies"][0]), bytes.fromhex(stop["replies"][1])
    assert len(stop["replies"]) == 2 and head.endswith(b"\x55") and rest == b"\xaa"
    host = TailHost(exe)
    host.phase = -1
    tail = receipt.tail
    host.parts = (tail[:before], tail[before:mid], tail[mid:], b"", head, rest)
    host.a, host.lo, host.hi = plan.mv, plan.low_mv, plan.high_mv
    host.legs, host.up, host.rate = plan.segments, plan.up, plan.rate
    host.replay(
        plan,
        raw=raw,
        internal=False,
        zero=spec.adc_zero,
        gain=spec.adc_gain,
        check=bytes.fromhex(series["startup_raw_hex"]),
    )
    assert host.phase == 6 and host.cursor == len(host.rx)
    assert host.get(OBJ + 0x1340) == plan.count
    assert np.array_equal(x, host.series(X, plan.count)) and np.array_equal(y, host.series(Y, plan.count))
    assert host.reads == [len(raw), 0, 0, 0, mid + 1, len(tail) + len(head) + len(rest) - mid - 1]
    assert host.records[host.boundary - 1][0] == b"\x55\xaa" + plan.request
    assert host.records[host.boundary][1] == tail + head + rest
    assert [tx[2:] for tx, _ in host.records[host.boundary :]] == [packet for packet, _ in plan.finish]
    return dict(
        state=state,
        points=plan.count,
        adcBytes=len(raw),
        beforeESC=before,
        afterESC=mid,
        readsTo55=host.reads[4],
        readsToAA=host.reads[5],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("vlt", type=Path, nargs="+")
    args = parser.parse_args()
    for vlt in args.vlt:
        print(compare(args.exe, vlt))
