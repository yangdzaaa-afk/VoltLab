import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.acquisition.checks.fourier import ftacv
from voltlab.data.fourier import RAW, REOPENED, SIGNAL, Sampling
from voltlab.formats.chi_archive import prefix
from voltlab.formats.dataio import binary_bundle, bundle
from voltlab.workflow import sessions


def record(plan, points=None, step=None):
    p = [
        plan.start,
        plan.end,
        0,
        0,
        0,
        0,
        int(plan.increment > 0),
        plan.segments,
        plan.increment if step is None else step,
    ]
    raw = bytearray(raw_record("FTACV", plan.count, p=p, cols=3))
    words = np.frombuffer(raw, "<f4", count=335, offset=prefix(raw)[2])
    words[[199, 201, 202]] = plan.points if points is None else points, plan.amplitude, plan.frequency
    return bytes(raw)


def test_bin_keeps_both_axes_in_history(tmp_path):
    plan = ftacv(0.8, -0.2, 0.01, 2, 32, 8192, 2)
    items = binary_bundle("sweep.bin", record(plan))
    ((name, (kind, x, y, _)),) = items
    assert kind == "E" and name.technique == "FTACV"
    clock = Sampling.from_metadata(name.metadata)
    assert clock == Sampling(32, 2, 8192, 2)
    assert name.metadata["交流幅值 / mV"] == 10
    assert name.metadata["原厂重开最大差 / mV"] == pytest.approx(0.244156, abs=1.0e-5)
    np.testing.assert_array_equal(x, [plan.potential(i) for i in range(8192)])
    np.testing.assert_array_equal(y, np.arange(8192) * 3 + 2)
    assert name.source[REOPENED][0] == pytest.approx(0.8 - 2 / 8192)
    session = sessions.Session(items, {"mode": "raw"}, 1, tmp_path)
    session.save_analysis()
    restored, _, _ = sessions.load(session.path)
    other, (_, z, _, _) = restored[0]
    np.testing.assert_array_equal(z, x)
    np.testing.assert_array_equal(other.source[REOPENED], name.source[REOPENED])
    assert Sampling.from_metadata(other.metadata) == clock


@pytest.mark.parametrize(
    "changes",
    [{"points": 0}, {"points": float("nan")}, {"points": 12}, {"points": 16.75}, {"step": -0.004}],
)
def test_unverified_bin_settings_keep_original_reader(changes):
    plan = ftacv(0.8, -0.2, 0.01, 2, 32, 8192, 1)
    ((name, (_, x, _, _)),) = binary_bundle("a.bin", record(plan, **changes))
    assert x[0] == pytest.approx(0.8 + changes.get("step", plan.increment))
    assert not name.source and SIGNAL not in name.metadata


def test_multisection_text_distinguishes_raw_and_native_exports(tmp_path):
    path = tmp_path / "f.txt"
    labels = [
        "Absolute ACV",
        "DC Voltammetry",
        *[f"{i} harmonic ACV" for i in "First Second Third Fourth Fifth Sixth".split()],
    ]
    text = "FT A.C. Voltammetry\nFrequency (Hz) = 2\nData Points per Sine = 32\nTotal Data Points = 8192\nSegment = 2\nPotential/V, Current/A\n"
    text += ".1, 1e-4\n" * 8192
    for j, label in enumerate(labels):
        text += f"\n{label} data: E/V, i/A\n.5, 0\n.6, {j}e-6\n"
    path.write_text(text, encoding="utf8")
    items = bundle(path)
    assert len(items) == 9
    name, _ = items[0]
    assert name.metadata[SIGNAL] == RAW
    assert Sampling.from_metadata(name.metadata) == Sampling(32, 2, 8192, 2)
    for j, (name, (_, x, y, _)) in enumerate(items[1:]):
        assert name.metadata[SIGNAL] in str(name)
        assert name.technique == "FTACV"
        assert x[-1] == 0.6 and y[-1] == pytest.approx(j * 1e-6)
        with pytest.raises(ValueError, match="原始"):
            Sampling.from_metadata(name.metadata)
    assert items[-1][0].metadata[SIGNAL] == "原厂第 6 次谐波"


def test_text_rejects_conflicting_method_and_incomplete_raw(tmp_path):
    path = tmp_path / "raw.txt"
    path.write_text("Cyclic Voltammetry\nAbsolute ACV data: E/V, i/A\n0,1\n1,2\n", encoding="utf8")
    with pytest.raises(ValueError, match="冲突"):
        bundle(path)
    path.write_text(
        "FT A.C. Voltammetry\nTotal Data Points = 8192\nData Points per Sine = 4\nSegment = 1\nFrequency (Hz) = 1\nE/V, i/A\n0,1\n1,2\n",
        encoding="utf8",
    )
    assert SIGNAL not in bundle(path)[0][0].metadata
