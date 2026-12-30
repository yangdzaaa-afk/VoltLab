"""Check the native CP priority byte and variable-length channel split, without USB."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks import we1_cp
from voltlab.acquisition.checks.chronopotentiometry import cp

from .chronopotentiometry import TaggedHost
from .current_ramp import calibration
from .daily_native import forbid_serial


def frames(p):
    c = calibration(p)
    spec = p.channel(c)

    def adc(tag, volts):
        count = round((32768 + (volts * c["gain"] + c["zero"]) * 32768 / p.span) * spec.divider)
        return bytes([tag]) + count.to_bytes(4, "little")

    for i, n in enumerate((11, 14, 7)):
        tag = int(p.first == "a") ^ (i % 2)
        for j in range(1, n + 1):
            yield adc(tag, -spec.amplification * (-0.026, 0.022)[tag] * j / n)
        for j in range(p.counts[tag + 2]):
            yield adc(3 - tag, (0.10, -0.10)[tag] / (1 + j))
    yield bytes([99])


def verify(exe):
    if not __debug__:
        raise RuntimeError("原厂逐字节核对不能关闭断言")
    forbid_serial()
    host = TaggedHost(exe)
    result = []
    for first in ("c", "a"):
        for holds in (False, True):
            p = cp(
                0.040,
                -0.038,
                0.4,
                0.3,
                3,
                10000,
                first=first,
                low=-0.025,
                high=0.021,
                low_hold=0.1 * holds,
                high_hold=0.15 * holds,
                timed=False,
            )
            data = b"".join(frames(p))
            count = host.compare(p, data, selector=0)
            assert p.request(host.coeff)[44:46] == bytes(2)
            transitions = we1_cp.Switching(p)
            rec = p.decode(data, host.coeff)
            for point in rec.points:
                transitions.accept(point.tag, point.value)
            assert rec.complete and transitions.finish() == [11, 14, 7]
            assert count == len(rec.points) == 32 + p.current_count
            result.append(count)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("21.02 CP potential priority, points per replay (no USB)", verify(parser.parse_args().exe))
