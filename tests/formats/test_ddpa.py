import numpy as np
import pytest

from voltlab.formats.dataio import bundle
from voltlab.workflow import sessions
from voltlab.workflow.pulse_review import available, review


def test_ddpa_ordered_by_column_number(tmp_path):
    p = tmp_path / "pulses.csv"
    p.write_text("Time/s, i4/uA, i2(A), i3/mA, i1/A\n0.2,4,2,3,1\n0.4,9,7,8,6\n")
    items = bundle(p)
    assert len(items) == 4
    for i, item in enumerate(items):
        assert item[0].metadata["通道"] == f"通道 {i + 1}"
        _, table = review([item], dict(mode="pulsePairs"))
        np.testing.assert_allclose(table[-1][-2], [-1, -1])
        np.testing.assert_allclose(table[-1][-1], [0.003 - 4e-6, 0.008 - 9e-6])
    p = tmp_path / "ch2.vlt"
    sessions.Session(
        items[1:2], dict(mode="pulsePairs"), 1, destination=p, folder=tmp_path
    ).save_analysis()
    (second,), opts, _ = sessions.load(p)
    _, restored = review([second], opts)
    np.testing.assert_array_equal(restored[-1], table[-1])


@pytest.mark.parametrize("last", ["i1/A", "i2/A", "i3/A", "Current/A"])
def test_ddpa_duplicate(tmp_path, last):
    p = tmp_path / "ambiguous.csv"
    p.write_text(f"Time/s, i1/A, i2/A, i3/A, {last}\n0.2,1,2,3,4\n0.4,5,6,7,8\n")
    with pytest.raises(ValueError, match="编号"):
        bundle(p)


def test_four_currents_without_identification_are_not_ddpa(tmp_path):
    p = tmp_path / "four.csv"
    p.write_text("Time/s, i/A, i/A, i/A, i/A\n0.2,4,2,3,1\n0.4,9,7,8,6\n")
    items = bundle(p)
    assert len(items) == 4 and not any(available(name, kind) for name, (kind, *_) in items)
