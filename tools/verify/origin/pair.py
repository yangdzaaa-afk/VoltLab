"""Candidate-only native pair validation: no involvement of the production template.

Run on Windows with explicit --allow-host. All paths and data are temporary.
"""

import argparse
import hashlib
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from tools.verify.origin import reopen, template
from voltlab.reporting.origin import pair, specification, worker
from voltlab.workflow.pipeline import prepare


def event_source():
    """Generate a fixed second slot from audited script, never from user data."""
    event = template.SCRIPT.read_text(encoding="ascii")
    start = event.index("    range vlView")
    end = event.index("\n}\n", start)
    original = event[start:end]
    # Only the four fixed worksheet references and internal variables change.
    # plotxy's first invocation must create a new native graph on the host.
    other = re.sub(r"\[VoltLab\](View|Text|Style|Plot)!", r"[VoltLab]\g<1>2!", original)
    other = re.sub(r"\bvl([A-Z]\w*)", r"v2\1", other)
    return event[:end] + "\n" + other + event[end:]


def fixture():
    """Same LSV source in a raw view and its electrochemical Tafel analysis."""
    _, items, options = list(reopen.examples())[-1]
    options = dict(options, paper=dict(chartTitle="Tafel fit of sample"))
    raw_options = dict(
        mode="raw",
        basis=options["basis"],
        area=options["area"],
        paper=dict(chartTitle="Source LSV of sample"),
    )
    specs = []
    for cfg in (raw_options, options):
        spec, png = specification.build(prepare(items, cfg), items, cfg)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        specs.append(spec)
    return pair.workbook(*specs)


def check(op, path, workbook, *, changed=False, deleted=False):
    assert list(path.parent.iterdir()) == [path]
    assert op.open(str(path)) and Path(op.path("p")).resolve() == path.parent.resolve()
    graphs = list(op.pages("g"))
    assert len(graphs) == (1 if deleted else 2), "Not two independent native graph windows"
    for slot, suff in enumerate(("", "2")):
        for key in ("Raw", "Results", "Plot", "Fit"):
            name = key + suff
            sheet = op.find_sheet("w", "[VoltLab]" + name)
            assert sheet.cols == len(workbook[name])
            for i, (_, _, kind, values) in enumerate(workbook[name]):
                if kind != "T":
                    expected = values.copy()
                    if key == "Plot" and slot == 1 and changed and i == 1:
                        expected[0] = 42.0
                    np.testing.assert_array_equal(sheet.to_list(i), expected, err_msg=f"{name}:{i}")
        view = op.find_sheet("w", "[VoltLab]View" + suff).to_list(0)
        assert view[1] == 1
        if slot == 0 and deleted:
            continue
        chart_title = workbook["Text" + suff][0][3][3]
        matches = [graph for graph in graphs if graph[0].label("VoltLabTitle").text == chart_title]
        assert len(matches) == 1
        graph = matches[0]
        layer = graph[0]
        layer.activate()
        assert len(layer.plot_list()) == view[2]
        assert layer.axis("x").title == workbook["Text" + suff][0][3][1]
        assert layer.axis("y").title == workbook["Text" + suff][0][3][2]
        for i in range(int(view[2])):
            # A graph native data range must follow the corresponding workbook,
            # not an active unrelated graph or a screenshot.
            graph_range = f"[{graph.name}]1!{i + 1}"
            assert op.lt_exec(f"range testY = {graph_range}; double pairY = testY[1];")
            expected = (
                42.0 if slot == 1 and changed and i == 0 else workbook["Plot" + suff][2 * i + 1][3][0]
            )
            np.testing.assert_allclose(op.lt_float("pairY"), expected)
        if slot == 1 and changed:
            assert graph.name == "EditedFit"
            assert layer.get_float("plot1.line.width") == 5
    return graphs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("需要 Windows 和启用断言的 Python")
    with TemporaryDirectory(prefix="voltlab-pair-candidate-") as tmp:
        root = Path(tmp)
        source = root / "PairEvents.ogs"
        source.write_text(event_source(), encoding="ascii")
        build = root / "build"
        build.mkdir()
        with template.private_session() as op:
            template._create(op, build, sheet_names=pair.SHEETS, event_source=source)
        workbook = fixture()
        original = reopen.isolated(root, "initial")
        worker.produce(build / "empty.opju", original, workbook)
        assert original.read_bytes().startswith(b"CPYUA ")
        initial_hash = hashlib.sha256(original.read_bytes()).digest()
        edited = reopen.isolated(root, "edited")
        removed = reopen.isolated(root, "removed")
        with template.private_session() as op:
            graphs = check(op, original, workbook)
            fit = next(g for g in graphs if g[0].label("VoltLabTitle").text == "Tafel fit of sample")
            fit.name = "EditedFit"
            op.find_sheet("w", "[VoltLab]Plot2").from_list(1, [42.0], start=0)
            fit[0].activate()
            fit[0].set_float("plot1.line.width", 5)
            assert op.save(str(edited))
        with template.private_session() as op:
            graphs = check(op, edited, workbook, changed=True)
            next(g for g in graphs if g.name != "EditedFit").destroy()
            assert len(list(op.pages("g"))) == 1 and op.save(str(removed))
        with template.private_session() as op:
            check(op, removed, workbook, changed=True, deleted=True)
        assert hashlib.sha256(original.read_bytes()).digest() == initial_hash
        print("Candidate native pair: separate graph binding, persistent edit/deletion passed.")


if __name__ == "__main__":
    main()
