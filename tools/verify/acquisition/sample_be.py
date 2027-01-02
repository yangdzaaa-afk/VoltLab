"""Independently compare ordinary electrolysis against the 21.02 memory-only host."""

import argparse
import struct
from pathlib import Path

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_be, sample_route
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sample_bytes

from .be_preparation import DualStage
from .daily_native import forbid_serial
from .ocpt_run import OBJ, X, Y


class Host(DualStage):
    def stage_bytes(self, main, generated):
        self.current_stage = int(main)
        if not self.records_in:
            return generated
        nm, (_, x, _, _) = self.records_in[-1 if main else 0]
        return sample_bytes._words(nm, len(x), nm.metadata["每点字节数"]).tobytes()

    def compare(self):
        super().compare()
        if self.records_in:
            n = self.get(OBJ + 0x1340)
            name, (_, x, y, _) = self.records_in[-1 if self.current_stage else 0]
            assert np.array_equal(self.series(X, n), x)
            assert np.array_equal(self.series(Y, n), name.source["接收累积电量 / C"])
            assert np.array_equal(self.series(Y + 4 * n, n), y)


def compare(h, row, *, records=None, ratio=1.0):
    _, program, audit = sample_route.resolve(row)
    f = audit["operationalPlan"]["fields"]
    return _compare(h, f, program["prePoints"], records, ratio)


def _compare(h, f, pre_points, records, ratio, *, blocked_code=None):
    h.records_in = records
    h.pre_mv = float(f["pre"]) * 1000 if pre_points else 0
    h.pre, h.interval, h.sign, h.capacity = (
        float(f["preTime"]),
        float(f["dt"]),
        -1 if h.pre_mv < 0 else 1,
        2000,
    )
    h.timing = sample_be.requested_clock(f)
    n = len(records[-1][1][1]) if records else 13
    h.main_count = h.planned = n * h.timing.group
    h.pre_count = pre_points
    h.threshold, h.measured, h.ratios, h.accesses = 0, None, [], set()
    zero, gain = 0.0017, 0.993
    check = round((32768 - float(f["ei"]) * 32768 / 10) * 50000).to_bytes(4, "little")
    if records:
        t = records[0][0].metadata["样品采集核查"]
        ratio = t["ratio"]
        (coeff,) = [a for a in t["calibration"]["rows"] if a["channel"] == 1 and a["span"] == 10.0]
        zero, gain = coeff["zero"], coeff["gain"]
        check = bytes.fromhex(t["series"]["startup_raw_hex"])
    ratio = single(ratio)
    h.em.mem_write(0xD915E8, struct.pack("<f", ratio))
    plans = sample_be.compile_stages(f, ratio, budget=h.main_count)
    main, pre = plans.main, plans.pre
    h.replay(main, zero=zero, gain=gain, check=check, internal=False)
    if blocked_code is None:
        h.compare()
    else:
        _check_gain_mismatch(h, blocked_code, n)
    assert not h.halted and h.cursor == len(h.rx)
    assert not h.accesses and bool(pre) == bool(h.measured)
    if pre and records:
        s = records[-1][0].source
        assert h.measured == (s["残余电流 / A"][0], s["背景取点数"][0])
    packets = [*(pre or main).setup]
    if pre:
        packets.extend([(pre.request, 0), *pre.finish])
    packets.extend([(main.request, 0), *main.finish])
    tx = bytearray()
    waits = []
    for j, ((p, delay), (frame, echo)) in enumerate(zip(packets, h.records, strict=True), 1):
        assert echo == b"\x55\xaa" and frame == echo + p, (j, frame.hex(), p.hex())
        tx += frame
        if delay:
            waits.append((j, delay))
        if p[0] == 27:
            tx += b"\x1b\x1b"
            waits.extend([(j, 100)] * 3)
    assert tx == h.tx and waits == h.waits
    return h.main_count + h.pre_count, n + h.pre_count


