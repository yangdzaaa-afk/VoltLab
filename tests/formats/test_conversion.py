"""Verify the exported columns, not just the text produced by a writer."""

import csv

import numpy as np
import pytest

from tests.formats.test_archive import raw_record
from voltlab.formats.dataio import TraceName, binary_bundle, bundle
from voltlab.formats.text_export import SEPARATORS, Options, lines, tables


def channel(key, kind, x, y, label="", f=None):
    n = TraceName("trial.bin" + (" · " + label if label else ""))
    n.technique = key
    n.metadata = {"通道": label, "方法": key, "实验时间": "2026-01-01 11:12:13"}
    return n, (
        kind,
        np.asarray(x, float),
        np.asarray(y, float),
        None if f is None else np.asarray(f, float),
    )


def round_trip(tmp_path, src, sep):
    options = Options(separator=sep)
    chunks = tables(src)
    data = list(lines(src[0][0], chunks, options))
    file = tmp_path / ("test" + options.suffix)
    file.write_text("\n".join(data), encoding="utf-8-sig", newline="\r\n")
    got = bundle(file)
    for (n, a), (m, b) in zip(src, got, strict=True):
        assert (m.scan, m.technique, b[0]) == (n.scan, n.technique, a[0])
        assert m.metadata["实验时间"] == n.metadata["实验时间"]
        for v, w in zip(a[1:], b[1:], strict=True):
            if v is None:
                assert w is None
            else:
                np.testing.assert_array_equal(v, w)
    return data, got


@pytest.mark.parametrize("sep", SEPARATORS)
def test_all_channel_layouts(tmp_path, sep):
    x = [0.1, 0.2, 0.3]
    y = [-0.3, 0.2, 100.01]
    z = [0.3, -0.1, 1.234567890123456e-10]
    src = binary_bundle("cv.bin", raw_record())
    _, readback = round_trip(tmp_path, src, sep)
    for field in ["起始电位 / V", "静置时间 / s", "起扫方向", "电位间隔 / V", "扫描段数"]:
        assert readback[0][0].metadata[field] == src[0][0].metadata[field]
    for method, kind, ys in (
        ("SWV", "E", [np.subtract(y, z), y, z]),
        ("DPA", "t", [np.subtract(y, z), y, z]),
        ("DDPA", "t", [z, y, x, z]),
        ("SHACV", "E", [np.hypot(y, z), y, z]),
        ("IMPE", "ZE", [np.hypot(y, z), y, z]),
        ("IMPT", "ZT", [np.hypot(y, z), y, z]),
        ("TAFEL", "E", [y]),
    ):
        round_trip(tmp_path, [channel(method, kind, x, a) for a in ys], sep)
    round_trip(tmp_path, [channel("BE", "t", x, y), channel("BE", "C", x, z)], sep)
    round_trip(tmp_path, [channel("ECN", "t", x, y), channel("ECN", "U", x, z)], sep)
    round_trip(
        tmp_path,
        [channel("SSF", "E", y, x, "第 1 段 · 扫描"), channel("SSF", "t", x, z, "第 3 段 · 阶跃")],
        sep,
    )
    rows, _ = round_trip(tmp_path, [channel("IMP", "Z", x, y, f=[100, 10, 1])], sep)
    if sep == "csv":
        header, row = list(csv.reader(rows[-4:]))[:2]
        assert header == ["Freq/Hz", "Z'/ohm", 'Z"/ohm', "Z/ohm", "Phase/deg"]
        assert list(map(float, row[:3])) == [100, 0.1, 0.3]


def test_zero_tafel_current_preserves_points():
    (t,) = tables([channel("TAFEL", "E", [0, 1], [0, 1])])
    assert "零" in t.warning and len(t.names) == 2 and t.values[1][0] == 0


def test_skip_and_rounding_apply_per_segment():
    items = [
        channel("SSF", k, [1.234, 2.5, 3.789, 4], [2, 4, 6, 8], f"第 {i} 段 · 测试")
        for i, k in [(1, "E"), (4, "t")]
    ]
    opts = Options(memo=False, parameters=False, separator="space", digits=2, interval=2)
    assert list(lines(items[0][0], tables(items), opts)) == [
        "Channel 1:",
        "Potential/V Current/A",
        "1.2 2",
        "3.8 6",
        "Channel 4:",
        "Time/sec Current/A",
        "1.2 2",
        "3.8 6",
    ]


def test_vertical_input_must_have_complete_rows(tmp_path):
    file = tmp_path / "broken.txt"
    file.write_text(
        "# VoltLab · 每个数值单独一行\nPotential/V\tCurrent/A\n1\n2\n3\n4\n5", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="换行数据"):
        bundle(file)


@pytest.mark.parametrize(
    "options",
    [
        dict(interval=0),
        dict(interval=True),
        dict(interval=1.5),
        dict(digits=11),
        dict(digits=-1),
        dict(currentSign="bad"),
        dict(separator="bad"),
        dict(memo=False, data=False, parameters=False),
    ],
)
def test_invalid_options(options):
    with pytest.raises(ValueError):
        Options(**options)
