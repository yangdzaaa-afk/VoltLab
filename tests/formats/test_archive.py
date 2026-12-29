"""No CHI executable, examples or instrument are needed for this test module."""

import struct
from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.fixtures.chi import raw_record
from voltlab.analysis.core import process
from voltlab.experiments.methods import CODES, METHODS
from voltlab.formats.chi_archive import NUMBER, TRIAL, prefix, sweep, unpack
from voltlab.formats.dataio import bundle, channels
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def mutate(raw, at, v):
    data = bytearray(raw)
    struct.pack_into("<I", data, prefix(raw)[2] + at * 4, v)
    return bytes(data)


def test_all_methods():
    assert set(NUMBER) == {CODES.get(k, k.upper()) for k in METHODS}
    assert len(NUMBER) == 31 and len(TRIAL) == 9


def test_variable_header_and_capture(tmp_path):
    path = tmp_path / "sv.bin"
    path.write_bytes(raw_record(notes="a长备注" * 450))
    items = bundle(path)
    label, (_, x, y, _) = items[0]
    assert label.technique == "CV" and label.scan == 100
    assert label.metadata["实验时间"] == "2026-03-01 17:54:12"
    assert label.metadata["电位间隔 / V"] == 0.004
    assert x[0] == pytest.approx(0.498)
    assert x[149] == pytest.approx(-0.098)
    assert x[150] == pytest.approx(-0.098)
    assert x[-1] == pytest.approx(0.498)
    opts = {"mode": "raw"}
    session = sessions.Session(items, opts, 1, tmp_path)
    session.save_analysis()
    restored, _, _ = sessions.load(session.path)
    assert label.metadata == restored[0][0].metadata
    np.testing.assert_array_equal(restored[0][1][2], y)
    wb = load_workbook(BytesIO(book(prepare(restored, opts), restored, opts)), read_only=True)
    meta = {r[1]: r[2] for r in list(wb["采集条件"].values)[1:]}
    assert label.metadata == meta
    wb.close()


@pytest.mark.parametrize(
    "at,v",
    [
        (91, 1),
        (96, 42),
        (98, 25),
        (100, 14),
        (101, 0),
        (73, 0),
        (17, 1),
        (27, 1),
        (42, 1),
        (77, 1),
        (86, 1),
        (185, 0x7FC00000),
    ],
)
def test_no_guess_on_conflicting_headers(at, v):
    with pytest.raises(ValueError):
        channels(mutate(raw_record(), at, v))


def test_bad_lengths():
    raw = raw_record()
    for blob in (
        raw[:-4],
        raw + b"\x00",
        raw[:7],
        raw[:4] + b"\xff" * 4 + raw[8:],
        raw[:-4] + struct.pack("<f", float("nan")),
    ):
        with pytest.raises(ValueError):
            channels(blob)


@pytest.mark.parametrize(
    "start,sign,count,first", [(0.2, 0, 225, 0.198), (0.2, 1, 225, 0.202), (-0.1, 1, 300, -0.097)]
)
def test_start_inside_and_negative_truncation(start, sign, count, first):
    p = [start, 0, 0.5, -0.1, 0.1, 0.004, sign, 2, 0.004]
    x = sweep("CV", p, count)
    assert x[0] == pytest.approx(first)
    assert max(x) <= 0.50001 and min(x) >= -0.10001
    with pytest.raises(ValueError):
        sweep("CV", p, count - 2)


@pytest.mark.parametrize(
    "key,kind",
    [
        ("STEP", "t"),
        ("ISTEP", "V"),
        ("IPAD", "t"),
        ("CPCR", "V"),
        ("PSA", "V"),
        ("HMV", "E"),
        ("ECN", "t"),
        ("TPA", "E"),
        ("FTACV", "E"),
    ],
)
def test_provisional_layout(key, kind):
    raw = raw_record(key, 10, cols=3 if key == "FTACV" else 1)
    ((_, data),) = channels(raw)
    assert data[0] == kind
    assert unpack(raw).metadata["核验范围"].startswith("结构推断")
    if key == "FTACV":
        np.testing.assert_allclose(data[2], np.arange(10) * 3 + 2)
        np.testing.assert_allclose(data[1][[0, 4, 9]], [0.504, 0.52, 0.5], atol=2e-7)


def test_voltage_noise_is_not_a_reference_potential():
    parts = channels(raw_record("ECN", 15, mode=2, cols=2, explicit=True))
    assert [d[0] for _, d in parts] == ["t", "U"]
    name, d = parts[1]
    np.testing.assert_allclose(d[1], np.arange(15) * 0.01)
    np.testing.assert_array_equal(d[2], np.arange(15) * 2 + 1)
    labels, rows, notes = prepare([(name, d)], {"basis": "raw"})
    assert labels[1] == "Voltage (V)"
    np.testing.assert_array_equal(rows[0][2], d[2])
    with pytest.raises(ValueError):
        process([(name, d)], {"shift": 0.8})
    with pytest.raises(ValueError):
        channels(raw_record("ECN", 15, mode=3))


def test_tpa_time_and_explicit_coordinate():
    p = [0.5, 0, 0.5, -0.1, 0.1, 0, 0, 2, 0.2]
    ((_, d),) = channels(raw_record("TPA", 5, p))
    assert d[0] == "t"
    np.testing.assert_allclose(d[1], [0.2, 0.4, 0.6, 0.8, 1])
    ((_, d),) = channels(raw_record("LSV", 25, p, explicit=True))
    np.testing.assert_allclose(d[1], np.arange(25) * 0.01)


@pytest.mark.parametrize(
    ("method", "direction", "expected"),
    [
        ("CA", 0, [-0.1, 0.6, -0.1]),
        ("CA", 1, [0.6, -0.1, 0.6]),
        ("CC", 1, [0.25, 0.15, 0.25]),
    ],
)
def test_step_metadata_requires_consistent_pulse_width_count_and_interval(method, direction, expected):
    raw = bytearray(raw_record(method, n=750, p=[0.15, 0.25, 0.6, -0.1, 0.1, 0.004, direction, 3, 0.001]))
    start = prefix(raw)[2]
    struct.pack_into("<I", raw, start + 4 * 114, 250)
    struct.pack_into("<f", raw, start + 4 * 197, 0.25)
    rec = unpack(raw)
    assert rec.metadata["阶跃序列 / V vs. Ref."] == expected
    assert rec.metadata["每段点数"] == 250 and rec.metadata["脉宽 / s"] == 0.25
    assert rec.metadata["阶跃段数"] == 3
    for field, value in ((114, 249), (197, 0), (192, 0), (197, 0x7FC00000)):
        partial = unpack(mutate(raw, field, value))
        assert "每段点数" not in partial.metadata
        np.testing.assert_array_equal(partial.data, rec.data)
