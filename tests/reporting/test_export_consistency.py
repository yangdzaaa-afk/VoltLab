"""Offline checks of the same view across raster, vector and numeric exports."""

import base64
import io
import re
from copy import deepcopy
from xml.etree import ElementTree

import numpy as np
import pytest
from openpyxl import load_workbook
from PIL import Image

from tests.reporting.test_panels import config, examples
from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting import panels
from voltlab.reporting.paper import STYLE, chart
from voltlab.workflow.pipeline import prepare


def svg_geometry(data):
    root = ElementTree.fromstring(data)
    view = tuple(map(float, root.attrib["viewBox"].split()))
    # SVG uses random clip/glyph IDs and timestamps. Compare paths and positions
    # without those serialization-only details, and the visible text comments.
    paths = [
        (e.tag, e.get("d"), e.get("transform"), e.get("x"), e.get("y"))
        for e in root.iter()
        if e.tag.rsplit("}", 1)[-1] in ("path", "g", "use", "rect")
    ]
    return view, paths, re.findall(rb"<!-- (.*?) -->", data, flags=re.S)


def compare_page_size(view, png, pdf, page):
    w, h = view[2:]
    with Image.open(io.BytesIO(png)) as im:
        assert im.format == "PNG"
        assert im.width == pytest.approx(w / 72 * STYLE["exportDpi"], abs=1)
        assert im.height == pytest.approx(h / 72 * STYLE["exportDpi"], abs=1)
    sizes = re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
    assert tuple(map(float, sizes[page])) == pytest.approx((w, h), rel=1e-6)


def font_kinds(pdf):
    return set(re.findall(rb"/Subtype /(Type3|CIDFontType2)", pdf))


def test_current_multicurve_plot_and_raw_workbook_share_one_settings_snapshot(monkeypatch):
    api = Api()
    raw = []
    for i, n in enumerate((31, 47)):
        name = TraceName(f"sample-{i + 1}.csv")
        name.technique = "LSV"
        x = np.linspace(0.0, 1.0, n)
        y = (x + i) * 1e-3
        raw.append((name, ("E", x, y, None)))
    api._add(raw)
    payload = dict(
        ids=[0, 1],
        o=dict(
            mode="raw",
            basis="original",
            paper=dict(
                unit="mA",
                rangeX="Potential (V, raw ref)",
                rangeY="Current (mA)",
                xmin="0.2",
                xmax="0.4",
                ymin="0.1",
                ymax="1.4",
                legend="on",
                series=[dict(name="sample-2.csv", alias="Sample B", color="#2266aa")],
            ),
        ),
    )
    monkeypatch.setattr(dialogs, "save_as", lambda name, content: content)
    preview = api._dispatch("preview", deepcopy(payload))
    assert preview[-1]["x"] == [0.2, 0.4] and preview[-1]["y"] == [0.1, 1.4]
    assert [t["label"] for t in preview[-1]["traces"]] == ["sample-1", "Sample B"]
    svg, png, pdf, xlsx = (api._dispatch(fmt, deepcopy(payload)) for fmt in ("svg", "png", "pdf", "xlsx"))
    visible = svg_geometry(base64.b64decode(preview[0]))
    assert svg_geometry(svg) == visible
    compare_page_size(visible[0], png, pdf, 0)
    wb = load_workbook(io.BytesIO(xlsx), read_only=True, data_only=True)
    try:
        for i, (_, (_, x, y, _)) in enumerate(raw, 1):
            values = list(wb[f"原始{i}"].values)
            assert len(values[2:]) == len(x)
            np.testing.assert_allclose([v[0] for v in values[2:]], x)
            np.testing.assert_allclose([v[1] for v in values[2:]], y)
    finally:
        wb.close()


def test_multi_panel_current_page_png_svg_and_all_pdf_use_the_same_view_and_fonts():
    inputs = examples()
    cfg = config()
    cfg["entries"].extend([dict(id=4, mode="bode"), dict(id=4, mode="negative")])
    before = [
        (name, (kind, x.copy(), y.copy(), None if f is None else f.copy()))
        for name, (kind, x, y, f) in inputs
    ]

    def export(fmt, page):
        return panels.dispatch(dict(cfg, format=fmt, page=page), inputs, prepare, lambda _, data: data)

    pdf = export("pdf", 0)
    assert pdf.count(b"/Type /Page ") == 2
    # Matplotlib's font embedding option is consumed when saving a PDF. A
    # panel export must not escape the shared journal style's rc_context.
    single = chart(prepare([inputs[0]], {}), "pdf")
    assert font_kinds(pdf) == font_kinds(single)
    for page in range(2):
        preview = export("preview", page)
        actual = svg_geometry(base64.b64decode(preview["image"]))
        assert preview["pages"] == 2
        assert actual == svg_geometry(export("svg", page))
        compare_page_size(actual[0], export("png", page), pdf, page)
    assert preview["details"][-1]["labels"] == ("Frequency (Hz)", "−Phase angle (°)")
    for (name, data), (n, saved) in zip(inputs, before, strict=True):
        assert name == n and data[0] == saved[0]
        for source, copy in zip(data[1:], saved[1:], strict=True):
            np.testing.assert_array_equal(source, copy)
