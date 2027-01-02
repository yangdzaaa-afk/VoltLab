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
        elif p.method == "STEP":
            # Feed requested widths to the original parser, never n × dt.
            self.floats(
                {
                    0x1728 + 4 * (i % 6) + (0x60 if i >= 6 else 0): float(t / 1000)
                    for i, t in enumerate(p.durations_ms)
                }
            )


class AuxiliaryHost(Host):
    def __init__(self, exe):
        from unicorn import UC_HOOK_CODE

        super().__init__(exe)
        self.load(0x722F20, 0x727200)
        for addr in (0x7C9A80, 0x7C99F0, 0x7C9B30):
            self.em.hook_add(UC_HOOK_CODE, self.next_byte, begin=addr, end=addr)

    def settings_boundary(self):
        super().settings_boundary()
        self.put(OBJ + 0x19B4, 1)

    def observe(self, em, addr, *args):
        if addr != 0x7CC592 or self.frames[-1][0] != 16:
            return super().observe(em, addr, *args)
        from .dummy import Host as Transport

        Transport.observe(self, em, addr, *args)
        n = self.get(OBJ + 0x1B88)
        mode = self.get(OBJ + 0x1B94)
        d = int(self.f(0x1E3C))
        assert mode in (24, 25) and n == self.plan.count and self.cursor == len(self.rx)
        if self.raw is None:
            self.raw = b"".join(
                ((b + i % 100) * d + i % d).to_bytes(mode - 20, "little")
                for i in range(n)
                for b in (32200, 36452)
            )
        assert len(self.raw) == 2 * n * (mode - 20)
        self.payload = True
        self.rx += self.raw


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
    paired = bool(program.get("auxiliaryVoltage"))
    assert paired == isinstance(host, AuxiliaryHost)
    if record is not None:
        from voltlab.workflow import sample_bytes

        name, (_, saved_x, saved_y, _) = record
        t = name.metadata["样品采集核查"]["series"]
        assert t["request_hex"] == native.request.hex() and t["received"] == source.count
        raw = sample_bytes._words(name, source.count, name.metadata["每点字节数"]).tobytes()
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
    aux = dict(zero=host.f(0x1824), gain=host.f(0x182C)) if paired else None
    if paired:
        offset = host.get(OBJ + 0x1348) // 2
        voltage = (
            struct.unpack(f"<{count}f", host.em.mem_read(host.get(OBJ + 0x1980) + 4 * offset, 4 * count))
            if count
            else ()
        )
    spec = sample_route.channel(
        native, audit, dict(zero=host.f(0x1820), gain=host.f(0x1828)), auxiliary=aux
    )
    check_control(host, native, program, spec, abort)
    charge = 0.0
    for i, (x, y) in enumerate(zip(host.series(X, count), host.series(Y, count), strict=True)):
        point = spec.sample(host.raw[i * spec.size : (i + 1) * spec.size], i, charge)
        if paired:
            assert spec.voltage(host.raw[i * spec.size : (i + 1) * spec.size]) == voltage[i], i
        charge = point.charge
        assert x == single((i + 1) * spec.interval), (i, x, spec.interval)
        expected_y = charge if source.method == "CC" else point.value
        assert expected_y == y, (i, y, expected_y)
        if record is not None:
            assert (x, y) == (saved_x[i], saved_y[i]), (i, x, y, saved_x[i], saved_y[i])
    if paired and count:
        assert charge == host.f(0x1814)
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


def verify_auxiliary(exe):
    forbid_serial()
    host = AuxiliaryHost(exe)
    runs = total = 0
    for us in (5000, 5100, 10000, 10001, 29994, 99978, 131871, 131872, 131873, 200000, 9997000, 10000000):
        for code in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12) if us in (5000, 200000) else (3, 4):
            row = design("ca", code, Decimal(us) / 1000)
            row["fields"]["aux"] = "on"
            total += compare(host, row, ratio=1.001)
            runs += 1
    for abort in (False, True):
        row = design("ca", 5, 15, 0.07, start=-0.00705)
        row["fields"]["aux"] = "on"
        total += compare(host, row, abort)
        runs += 1
    return runs, total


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


def verify_durations(exe):
    """Off-grid pulse widths, including high gains and both voltage inputs."""
    forbid_serial()
    host, pair = Host(exe), AuxiliaryHost(exe)
    total = runs = 0
    for tech in ("ca", "cc", "step", "paired"):
        for us in (5_000, 10_000, 300_000) if tech == "paired" else (350, 1_100, 10_000, 300_000):
            for code in (4, 9, 10, 11, 12):
                row = design("ca" if tech == "paired" else tech, code, Decimal(us) / 1000)
                f = row["fields"]
                f["durationPolicy"] = "native"
                if tech == "step":
                    f["steps"] = ",".join(
                        f"{v}:{(n * us + us // 2) / 1e6}"
                        for n, v in ((12, 0.0591), (13, -0.042), (16, 0.007))
                    )
                else:
                    f["pulse"] = str((12 * us + us // 2) / 1e6)
                    if tech == "paired":
                        f["aux"] = "on"
                total += compare(pair if tech == "paired" else host, row)
                runs += 1
    return runs, total


def verify(exe):
    forbid_serial()
    host = Host(exe)
    runs, total = verify_durations(exe)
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
    mode.add_argument("--auxiliary", action="store_true")
    args = parser.parse_args()
    print(
        "21.02 potential steps, runs and matching points:",
        (
            verify_auxiliary
            if args.auxiliary
            else verify_fast
            if args.fast
            else verify_wide
            if args.wide
            else verify
        )(args.exe),
    )
