"""Candidate-only native legend check; fixed event, temporary synthetic data."""

import argparse
import json
import re
import sys
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from tools.verify.origin import reopen, template
from voltlab.reporting import native_figure
from voltlab.reporting.origin import sheets, specification, worker
from voltlab.workflow.pipeline import prepare


def event_source():
    baseline = template.SCRIPT.read_text(encoding="ascii")
    marker = "        legend.background = 0;\n"
    assert baseline.count(marker) == 1
    return baseline.replace(marker, marker + "        if (vlView[46] > 1) label -al $(vlView[46]);\n")


def legend_rows(entries, columns):
    """Matplotlib fills columns; Origin label -al fills rows.

    Retain each existing linked symbol/label expression intact. Only permute
    the list of legend entries, never their linked plot or its data/style.
    """
    if columns < 1 or columns > len(entries):
        raise ValueError("Invalid legend columns")
    n, remainder = divmod(len(entries), columns)
    groups = []
    start = 0
    for column in range(columns):
        end = start + n + (column < remainder)
        groups.append(entries[start:end])
        start = end
    return [entry for row in zip_longest(*groups) for entry in row if entry is not None]


def candidate_book(spec):
    book = sheets.sheets(spec)
    legend = spec["native"]["legend"]
    if legend and legend["columns"] > 1:
        values = book["Text"][0][3]
        entries = values[4].splitlines()
        if len(entries) != len(legend["labels"]):
            raise ValueError("Native legend and source legend entry counts differ")
        values[4] = "\n".join(legend_rows(entries, legend["columns"]))
    return book


def fixture(count, *, position="upper left", return_preview=False):
    if count not in (8, 15):
        raise ValueError("Only the isolated two/three-column verification fixtures are supported")
    x = np.linspace(0, 1, 101)
    # Default-place fixture uses descending curves so the true best corner can
    # differ from the deliberately requested upper-left cases.
    profile = 1 - x if position is None else x
    items = [
        reopen.trace(
            "LSV",
            "E",
            x,
            (profile + i / 4) * 1e-3,
            name=f"样品{i + 1:02d}" if count == 15 and i % 2 else f"Sample {i + 1:02d}",
        )
        for i in range(count)
    ]
    # Deliberately keep both a fixed placement and the normal best placement;
    # a fixed transparent legend may overlap data in the source itself.
    paper = dict(legend="on")
    if position is not None:
        paper["legendPos"] = position
    cfg = dict(mode="raw", basis="original", paper=paper)
    captured = native_figure.capture

    # Scope the optional capture only to this temporary validation fixture.
    # The official specification.build and runtime are not enabled to export it.
    with patch.object(
        native_figure, "capture", lambda ax, divisor: captured(ax, divisor, candidate_multicolumn=True)
    ):
        spec, png = specification.build(prepare(items, cfg), items, cfg)
    assert png.startswith(b"\x89PNG")
    assert spec["native"]["legend"]["columns"] == (2 if count == 8 else 3)
    data = candidate_book(spec)
    return (data, png) if return_preview else data


def _source_text(columns):
    rows = list(zip(*columns, strict=True))
    (index,) = [i for i, (group, field, _) in enumerate(rows) if (group, field) == ("VoltLab", "sources")]
    chunks = [rows[index][2]]
    while index + 1 < len(rows) and rows[index + 1][:2] == ("VoltLab", "↳"):
        index += 1
        chunks.append(rows[index][2])
    return "".join(chunks)


def check_record_sources(op, book, count):
    record = op.find_sheet("w", "[VoltLab]Record")
    assert record.cols == 3
    expected = _source_text([column[3] for column in book["Record"]])
    actual = _source_text([record.to_list(i) for i in range(3)])
    assert actual == expected, (
        f"Record sources differ: expected {len(expected.encode('utf-8'))} bytes, "
        f"read {len(actual.encode('utf-8'))}"
    )
    assert len(json.loads(actual)) == count
    print(
        f"Record sources: {count} complete entries, {len(actual.encode('utf-8'))} UTF-8 bytes", flush=True
    )


