"""Isolate the two current conventions from sweep direction in 21.02."""

import csv
import sys
from pathlib import Path

import numpy as np

from tools.verify.analysis.autopeak import Reference
from voltlab.formats.dataio import bundle
from voltlab.workflow.pipeline import prepare


def compare(folder, dest):
    ref = Reference(folder / "chi660e.exe")
    rows = []
    for file in sorted(folder.glob("cv*.bin")):
        name, (_, xx, yy, _) = bundle(file)[0]
        for j, (x, y) in enumerate(zip(np.split(xx, 2), np.split(yy, 2)), 1):
            step = abs(x[1] - x[0])
            sweep = 1 if x[0] > x[-1] else -1
            for cathodic in (True, False):
                sign = "cathodic" if cathodic else "anodic"
                signal = y if cathodic else -y
                for shape in ("diffusion", "gaussian"):
                    for width in (0.2, 0.35, 0.5):
                        opts = dict(
                            mode="autopeak",
                            currentSign=sign,
                            peakShape=shape,
                            searchWidth=width,
                            peakSign="scan",
                            area=1.0,
                            paper=dict(unit="auto"),
                        )
                        expected = [
                            r
                            for r in ref.run(x, signal, shape, width, step, sweep, cathodic=cathodic)
                            if r[2] != 0
                        ]
                        labels, out, notes = prepare([(name, ("E", x, signal, None))], opts)
                        actual = [
                            [v["Ep / V"], v["Eh / V"], v["ip / A"], v["面积 / (V A)"]]
                            for _, v in out.metrics
                        ]
                        assert len(actual) == len(expected), (file, j, sign, shape, width)
                        if expected:
                            diff = abs(np.asarray(actual) - np.asarray(expected)[:, :4]).max(axis=0)
                            assert (diff <= [1e-7, 1e-7, 1e-11, 1e-12]).all(), (file, sign, diff)
                        rows.append([file.name, j, sign, shape, width, len(actual), "OK"])
    with dest.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file", "segment", "positive", "shape", "width", "peaks", "checked"])
        writer.writerows(rows)
    print(len(rows), "groups,", sum(r[-2] for r in rows), "reported peaks matched")


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
