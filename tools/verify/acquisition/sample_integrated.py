"""IPAD sample path vs. the native six-phase encoder and reader, without serial I/O."""

import argparse
import struct
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition.checks import quiet
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.experiments.native_program import adc
from voltlab.experiments.sample_pulse import integration_levels

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, X, Y
from .integrated import Host
from .sample_quiet import WithQuiet


class Native(WithQuiet, Host):
    abort = False


def compare(host, row, *, ratio=1.0, record=None):
    _, program, audit = sample_route.resolve(row)
    zero, gain = 0.0017, 0.993
    raw = None
    if record is not None:
        from voltlab.workflow.sample_bytes import _words

        name, (_, xs, ys, _) = record[0]
        trace = name.metadata["样品采集核查"]
        ratio = trace["ratio"]
        spec = trace["series"]["spec"]
        zero, gain = spec["adc_zero"], spec["adc_gain"]
        raw = _words(name, len(xs), 8).tobytes()
    native = adc(audit["operationalPlan"], ratio=single(ratio))
    f = audit["operationalPlan"]["fields"]
    levels = integration_levels(f)
    plan = SimpleNamespace(
        method="IPAD",
        count=native.timing.count,
        interval=native.timing.interval,
        sensitivity=single(float(f["sens"])),
        range_code=next(k for k in range(1, 13) if 10.0**-k == float(f["sens"])),
        mv=levels[0] * 1000,
        levels=[v * 1000 for v in levels],
        durations=[float(f[k]) * 1000 for k in ("t1", "forward", "backward", "stayT", "oxT", "redT")],
        windows=native.windows,
        request=native.request,
        timing=native.timing,
    )
    host.seconds = program.get("quietSeconds", 0)
    host.em.mem_write(0xD915E8, struct.pack("<f", ratio))
    check = round((32768 - 32768 * levels[0] / 10) * 50000).to_bytes(4, "little")
    partial = raw is not None and len(raw) < 8 * plan.count
    host.replay(plan, raw=raw, check=check, zero=zero, gain=gain, internal=False, partial=partial)
    assert host.cursor == len(host.rx)
    n = len(host.raw) // 8
    assert n == host.get(OBJ + 0x1340)
    assert bool(host.codes) == bool(host.seconds)
    spec = sample_route.channel(native, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)))
    assert host.current == [quiet.current(v, spec) for v in host.codes]
    expected = []
    setup = sample_route.external_setup(native, "IPAD")
    for i, (pkt, delay) in enumerate(setup):
        # The setup yields for a millisecond on each side of the external switch.
        d = delay - int(i in (18, 19))
        expected.append((pkt, b"", (d,) if d else ()))
        if i and setup[i - 1][0] == quiet.AUX_ZERO:
            expected.extend((quiet.CURRENT, b"", ()) for _ in host.codes)
    if partial:
        assert host.halted == "end of recorded prefix"
        expected.append((native.request, b"", ()))
    else:
        expected.append((native.request, bytes([27, 27]), (100, 100)))
        expected.extend((pkt, b"", (ms,) if ms else ()) for pkt, ms in native.finish)
    assert [(tx, echo) for tx, echo in host.records] == [(ECHO + pkt, ECHO) for pkt, _, _ in expected]
    assert host.tx == b"".join(ECHO + pkt + suffix for pkt, suffix, _ in expected)
    assert [(i, d) for i, d in host.waits if d != 1] == [
        (i, d) for i, (_, _, delays) in enumerate(expected, 1) for d in delays
    ]
    for j in range(n):
        x = single((j + 1) * spec.interval)
        y = spec.sample(host.raw[8 * j : 8 * j + 8], j, 0).values[0]
        assert host.series(X + 4 * j, 1)[0] == x and host.series(Y + 4 * j, 1)[0] == y
        if record is not None:
            assert xs[j] == x and ys[j] == y
    return n


def verify(exe):
    forbid_serial()
    host = Native(exe)
    count = cases = 0
    for code in range(1, 13):
        for reverse in (False, True):
            for monitor in (False, True):
                f = {k: FIELDS[k][1] for k in METHODS["ipad"][1]}
                f.update(
                    ei=".578" if reverse else ".188",
                    peak="-.2" if reverse else ".912",
                    ret=".314",
                    stay=".7285",
                    ox="1.47",
                    red="-.2",
                    t1=".079315",
                    forward=".15" if monitor else ".21365",
                    backward=".83" if monitor else ".3741",
                    stayT=".492",
                    redT=".35",
                    oxT=".66",
                    repeat="11",
                    sens=f"1e-{code}",
                    qt=".074" if monitor else "0",
                )
                row = dict(
                    tech="ipad",
                    fields=f,
                    basis="rhe",
                    ref=dict(kind="total", offset=".32769"),
                    name="Integrated",
                    area="",
                )
                # 656/377 selects display scales. For identical acquisition
                # settings, additional monitors must never change the wire.
                baseline = None
                for scales in ("1", "2", "3") if code == 4 else ("1",):
                    f["scales"] = scales
                    count += compare(host, row, ratio=0.997 if reverse else 1.011)
                    if baseline is None:
                        baseline = bytes(host.tx)
                    assert baseline == host.tx
                    cases += 1
    return cases, count


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请勿禁用断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("IPAD matched %d programs and %d readings" % verify(parser.parse_args().exe))
