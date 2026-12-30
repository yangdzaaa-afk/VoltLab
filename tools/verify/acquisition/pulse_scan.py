"""Compare native 21.02 pulse requests, ADC values and switch waits in memory."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks import pulse_scan
from voltlab.acquisition.decoders.adc import single

from .daily_native import forbid_serial
from .dummy import InternalHost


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


def verify(exe):
    if not __debug__:
        raise RuntimeError("原厂逐字节核对不能关闭断言")
    forbid_serial()
    host = InternalHost(exe)
    runs = points = 0
    for cfg in cases():
        plan = pulse_scan.resolve(cfg)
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
    runs, points = verify(parser.parse_args().exe)
    print(f"21.02 pulse replay: {runs} runs, {points} points (no USB)")
