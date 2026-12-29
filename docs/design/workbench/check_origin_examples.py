"""Create and check three synthetic native figures, without connecting a station."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
KINDS = ("lsv", "eis", "it")
BOOK = "[VoltLab]Sheet1"


def inputs():
    text = (HERE / "example-data.js").read_text(encoding="utf-8")
    return json.loads(text.removeprefix("const examples = ").removesuffix(";\n"))


def figure_data(kind, data, labels):
    x, y, *z = np.array(data[kind]).T
    if kind == "lsv":
        columns = np.column_stack((x, y, x - data["offset"], y * data["area"]))
        names = ["Potential", "Current density", "Raw Ag/AgCl 3 M KCl", "Current"]
        units = ["V vs. RHE", "mA cm⁻²", "V", "mA"]
        titles = labels["polarization"]["x"]["rhe"], labels["polarization"]["y"]["geometricArea"]
        return columns, names, units, titles, (0, 1.2, 0.2), (0, 9, 2)
    if kind == "eis":
        columns = np.column_stack((y, z[0], x, -z[0]))
        titles = tuple(labels["eis_nyquist"][axis]["ohm"] for axis in "xy")
        return (
            columns,
            ["Real", "Negative imaginary", "Frequency", "Imaginary"],
            ["Ω", "Ω", "Hz", "Ω"],
            titles,
            (0, 40, 10),
            (0, 20, 5),
        )
    return (
        np.column_stack((x, y, y * data["area"])),
        ["Time", "Current density", "Current"],
        ["s", "mA cm⁻²", "mA"],
        (labels["it"]["x"]["seconds"], labels["it"]["y"]["geometricArea"]),
        (0, 1800, 500),
        (20, 28, 2),
    )


def template(op, kind, spec, target):
    from origin_native import origin_text, style_graph

    columns, names, units, titles, xlim, ylim = spec
    op.new()
    sheet = op.new_sheet("w", lname=f"VoltLab synthetic {kind.upper()}")
    sheet.get_book().name = "VoltLab"
    assert sheet.lt_range() == BOOK
    sheet.cols = len(names)
    for index, (values, name, unit) in enumerate(zip(columns.T, names, units, strict=True)):
        values = values if index != 1 else values * 0.95
        comments = "Synthetic data | geometric area 0.196 cm2"
        if kind == "lsv":
            comments += " | Ag/AgCl 3 M KCl + 0.97908 V to RHE | pH 13 | 25 C"
        sheet.from_list(index, values.tolist(), name, unit, comments, axis="X" if index == 0 else "Y")

    graph = op.new_graph(template="line")
    layer = graph[0]
    layer.add_plot(sheet, coly=1, colx=0, type="l")
    layer.rescale()
    graph.activate()
    layer.activate()
    op.lt_exec(
        "label -r legend; layer.x2.showAxes=1; layer.y2.showAxes=1; layer.x2.ticks=0; layer.y2.ticks=0;"
    )
    layer.set_xlim(*xlim)
    layer.set_ylim(*ylim)
    for axis, title in zip("xy", titles, strict=True):
        layer.axis(axis).title = origin_text(title)
    style_graph(
        op,
        graph,
        {
            "font": "Arial",
            "colors": ["#111111"],
            "tick_pt": 18,
            "title_pt": 22,
            "axis_pt": 1.5,
            "line_pt": 3,
        },
    )
    if kind == "eis":
        op.lt_exec("layer.unit=1;layer.height=55;layer.top=12;doc -uw;")
    if not op.save(str(target)):
        raise RuntimeError(f"Could not save template {target.name}")


def fill(progid, source, columns, target):
    import pythoncom
    from win32com.client import DispatchEx

    # Use the identified in-process Orglab class directly. Never create an alias
    # under Origin's COM identifiers or fall back to the Origin application.
    app = DispatchEx(progid, clsctx=pythoncom.CLSCTX_INPROC_SERVER)
    app._FlagAsMethod("Load", "Save", "FindWorksheet")
    if not app.Load(str(source)):
        raise RuntimeError(f"Orglab could not load {source.name}")
    sheet = app.FindWorksheet(BOOK)
    if sheet.Rows != columns.shape[0] or sheet.Cols != columns.shape[1]:
        raise ValueError("Template dimension mismatch")
    sheet._FlagAsMethod("SetData")
    if not sheet.SetData(columns.tolist(), 0, 0) or not app.Save(str(target)):
        raise RuntimeError(f"Orglab write failed for {target.name}")


def verify(op, kind, spec, project, scratch, make_png=False):
    from origin_native import origin_text, reopen

    columns, _, _, titles, xlim, ylim = spec
    graph = reopen(op, project, None)
    sheet = op.find_sheet("w", BOOK)
    layer = graph[0]
    plots = layer.plot_list()
    assert len(plots) == 1
    np.testing.assert_allclose(layer.xlim, xlim)
    np.testing.assert_allclose(layer.ylim, ylim)
    for axis, title in zip("xy", titles, strict=True):
        assert layer.axis(axis).title == origin_text(title)
    for index, expected in enumerate(columns.T):
        np.testing.assert_allclose(sheet.to_list(index), expected, atol=1e-12, rtol=1e-12)

    png = project.with_suffix(".png") if make_png else scratch / "reopened.png"
    graph.save_fig(str(png), width=1500)
    sheet.from_list(1, (columns[:, 1] * 0.93).tolist())
    op.lt_exec("doc -uw;")
    alt = scratch / "edited.png"
    graph.save_fig(str(alt), width=1500)
    with Image.open(png) as original, Image.open(alt) as changed:
        original_pixels = np.asarray(original.convert("RGB"))
        if not make_png:
            with Image.open(project.with_suffix(".png")) as preview:
                np.testing.assert_array_equal(original_pixels, np.asarray(preview.convert("RGB")))
        changed_pixels = np.asarray(changed.convert("RGB"))
        assert original_pixels.shape == changed_pixels.shape
        difference = np.count_nonzero(original_pixels != changed_pixels)
        assert difference > 500
    print(f"{kind}: {len(columns)} rows, {len(columns.T)} columns, axes and edit verified")
    op.new()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill-scripts", required=True, type=Path)
    parser.add_argument("--progid", default="OrgLab1040.Application")
    parser.add_argument(
        "--output",
        type=Path,
        help="New directory for generated pairs. Omit to check the checked-in examples.",
    )
    parser.add_argument(
        "--allow-origin", action="store_true", help="Allow a separate local Origin instance."
    )
    args = parser.parse_args()
    if not args.allow_origin:
        parser.error("A private Origin instance requires --allow-origin")
    if not args.progid.startswith("OrgLab") or not args.progid.endswith(".Application"):
        parser.error("Expected an Orglab component ProgID")
    sys.path.insert(0, str(args.skill_scripts.resolve(strict=True)))
    from origin_session import origin_session

    labels = json.loads(
        (Path.home() / ".codex" / "chart-presets" / "electrodesk.json").read_text(encoding="utf-8")
    )["axisLabels"]
    data = inputs()
    specs = {kind: figure_data(kind, data, labels) for kind in KINDS}

    with tempfile.TemporaryDirectory(prefix="voltlab-origin-proof-") as temporary:
        scratch = Path(temporary)
        if args.output is None:
            with origin_session() as op:
                for kind in KINDS:
                    project = HERE / "figures" / f"NF-07-{kind.upper()}.opju"
                    verify(op, kind, specs[kind], project, scratch)
            return
        output = args.output.resolve()
        output.mkdir()
        # This process only loads the component after making the templates.
        with origin_session() as op:
            for kind in KINDS:
                template(op, kind, specs[kind], scratch / f"{kind}.opju")
        for kind in KINDS:
            fill(
                args.progid,
                scratch / f"{kind}.opju",
                specs[kind][0],
                output / f"NF-07-{kind.upper()}.opju",
            )
        with origin_session() as op:
            for kind in KINDS:
                verify(
                    op, kind, specs[kind], output / f"NF-07-{kind.upper()}.opju", scratch, make_png=True
                )


if __name__ == "__main__":
    main()
