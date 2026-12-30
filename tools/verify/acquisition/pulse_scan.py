"""Compare native 21.02 pulse requests, ADC values and switch waits in memory."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks import amperometric, pulse_scan
from voltlab.acquisition.decoders.adc import single

from .daily_native import forbid_serial
from .dummy import InternalHost, X, Y
from .we1_range_native import TimedHost


class PulseHost(TimedHost):
    """Use the constructor capacity even for a multi-channel 4000-cycle run."""

    def series(self, address, count):
        if address == X:
            return super().series(X, count)
        assert Y <= address and address + 4 * count <= Y + 4 * self.history.INITIAL[0]
        return InternalHost.series(self, self.history.Y + (address - Y), count)


def cases():
    for start, end in ((-15, 15), (15, -15)):
        for amp in (25, -25):
            yield dict(
                method="DPV",
                start_mv=start,
                end_mv=end,
                step_mv=2,
                amplitude_mv=amp,
                width_ms=50,
                sample_us=16700,
                period_ms=200,
            )
        for width, sample in ((40, 7900), (40, 16700), (50, 15700), (50, 15800)):
            yield dict(
                method="NPV",
                start_mv=start,
                end_mv=end,
                step_mv=1,
                width_ms=width,
                sample_us=sample,
                period_ms=150,
            )
        for hz in (8, 15, 83, 84):
            yield dict(method="SWV", start_mv=start, end_mv=end, step_mv=3, amplitude_mv=5, frequency=hz)
    # Dry compilation well beyond the passive fixture. 56 Hz exercises x87
    # midpoint rounding on the fifth generated point with zero offset.
    yield dict(method="SWV", start_mv=492, end_mv=626, step_mv=17, amplitude_mv=381, frequency=56)
    yield dict(
        method="DPV",
        start_mv=-300,
        end_mv=600,
        step_mv=5,
        amplitude_mv=25,
        width_ms=50,
        sample_us=16700,
        period_ms=200,
    )


def double_cases():
    for start, end, step, amp, w1, w2, sample, period in (
        (-15, 15, 2, 10, 40, 60, 16700, 200),
        (15, -15, 3, 5, 50, 50, 7900, 200),
        (300, -150, 5, -25, 25, 30, 7500, 150),
        (-120, 80, 10, 40, 10, 11, 5000, 100),
        (-10, 10, 1, 5, 2, 2, 1000, 50),
        (10, -10, 1, 5, 4, 20, 1100, 50),
        (10, -10, 1, 5, 4, 20, 1000, 50),
        (-10, 10, 1, 5, 32, 20, 2100, 100),
        (-10, 10, 1, 5, 32, 20, 2000, 100),
    ):
        yield dict(
            method="DNPV",
            start_mv=start,
            end_mv=end,
            step_mv=step,
            amplitude_mv=amp,
            width_ms=w1,
            second_ms=w2,
            sample_us=sample,
            period_ms=period,
        )


def timed_cases():
    for method, levels in (("DPA", [0, 6, -10]), ("TPA", [0, 3, 10]), ("DDPA", [0, 10, -10, 0, -7, 10])):
        edge = 30 if method == "DDPA" else 45
        for ms in (edge - 1, edge, 10 * edge - 1, 10 * edge):
            times = [100, ms, 550] + ([50, 450, 600] if method == "DDPA" else [])
            yield dict(method=method, levels_mv=levels, times_ms=times, cycles=11)
    yield dict(method="DPA", levels_mv=[0, 6, -10], times_ms=[100, 77, 130], cycles=11)
    yield dict(
        method="DDPA", levels_mv=[0, 10, -10, 0, -7, 10], times_ms=[50, 29, 250, 50, 450, 387], cycles=11
    )
    yield dict(method="TPA", levels_mv=[0, 3, 10], times_ms=[100, 470, 550], cycles=11)


def long_cases():
    # The small default emulator arrays trigger display decimation well
    # before the acquisition limit, particularly with four DDPA columns.
    for cfg in list(timed_cases())[-3:]:
        yield dict(cfg, cycles=4000)


def verify(exe, *, double_only=False):
    if not __debug__:
        raise RuntimeError("原厂逐字节核对不能关闭断言")
    forbid_serial()
    host = PulseHost(exe)
    runs = points = 0
    selected = (
        double_cases() if double_only else (*cases(), *timed_cases(), *long_cases(), *double_cases())
    )
    for cfg in selected:
        plan = amperometric.sequence(cfg) if "times_ms" in cfg else pulse_scan.resolve(cfg)
        check = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000).to_bytes(4, "little")
        for internal in (True, False):
            zero = 0.0 if plan.frequency == 56 else single(0.007)
            n = host.verify(plan, internal=internal, check=check, zero=zero, gain=single(0.993))
            assert n == plan.count, (cfg, internal, n)
            runs += 1
            points += n
    return runs, points


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--double-only", action="store_true", help="仅核对 DNPV 双脉冲")
    args = parser.parse_args()
    runs, points = verify(args.exe, double_only=args.double_only)
    print(f"21.02 pulse replay: {runs} runs, {points} points (no USB)")
