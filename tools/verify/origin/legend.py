"""Explicit private native regression for single-curve legend on/off.

Only synthetic ordinary(1) inputs, own newly created projects, and the
existing PID-verified private Origin session are used. Both public exporters
are checked; never attach to a user's existing Origin window.
"""

import argparse
import hashlib
import sys
from pathlib import Path
from unittest.mock import patch

from tools.verify.origin import multicolumn, reopen
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.desktop.standalone_check import ordinary
from voltlab.reporting.origin import runtime, sheets, specification
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare

EDIT = 0.1523


def export(root, legend, backend):
    items, options = ordinary(1)
    options["paper"]["legend"] = legend
    spec, _ = specification.build(prepare(items, options), items, options, single_multicolumn=True)
    book = sheets.sheets(spec)
    api = Api()
    api._add(items)
    path = reopen.isolated(root, f"{legend}-{backend}")
    payload = {"ids": [0], "o": options}
    with (
        patch.object(dialogs, "select_destination", return_value=path),
        patch.object(sessions, "home", return_value=root / "sessions"),
    ):
        if backend == "standalone":
            with patch.object(runtime, "unavailable", return_value="native standalone check, no Orglab"):
                assert api.call("opju", payload)["ok"]
        else:
            assert not runtime.unavailable(), "Native Orglab path is not installed"
            reply = api.call("opju", payload)
            assert reply["ok"], reply
    assert path.is_file()
    return path, book, hashlib.sha256(path.read_bytes()).hexdigest()


def check(root):
    root = Path(root)
    if root.exists() or root.is_symlink():
        raise ValueError("Specify an unused review directory")
    root.mkdir()
    cases = [
        (legend, backend, *export(root, legend, backend))
        for legend in ("on", "off")
        for backend in ("orglab", "standalone")
    ]
    saved = reopen.isolated(root, "edited")
    with multicolumn._closed_session() as op:
        for legend, backend, path, book, sha in cases:
            assert op.new() is not False
            reopen.open_only(op, path, book, "check")
            (graph,) = op.pages("g")
            layer = graph[0]
            actual = layer.label("Legend")
            assert (actual is not None) == (legend == "on")
            if legend == "on":
                assert actual.text.replace("\r", "") == book["Text"][0][3][4]
            graph.save_fig(str(root / f"{legend}-{backend}.png"), width=1200)
            assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
            print("Native single legend", legend, backend, sha, flush=True)
            if legend == "on" and backend == "standalone":
                graph.name = "EditedCurve"
                sheet = op.find_sheet("w", "[VoltLab]Plot")
                sheet.from_list(1, [EDIT], start=5)
                layer.set_float("plot1.line.width", 5)
                assert op.save(str(saved))
        assert op.new() is not False
        assert op.open(str(saved))
        (graph,) = op.pages("g")
        assert graph.name == "EditedCurve"
        assert len(graph[0].plot_list()) == 1
        assert op.find_sheet("w", "[VoltLab]View").to_list(0)[1] == 1
        assert op.find_sheet("w", "[VoltLab]Plot").to_list(1)[5] == EDIT
        assert graph[0].get_float("plot1.line.width") == 5
        assert graph[0].label("Legend").text == r"\l(1) %(1,@L)"
        assert op.lt_exec("range vlVerify = [EditedCurve]1!1; double vlYValue=vlVerify[6];")
        assert op.lt_float("vlYValue") == EDIT
        print("Edited native single reopened; linked Y, legend and changed width retained", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.add_argument("--review", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("Native check requires Windows and assertion-enabled Python")
    check(args.review)


if __name__ == "__main__":
    main()
