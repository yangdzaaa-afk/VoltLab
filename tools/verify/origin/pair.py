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


def _graph_slot(block, graph, prefix):
    # In LabTalk most page/layer properties act on the active window. Use an
    # explicit new graph and explicit later destination, then activate the
    # graph we just created before applying its existing verified style block.
    first = f"plot:=$({prefix}P);"
    later = f"plot:=$({prefix}P) ogl:=1!;"
    assert block.count(first) == block.count(later) == 1
    block = block.replace(first, f"plot:=$({prefix}P) ogl:=[<new name:={graph}>];").replace(
        later, f"plot:=$({prefix}P) ogl:=[{graph}]1!;"
    )
    anchor = f"        layer.plot$({prefix}I).color"
    assert block.count(anchor) == 1
    return block.replace(anchor, f"        win -a {graph};\n" + anchor)


def event_source():
    """Generate two independent fixed sections, never from user data."""
    event = template.SCRIPT.read_text(encoding="ascii")
    start = event.index("    range vlView")
    end = event.index("\n}\n", start)
    original = event[start:end]
    other = re.sub(r"\[VoltLab\](View|Text|Style|Plot)!", r"[VoltLab]\g<1>2!", original)
    other = re.sub(r"\bvl([A-Z]\w*)", r"v2\1", other)
    source = _graph_slot(original, "VLSource", "vl")
    fit = _graph_slot(other, "VLFit", "v2")
    # Separate sections prevent an early return from the first slot
    # swallowing the second. Each retains its own rendered flag, so editing
    # or deleting either graph after first open never regenerates it.
    return (
        "[AfterOpenDoc]\n{\n"
        "    run.section(ProjectEvents, VLSourceGraph);\n"
        "    run.section(ProjectEvents, VLFitGraph);\n"
        "}\n\n"
        "[VLSourceGraph]\n{\n" + source + "\n}\n\n"
        "[VLFitGraph]\n{\n" + fit + event[end:]
    )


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
    info = f"{path} ({path.stat().st_size} bytes, SHA256 {hashlib.sha256(path.read_bytes()).hexdigest()})"
    print(f"Opening native pair: {info}", flush=True)
    try:
        opened = op.open(str(path))
    except BaseException as error:
        error.add_note(f"Native Load raised for {info}")
        raise
    # Keep Load's result and the reported directory distinct. An unopened
    # project must never be accepted just because the directory matches.
    try:
        actual = op.path("p")
    except Exception as error:
        actual = None
        print(f"Origin project path query failed: {error}", flush=True)
    try:
        project_name = op.get_lt_str("%G")
    except Exception as error:
        project_name = None
        print(f"Origin project name query failed: {error}", flush=True)
    print(
        f"Origin Load={opened!r}; actual path={actual!r}; project={project_name!r}; "
        f"expected directory={str(path.parent)!r}",
        flush=True,
    )
    if not opened:
        raise RuntimeError(
            f"Origin Load returned false: {info}; actual path={actual!r}; project={project_name!r}"
        )
    if not actual or Path(actual).resolve() != path.parent.resolve():
        raise RuntimeError(
            f"Origin opened an unexpected project directory: actual={actual!r}; expected={path.parent}"
        )
    graphs = list(op.pages("g"))
    states = {}
    for name in ("View", "View2"):
        try:
            sheet = op.find_sheet("w", "[VoltLab]" + name)
            states[name] = sheet.to_list(0)[:3]
        except Exception as error:
            states[name] = f"{type(error).__name__}: {error}"
    graph_state = {}
    for graph in graphs:
        try:
            graph_state[graph.name] = len(graph[0].plot_list())
        except Exception as error:
            graph_state[graph.name] = f"{type(error).__name__}: {error}"
    print(f"Pair opened: graphs={graph_state}; View schema/rendered/curves={states}", flush=True)
    assert len(graphs) == (1 if deleted else 2), (
        f"Not two independent native graph windows: graphs={graph_state}; View states={states}"
    )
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
        expected_graph = "VLSource" if slot == 0 else "EditedFit" if changed else "VLFit"
        matches = [graph for graph in graphs if graph.name == expected_graph]
        assert len(matches) == 1
        graph = matches[0]
        # The product source view may intentionally have no title.
        if chart_title:
            assert graph[0].label("VoltLabTitle").text == chart_title
        layer = graph[0]
        layer.activate()
        assert len(layer.plot_list()) == view[2]
        assert layer.axis("x").title == workbook["Text" + suff][0][3][1]
        assert layer.axis("y").title == workbook["Text" + suff][0][3][2]
        for i in range(int(view[2])):
            # Directly identify the actual worksheet-bound datasets. This
            # candidate template's fixed Plot and Plot2 sheets are the 1st
            # and 9th sheet (Origin formal names use creation-order index).
            expected_name = "VoltLab_" + chr(66 + 2 * i) + ("@9" if slot else "")
            actual_name = layer.get_str(f"plot{i + 1}.name")
            assert actual_name == expected_name, (graph.name, actual_name, expected_name)
            # Independently read every plotted Y value and its range size.
            # Two Tafel series can have the same first Y, so that alone
            # would not establish correct binding.
            graph_range = f"[{graph.name}]1!{i + 1}"
            variable = f"vpY{slot}_{i}"
            count = f"vpCount{slot}_{i}"
            expected = workbook["Plot" + suff][2 * i + 1][3].copy()
            if slot == 1 and changed and i == 0:
                expected[0] = 42.0
            commands = [f"range {variable} = {graph_range}; int {count} = {variable}.getSize();"]
            values = [f"vpVal{slot}_{i}_{j}" for j in range(len(expected))]
            commands.extend(f"double {name} = {variable}[{j + 1}];" for j, name in enumerate(values))
            assert op.lt_exec(" ".join(commands)), graph_range
            assert op.lt_float(count) == len(expected), graph_range
            np.testing.assert_allclose([op.lt_float(name) for name in values], expected)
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
