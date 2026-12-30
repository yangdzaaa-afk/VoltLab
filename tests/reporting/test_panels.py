import base64

import numpy as np
import pytest

from voltlab.data.units import scale_current
from voltlab.desktop.app import Api
from voltlab.reporting import panels
from voltlab.workflow.pipeline import prepare


def examples():
    x = np.array([0.0, 0.1, 0.2, 0.3])
    y = np.array([1.0, 4.0, 5.0, 3.0])
    return [
        ("tiny", ("E", x, y * 1.0e-6, None)),
        ("big", ("E", x + 0.2, y * 0.04, None)),
        ("q", ("C", 4 * x, y * 1.0e-6, None)),
        ("open", ("V", 10 * x, x, None)),
        ("ac", ("Z", 10 * y, y + 1, np.array([10000.0, 1000.0, 100.0, 10.0]))),
    ]


def config():
    return dict(
        entries=[dict(id=i) for i in range(5)],
        grid="2x2",
        share="both",
        ref=dict(kind="ags", temp=25, ph=7),
        style=dict(unit="auto"),
    )


def test_panel_axes_share_only_compatible_values_and_offsets():
    cfg = config()
    cfg["entries"][0].update(basis="offset", offset="0.287")
    inputs = examples()
    data = panels.panel_data(cfg, inputs, prepare)
    assert data[0].bounds == data[1].bounds
    assert data[2].bounds[0] == data[3].bounds[0]
    assert data[2].bounds[0] != data[0].bounds[0]
    assert data[2].bounds[1] != data[3].bounds[1]
    assert data[0].data[0][1] == data[1].data[0][1] == "Current (mA)"
    assert data[0].data[1][0][1][0] == 0.287
    assert data[1].data[1][0][1][0] == pytest.approx(0.81111544779)
    assert data[0].data[1][0][2][-1] == pytest.approx(0.003)
    assert data[2].data[0][1] == "Charge (µC)"
    np.testing.assert_allclose(data[2].data[1][0][2], [1, 4, 5, 3])
    assert inputs[0][1][1][0] == 0 and inputs[2][1][2][0] == 1.0e-6
    parallel = panels.panel_data(dict(cfg, share="none"), inputs, prepare)
    assert parallel[0].data[0][1] == "Current (µA)"
    assert parallel[0].bounds != parallel[1].bounds


def test_charge_units_keep_old_sessions_with_fixed_limits_in_coulombs():
    raw = (("Time (s)", "Charge (C)"), [("a", np.array([0.0, 1.0]), np.array([0.0, 1.0e-6]), None)], [])
    assert scale_current(raw, dict(ymax="1.e-6"))[0][1] == "Charge (C)"
    assert scale_current(raw, dict(chargeUnit="mC"))[1][0][2][-1] == pytest.approx(0.001)
    assert scale_current(raw, {})[0][1] == "Charge (µC)"


def test_multiple_views_same_source_and_paging():
    cfg = config()
    cfg["entries"].extend([dict(id=4, mode="bode"), dict(id=4, mode="negative")])
    a = Api()
    a._add(examples())
    result = a._dispatch("panels", dict(cfg, page=1))
    assert result["pages"] == 2 and b"<svg" in base64.b64decode(result["image"])
    assert result["details"][-1]["labels"] == ("Frequency (Hz)", "−Phase angle (°)")
    pdf = panels.dispatch(dict(cfg, format="pdf"), examples(), prepare, lambda _, data: data)
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page ") == 2
    with pytest.raises(ValueError, match="页码"):
        a._dispatch("panels", dict(cfg, page=2))
    with pytest.raises(ValueError, match="频域"):
        a._dispatch("panels", dict(cfg, entries=[dict(id=1, mode="phase")]))


def test_original_potential_and_rhe_have_different_labels():
    cfg = config()
    cfg["entries"][0].update(basis="original")
    cfg["entries"][1].update(basis="rhe")
    out = panels.panel_data(cfg, examples(), prepare)
    assert out[0].data[0][0] == "Potential (V, raw ref)"
    assert out[1].data[0][0] == "Potential (V vs. RHE)"
    assert out[0].bounds[0] != out[1].bounds[0]
    assert out[1].data[1][0][1][0] == 0.2


@pytest.mark.parametrize("shared", ["x", "y", "both"])
def test_shared_nyquist_ranges_are_preserved_by_the_equal_aspect_renderer(shared):
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    f = np.array([1000.0, 100.0, 10.0])
    short = np.array([1.0, 2.0, 3.0])
    tall = np.array([0.0, 10.0, 50.0])
    if shared == "y":
        inputs = [("a", ("Z", short, short, f)), ("b", ("Z", tall, short, f))]
    else:
        inputs = [("a", ("Z", short, short, f)), ("b", ("Z", short, tall, f))]
    data = panels.panel_data(dict(entries=[dict(id=0), dict(id=1)], share=shared), inputs, prepare)
    fig = panels.draw(data, 2, 1)
    FigureCanvasAgg(fig).draw()
    for axis in "xy":
        if shared not in (axis, "both"):
            continue
        j = "xy".index(axis)
        for entry, rendered in zip(data, fig.axes, strict=True):
            assert axis in entry.fixed_axes
            assert getattr(rendered, "get_" + axis + "lim")() == pytest.approx(entry.bounds[j][:2])
        assert getattr(fig.axes[0], "get_" + axis + "lim")() == pytest.approx(
            getattr(fig.axes[1], "get_" + axis + "lim")()
        )
    for ax in fig.axes:
        assert ax.get_aspect() == 1.0
        # Equal physical length per ohm, not equally sized plots with false scales.
        assert ax.bbox.width / np.ptp(ax.get_xlim()) == pytest.approx(
            ax.bbox.height / np.ptp(ax.get_ylim())
        )
    for entry, (name, (_, x, y, _)) in zip(data, inputs, strict=True):
        np.testing.assert_array_equal(entry.data[1][0][1], x)
        np.testing.assert_array_equal(entry.data[1][0][2], y)
