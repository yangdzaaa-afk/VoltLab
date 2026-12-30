"""Private Windows acceptance of actual gated product route, including Cdl."""

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

from tools.verify.origin import pair as native_pair
from tools.verify.origin import reopen
from tools.verify.origin.multicolumn import _closed_session, _run_job, _save_failure
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting.origin import pair, pair_runtime, transfer
from voltlab.workflow import sessions


def export(root, name):
    _, items, options = next(case for case in reopen.examples() if case[0] == name)
    api = Api()
    api._add(items)
    project = reopen.isolated(root, name)
    expected, _ = pair.prepare_views(items, options)
    workbook = pair_runtime.validate(expected)
    request = {"ids": list(range(len(items))), "o": options}
    # Only replace the file picker with a private path. The route, frozen
    # figure payload, pinned template, headless worker and publication are real.
    with patch.object(dialogs, "select_destination", return_value=project) as picker:
        result = api.call("exportRelatedOpju", request)
    print(f"Product export {name}: {result!r}", flush=True)
    assert result["ok"], result
    picker.assert_called_once_with("VoltLab-related.opju")
    assert list(project.parent.iterdir()) == [project]
    assert project.read_bytes().startswith(b"CPYUA ")
    return project, workbook


def _file_evidence(path):
    """Actual file identity; never claim that a save occurred without a file."""
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Expected synthetic project missing: {path}")
    contents = path.read_bytes()
    result = dict(
        path=str(path.resolve()), size=len(contents), sha256=hashlib.sha256(contents).hexdigest()
    )
    print(f"Project evidence: {json.dumps(result, ensure_ascii=False)}", flush=True)
    if not contents.startswith(b"CPYUA "):
        raise RuntimeError(f"Invalid native project identifier: {path}")
    return result


def _workbook_folder(root, name):
    return root / (name + "-workbook")


def _export_case(root, name):
    print(f"Product export Python PID={os.getpid()}", flush=True)
    with patch.object(sessions, "home", lambda: root / "sessions"):
        project, workbook = export(root, name)
    folder = _workbook_folder(root, name)
    folder.mkdir()
    transfer.write(folder, workbook)
    _file_evidence(project)


def _private_ready(op):
    print(
        f"Native job Python PID={os.getpid()}; private Origin PID={op.lt_float('spi_private_pid()')}",
        flush=True,
    )
    if op.new() is False:
        raise RuntimeError("Private Origin refused to initialize an empty project")


def _verify_case(path, folder):
    workbook = transfer.read(folder)
    with _closed_session() as op:
        _private_ready(op)
        native_pair.check(op, path, workbook)


def _edit_case(path, folder, target):
    workbook = transfer.read(folder)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    _file_evidence(path)
    with _closed_session() as op:
        _private_ready(op)
        graphs = native_pair.check(op, path, workbook)
        fit = next(g for g in graphs if g.name == "VLFit")
        fit.name = "EditedFit"
        plotted = op.find_sheet("w", "[VoltLab]Plot2")
        plotted.from_list(1, [42.0], start=0)
        fit[0].activate()
        fit[0].set_float("plot1.line.width", 5)
        # Confirm the actual edit before saving, independently of the later
        # reopened project assertions.
        assert fit.name == "EditedFit"
        assert plotted.to_list(1)[0] == 42.0
        assert fit[0].get_float("plot1.line.width") == 5
        saved = op.save(str(target))
        print(
            f"Origin Save={saved!r}; requested={str(target)!r}; "
            f"actual directory={op.path('p')!r}; project={op.get_lt_str('%G')!r}",
            flush=True,
        )
        assert saved, f"Origin Save returned false: {target}"
        # Origin may still hold the file while open. The parent verifies
        # content/size/hash after this process fully exits.
        print(f"Saved path present={target.is_file()}", flush=True)


def _reopen_case(path, folder):
    workbook = transfer.read(folder)
    _file_evidence(path)
    with _closed_session() as op:
        _private_ready(op)
        native_pair.check(op, path, workbook, changed=True)


def _persist_manifest(root, files):
    # A new log per state makes evidence visible even if the next phase fails.
    with (root / "projects.json").open("x", encoding="utf-8") as handle:
        json.dump(files, handle, ensure_ascii=False, indent=2)


def run_cases(root, *, cdl_only=False):
    names = ("Cdl",) if cdl_only else ("Tafel", "Cdl")
    evidence = {}
    try:
        for name in names:
            # Product bridge child itself waits for the independent headless
            # Orglab worker to exit. It is not a live Origin session.
            _run_job(_export_case, (root, name), root / (name + "-export.log"))
            path = root / name / "仅工程.opju"
            evidence[name] = _file_evidence(path)
            if name == "Tafel":
                _run_job(_verify_case, (path, _workbook_folder(root, name)), root / "Tafel-open.log")
        source = root / "Cdl" / "仅工程.opju"
        target = reopen.isolated(root, "Cdl-edited")
        # Each Origin lifecycle gets a fresh Python child and guarded private
        # session; no live Graph/Worksheet/COM references survive between them.
        _run_job(_edit_case, (source, _workbook_folder(root, "Cdl"), target), root / "Cdl-edit.log")
        evidence["Cdl-edited"] = _file_evidence(target)
        assert _file_evidence(source) == evidence["Cdl"], "Original Cdl project changed"
        _run_job(_reopen_case, (target, _workbook_folder(root, "Cdl")), root / "Cdl-reopen.log")
        assert _file_evidence(target) == evidence["Cdl-edited"], "Edited project changed on reopen"
        for name in names:
            assert _file_evidence(root / name / "仅工程.opju") == evidence[name]
    except BaseException as error:
        # A job may have created its output before another assertion failed.
        # Keep and describe it without replacing the original failure.
        for label, path in (
            *((name, root / name / "仅工程.opju") for name in names),
            ("Cdl-edited", root / "Cdl-edited" / "仅工程.opju"),
        ):
            if path.is_file() and label not in evidence:
                try:
                    evidence[label] = _file_evidence(path)
                except Exception as inspect_error:
                    error.add_note(f"Could not inspect {label}: {inspect_error}")
        try:
            _persist_manifest(root, evidence)
        except Exception as manifest_error:
            error.add_note(f"Could not save project identity manifest: {manifest_error}")
        raise
    else:
        _persist_manifest(root, evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.add_argument(
        "--review", "--evidence", type=Path, help="New directory for synthetic OPJUs and logs"
    )
    parser.add_argument("--cdl-reopen-only", action="store_true", help="Skip already verified Tafel case")
    args = parser.parse_args()
    if not args.allow_host or sys.platform != "win32" or not __debug__:
        raise SystemExit("需要 Windows 和启用断言的 Python")
    if reason := pair_runtime.unavailable():
        raise SystemExit(reason)
    # No runtime template path or digest override. This runs only in an
    # isolated checkout carrying the retained reviewed binary and literal pin.
    review = args.review
    if review is not None:
        review.mkdir(exist_ok=False)
        root = review.resolve()
    else:
        root = Path(mkdtemp(prefix="voltlab-related-product-")).resolve()
    print(f"Private related-product evidence directory: {root}", flush=True)
    try:
        run_cases(root, cdl_only=args.cdl_reopen_only)
    except BaseException as error:
        _save_failure(root, error)
        print(f"Failed; synthetic evidence retained at {root}", flush=True)
        raise
    else:
        if review is None:
            shutil.rmtree(root)
        else:
            print(f"Synthetic evidence retained at {root}", flush=True)
    print("Gated product related OPJU: real worker, native binding and Cdl edit/reopen passed.")


if __name__ == "__main__":
    main()
