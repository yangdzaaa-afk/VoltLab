"""Replay HMV samples including table upload and monitored quiet time in memory only."""

import struct
import sys
from pathlib import Path

from voltlab.acquisition.checks import quiet
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import adc
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.formats.chi_archive import NUMBER

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, X, Y
from .hydrodynamic import HydrodynamicHost
from .sample_quiet import WithQuiet


class External(WithQuiet, HydrodynamicHost):
    abort = False
    internal = 0
    connection = True
    response = 0x80
    partial = False


def compare(host, row, *, ratio=1.0, coeff=None, raw=None):
    audit = compile_operating_plan(row)
    fields = audit["operationalPlan"]["fields"]
    native = adc(audit["operationalPlan"], ratio=single(ratio))
    wave = host.plan = native.wave
    assert wave.count == audit["nominalPoints"] <= 4000
    host.seconds = float(fields["qt"])
    host.payload = host.ack = False
    host.check = round(50000 * 32768 * (1 - wave.start / 10)).to_bytes(4, "little")
    host.em.mem_write(0xD915E8, struct.pack("<f", wave.ratio))
    coeff = coeff or dict(channel=1, span=10.0, zero=single(0.001), gain=single(0.995))
    spec = native.channel(coeff)
    if raw is None:
        raw = b"".join(
            ((32768 - 13 + i) * wave.divider + i * 3).to_bytes(5, "little")
            + ((32768 + 14 - i) * wave.divider - i).to_bytes(5, "little")
            + bytes(1)
            for i in range(wave.count)
        )
    assert len(raw) == wave.count * 11
    host.init(method=NUMBER[wave.method], raw=raw, zero=coeff["zero"], gain=coeff["gain"])
    assert not host.halted and host.cursor == len(host.rx)
    assert host.ack and host.payload and host.get(OBJ + 0x1340) == wave.count
    assert bool(host.seconds) == bool(host.codes)
    assert [quiet.current(code, spec) for code in host.codes] == host.current
    setup = sample_route.external_setup(native, "HMV")
    expected = []
    for i, pair in enumerate(setup):
        expected.append(pair)
        if i and setup[i - 1][0] == quiet.AUX_ZERO:
            expected.extend((quiet.CURRENT, 0) for _ in host.codes)
    expected.extend(((wave.request, 0), *wave.finish))
    assert [(ECHO + pkt, ECHO) for pkt, _ in expected] == host.records
    assert host.tx == b"".join(ECHO + pkt + (wave.table if pkt[0] == 50 else b"") for pkt, _ in expected)
    assert [sum(ms for j, ms in host.waits if j == i + 1) for i in range(len(expected))] == [
        ms + int(i + 1 < len(expected) and expected[i + 1][0] == quiet.CURRENT)
        for i, (_, ms) in enumerate(expected)
    ]
    for i, (x, y) in enumerate(zip(host.series(X, wave.count), host.series(Y, wave.count), strict=True)):
        point = spec.sample(raw[11 * i : 11 * i + 11], i, 0)
        assert (x, y) == (wave.coordinate(i + 1), point.values[0]), (i, x, y, point)
    return wave.count


def verify(path):
    from tests.desktop.sample_hmv_peer import experiment

    forbid_serial()
    host = External(path)
    points = 0
    for code in range(1, 13):
        for i, (rpm, modulation, hz, cycles) in enumerate(
            ((0, 0, 2, 1), (0, 0, 5, 4), (400, 100, 3.5, 2), (1600, 400, 1, 10))
        ):
            start, end = (".18751", ".38751") if (code + i) % 2 else (".5219", ".3219")
            row = experiment(
                ei=start,
                ef=end,
                si="5" if i % 2 else "2.5",
                modfreq=str(hz),
                cycles=str(cycles),
                rpm=str(rpm),
                modulation=str(modulation),
                sens=f"1e-{code}",
                qt=".09" if i % 2 else "0",
            )
            points += compare(host, row, ratio=0.992 if code % 2 else 1.006)
    print("HMV external replay, no rotation commands sent:", points)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
