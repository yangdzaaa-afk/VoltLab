"""Offline comparison of the three timed pulse methods against CHI 21.02."""

import argparse
import struct
from pathlib import Path
from random import Random
from types import SimpleNamespace

from voltlab.acquisition.decoders import pulse_clock
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.experiments.native_program import adc

from .daily_native import forbid_serial
from .dummy import OBJ, X, Y
from .pulse_scan import PulseHost
from .sample_quiet import WithQuiet
from .sample_steps import check_control


class Host(WithQuiet, PulseHost):
    def settings_boundary(self):
        super().settings_boundary()
        p = self.plan
        self.put(OBJ + 0xFFC, int(p.open1))
        self.put(OBJ + 0x1000, int(p.open2))
        self.em.mem_write(0xD915E8, struct.pack("<f", self.ratio))
        self.floats(
            {
                0x15EC: p.inc,
                0x15D8: p.last,
                0x15F4: p.repeat,
                **{0x16F8 + 4 * j: v for j, v in enumerate(p.levels)},
                **{0x1728 + 4 * j: v for j, v in enumerate(p.times)},
            }
        )


def original(row, count):
    k = row["tech"].upper()
    f = row["fields"]
    if k == "TPA":
        times = [float(f[key]) for key in ("t1", "t2", "t3")]
        vs = [float(f[key]) for key in ("e1", "e2", "e3")]
    else:
        times = [float(f[key]) for key in ("cleanT", "t1", "t2")]
        vs = [float(f[key]) for key in ("clean", "e1", "e2")]
        if k == "DDPA":
            times.extend(float(f[key]) for key in ("cleanT2", "t3", "t4"))
            vs.extend(float(f[key]) for key in ("clean2", "e3", "e4"))
    code = next(i for i in range(1, 13) if float(f["sens"]) == 10.0**-i)
    return SimpleNamespace(
        method=k,
        open1=f["open1"] == "on",
        open2=f.get("open2") == "on",
        width=0,
        up=True,
        hold_ms=50,
        mv=float(f["ei"]) * 1000,
        interval=pulse_clock.period(times),
        count=count,
        repeat=int(f["repeat"]),
        range_code=code,
        sensitivity=single(float(f["sens"])),
        inc=float(f.get("incr", 0)) / 1000,
        last=float(f.get("ef", 0)),
        levels=vs,
        times=times,
        divisors=pulse_clock.divisors(k, times),
    )


def compare(host, row, abort=False, *, records=None, ratio=1.0):
    _, program, audit = sample_route.resolve(row)
    f = audit["operationalPlan"]
    p = original(f, program["points"])
    zero, gain = 0.007, 0.993
    check = round((32768 - p.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
    if records:
        from voltlab.workflow import sample_bytes

        name = records[0][0]
        trace = name.metadata["样品采集核查"]
        series = trace["series"]
        ratio = trace["ratio"]
        check = bytes.fromhex(series["startup_raw_hex"])
        zero, gain = series["spec"]["adc_zero"], series["spec"]["adc_gain"]
        assert p.count == series["received"]
        raw = sample_bytes._words(name, p.count, len(p.divisors) * 5).tobytes()
    else:
        raw = b"".join(
            (d * (32760 + i % 30) + j * 97).to_bytes(5, "little")
            for i in range(p.count)
            for j, d in enumerate(p.divisors)
        )
    host.seconds, host.abort, host.ratio = program.get("quietSeconds", 0.0), abort, ratio
    native = adc(f, ratio=ratio)
    host.replay(p, zero=zero, gain=gain, internal=False, check=check, raw=raw)
    assert not host.halted and host.cursor == len(host.rx)
    assert host.get(OBJ + 0x19A8) == int(abort)
    count = host.get(OBJ + 0x1340)
    assert count == (0 if abort else p.count)
    spec = sample_route.channel(native, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)))
    check_control(host, native, program, spec, abort, host_end=True)
    if abort:
        return 0
    axis = (
        pulse_clock.native_axis(p.levels[-1], p.inc if p.last > p.levels[-1] else -p.inc, count)
        if p.inc
        else pulse_clock.native_axis(0, p.interval, count)
    )
    currents = [host.series(Y + 4 * j * count, count) for j in range(len(p.divisors))]
    if p.method == "DPA":
        currents.insert(0, host.difference)
    assert len(currents) == program["channels"]
    for i, x in enumerate(host.series(X, count)):
        point = spec.sample(raw[i * spec.size : (i + 1) * spec.size], i, 0)
        assert x == next(axis), (i, x)
        for j, y in enumerate(point.values):
            assert currents[j][i] == y, (p.method, i, j, currents[j][i], y)
            if records:
                assert records[j][1][1][i] == x and records[j][1][2][i] == y
    return count


