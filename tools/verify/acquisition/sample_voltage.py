"""Run the original 21.02 i-t routine in memory. No ports, files or electrodes."""

import struct
import sys
from pathlib import Path

from voltlab.acquisition import dummy, ocpt_run
from voltlab.acquisition.checks.native_adc import timed_voltage
from voltlab.acquisition.decoders.adc import single

from .daily_native import OBJ, InternalHost, forbid_serial


class VoltageHost(InternalHost):
    def settings_boundary(self):
        super().settings_boundary()
        self.floats({0x15CC: self.voltage})
        self.em.mem_write(0xD915E8, struct.pack("<f", self.ratio))


def verify(exe):
    forbid_serial()
    host = VoltageHost(exe)
    source = dummy.amperometry(5, 0.1, 10)
    total = 0
    for ratio in (1.0, single(1.00016), single(0.998)):
        host.ratio = ratio
        for volts in (
            0.0,
            0.00509,
            -0.00501,
            -0.12537,
            0.12537,
            0.23456789,
            -3.2767,
            3.2767,
            -3.27671,
            3.27671,
            -10.0,
            -4.0,
            3.277,
            4.0,
            10.0,
        ):
            host.voltage = volts
            check = round((32768 - volts * 32768 / 10) * 50000).to_bytes(4, "little")
            host.replay(source, internal=False, zero=0, gain=1, check=check)
            p = timed_voltage(volts, 100, 10, 4, ratio=ratio)
            commands = [packet for packet, _ in p.setup]
            commands.insert(17, ocpt_run._packet(2))
            commands += [p.request] + [packet for packet, _ in p.finish]
            if (
                host.halted
                or host.cursor != len(host.rx)
                or host.get(OBJ + 0x1340) != 10
                or commands != [tx[2:] for tx, _ in host.records]
            ):
                raise AssertionError((volts, ratio, host.halted))
            total += 1
    return total


def verify_scans(exe):
    from types import SimpleNamespace

    from tests.desktop.test_sample_scan import scan
    from voltlab.acquisition.decoders.adc import sweep
    from voltlab.experiments.sample_route import channel, resolve, scan_bounds

    from .daily_native import Scan
    from .dummy import X, Y

    forbid_serial()
    host = Scan(exe)
    total = 0
    for tech in ("cv", "lsv"):
        for auto in (False, True):
            row = scan(tech, auto)
            program, meta, audit = resolve(row)
            fields = audit["operationalPlan"]["fields"]
            a, lo, hi, up = scan_bounds(fields)
            host.a, host.lo, host.hi, host.up = 1000 * a, 1000 * lo, 1000 * hi, up
            host.legs, host.rate = int(fields.get("cl", 1)), int(fields["v"])
            base = dummy.sweep_check(tech.upper(), 10, 20, up)
            proxy = SimpleNamespace(
                **dict(
                    vars(base),
                    sensitivity=single(float(fields["sens"])),
                    range_code=3,
                    step_mv=int(fields["si"]),
                    timing=program.timing,
                )
            )
            check = round((32768 - a * 32768 / 10) * 50000).to_bytes(4, "little")
            host.replay(proxy, zero=0, gain=1, internal=False, check=check)
            commands = [p for p, _ in program.setup]
            commands.insert(17, ocpt_run._packet(2))
            commands += [program.request] + [p for p, _ in program.finish]
            count = host.get(OBJ + 0x1340)
            assert not host.halted and host.cursor == len(host.rx) and count == meta["points"]
            assert commands == [tx[2:] for tx, _ in host.records]
            spec = channel(program, audit, dict(zero=0.0, gain=1.0))
            xs = list(sweep(spec, a, lo, hi, up))
            ys = [
                spec.sample(host.raw[i * spec.size : (i + 1) * spec.size], i, 0.0).value
                for i in range(count)
            ]
            for address, actual in [(X, xs), (Y, ys)]:
                expected = list(host.series(address, count))
                if expected != actual:
                    ix = next(i for i, (x, y) in enumerate(zip(expected, actual)) if x != y)
                    raise AssertionError(
                        (
                            tech,
                            auto,
                            address,
                            ix,
                            expected[ix],
                            actual[ix],
                            max(abs(x - y) for x, y in zip(actual, expected)),
                        )
                    )
            total += count
    return total


if __name__ == "__main__":
    print(verify_scans(Path(sys.argv[1])), "CV/LSV points and original packets match")
    print(verify(Path(sys.argv[1])), "external i-t 21.02 programs match")
