"""Regression cases for discrepancies found with CHI660E File Conversion."""

import numpy as np
import pytest

from voltlab.formats.dataio import decode_block, bundle
from tools.verify.formats.exports import columns


@pytest.mark.parametrize("key", ["ACV", "SHACV", "DPV", "DNPV", "NPV", "SWV", "LSV"])
@pytest.mark.parametrize("sign", [-1, 1])
def test_first_and_last(key, sign):
    p = np.zeros(10)
    p[0], p[1], p[8] = 0.5, 0.5 + sign * 0.012, 0.004 * sign
    data = np.array([[5, 3, 4]] * 3, dtype=float)
    if key == "SWV":
        data[:, 0] = -1
    for _, (_, x, _, _) in decode_block(key, p, data):
        i = 0 if key == "LSV" else 1
        np.testing.assert_allclose(x, 0.5 + sign * 0.004 * np.arange(i, i + 3))


def test_ssf_slots_and_intervals():
    p = np.zeros(41)
    p[8] = 0.001
    p[10:22] = [600, 603, 603, 603] + [606] * 8
    p[22], p[28], p[24], p[30], p[-1] = 0.5, -0.1, -0.2, -0.197, 0.004
    a = np.arange(606)[:, None]
    chunks = decode_block("SSF", p, a)
    assert [d[0] for _, d in chunks] == ["E", "t", "E"]
    assert chunks[0][1][1][499] == pytest.approx(2.887e-6, abs=5e-10)
    np.testing.assert_allclose(chunks[1][1][1], [0.004, 0.008, 0.012])
    np.testing.assert_array_equal(columns("SSF", chunks)[:, 1], a[:, 0])
    p[12] = 601
    with pytest.raises(ValueError):
        decode_block("SSF", p, a)


def test_dpa_diff_and_direction():
    p = np.zeros(10)
    p[8] = 0.2
    parts = decode_block("DPA", p, np.array([[1, 5], [2, 3]]))
    np.testing.assert_allclose(columns("DPA", parts), [[0.2, -4, 1, 5], [0.4, -1, 2, 3]])


@pytest.mark.parametrize(
    "header,row,kinds",
    [
        ("Freq/Hz, Z'/ohm, Z\"/ohm, Z/ohm, Phase/deg", "10,3,-4,5,-53.1", ["Z"]),
        ("Time/sec, Charge/C, Current/A", "1,2,3", ["t", "C"]),
        ("Potential/V, Total(i/A), In-phase(i/A), Out-of-phase(i/A)", "1,5,3,4", ["E"] * 3),
        ("Time/s, i1/A, i2/A, i3/A, i4/A", "1,2,3,4,5", ["t"] * 4),
    ],
)
def test_text(tmp_path, header, row, kinds):
    p = tmp_path / "file.txt"
    p.write_text("\n".join([header, row, row]))
    items = bundle(p)
    assert [d[0] for _, d in items] == kinds
    if kinds == ["Z"]:
        assert items[0][1][2][0] == 4


def test_log_rounding():
    y = np.array([-3.806273127793247e-7])
    assert "%.3e" % columns("TAFEL", [("", ("E", y, y, None))])[0, 2] == "-6.419e+00"
