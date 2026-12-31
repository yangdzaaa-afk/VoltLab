"""Compare the external FTACV editor plan with native 21.02 in memory only."""

import struct
import sys
from pathlib import Path

from voltlab.acquisition.checks import ft_scan, quiet
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import adc
from voltlab.formats.chi_archive import NUMBER

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ
from .fourier import FourierHost, X, Y
from .sample_quiet import WithQuiet


class External(WithQuiet, FourierHost):
    abort = False
    check_external = True
    internal = 0
    cache = 0
    direction = 0


def compare(host, row, *, count=None, ratio=1.0, factor=1.0):
    _, pr, audit = sample_route.resolve(row)
    scan = adc(audit["operationalPlan"], ratio=single(ratio))
    p = scan.grid
    host.plan = p
    host.seconds = pr.get("quietSeconds", 0)
    n = count or p.count
    host.partial, host.payload = n < p.count, False
    coeff = dict(zero=single(0.0017), gain=single(0.993), span=10.0, channel=1)
    raw_start = coeff["zero"] - p.start * coeff["gain"]
    host.check = int(50000 * 32768 * (1 + raw_start / 10)).to_bytes(4, "little")
    host.em.mem_write(0xD915E8, struct.pack("<f", p.ratio))
    host.em.mem_write(0xD915F0, struct.pack("<4f", *([factor] * 4)))
    raw = b"".join((32540 + i % 457).to_bytes(2, "little") for i in range(n))
    host.init(method=NUMBER[p.method], raw=raw, zero=coeff["zero"], gain=coeff["gain"])
    assert host.halted == ("end of recorded prefix" if host.partial else ""), host.halted
    assert host.payload and host.cursor == len(host.rx) and host.get(OBJ + 0x1340) == n
    assert bool(host.codes) == bool(host.seconds)
    spec = sample_route.channel(scan, audit, coeff)
    assert [quiet.current(code, spec) for code in host.codes] == host.current
    wave = ft_scan.waveform(scan, single(factor))
    setup = sample_route.external_setup(scan, p.method)
    expected = []
    for i, (pkt, ms) in enumerate(setup):
        expected.append((pkt, b"", ms))
        if pkt[0] == 67:
            expected.extend((request, block, 0) for request, block in wave.tables)
        if i and setup[i - 1][0] == quiet.AUX_ZERO:
            expected.extend((quiet.CURRENT, b"", 0) for _ in host.codes)
    expected.append((scan.request, b"" if host.partial else b"\x1b\x1b", 0 if host.partial else 200))
    if not host.partial:
        expected.extend((pkt, b"", ms) for pkt, ms in scan.finish)
    assert [(ECHO + pkt, ECHO) for pkt, _, _ in expected] == host.records
    assert host.tx == b"".join(ECHO + pkt + suffix for pkt, suffix, _ in expected)
    assert [sum(ms for j, ms in host.waits if j == i) for i in range(1, len(expected) + 1)] == [
        e[2] + int(k + 1 < len(expected) and expected[k + 1][0] == quiet.CURRENT)
        for k, e in enumerate(expected)
    ]
    for i, (x, y) in enumerate(zip(host.series(X, n), host.series(Y, n), strict=True)):
        point = spec.sample(raw[2 * i : 2 * i + 2], i + 1, 0)
        assert x == p.potential(i) and point.values == (y,), (i, x, y, point)
    return n


def verify(path):
    from tests.desktop.sample_sine_peer import experiment
    from voltlab.data.fourier import PERIODS, TOTALS

    forbid_serial()
    host = External(path)
    rows = points = 0
    for code in range(1, 13):
        for j, freq in enumerate((".1", ".999", "1", "9.99", "10", "15", "50")):
            m = code + j
            ei, ef = (".52605", "-.3729") if m % 2 else ("-.01566", ".7111")
            row = experiment(
                "ftacv",
                ei=ei,
                ef=ef,
                segments=str(1 + j % 2),
                freq=freq,
                amp=("1", "8.8", "20", "43", "50", "75", "500")[m % 7],
                points=str(PERIODS[m % 7]),
                total=str(TOTALS[m % 4]),
                qt=".08" if m % 3 else "0",
                sens=f"1e-{code}",
            )
            points += compare(
                host, row, count=17, ratio=1.003 if j % 2 else 0.991, factor=0.982 if code % 2 else 1.013
            )
            rows += 1
    for segments in ("1", "2"):
        for points_per_period in ("32", "128"):
            row = experiment("ftacv", segments=segments, points=points_per_period, qt=".08", freq="25")
            points += compare(host, row, ratio=0.997, factor=1.007)
            rows += 1
    print(f"FTACV external plans: {rows}, full programs: 4, readings: {points}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