def _check_gain_mismatch(h, code, n):
    # 21.02 keeps the dialog's gain in +1608 but scales I and Q using
    # +1e5c. The actual analog gain still needs an independent reference.
    assert h.get(OBJ + 0x1340) == n
    assert h.f(0x1608) == single(10.0**-code)
    assert h.f(0x1E5C) == single(1e-9)
    for offset, field in ((Y, "charge"), (Y + 4 * n, "current")):
        predicted = np.array([getattr(item, field) for item in h.store.display])
        assert np.any(predicted)
        np.testing.assert_allclose(h.series(offset, n), predicted * 10 ** (code - 9), rtol=1e-5, atol=0)


def verify_blocked_gains(h):
    """Replay out-of-range controls only in the original PE, never on a device."""
    for code in (10, 11, 12):
        for dt in (".03", ".3", "10"):
            fields = {k: FIELDS[k][1] for k in METHODS["be"][1]}
            fields.update(ei=".151", auto="off", sens=f"1e-{code}", dt=dt, preTime="0", duration="2000")
            try:
                sample_route.resolve(dict(tech="be", name="BE", basis="raw", area="", fields=fields))
            except ValueError as exc:
                assert sample_be.HIGH_GAIN_NOTE in str(exc), str(exc)
            else:
                raise AssertionError("BE unverified sensitivity was accepted")
            _compare(h, fields, 0, None, 1.0, blocked_code=code)


def verify(exe):
    if not __debug__:
        raise RuntimeError("不能关闭比对断言")
    forbid_serial()
    h = Host(exe)
    verify_blocked_gains(h)
    timings = [
        0.01,
        0.015,
        0.02,
        0.035,
        0.05,
        0.08,
        0.09999,
        0.1,
        0.125,
        0.14,
        0.25,
        0.5,
        1.0,
        3.0,
        10.0,
        100.0,
    ]
    for value in (
        0.09997700899839401,
        0.09999900311231613,
        0.29993104934692383,
        0.9997701048851013,
        2.9993104934692383,
        9.997700691223145,
        99.97705841064453,
    ):
        timings.extend([float(np.nextafter(np.float32(value), np.float32(0))), value])
    total = windows = count = 0
    for auto in ("off", "on"):
        for pre in ("0", ".5", "1.217"):
            for i, dt in enumerate(timings):
                values = {k: FIELDS[k][1] for k in METHODS["be"][1]}
                volt = (-9.98, -3.2768, -3.2767, -0.074472, 0.0, 0.07883, 3.2767, 3.2768, 9.85)[i % 9]
                values.update(
                    ei=str(volt),
                    dt=str(dt),
                    auto=auto,
                    pre="-.04279" if volt > 0 else "4.0132",
                    preTime=pre,
                    duration="2000",
                    ratio="5",
                )
                row = dict(tech="be", name="native BE", basis="raw", area="", fields=values)
                a, b = compare(h, row, ratio=(1.0, 0.9961, 1.011)[i % 3])
                total += a
                windows += b
                count += 1
    # 725/321 selects both pre- and main-stage relays. Compare each usable
    # fixed decade on both sides of the gain-dependent filter transitions.
    for code in range(1, 10):
        for dt, pre in ((".05", "0"), (".3", ".7"), ("3", "1.1"), ("100", "0")):
            fields = {k: FIELDS[k][1] for k in METHODS["be"][1]}
            fields.update(
                ei=".151",
                pre="-.04279",
                auto="off",
                sens=f"1e-{code}",
                dt=dt,
                preTime=pre,
                duration="2000",
                ratio="5",
            )
            row = dict(tech="be", name="native BE", basis="raw", area="", fields=fields)
            a, b = compare(h, row, ratio=0.9961)
            total += a
            windows += b
            count += 1
    print(
        f"Ordinary BE: {count} command/wait sequences, {total} conversions and {windows} current/charge points. No serial access."
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("exe", type=Path)
    verify(cli.parse_args().exe)