def design(tech, code, dt=0.089, qt=0.0, start=0.02104, repeat=13):
    f = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    f.update(
        ei=str(start), e1=".03512", e2="-.06001", qt=str(qt), sens="1e-" + str(code), repeat=str(repeat)
    )
    if tech == "tpa":
        f.update(t1="0.041", t2=str(dt), t3="0.52", e3="-.04", ef=".04")
    else:
        f.update(clean=".01134", cleanT=".041", t1=str(dt), t2=".52")
        if tech == "ddpa":
            f.update(clean2="-.0081", cleanT2="0", e3=".0467", t3=".55", e4="-.0181", t4=".62")
    return dict(name="Time pulse", tech=tech, fields=f, basis="raw", area="")


def short_phases():
    """21.02 repeat, relay and filter transitions, including adjacent binary32 values."""
    for k in ("dpa", "ddpa", "tpa"):
        for code, edge in ((8, 0x3C23D70D), (7, 0x3A83126F)):
            for word in (edge - 1, edge):
                dt = str(struct.unpack("<f", struct.pack("<I", word))[0])
                row = design(k, code, qt=0.06 if word == edge else 0)
                f = row["fields"]
                f.update(open1="on")
                if k == "tpa":
                    f.update(t1="0.0005", t2=dt, incr="5", e3=".04", ef="-.04")
                else:
                    f.update(cleanT=dt if code == 7 else ".0005", t1=dt if code == 8 else ".01")
                    if k == "ddpa":
                        f.update(cleanT2=".0007", open2="on", t3=".039", t4=".057")
                yield row
    for code in range(1, 13):
        for edge in (0x3A831272, 0x3B936C0C):
            for word in (edge - 1, edge):
                dt = struct.unpack("<f", struct.pack("<I", word))[0]
                row = design("tpa", code, dt)
                row["fields"].update(t1="0", t3=".055")
                yield row


def verify(exe):
    forbid_serial()
    h = Host(exe)
    runs = total = 0
    for row in short_phases():
        total += compare(h, row)
        runs += 1
        if float(row["fields"]["qt"]):
            total += compare(h, row, abort=True)
            runs += 1
    rng = Random(1721)
    for k in ("dpa", "ddpa", "tpa"):
        for j in range(50):
            row = design(
                k, rng.randint(1, 12), qt=0.06 if j % 3 == 0 else 0.0, start=rng.uniform(-1.5, 1.5)
            )
            f = row["fields"]
            for key in list(f):
                if key in ("e1", "e2", "e3", "e4", "clean", "clean2"):
                    f[key] = str(rng.uniform(-2.99, 2.99))
                elif key in ("t1", "t2", "t3", "t4", "cleanT", "cleanT2"):
                    f[key] = str(rng.randint(10, 32000) / 1000)
            total += compare(h, row, ratio=single(rng.uniform(0.99, 1.01)))
            runs += 1
        edges = (
            (0.029993102, 0.29993102, 2.99931025, 29.993103)
            if k == "ddpa"
            else (0.044989657, 0.44989654, 4.49896574)
        )
        sides = [
            struct.unpack("<f", struct.pack("<I", struct.unpack("<I", struct.pack("<f", e))[0] + i))[0]
            for e in edges
            for i in (-1, 0)
        ]
        for seconds in (2.999, 3.0, 4.499, 4.5, 29.999, 30.0, 32.0, *sides):
            row = design(k, 12)
            for key in ("t1", "t2", "t3", "t4"):
                if key in row["fields"]:
                    row["fields"][key] = str(seconds)
            total += compare(h, row)
            runs += 1
        total += compare(h, design(k, 4, repeat=4100))
        runs += 1
        for code in range(1, 13):
            for dt in (0.01, 0.011, 0.029, 0.03, 0.044, 0.045, 0.3, 0.45):
                row = design(k, code, dt)
                total += compare(h, row, ratio=single(0.99812))
                runs += 1
            for abort in (True, False):
                row = design(k, code, qt=0.07, start=-0.031105)
                total += compare(h, row, abort, ratio=single(1.00016))
                runs += 1
        row = design(k, 4)
        if k == "tpa":
            row["fields"].update(t1="0", t2="0", incr="5")
            for a, b in (("-.04", ".04"), (".04", "-.04")):
                row["fields"].update(e3=a, ef=b)
                total += compare(h, row)
                runs += 1
        else:
            row["fields"]["cleanT"] = "0"
            total += compare(h, row)
            runs += 1
    return runs, total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("21.02 timed pulses and positions:", verify(parser.parse_args().exe))
