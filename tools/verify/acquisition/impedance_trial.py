"""Apply the vendor's in-memory numerical kernels to simulated I/V windows only."""

import argparse
from dataclasses import replace
from pathlib import Path

import numpy as np

from tools.verify.acquisition.fft_adc import Frequency
from voltlab.acquisition.decoders import window_review
from voltlab.data import TraceName
from voltlab.desktop.controllers.trials import create
from voltlab.experiments.methods import FIELDS, METHODS


def cases():
    for mode in ("ft", "single", "galv"):
        yield (
            "eis",
            dict(
                high=2000000,
                low=0.00001,
                ppd=2,
                impedance=mode,
                avgLow=21,
                avgHigh=1.3,
                n1=4,
                n2=5,
                n3=3,
                n4=2,
            ),
        )
    for key in ("impe", "impt"):
        for f in (0.1, 7, 10, 50, 2000, 100000):
            kw = (
                dict(ei=-0.01, ef=0.01, si=3)
                if key == "impe"
                else dict(zdt=2, duration=7 * max(2, 3 / f))
            )
            yield key, dict(kw, freq=f, zcycles=3, amp=5)


def compare(exe):
    native = Frequency(exe)
    cases_done = n = exact = exact_parts = 0
    worst = 0.0
    for key, kwargs in cases():
        fields = {k: FIELDS[k][1] for k in METHODS[key][1]}
        fields.update(kwargs, auto="on")
        row = dict(name="核对", basis="raw", tech=key, fields=fields, ref=dict(kind="ags", ph=7, temp=25))
        z = create("impedance", row)
        with z.open() as (fp, c, _):
            while c.advance(fp):
                pass
            assert c.count == z.planned and not c.issue
            item = c.traces(TraceName)[0]
        spec = window_review.restore(item)
        local = window_review.review(item).T
        for j, raw in enumerate(item[0].frames):
            setting = spec.settings[j]
            vendor, components = native.run(replace(spec, length=1, settings=[setting]), raw)
            a = spec.sample(raw, j + 1, None).auxiliary
            expected = (a[5], *a[8:12], *a[13:15])
            err = abs(complex(*local[j]) - complex(*vendor)) / abs(complex(*vendor))
            assert err < 1.0e-5 and np.allclose(expected, components, rtol=2e-5, atol=1e-10), (
                key,
                setting,
                err,
                components,
                expected,
            )
            worst = max(worst, err)
            n += 1
            exact += int(tuple(local[j]) == vendor)
            exact_parts += int(expected == components)
        cases_done += 1
    print(
        f"离线阻抗试读 {cases_done} 组，共 {n} 对窗。实虚部完全一致 {exact} 对，频点、分量、相位和幅值完全一致 {exact_parts} 对，最大相对差 {worst:.6g}。"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    compare(parser.parse_args().exe)
