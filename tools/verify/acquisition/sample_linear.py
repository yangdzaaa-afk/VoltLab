"""Compare physical SCV/Tafel commands and values with the offline 21.02 host."""

import argparse
from decimal import Decimal
from pathlib import Path
from struct import unpack
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EBP

from voltlab.acquisition.checks import linear_adc, quiet
from voltlab.acquisition.decoders.adc import range_value, single
from voltlab.experiments import sample_linear, sample_route
from voltlab.experiments.methods import FIELDS, METHODS

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, InternalHost, X, Y
from .sample_quiet import WithQuiet
from .we1_range_native import TimedHost


class Host(WithQuiet, TimedHost):
    abort = False

    def __init__(self, exe):
        super().__init__(exe)
        self.em.hook_add(UC_HOOK_CODE, self.held, begin=0x71ECB6, end=0x71ECB6)

    def held(self, em, *_):
        self.hold_current.append(unpack("<f", em.mem_read(em.reg_read(UC_X86_REG_EBP) - 4, 4))[0])

    def settings_boundary(self):
        super().settings_boundary()
        self.hold_words, self.hold_current = [], []
        p = self.plan
        self.floats({0x15D8: p.end, 0x15F4: p.segments, 0x15F8: p.segments})
        if p.method == "TAFEL":
            self.floats({0x1604: 0.001, 0x163C: p.hold})
            self.put(OBJ + 0xFF0, int(p.auto))
        else:
            self.floats({0x15EC: p.increment, 0x161C: p.window, 0x1624: p.interval})

    def observe(self, em, addr, *args):
        if addr == 0x7CC592 and self.payload:
            slot = self.frames[-1][0]
            if slot == 7:
                InternalHost.observe(self, em, addr, *args)
                assert self.records[-1][0][2:] == quiet.VERTEX and self.cursor == len(self.rx)
                w = ((32768 + len(self.hold_words) % 71 - 38) * 50000 + 13).to_bytes(4, "little")
                self.hold_words.append(w)
                self.rx += w
                return
            if slot == 13:
                assert self.plan.segments == 2 and self.cursor == len(self.rx)
                first, self.raw = self.raw, self.second
                super().observe(em, addr, *args)
                self.raw = first + self.raw
                return
        super().observe(em, addr, *args)


def original(raw, points):
    f = raw["fields"]
    a, b = float(f["ei"]), float(f["ef"])
    rate = float(f.get("slow", 1))
    return SimpleNamespace(
        method=raw["tech"].upper(),
        count=points,
        interval=float(f.get("period", 1 / rate)),
        mv=a * 1000,
        end=b,
        width=1000 * max(abs(a), abs(b)),
        rate=rate,
        up=b > a,
        segments=int(f["segments"]),
        sensitivity=single(float(f["sens"])),
        range_code=-Decimal(f["sens"]).normalize().as_tuple().exponent,
        auto=f.get("auto") == "on",
        hold=float(f.get("hold", 0)),
        increment=float(Decimal(f["si"]) / 1000),
        window=float(f.get("sample", 0)),
        timing=SimpleNamespace(mode=14 if f.get("auto") == "on" else 0),
    )


def compare(host, row, *, record=None):
    native, program, audit = sample_route.resolve(row)
    raw = audit["operationalPlan"]
    plan = original(raw, program["points"])
    host.seconds = program.get("quietSeconds", 0)
    host.second = None
    check = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
    if record is None:
        host.replay(plan, internal=False, check=check, zero=0.0037, gain=0.991)
    else:
        from voltlab.workflow.sample_bytes import _words

        name, (_, xs, ys, _) = record
        trace = name.metadata["样品采集核查"]
        s = trace["series"]
        assert s["request_hex"] == native.request.hex() and s["received"] == plan.count
        words = _words(name, plan.count, name.metadata["每点字节数"]).tobytes()
        if native.turnaround:
            half = len(words) // 2
            words, host.second = words[:half], words[half:]
        host.replay(
            plan,
            internal=False,
            check=bytes.fromhex(s["startup_raw_hex"]),
            zero=s["spec"]["adc_zero"],
            gain=s["spec"]["adc_gain"],
            raw=words,
        )
    assert not host.halted and host.cursor == len(host.rx) and host.get(OBJ + 0x1340) == plan.count
    spec = sample_route.channel(native, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)))
    verify_control(host, native, spec)
    f = raw["fields"]
    axis, _, _ = sample_linear.coordinates(spec, f, sample_route.scan_bounds(f))
    for i, (x, y, t) in enumerate(
        zip(host.series(X, plan.count), host.series(Y, plan.count), axis, strict=True)
    ):
        adc = host.raw[i * spec.size : (i + 1) * spec.size]
        val = spec.sample(adc, i, 0.0).value
        assert x == t and val == y, (i, t, x, val, y)
        if record is not None:
            assert x == xs[i] and y == ys[i], (i, t, x, ys[i], y)
    return plan.count


