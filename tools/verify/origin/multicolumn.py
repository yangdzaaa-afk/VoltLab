"""Candidate-only native legend check; fixed event, temporary synthetic data."""

import argparse
import json
import multiprocessing
import re
import shutil
import sys
import traceback
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from tools.verify.origin import reopen, template
from voltlab.reporting.origin import multicolumn, specification, worker
from voltlab.reporting.origin.multicolumn import legend_rows as legend_rows
from voltlab.workflow.pipeline import prepare


def event_source():
    baseline = template.SCRIPT.read_text(encoding="ascii")
    marker = "        legend.background = 0;\n"
    assert baseline.count(marker) == 1
    return baseline.replace(marker, marker + "        if (vlView[46] > 1) label -al $(vlView[46]);\n")


def candidate_book(spec):
    return multicolumn.workbook(spec)


def fixture_inputs(count, position):
    if not 8 <= count <= 21:
        raise ValueError("Only two/three-column synthetic fixtures are supported")
    x = np.linspace(0, 1, 101)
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
    paper = dict(legend="on")
    if position is not None:
        paper["legendPos"] = position
    return items, dict(mode="raw", basis="original", paper=paper)


def fixture(count, *, position="upper left", return_preview=False):
    if count not in (8, 15):
        raise ValueError("Only the isolated two/three-column verification fixtures are supported")
    items, cfg = fixture_inputs(count, position)
    spec, png = specification.build(prepare(items, cfg), items, cfg, single_multicolumn=True)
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
    if count in (8, 15):
        assert len(actual.encode("utf-8")) == {8: 641, 15: 1194}[count]
    print(
        f"Record sources: {count} complete entries, {len(actual.encode('utf-8'))} UTF-8 bytes", flush=True
    )


def check(op, path, book, *, review=None):
    assert list(path.parent.iterdir()) == [path]
    if not op.open(str(path)):
        raise RuntimeError(
            f"Origin Load returned false for {path.parent.name} ({path.stat().st_size} bytes)"
        )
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
        if review.exists() or review.is_symlink():
            raise FileExistsError(review)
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


def _copy_new(source, target):
    """Keep only our own synthetic evidence, never overwrite a previous file."""
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Candidate evidence missing or not a regular file: {source}")
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst)


def _logged_job(action, args, log):
    with log.open("x", encoding="utf-8") as handle, redirect_stdout(handle), redirect_stderr(handle):
        try:
            print(f"Private candidate job: {action.__name__}", flush=True)
            action(*args)
            print("Private candidate job completed", flush=True)
        except BaseException:
            traceback.print_exc()
            # Keep failure and traceback in review evidence; parent checks
            # exitcode before opening or accepting any candidate.
            raise SystemExit(1) from None


def _run_job(action, args, log, *, timeout=None):
    """Run a single private COM job in a fresh Python process and wait for exit.

    Only the in-process Orglab writer has a forced timeout. A guarded private
    Origin application's teardown must run rather than orphaning it by killing
    its Python controller.
    """
    process = multiprocessing.get_context("spawn").Process(target=_logged_job, args=(action, args, log))
    process.start()
    try:
        process.join(timeout)
        if process.is_alive():
            # This branch is only possible for the headless in-process writer.
            process.terminate()
            process.join(10)
            if process.is_alive():
                process.kill()
                process.join()
            raise TimeoutError(f"Private Orglab writer timed out: {log.name}")
        if process.exitcode != 0:
            raise RuntimeError(f"Private candidate job failed ({log.name}, exit {process.exitcode})")
    finally:
        if not process.is_alive():
            process.close()
        if log.is_file():
            print(log.read_text(encoding="utf-8"), end="", flush=True)


@contextmanager
def _closed_session():
    """Explicitly close our project on success and on failed native Load/check."""
    with template.private_session() as op:
        try:
            yield op
        except BaseException as error:
            try:
                if op.new() is False:
                    raise RuntimeError("Private Origin refused to close its project")
            except Exception as close_error:
                error.add_note(f"Private project close also failed: {close_error}")
            raise
        else:
            if op.new() is False:
                raise RuntimeError("Private Origin refused to close its project")


def _build_template(build, source):
    with _closed_session() as op:
        template._create(op, build, event_source=source)


def _verify_case(path, data, review):
    with _closed_session() as op:
        if op.new() is False:
            raise RuntimeError("Private Origin refused to initialize an empty project")
        check(op, path, data, review=review)


def _job_with_evidence(action, args, log, review, *, timeout=None, candidate=None, case=None):
    def preserve():
        if review is None:
            return
        if log.exists():
            _copy_new(log, review / log.name)
        if candidate is not None and candidate.exists():
            _copy_new(candidate, review / (case + ".opju"))

    try:
        _run_job(action, args, log, timeout=timeout)
    except BaseException as error:
        try:
            preserve()
        except Exception as copy_error:
            error.add_note(f"Candidate evidence copy also failed: {copy_error}")
        raise
    else:
        preserve()


def run_cases(root, review):
    source = root / "LegendEvent.ogs"
    source.write_text(event_source(), encoding="ascii")
    if review is not None:
        _copy_new(source, review / source.name)
    build = root / "build"
    build.mkdir()
    _job_with_evidence(_build_template, (build, source), root / "template.log", review)
    cases = []
    for count, position in ((8, "upper left"), (15, "upper left"), (8, None)):
        case = f"legend-{count}-{'best' if position is None else 'fixed'}"
        data, png = fixture(count, position=position, return_preview=True)
        path = reopen.isolated(root, case)
        if review is not None:
            with (review / (case + "-source.png")).open("xb") as handle:
                handle.write(png)
        # No same-process Orglab COM instance or file handle can survive into
        # the native reopen job: the writer must fully exit first.
        _job_with_evidence(
            worker.produce,
            (build / "empty.opju", path, data),
            root / (case + "-worker.log"),
            review,
            timeout=180,
            candidate=path,
            case=case,
        )
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"Private writer returned no project: {case}")
        cases.append((path, data, case))
    # Preserve every generated candidate for inspection even if the first
    # real Origin open fails. Each case gets a fresh guarded private session.
    for path, data, case in cases:
        native = None if review is None else review / (case + "-native.png")
        _job_with_evidence(_verify_case, (path, data, native), root / (case + "-native.log"), review)


def _save_failure(review, error):
    if review is None:
        return
    try:
        with (review / "failure.log").open("x", encoding="utf-8") as handle:
            traceback.print_exc(file=handle)
    except OSError as log_error:
        error.add_note(f"Candidate failure log could not be saved: {log_error}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.add_argument("--review", type=Path, help="New directory for candidate OPJUs, PNGs and logs")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("需要 Windows 和启用断言的 Python")
    review = args.review
    if review is not None:
        review.mkdir(exist_ok=False)
        review = review.resolve()
    temporary = TemporaryDirectory(prefix="voltlab-multicolumn-candidate-")
    root = Path(temporary.name)
    try:
        run_cases(root, review)
    except BaseException as error:
        # A secondary WinError 32 during cleanup must not mask the original
        # native Load/check failure. Retain the failed location in the log.
        try:
            temporary.cleanup()
        except OSError as cleanup_error:
            error.add_note(f"Temporary candidate cleanup failed at {root}: {cleanup_error}")
        _save_failure(review, error)
        raise
    else:
        try:
            temporary.cleanup()
        except OSError as error:
            error.add_note(f"Temporary candidate cleanup failed at {root}")
            _save_failure(review, error)
            raise
    print("Candidate multi-column native geometry checked; still review labels, colors and placement.")


if __name__ == "__main__":
    main()
