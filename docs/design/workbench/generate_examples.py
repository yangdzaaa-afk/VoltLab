"""Rebuild synthetic arrays, the replay graph and the raw-scale preview."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import MultipleLocator
from PIL import Image

PRESET_PATH = Path.home() / ".codex" / "chart-presets" / "electrodesk.json"
sys.path.insert(0, str(PRESET_PATH.parent))
from matplotlib_style import chart_style, finish_axes  # noqa: E402

from voltlab.reporting.paper import nice_step

OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(parents=True, exist_ok=True)
PRESET = json.loads(PRESET_PATH.read_text(encoding="utf-8"))


def locators(ax, xlo: float, xhi: float, ylo: float, yhi: float) -> None:
    ax.xaxis.set_major_locator(MultipleLocator(nice_step(xlo, xhi)))
    ax.yaxis.set_major_locator(MultipleLocator(nice_step(ylo, yhi)))


def frame(name):
    """Locate the closed plot box on this particular exported page."""
    with Image.open(OUT / f"{name}.png") as page:
        ink = np.asarray(page.convert("L")) < 150
        result = [page.width, page.height]
        for axis in (0, 1):
            density = ink.sum(axis=axis)
            edges = np.flatnonzero(density > 0.65 * density.max())
            left, right = np.split(edges, np.where(np.diff(edges) > 1)[0] + 1)
            result.extend([float(left.mean()), float(right.mean())])
        return result


with chart_style("single", figsize_mm=(234, 148)):
    figure, ax = plt.subplots()
    figure.subplots_adjust(left=0.19, right=0.94, top=0.93, bottom=0.21)
    potential = np.linspace(0.0, 1.2, 241)
    current_density = 0.12 + 0.045 * np.exp(-(((potential - 0.48) / 0.12) ** 2))
    current_density += 8.0 / (1 + np.exp(-(potential - 0.88) * 13))
    (curve,) = ax.plot(potential, current_density)
    ax.set(
        xlabel=PRESET["axisLabels"]["polarization"]["x"]["rhe"],
        ylabel=PRESET["axisLabels"]["polarization"]["y"]["geometricArea"],
    )
    ax.set_xlim(0, 1.2)
    locators(ax, 0.0, 1.2, 0.0, float(current_density.max()))
    finish_axes(ax)
    offset = 0.210 + 0.05916 * 13.0
    area = 0.196
    curve.set_data(potential - offset, current_density * area)
    ax.set(
        xlabel=PRESET["axisLabels"]["polarization"]["x"]["rawReference"],
        ylabel="Current (mA)",
        ylim=(0, 1.65),
    )
    ax.set_xlim(-offset, 1.2 - offset)
    locators(ax, -offset, 1.2 - offset, 0, 1.65)
    figure.savefig(OUT / "lsv-raw.png", dpi=190)
    plt.close(figure)

frequency = np.geomspace(100_000, 0.1, 48)
real = 9.0 + 26.0 / (1 + (frequency / 42.0) ** 0.82)
imag = 18.0 * (frequency / 42.0) ** 0.82 / (1 + (frequency / 42.0) ** 1.64)

seconds = np.linspace(0, 1800, 121)
current = 24.0 + 2.6 * np.exp(-seconds / 220.0) + 0.38 * np.sin(seconds / 64)

catalog = {
    "offset": offset,
    "area": area,
    "lsv": np.column_stack((potential, current_density)).round(10).tolist(),
    "eis": np.column_stack((frequency, real, imag)).round(10).tolist(),
    "it": np.column_stack((seconds, current)).round(10).tolist(),
    "frames": {name: frame(name) for name in ("lsv-raw", "NF-07-LSV", "NF-07-EIS", "NF-07-IT")},
}
(OUT.parent / "example-data.js").write_text(
    "const examples = " + json.dumps(catalog, separators=(",", ":")) + ";\n",
    encoding="utf-8",
)
