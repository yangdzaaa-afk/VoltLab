"""Check the sample PSA protocol against original code in memory. No hardware I/O."""

import argparse
import struct
from pathlib import Path

from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ESP

from voltlab.acquisition import sample_psa
from voltlab.acquisition.checks import dac
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS

from . import stripping
from .daily_native import forbid_serial
from .dummy import ECHO, X, Y


class External(stripping.StrippingHost):
    def settings_boundary(self):
        super().settings_boundary()
        self.em.mem_write(0xD915E8, struct.pack("<f", self.ratio))
        for c in self.rows:
            if c["channel"] != 1:
                continue
            offset = 0 if c["span"] == 10 else 4
            self.em.mem_write(0xE177A4 + offset, struct.pack("<f", c["zero"]))
            self.em.mem_write(0xD91614 + offset, struct.pack("<f", c["gain"]))

    def _windows(self, em, address, size, data):
        super()._windows(em, address, size, data)
        if self.api[address] != b"GetTickCount":
            return
        caller = self.get(em.reg_read(UC_X86_REG_ESP))
        if caller == 0x70AAEA:
            assert self.frames[-1][0] == 6
            self.origin = self.ticks
        elif caller == 0x70AD6A:
            assert self.frames[-1][0] == (7 if self.monitor else 0)
            if self.observations is not None:
                n = len(self.monitor)
                elapsed = (
                    self.observations[n][0]
                    if n < len(self.observations)
                    else int(self.plan.duration * 1000) + 1
                )
                self.ticks = self.origin + elapsed
                em.reg_write(UC_X86_REG_EAX, self.ticks)

    def poll_word(self, i):
        return self.observations[i][1] if self.observations is not None else super().poll_word(i)


def compare(host, row, rows, ratio, *, raw=None, observations=None):
    p, program, _ = sample_route.resolve(row)
    limits = dict(minPotentialV=-10, maxPotentialV=10, maxCurrentA=0.25)
    voltage, current, setup, packet = sample_psa.parameters(p, rows, ratio, limits)
    host.ratio, host.rows, host.observations = ratio, rows, observations
    coeff = dict(
        next(c for c in rows if c["channel"] == 1 and c["span"] == p.span), hold_gain=dac.scale(ratio)
    )
    if raw is None:
        raw = stripping.sample(p, 11)
    size, dc = host.compare(p, raw, selector=0, voltage=coeff, current=current)
    if observations is not None:
        assert observations == list(zip((v[0] for v in host.values), host.monitor, strict=True))
    expected = []
    for tx, _ in setup:
        expected.extend([tx] * (dc if tx == sample_psa.MONITOR else 1))
    expected.extend([packet, *(tx for tx, _ in p.finish)])
    assert host.tx == b"".join(ECHO + tx for tx in expected)
    state = sample_psa.Decoder(p, program, voltage, current, limits)
    for data, (ms, value, q) in zip(host.monitor, host.values, strict=True):
        pt = state.deposit(ms, data)
        assert pt.value == value and pt.native_charge == q
    assert len(raw) == size * voltage.size + 1 and raw[-1] == 99
    for i, (x, y) in enumerate(zip(host.series(X, size), host.series(Y, size), strict=True)):
        pt = state.accept(raw[i * voltage.size : (i + 1) * voltage.size])
        assert (pt.time, pt.value) == (x, y)
    assert state.endpoint() == dict(deposition=dc, stripping=size, ending="device-tagged-end")
    return size, dc


def verify(exe):
    forbid_serial()
    host = External(exe)
    rows = [
        dict(channel=1, span=span, zero=single(zero), gain=single(gain))
        for span, zero, gain in ((10.0, 0.0021, 1.006), (2.5, -0.0019, 0.997))
    ]
    tests = points = polls = 0
    for a, b in ((".267", ".363"), (".46", ".21"), ("1.05", "-.3"), ("-1.2", "1.8")):
        for dep, qt, dt in (("0", "0", ".002"), (".22", "0", ".02"), (".16", ".03", ".1")):
            fields = {k: FIELDS[k][1] for k in METHODS["psa"][1]}
            fields.update(ei=a, ef=b, deposit=dep, qt=qt, current=".4", dt=dt, duration="2", psaGuard="8")
            row = dict(
                name="strip",
                tech="psa",
                basis="rhe",
                currentBasis="density",
                ref=dict(kind="total", offset=".3"),
                area=".2",
                fields=fields,
            )
            for obs in (
                (
                    None,
                    [
                        (26, (32760 * 9999).to_bytes(4, "little")),
                        (85, (32786 * 9999).to_bytes(4, "little")),
                    ],
                )
                if dep != "0"
                else (None,)
            ):
                n, m = compare(host, row, rows, single(0.998), observations=obs)
                tests += 1
                points += n
                polls += m
    print("External PSA replay, records / stripping points / deposition polls", tests, points, polls)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
