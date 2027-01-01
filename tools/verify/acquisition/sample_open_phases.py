"""Compare non-default open phases, startup and host stop in the offline 21.02 host."""

import argparse
from pathlib import Path

from . import sample_chrono_pulse, sample_pulse
from .daily_native import forbid_serial


def verify(exe):
    forbid_serial()
    points = finished = interrupted = 0
    for tech in ("dnpv", "dpa", "ddpa", "tpa"):
        test = sample_pulse if tech == "dnpv" else sample_chrono_pulse
        host = test.Host(exe)
        phases = [(True, False)]
        if tech == "ddpa":
            phases += [(False, True), (True, True)]
        for first, second in phases:
            for code, qt in ((3, 0), (6, 0.07), (10, 0.05)):
                row = test.design(tech, code, qt=qt)
                settings = row["fields"]
                settings["open1"] = "on" if first else "off"
                if tech == "ddpa":
                    settings.update(open2="on" if second else "off", cleanT2="0.052")
                if tech == "dnpv" and qt:
                    settings["ef"], settings["ei"] = settings["ei"], settings["ef"]
                if tech == "tpa" and qt:
                    settings["incr"] = "5"
                points += test.compare(host, row)
                finished += 1
                if qt:
                    assert test.compare(host, row, abort=True) == 0
                    interrupted += 1
    return finished, interrupted, points


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("Open phase runs, stops and points:", verify(parser.parse_args().exe))
