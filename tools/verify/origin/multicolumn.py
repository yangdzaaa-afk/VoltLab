"""Candidate-only native legend check; fixed event, temporary synthetic data."""

import argparse
import json
import re
import sys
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


def fixture(count):
    if count not in (8, 15):
        raise ValueError("Only the isolated two/three-column verification fixtures are supported")
    x = np.linspace(0, 1, 101)
    items = [
        reopen.trace(
            "LSV",
            "E",
            x,
            (x + i / 4) * 1e-3,
            name=f"样品{i + 1:02d}" if count == 15 and i % 2 else f"Sample {i + 1:02d}",
        )
        for i in range(count)
    ]
    cfg = dict(mode="raw", basis="original", paper=dict(legend="on", legendPos="upper left"))
    captured = native_figure.capture

    # Scope the optional capture only to this temporary validation fixture.
    # The official specification.build and runtime are not enabled to export it.
    with patch.object(
        native_figure, "capture", lambda ax, divisor: captured(ax, divisor, candidate_multicolumn=True)
    ):
        spec, png = specification.build(prepare(items, cfg), items, cfg)
    assert png.startswith(b"\x89PNG")
    assert spec["native"]["legend"]["columns"] == (2 if count == 8 else 3)
    return sheets.sheets(spec)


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


def check(op, path, book):
    assert list(path.parent.iterdir()) == [path]
    assert op.open(str(path))
    (graph,) = op.pages("g")
    layer = graph[0]
    layer.activate()
    view = book["View"][0][3]
    count, columns = int(view[2]), int(view[45])
    assert len(layer.plot_list()) == count
    assert op.find_sheet("w", "[VoltLab]Plot").cols == 2 * count
    check_record_sources(op, book, count)
    legend = layer.label("Legend")
    raw = legend.text
    assert set(re.findall(r"\\l\((\d+)\)", raw)) == {str(i) for i in range(1, count + 1)}
    assert set(re.findall(r"%\((\d+),@L\)", raw)) == {str(i) for i in range(1, count + 1)}
    width, height = op.lt_float("legend.width"), op.lt_float("legend.height")
    assert width > 0 and height > 0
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
    parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("需要 Windows 和启用断言的 Python")
    with TemporaryDirectory(prefix="voltlab-multicolumn-candidate-") as tmp:
        root = Path(tmp)
        source = root / "LegendEvent.ogs"
        source.write_text(event_source(), encoding="ascii")
        build = root / "build"
        build.mkdir()
        with template.private_session() as op:
            template._create(op, build, event_source=source)
        cases = []
        for count in (8, 15):
            data = fixture(count)
            path = reopen.isolated(root, f"legend-{count}")
            worker.produce(build / "empty.opju", path, data)
            cases.append((path, data))
        with template.private_session() as op:
            for path, data in cases:
                check(op, path, data)
    print("Candidate multi-column native geometry checked; still review labels, colors and placement.")


if __name__ == "__main__":
    main()
