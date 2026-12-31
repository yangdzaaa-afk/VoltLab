"""Recheck the variable DNPV and single-reading BE VLTs in 21.02 memory, without USB."""

import argparse
import struct
from hashlib import sha256
from math import isclose
from pathlib import Path

from voltlab.acquisition.checks import be_history, electrolysis, pulse_scan
from voltlab.workflow.sessions import load

from .be_history import OBJ, InternalHost, X, Y
from .be_preparation import DualStage
from .daily_native import forbid_serial
from .pulse_scan import PulseHost


class Prefix(DualStage):
    """Supply only the recorded ADC prefix, including the pre-stage exit."""

    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 27:
            return super().observe(em, addr, *args)
        InternalHost.observe(self, em, addr, *args)
        main = self.get(OBJ + 0x1B98)
        assert self.cursor == len(self.rx) and main in (0, 1)
        s = self.series_trace
        observed = s if main else s["preparation"]
        spec = observed["spec"]
        assert self.records[-1][0][2:] == bytes.fromhex(observed["request_hex"])
        assert self.get(OBJ + 0x1B94) == spec["mode"] and self.f(0x1E3C) == spec["divider"]
        self.payload = bool(main)
        rows = s["readings" if main else "monitor"]
        self.rx += b"".join(bytes.fromhex(r["raw_hex"]) for r in rows)
        if not main:
            self.store = be_history.Storage(be_history.PRE, self.capacity)
            self.metrics = [self.store.feed(r["value"]).ratio for r in rows]


def first_charge(exe, items, state):
    [(name, (_, x, y, _)), (_, (_, t, i, _))] = items
    trace = name.metadata["WE1 原始记录"]
    h = Prefix(exe)
    h.series_trace = s = trace["series"]
    p = trace["configuration"]["profile"]
    assert state == "incomplete" and s["state"] == "review" and len(s["readings"]) == len(x) == 1
    assert p["auto"] == 1 and p["ratio_milli_pct"] == 0 and p["charge_pc"] > 0
    h.pre_mv, h.pre, h.interval, h.capacity = p["pre_mv"], p["pre_ms"] / 1000, p["ms"] / 1000, 2000
    h.timing = be_history.clock(h.interval, automatic=True)
    h.main_count, h.planned, h.pre_count = 1, p["count"], be_history.pre_count(h.pre)
    assert len(t) == len(s["monitor"]) == h.pre_count and list(i) == [r["value"] for r in s["monitor"]]
    h.threshold, h.measured, h.ratios, h.accesses = 0, None, [], set()
    h.em.mem_write(0xD915E8, struct.pack("<f", trace["ratio"]))
    main = electrolysis.continuous(p["mv"], p["ms"], p["count"], automatic=True, ratio=trace["ratio"])
    h.replay(main, zero=s["spec"]["adc_zero"], gain=s["spec"]["adc_gain"], internal=False, partial=True)
    assert h.halted == "end of recorded prefix" and h.cursor == len(h.rx) and h.get(OBJ + 0x1340) == 1
    assert h.measured[0] == name.source["残余电流 / A"][0]
    assert h.series(X, 1) == tuple(x) and h.series(Y + 4 * h.capacity, 1) == tuple(y)
    q = h.f(0x1814)
    assert h.series(Y, 1) == (q,) and q == s["endpoint"]["charge_C"] == name.source["接收累积电量 / C"][0]
    assert abs(q) >= p["charge_pc"] / 1e12 and s["endpoint"]["reasons"] == ["charge"]
    background = h.measured[0] * x[0]
    net = name.source["净电量 / C"][0]
    assert isclose(background, name.source["扣除电量 / C"][0])
    assert isclose(net, q - background) and isclose(q, y[0] * h.interval, rel_tol=1e-6)
    print(
        "21.02 BE prefix only",
        len(t),
        len(x),
        "mean A",
        y[0],
        "charge C",
        q,
        "background C",
        background,
        "net C",
        net,
    )


def dual(exe, items, settings, state):
    [(n, (_, x, y, _))] = items
    plan = pulse_scan.resolve(settings["plannedDeviceCheck"]["program"]["externalProgram"])
    assert state == "complete" and plan.method == "DNPV"
    raw = b"".join(
        struct.pack("<II", int(a), int(b))
        for a, b in zip(n.source["原码字节 1–4 / LE"], n.source["原码字节 5–8 / LE"], strict=True)
    )
    host = PulseHost(exe)
    check = bytes.fromhex(n.metadata["启动原码"])
    assert plan.request.hex() == n.metadata["外接主请求"]
    assert sha256(raw).hexdigest() == n.metadata["外接原码 SHA256"]
    count = host.verify(
        plan,
        internal=False,
        check=check,
        zero=n.metadata["ADC 零点 / V"],
        gain=n.metadata["ADC 增益"],
        raw=raw,
    )
    assert count == plan.count and tuple(x) == host.series(X, count) and tuple(y) == host.series(Y, count)
    print("21.02 DNPV points", count, "bytes", len(raw))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("核对工具依赖断言")
    forbid_serial()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("records", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.records:
        before = sha256(path.read_bytes()).hexdigest()
        items, settings, state = load(path)
        if items[0][0].technique == "BE":
            first_charge(args.exe, items, state)
        else:
            dual(args.exe, items, settings, state)
        assert before == sha256(path.read_bytes()).hexdigest()
        print("unchanged VLT", before)