def verify_control(host, native, spec):
    assert bool(host.codes) == bool(host.seconds) and bool(host.hold_words) == bool(host.plan.hold)
    assert [quiet.current(w, spec) for w in host.codes] == host.current
    expected = []
    stops = set()

    def monitor(cmd, words):
        for _ in words:
            pkt, ms = expected.pop()
            expected.extend(((pkt, ms + 1), (cmd, 0)))

    for pkt, ms in sample_route.external_setup(native, spec.method):
        if len(expected) > 1 and expected[-2][0] == quiet.AUX_ZERO:
            monitor(quiet.CURRENT, host.codes)
        expected.append((pkt, ms))

    def request(packet):
        if spec.method == "TAFEL":
            stops.add(len(expected) + 1)
        expected.append((packet, 200 if spec.method == "TAFEL" else 0))

    request(native.request)
    if native.turnaround:
        code = host.raw[len(host.raw) // 2 - 3] if spec.mode == 14 else None
        sense = range_value(code) if code is not None else spec.sensitivity
        assert [
            quiet.current(w, spec, vertex_sensitivity=sense) for w in host.hold_words
        ] == host.hold_current
        a, b, (reverse, _) = linear_adc.at_vertex(native, code)
        expected.extend((a, b))
        monitor(quiet.VERTEX, host.hold_words)
        request(reverse)
    expected.extend(native.finish)
    delays = [0] * len(expected)
    for n, ms in host.waits:
        delays[n - 1] += ms
    for i, ((tx, echo), (packet, delay)) in enumerate(zip(host.records, expected, strict=True)):
        assert tx == ECHO + packet and echo == ECHO, (i, tx.hex(), packet.hex())
        assert delays[i] == delay, (i, delay, delays[i], host.waits[:20])
    assert host.tx == b"".join(
        tx + (bytes([27, 27]) if i in stops else b"") for i, (tx, _) in enumerate(host.records, 1)
    )


def cases():
    def row(method, code, **fields):
        f = {k: FIELDS[k][1] for k in METHODS[method][1]}
        f.update(ei="-.091236", ef=".056764", sens="1e-" + str(code), qt="0")
        f.update(fields)
        return dict(name="Linear", tech=method, basis="raw", fields=f, area="")

    for code in range(1, 13):
        for i, (period, window) in enumerate(
            (
                (".001", ".0002"),
                (".002999", ".00051"),
                (".003", ".000511"),
                (".029993", ".00413"),
                (".03", ".000512"),
                (".299931", ".13107"),
                (".3", ".131071"),
                ("2.99931", ".7"),
                ("3", "1.25"),
                ("29.993103", "2.1"),
                ("30", "3.5"),
                ("50", "25"),
            )
        ):
            yield row(
                "scv",
                code,
                period=period,
                sample=window,
                segments=str(1 + i % 3),
                si="2.5",
                qt=".1" if i == 7 else "0",
                ei=".839082" if i % 2 else ".23112",
                ef=".62331" if i % 2 else ".46982",
            )
        for auto in ("off", "on"):
            rate = (
                "0.001",
                ".03",
                ".1",
                ".511",
                "1.1",
                "1.101",
                "2.101",
                "5.011",
                "5.101",
                "7.629",
                "7.63",
                "10",
            )[code - 1]
            yield row(
                "tafel",
                code,
                segments="2",
                hold=".7",
                slow=rate,
                qt=".23",
                auto=auto,
                ef=str(Decimal("-.091236") - Decimal(12 + code) / 1000),
            )
            yield row("tafel", code, segments="1", slow=rate, auto=auto)
    for sw in (".000494", ".001002", ".002006"):
        yield row("scv", 5, sample=sw)
    for period, sw in (("50.001", "25"), ("120", "33.55392"), ("300", "40"), ("515.39", "50")):
        yield row("scv", 8, period=period, sample=sw, ei=".1", ef=".15", si="5", segments="1")
    yield row("scv", 6, ei="-1.34", ef="1.16", si="1", segments="2")


def verify_wrapped_clock(host):
    """Native periods beyond the 32-bit dividend are unsafe to dispatch."""
    row = next(cases())
    row["fields"].update(ei=".1", ef=".15", si="5", segments="1", sample=".0167", sens="1e-5")
    host.seconds, host.second = 0.0, None
    for period, expected in (("600", (56296, 3, 10758, 1)), ("2500", (54044, 3, 55748, 4))):
        row["fields"]["period"] = period
        p = original(row, 10)
        check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        host.replay(p, internal=False, check=check, zero=0.0037, gain=0.991)
        tx = next(tx for tx, _ in host.records if tx[2] == 20)
        assert unpack("<4H", tx[24:32]) == expected
        try:
            sample_route.resolve(row)
        except ValueError as exc:
            assert "时钟溢出" in str(exc)
        else:
            raise AssertionError("不能派发溢出后的原厂时钟")


def main(exe):
    forbid_serial()
    h = Host(exe)
    verify_wrapped_clock(h)
    count = 0
    for i, row in enumerate(cases(), 1):
        try:
            count += compare(h, row)
        except Exception:
            print(i, row["fields"])
            raise
    print("SCV / Tafel programs:", i, "matched observations:", count)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要启用断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    main(parser.parse_args().exe)
