"""Native-only acceptance. Creates and opens only its own temporary synthetic OPJUs."""

import argparse
import hashlib
import multiprocessing
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from tools.verify.origin.template import private_session
from voltlab.data import TraceName
from voltlab.reporting.origin import sheets, specification, transfer
from voltlab.workflow.pipeline import prepare

EDIT = 0.1523
NAME = "EditedCurve"


def trace(technique, kind, x, y, frequency=None, *, name=None, rate=None):
    n = TraceName(name or technique)
    n.technique = technique
    n.scan = rate
    n.metadata = {"来源": "临时合成验证", "方法": technique}
    return n, (kind, np.asarray(x, float), np.asarray(y, float), frequency)


def examples():
    x = np.linspace(-0.6, 0.6, 101)
    shifted = dict(mode="raw", basis="raw", ref=dict(kind="total", offset=0.2))
    overlay = [
        trace("LSV", "E", x, 1e-4 * np.tanh(10 * (x - 0.05 * i)) * (1 - 0.15 * i), name=n)
        for i, n in enumerate(("测试甲.csv", "B.csv"))
    ]
    yield (
        "LSV",
        overlay,
        dict(
            shifted,
            area="0.5",
            paper=dict(
                unit="mA",
                chartTitle="Electrode comparison",
                series=[dict(name="B.csv", alias="B", color="#e34532", line="dashed", marker="circle")],
            ),
        ),
    )
    cycle = np.r_[x, x[-2::-1]]
    yield (
        "CV",
        [trace("CV", "E", cycle, 1e-4 * np.r_[np.cos(x * 5), -np.cos(x[-2::-1] * 5)])],
        shifted.copy(),
    )
    time = np.linspace(0, 120, 61)
    yield "i-t", [trace("i-t", "t", time, 1e-6 * np.exp(-time / 50))], dict(mode="raw")
    yield "CP", [trace("CP", "V", time, 0.05 + time / 1200)], shifted.copy()
    f = np.geomspace(1e4, 1, 41)
    z = 4 + 30 / (1 + 2j * np.pi * f * 30 * 0.0001)
    yield "EIS", [trace("IMP", "Z", z.real, -z.imag, f)], dict(mode="raw")
    samples = [
        trace(
            "CV",
            "E",
            [-0.1, 0.1, 0.2, 0.1, -0.1],
            np.array([1, 1, 0, -1, -1]) * rate * 1e-6,
            rate=rate,
            name=f"CV {rate}",
        )
        for rate in (20, 40, 60, 80, 100)
    ]
    yield "Cdl", samples, dict(mode="cap", basis="original", target=0, area="0.5", cs=40)
    yield (
        "Tafel",
        [trace("LSV", "E", [-0.06, -0.12, -0.18], [-0.0005, -0.005, -0.05])],
        dict(mode="tafel", basis="original", area="0.5", low=-0.19, high=-0.05, eq=0),
    )


def isolated(root, name):
    folder = root / name
    folder.mkdir()
    return folder / "仅工程.opju"


def generate(root, description):
    name, items, options = description
    result = prepare(items, options)
    spec, png = specification.build(result, items, options)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    workbook = sheets.sheets(spec)
    path = isolated(root, name)
    with TemporaryDirectory(prefix="voltlab-orglab-worker-") as tmp:
        folder = Path(tmp)
        transfer.write(folder, workbook)
        subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "voltlab.reporting.origin.worker", tmp],
            check=True,
            timeout=180,
        )
        shutil.move(folder / "figure.opju", path)
    assert list(path.parent.iterdir()) == [path]
    return path, workbook


def check_scales(op, layer, case):
    """Check physical meaning against the synthetic inputs, independent of the request."""
    plotted = op.find_sheet("w", "[VoltLab]Plot")
    raw = op.find_sheet("w", "[VoltLab]Raw")
    fit = op.find_sheet("w", "[VoltLab]Fit")
    if case in ("CP", "i-t"):
        assert raw.to_list(0)[-1] == 120
        assert plotted.to_list(0)[-1] == 2 and layer.axis("x").title == "Time (min)"
        if case == "CP":
            np.testing.assert_allclose(plotted.to_list(1), np.asarray(raw.to_list(1)) + 0.2)
    elif case == "EIS":
        assert raw.to_list(2)[0] == 1e4 and raw.to_list(2)[-1] == 1
        assert all(v > 0 for v in plotted.to_list(1))
        layer.lt_exec("layer.unit=4;")
        width, height = layer.get_float("width"), layer.get_float("height")
        layer.lt_exec("layer.unit=1;")
        ratio = (layer.xlim[1] - layer.xlim[0]) / (layer.ylim[1] - layer.ylim[0])
        np.testing.assert_allclose(width / height, ratio, rtol=0.002)
    elif case == "Tafel":
        assert len(layer.plot_list()) == 2
        np.testing.assert_allclose([fit.to_list(i)[0] for i in (1, 2, 3)], [-60, -60, 1], atol=1e-11)
        np.testing.assert_allclose(plotted.to_list(1), [-60, -180])
        np.testing.assert_allclose(plotted.to_list(3), [-60, -120, -180])
    elif case == "Cdl":
        assert len(layer.plot_list()) == 2 and raw.cols == 10
        np.testing.assert_allclose([fit.to_list(i)[0] for i in (1, 2, 3)], [0.002, 0, 1], atol=1e-12)
        np.testing.assert_allclose(plotted.to_list(1), np.arange(1, 6) * 0.04)
    elif case == "CV":
        assert len(raw.to_list(0)) == 201
        np.testing.assert_allclose(plotted.to_list(0), np.asarray(raw.to_list(0)) + 0.2)
    elif case == "LSV":
        assert len(layer.plot_list()) == 2 and len(raw.to_list(1)) == 101
        np.testing.assert_allclose(plotted.to_list(1), np.asarray(raw.to_list(1)) * 2000)