def check(op, path, book, *, review=None):
    assert list(path.parent.iterdir()) == [path]
    assert op.open(str(path))
    (graph,) = op.pages("g")
    layer = graph[0]
    layer.activate()
    view = book["View"][0][3]
    count, columns = int(view[2]), int(view[45])
    assert len(layer.plot_list()) == count
    for i in range(count):
        assert layer.get_int(f"plot{i + 1}.color") == book["Style"][4][3][i]
    assert op.find_sheet("w", "[VoltLab]Plot").cols == 2 * count
    check_record_sources(op, book, count)
    legend = layer.label("Legend")
    raw = legend.text
    expected = re.findall(r"\\l\((\d+)\)", book["Text"][0][3][4])
    assert sorted(map(int, expected)) == list(range(1, count + 1))
    assert re.findall(r"\\l\((\d+)\)", raw) == expected
    assert re.findall(r"%\((\d+),@L\)", raw) == expected
    assert op.lt_float("legend.background") == 0, "Do not cover source curves with a new white legend"
    print(f"Native visual row order: {expected}", flush=True)
    width, height = op.lt_float("legend.width"), op.lt_float("legend.height")
    assert width > 0 and height > 0
    page_width, page_height = op.lt_float("page.width"), op.lt_float("page.height")
    left, top = op.lt_float("legend.left"), op.lt_float("legend.top")
    left_edge, bottom_edge, plot_width, plot_height = view[5:9]
    source_left, source_bottom, source_width, source_height = view[35:39]
    margin = 0.02 * plot_width * page_width
    expected_left = min(
        page_width * (left_edge + source_left * plot_width),
        page_width * (left_edge + plot_width) - width - margin,
    )
    expected_top = min(
        page_height * (1 - bottom_edge - (source_bottom + source_height) * plot_height),
        page_height * (1 - bottom_edge) - height - margin,
    )
    np.testing.assert_allclose([left, top], [expected_left, expected_top], atol=2.0, rtol=0.005)
    native_box = (
        (left / page_width - left_edge) / plot_width,
        (1 - bottom_edge - (top + height) / page_height) / plot_height,
        width / (page_width * plot_width),
        height / (page_height * plot_height),
    )
    print(f"Source legend box={tuple(view[35:39])}; native box={native_box}", flush=True)
    if review is not None:
        # Save the original first-open graph before the size/geometry test
        # temporarily rearranges its legend.
        assert graph.save_fig(str(review), width=880)
    # Demonstrate that the stored multi-column geometry is not just a one-column
    # legend. This only modifies the isolated opened test instance, not its file.
    assert op.lt_exec("legend -av; doc -uw;")
    one_w, one_h = op.lt_float("legend.width"), op.lt_float("legend.height")
    assert width > one_w and height < one_h, (columns, width, height, one_w, one_h)
    assert op.lt_exec(f"label -al {columns}; doc -uw;")
    print(
        f"{count} entries, {columns} columns; multi {width:.1f}x{height:.1f}, single {one_w:.1f}x{one_h:.1f}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.add_argument("--review", type=Path, help="New directory for matching source and native PNGs")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("需要 Windows 和启用断言的 Python")
    review = args.review
    if review is not None:
        review.mkdir(exist_ok=False)
    with TemporaryDirectory(prefix="voltlab-multicolumn-candidate-") as tmp:
        root = Path(tmp)
        source = root / "LegendEvent.ogs"
        source.write_text(event_source(), encoding="ascii")
        build = root / "build"
        build.mkdir()
        with template.private_session() as op:
            template._create(op, build, event_source=source)
        cases = []
        for count, position in ((8, "upper left"), (15, "upper left"), (8, None)):
            case = f"legend-{count}-{'best' if position is None else 'fixed'}"
            data, png = fixture(count, position=position, return_preview=True)
            path = reopen.isolated(root, case)
            worker.produce(build / "empty.opju", path, data)
            if review is not None:
                (review / (case + "-source.png")).write_bytes(png)
            cases.append((path, data, case))
        with template.private_session() as op:
            for path, data, case in cases:
                check(op, path, data, review=None if review is None else review / (case + "-native.png"))
                # Close our own current project before TemporaryDirectory
                # removes it; last host run still held the final file open.
                op.new()
    print("Candidate multi-column native geometry checked; still review labels, colors and placement.")


if __name__ == "__main__":
    main()
