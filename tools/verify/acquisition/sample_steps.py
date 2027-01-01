"""Replay potential steps through the 21.02 method entry without opening a device."""

import argparse
import struct
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition.checks import quiet
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route, sample_steps
from voltlab.experiments.methods import FIELDS, METHODS

from .daily_native import forbid_serial
from .dummy import ECHO, OBJ, X, Y
from .pulse_scan import PulseHost
from .sample_quiet import WithQuiet


class Host(WithQuiet, PulseHost):
    def settings_boundary(self):
        super().settings_boundary()
        self.em.mem_write(0xD915E8, struct.pack("<f", self.ratio))
        p = self.plan
        if p.method in ("CA", "CC"):
            self.floats(
                {
                    0x15D8: p.first_mv / 1000,
                    0x15DC: max(p.first_mv, p.second_mv) / 1000,
                    0x15E0: min(p.first_mv, p.second_mv) / 1000,
                }
            )


def original(row, count):
    """Transfer the user fields, never the compiled ADC counts or DAC codes."""
    cfg = sample_steps.settings(row)
    cfg.update(
        mv=cfg.pop("start_mv"),
        count=count,
        interval=cfg["sample_ms"] / 1000,
        sensitivity=single(float(row["fields"]["sens"])),
        range_code=-Decimal(str(row["fields"]["sens"])).normalize().as_tuple().exponent,
    )
    if cfg["method"] == "STEP":
        cfg.update(samples=[ms // cfg["sample_ms"] for ms in cfg["durations_ms"]])
    else:
        cfg.update(width=max(abs(cfg["first_mv"]), abs(cfg["second_mv"])), up=cfg["first_mv"] > cfg["mv"])
    return SimpleNamespace(**cfg)


def compare(host, row, abort=False, *, record=None, ratio=1.0):
    native, program, audit = sample_route.resolve(row)
    host.ratio = single(record[0].metadata["样品采集核查"]["ratio"] if record else ratio)
    if host.ratio != 1.0:
        native = sample_route.adc(audit["operationalPlan"], ratio=host.ratio)
    source = original(audit["operationalPlan"], program["points"])
    host.seconds, host.abort = program.get("quietSeconds", 0.0), abort
    check = round((32768 - source.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
    if record is not None:
        from voltlab.workflow import sample_bytes

        name, (_, saved_x, saved_y, _) = record
        t = name.metadata["样品采集核查"]["series"]
        assert t["request_hex"] == native.request.hex() and t["received"] == source.count
        raw = sample_bytes._words(name, source.count, t["spec"]["mode"]).tobytes()
        host.replay(
            source,
            raw=raw,
            zero=t["spec"]["adc_zero"],
            gain=t["spec"]["adc_gain"],
            internal=False,
            check=bytes.fromhex(t["startup_raw_hex"]),
        )
    else:
        host.replay(source, zero=0.007, gain=0.993, internal=False, check=check)
    assert not host.halted and host.cursor == len(host.rx)
    assert host.get(OBJ + 0x19A8) == int(abort)
    count = host.get(OBJ + 0x1340)
    assert count == (0 if abort else source.count)
    spec = sample_route.channel(native, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)))
    check_control(host, native, program, spec, abort)
    charge = 0.0
    for i, (x, y) in enumerate(zip(host.series(X, count), host.series(Y, count), strict=True)):
        point = spec.sample(host.raw[i * spec.size : (i + 1) * spec.size], i, charge)
        charge = point.charge
        assert x == single((i + 1) * spec.interval), (i, x, spec.interval)
        expected_y = charge if source.method == "CC" else point.value
        assert expected_y == y, (i, y, expected_y)
        if record is not None:
            assert (x, y) == (saved_x[i], saved_y[i]), (i, x, y, saved_x[i], saved_y[i])
    return count


def check_control(host, native, program, spec, abort, *, host_end=False):
    assert bool(host.codes) == bool(host.seconds)
    assert [quiet.current(raw, spec) for raw in host.codes] == host.current
    setup = sample_route.external_setup(native, program["method"])
    # Host yields 1 ms after the two adjacent requests and once on each
    # monitor loop. The driver combines them with each packet's delay.
    expected = [*setup[:-1], *[(quiet.CURRENT, 1)] * len(host.codes)]
    if not abort:
        expected.extend((setup[-1], (native.request, 0)))
    before_exit = len(expected)
    expected.extend(native.finish)
    assert len(expected) == len(host.records)
    delays = [0] * len(expected)
    for n, ms in host.waits:
        if (
            host.codes
            and before_exit - len(host.codes) - (0 if abort else 2)
            <= n
            < before_exit - (0 if abort else 2)
            and ms == 1
        ):
            n += 1
        delays[n - 1] += ms
    if abort or host_end:
        delays[before_exit - 1] -= 100 if abort else 200
    for i, ((tx, echo), (packet, delay)) in enumerate(zip(host.records, expected, strict=True)):
        assert tx == ECHO + packet and echo == ECHO, (i, tx.hex(), packet.hex())
        assert delays[i] == delay, (i, delay, delays[i], host.waits)
    assert host.tx == b"".join(
        tx + (bytes([27, 27]) if host_end and not abort and i == before_exit else b"")
        for i, (tx, _) in enumerate(host.records, 1)
    )


def design(tech, code, ms, quiet_seconds=0.0, start=0.007954):
    f = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    f.update(ei=str(start), qt=str(quiet_seconds), sens=f"1e-{code}")
    if tech == "step":
        f.update(
            steps=f"0.06237:{6 * ms / 1000},-0.03125:{7 * ms / 1000},0:{8 * ms / 1000}",
            cycles="2",
            dt=str(ms / 1000),
        )
    else:
        f.update(count="3", pulse=str(12 * ms / 1000), fast=str(ms / 1000))
        if tech == "ca":
            f.update(el="-0.12619", eh="0.12468", pn="p" if code % 2 else "n")
        else:
            f.update(ef="-0.05411" if code % 2 else "0.04826")
    return dict(name="Native " + tech, tech=tech, basis="raw", area="", fields=f)


def verify_wide(exe):
    """Independently feed the unconverted physical levels to the original code."""
    forbid_serial()
    host = Host(exe)
    runs = total = 0
    for tech in ("ca", "cc", "step"):
        for j, (initial, a, b) in enumerate(
            (
                (0, 3.276, -3.276),
                (0, -3.2767, 3.2767),
                (0, 3.27671, -1.1234),
                (-4.531, -6.117, -4.187),
                (4.3876, 4.9998, 3.9911),
                (0, 7.813, -4.273),
                (-1.35, -8.5, 3.333),
                (0, 8.10, -5.0),
                (9.1, 9.98, 8.433),
                (-8.35, -9.7, -7.112),
            )
        ):
            row = design(tech, 2 + j, 10, 0.05, start=initial)
            f = row["fields"]
            if tech == "ca":
                f.update(eh=str(max(a, b)), el=str(min(a, b)), pn="p" if a > initial else "n")
            elif tech == "cc":
                f.update(ef=str(a))
            else:
                f.update(steps=",".join(f"{v}:0.06" for v in (a, b, initial) * (4 if j % 3 == 0 else 1)))
            for ratio, abort in ((1.0, False), (1.00321, False), (0.991, True)):
                total += compare(host, row, abort, ratio=ratio)
                runs += 1
    return runs, total


def verify_fast(exe):
    """Sub-millisecond grids and the first period selecting each width or filter."""
    forbid_serial()
    host = Host(exe)
    total = runs = 0
    for tech in ("ca", "cc", "step"):
        grid = [
            *range(340, 1000, 10),
            *range(1000, 10001, 100),
            10001,
            29993,
            29994,
            99977,
            99978,
            131471,
            131472,
            131473,
            299931,
            299932,
            999770,
            999771,
        ]
        if tech == "step":
            grid.extend(
                (
                    334,
                    335,
                    339,
                    341,
                    351,
                    355,
                    434,
                    502,
                    604,
                    799,
                    809,
                    811,
                    822,
                    994,
                    1006,
                    2112,
                    2999,
                    3000,
                    3001,
                    16239,
                    198823,
                    191001,
                    1000000,
                )
            )
        else:
            grid.extend((9997700, 9997701, 10000000))
        for j, us in enumerate(grid):
            row = design(tech, j % 12 + 1, Decimal(us) / 1000)
            total += compare(host, row)
            runs += 1
        row = design(tech, 5, Decimal("0.81"), 0.05)
        for aborted in (False, True):
            total += compare(host, row, aborted)
            runs += 1
    return runs, total


def verify(exe):
    forbid_serial()
    host = Host(exe)
    total = runs = 0
    for tech in ("ca", "cc", "step"):
        intervals = (
            (1, 2, 3, 29, 30, 299, 300, 1000)
            if tech == "step"
            else (1, 9, 10, 99, 100, 131, 132, 999, 1000, 9997, 9998, 10000)
        )
        for ms in intervals:
            for code in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12):
                row = design(tech, code, ms)
                total += compare(host, row)
                runs += 1
        for code in (3, 5, 9, 12):
            row = design(tech, code, 5, 0.07, start=-0.00705)
            for abort in (False, True):
                total += compare(host, row, abort)
                runs += 1
    return runs, total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true")
    mode.add_argument("--wide", action="store_true")
    args = parser.parse_args()
    print(
        "21.02 potential steps, runs and matching points:",
        (verify_fast if args.fast else verify_wide if args.wide else verify)(args.exe),
    )