def open_only(op, path, workbook, mode, target=None):
    assert list(path.parent.iterdir()) == [path], "Unexpected sidecar"
    loaded = op.open(str(path))
    if not loaded:
        raise RuntimeError(
            f"Origin Load returned false for {path.parent.name} ({path.stat().st_size} B), "
            f"page names {[page.name for page in op.pages()]}"
        )
    assert Path(op.path("p")).resolve() == path.parent.resolve()
    assert op.get_lt_str("%G") == path.stem
    for key in ("Raw", "Results", "Plot", "Fit"):
        sheet = op.find_sheet("w", "[VoltLab]" + key)
        assert sheet.cols == len(workbook[key])
        for index, (_, _, kind, values) in enumerate(workbook[key]):
            if kind == "T":
                continue
            expected = values.copy()
            if mode == "edited" and key == "Plot" and index == 1:
                expected[50] = EDIT
            np.testing.assert_array_equal(
                sheet.to_list(index), expected, err_msg=f"{path.parent.name} {key} {index}"
            )
    view = op.find_sheet("w", "[VoltLab]View").to_list(0)
    assert view[1] == 1
    graphs = list(op.pages("g"))
    if mode == "deleted":
        assert len(graphs) == 0
        print("No graph recreated after deletion", flush=True)
        return
    assert len(graphs) == 1
    graph = graphs[0]
    layer = graph[0]
    layer.activate()
    assert len(layer.plot_list()) == view[2]
    for i in range(int(view[2])):
        plot = "plot" + str(i + 1)
        assert layer.get_str(plot + ".name") == "VoltLab_" + chr(66 + 2 * i)
        assert layer.get_int(plot + ".color") == workbook["Style"][4][3][i]
        if workbook["Style"][2][3][i] != 201:
            width = 5 if mode == "edited" and i == 0 else workbook["Style"][5][3][i]
            assert abs(layer.get_float(plot + ".line.width") - width) < 0.06
            assert layer.get_int(plot + ".line.type") == workbook["Style"][3][3][i]
        if workbook["Style"][2][3][i] != 200:
            assert layer.get_int(plot + ".symbol.kind") == workbook["Style"][6][3][i]
    np.testing.assert_allclose(layer.xlim, [view[9], view[10], view[13]], rtol=1e-10, atol=1e-13)
    np.testing.assert_allclose(layer.ylim, [view[14], view[15], view[17]], rtol=1e-10, atol=1e-13)
    assert layer.axis("x").title == workbook["Text"][0][3][1]
    assert layer.axis("y").title == workbook["Text"][0][3][2]
    if view[33]:
        assert layer.label("Legend").text.replace("\r", "") == workbook["Text"][0][3][4]
    check_scales(op, layer, path.parent.name.removesuffix("-saved"))
    if mode == "edit":
        graph.name = NAME
        assert graph.name == NAME
        sheet = op.find_sheet("w", "[VoltLab]Plot")
        sheet.from_list(1, [EDIT], start=50)
        layer.set_float("plot1.line.width", 5)
        assert sheet.to_list(1)[50] == EDIT and layer.get_float("plot1.line.width") == 5
    if mode in ("edit", "edited"):
        assert graph.name == NAME
        assert op.lt_exec("range vlVerify = [EditedCurve]1!1; double vlYValue=vlVerify[51];")
        assert op.lt_float("vlYValue") == EDIT, "The actual plot must follow the edited Y cell"
    if mode == "delete":
        graph.destroy()
        assert not list(op.pages("g"))
    if target:
        assert not target.exists() and op.save(str(target))
    print(path.parent.name, mode, "OK", flush=True)


def session(tasks):
    with private_session() as op:
        print("Private Origin", int(op.lt_float("spi_private_pid()")), flush=True)
        op.new()
        for task in tasks:
            open_only(op, *task)


def run(tasks):
    process = multiprocessing.get_context("spawn").Process(target=session, args=(tasks,))
    process.start()
    process.join()
    if process.exitcode:
        raise RuntimeError("Origin 原生重开核查失败")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.add_argument(
        "--reopen-only", action="store_true", help="Only run the two LSV edit/deletion cases"
    )
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("此验证需要 Windows 和启用断言的 Python")
    with TemporaryDirectory(prefix="voltlab-native-reopen-") as temp:
        root = Path(temp)
        cases = examples()
        path, book = generate(root, next(cases))
        initial = hashlib.sha256(path.read_bytes()).digest()
        duplicate = isolated(root, "Delete")
        shutil.copyfile(path, duplicate)
        edited = isolated(root, "Edited")
        removed = isolated(root, "Removed")
        run([(path, book, "edit", edited), (duplicate, book, "delete", removed)])
        assert hashlib.sha256(path.read_bytes()).digest() == initial
        assert hashlib.sha256(duplicate.read_bytes()).digest() == initial
        run([(edited, book, "edited"), (removed, book, "deleted")])
        if not args.reopen_only:
            first = []
            second = []
            for case in cases:
                source, workbook = generate(root, case)
                target = isolated(root, case[0] + "-saved")
                first.append((source, workbook, "initial", target))
                second.append((target, workbook, "reopen"))
            run(first)
            run(second)
    print("Isolated native OPJU checks passed; temporary files removed.")


if __name__ == "__main__":
    main()
