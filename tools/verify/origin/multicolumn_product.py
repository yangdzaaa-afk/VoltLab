"""Private Windows acceptance of the actual single-graph desktop OPJU route."""

import argparse
import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from tools.verify.origin import multicolumn as native
from tools.verify.origin import reopen
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting.origin import multicolumn, multicolumn_runtime, runtime, specification
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def export_case(root, review, count, position):
    case = f"legend-{count}-{'best' if position is None else 'fixed'}"
    items, options = native.fixture_inputs(count, position)
    expected_options = deepcopy(options)
    spec, png = specification.build(
        prepare(items, expected_options), items, expected_options, single_multicolumn=True
    )
    workbook = multicolumn.workbook(spec)
    runtime.validate(spec)
    project = reopen.isolated(root, case)
    with (review / (case + "-source.png")).open("xb") as handle:
        handle.write(png)
    api = Api()
    api._add(items)
    # Only the file picker is replaced. Freeze, render, gate, subprocess,
    # complete Orglab readback and exclusive publication use the real route.
    with patch.object(dialogs, "select_destination", return_value=project) as picker:
        result = api.call("opju", {"ids": list(range(len(items))), "o": options})
    with (review / (case + "-export.log")).open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False)
    if project.is_file():
        native._copy_new(project, review / (case + ".opju"))
    assert result["ok"], result
    picker.assert_called_once_with("VoltLab.opju")
    assert list(project.parent.iterdir()) == [project]
    assert project.read_bytes().startswith(b"CPYUA ")
    return project, workbook, case


def check_product(path, workbook, review):
    with native._closed_session() as op:
        if op.new() is False:
            raise RuntimeError("Private Origin refused to initialize an empty project")
        native.check(op, path, workbook, review=review)
        assert Path(op.path("p")).resolve() == path.parent.resolve()
        assert op.find_sheet("w", "[VoltLab]View").to_list(0)[1] == 1
        # Confirm every native worksheet data cell and representative actual
        # graph-bound Y points, independently of the linked legend strings.
        for name in ("Plot", "Raw", "Results"):
            sheet = op.find_sheet("w", "[VoltLab]" + name)
            assert sheet.cols == len(workbook[name])
            for i, (_, _, kind, expected) in enumerate(workbook[name]):
                if kind != "T":
                    np.testing.assert_array_equal(sheet.to_list(i), expected, err_msg=f"{name}:{i}")
        (graph,) = op.pages("g")
        layer = graph[0]
        assert layer.axis("x").title == workbook["Text"][0][3][1]
        assert layer.axis("y").title == workbook["Text"][0][3][2]
        for i, (_, _, _, expected) in enumerate(workbook["Plot"][1::2]):
            var = f"vmY{i}"
            size = f"vmSize{i}"
            vals = (f"vmFirst{i}", f"vmMid{i}", f"vmLast{i}")
            indices = (0, len(expected) // 2, len(expected) - 1)
            commands = [f"range {var} = [{graph.name}]1!{i + 1}; int {size} = {var}.getSize();"]
            commands.extend(f"double {v} = {var}[{j + 1}];" for v, j in zip(vals, indices, strict=True))
            assert op.lt_exec(" ".join(commands))
            assert op.lt_float(size) == len(expected)
            np.testing.assert_allclose([op.lt_float(v) for v in vals], expected[list(indices)])
        print("Actual graph-bound Y ranges and all Plot/Raw/Results cells verified.", flush=True)


def run(root, review):
    with patch.object(sessions, "home", lambda: root / "sessions"):
        # Existing verified shapes plus a new ragged-column default-position case.
        cases = [
            export_case(root, review, count, placement)
            for count, placement in ((8, "upper left"), (15, "upper left"), (9, None))
        ]
    hashes = [hashlib.sha256(path.read_bytes()).digest() for path, _, _ in cases]
    for path, workbook, case in cases:
        native._job_with_evidence(
            check_product,
            (path, workbook, review / (case + "-native.png")),
            root / (case + "-native.log"),
            review,
        )
    assert [hashlib.sha256(path.read_bytes()).digest() for path, _, _ in cases] == hashes


def create_template(path):
    # Reuse the exact isolated, successful fixed-event candidate generator.
    # The resulting file is not enabled/pinned by this command.
    if path.suffix.lower() != ".opju" or path.exists() or path.is_symlink():
        raise ValueError("请指定未使用的 .opju 模板输出路径")
    event = native.event_source()
    assert hashlib.sha256(event.encode("ascii")).hexdigest() == multicolumn_runtime.EVENT_SHA256
    with TemporaryDirectory(prefix="voltlab-multicolumn-template-") as tmp:
        root = Path(tmp)
        source = root / "LegendEvent.ogs"
        source.write_text(event, encoding="ascii")
        build = root / "build"
        build.mkdir()
        native._run_job(native._build_template, (build, source), root / "template.log")
        native._copy_new(build / "empty.opju", path)
    data = path.read_bytes()
    assert data.startswith(b"CPYUA ")
    print(f"Retained candidate template: {len(data)} bytes, SHA256 {hashlib.sha256(data).hexdigest()}")
    print("Not enabled; use the exact file for isolated actual product verification.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--review", type=Path)
    action.add_argument("--create-template", type=Path)
    args = parser.parse_args()
    if not args.allow_host or sys.platform != "win32" or not __debug__:
        raise SystemExit("需要 Windows 和启用断言的 Python")
    if args.create_template is not None:
        create_template(args.create_template)
        return
    # No path, checksum, capability or template override: use the same pinned
    # candidate binary and product gate that the real child worker verifies.
    if reason := runtime.unavailable():
        raise SystemExit(reason)
    multicolumn_runtime.template_bytes()
    args.review.mkdir(exist_ok=False)
    review = args.review.resolve()
    temporary = TemporaryDirectory(prefix="voltlab-multicolumn-product-")
    root = Path(temporary.name)
    try:
        run(root, review)
    except BaseException as error:
        try:
            temporary.cleanup()
        except OSError as cleanup:
            error.add_note(f"Temporary product cleanup failed at {root}: {cleanup}")
        native._save_failure(review, error)
        raise
    else:
        try:
            temporary.cleanup()
        except OSError as error:
            native._save_failure(review, error)
            raise
    print("Actual single-graph desktop OPJU product route: 8/15/9 real native cases passed.")


if __name__ == "__main__":
    main()
