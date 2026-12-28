"""Check positions independently of the circuit parameters and fitted spectrum."""

import copy

import numpy as np
import pytest

from voltlab.analysis.impedance.layout import X_BOUNDS, Y_BOUNDS, move, position, ranked
from voltlab.analysis.impedance.model import PRESETS, Circuit, grid, preset
from voltlab.analysis.impedance.results import signature
from voltlab.desktop.app import Api
from voltlab.formats.imp_file import pack, unpack


@pytest.mark.parametrize(
    "mode,ys",
    [
        (1, [5000, 3750, 6250, 3750, 6250]),
        (2, [5000, 6250, 3750, 6250, 3750]),
        (3, [5000, 6250, 3750, 3750, 6250]),
        (4, [5000, 7500, 5000, 7500, 5000]),
    ],
)
def test_two_time_constants(mode, ys):
    circuit = preset("two")
    points = position(circuit, mode)
    assert points["positions"] == [list(p) for p in zip([2000, 4000, 4000, 6000, 6000], ys)]
    assert not points["adapted"]


@pytest.mark.parametrize("key", PRESETS)
def test_layout_does_not_change_fit_identity_or_spectrum(key):
    model = preset(key)
    original = copy.deepcopy(model)
    freq = grid()
    z = Circuit(model).solve(freq)
    item = ("Data", ("Z", z.real, -z.imag, freq))
    mark = signature(item, {"model": model})
    for mode in range(1, 5):
        positions = Api()._dispatch("eisLayout", {"model": model, "mode": mode})["positions"]
        current = copy.deepcopy(model)
        for part, pos in zip(current["elements"], positions, strict=True):
            part["pos"] = pos
        assert signature(item, {"model": current}) == mark
        assert np.array_equal(Circuit(current).solve(freq), z)
        assert [e["pos"] for e in unpack(pack(current))["elements"]] == positions
    assert model == original


def test_exit_port_bypass_can_be_placed_outside_the_original_canvas():
    m = preset("one")
    m["elements"] = [
        dict(m["elements"][0], a=a, b=b, name=f"R{i}")
        for i, (a, b) in enumerate([(1, 0), (1, 0), (1, 3), (3, 2), (2, 0), (2, 0), (2, 0), (2, 0)])
    ]
    assert ranked(m["elements"], 1)[0] == [2000, -312]
    shown = position(m, 1)
    assert shown["adapted"]
    assert len({tuple(p) for p in shown["positions"]}) == len(m["elements"])
    assert all(
        X_BOUNDS[0] <= x <= X_BOUNDS[1] and Y_BOUNDS[0] <= y <= Y_BOUNDS[1] for x, y in shown["positions"]
    )


@pytest.mark.parametrize(
    "direction,delta",
    [("left", (-1000, 0)), ("right", (1000, 0)), ("up", (0, -1000)), ("down", (0, 1000))],
)
def test_motion_is_reversible(direction, delta):
    start = [[2000, 2000], [5500, 6400]]
    result, ok = move(start, direction)
    assert ok and result == [[x + delta[0], y + delta[1]] for x, y in start]
    reverse = {"left": "right", "right": "left", "up": "down", "down": "up"}
    assert move(result, reverse[direction]) == (start, True)


def test_motion_rolls_back_as_a_group_and_checks_values():
    p = [[3000, 5100], [8500, 6500]]
    assert move(p, "right") == (p, False)
    assert move([[0, 10001], [3000, 5000]], "left") == ([[1000, 9500], [3000, 5000]], False)
    with pytest.raises(ValueError):
        move(p, "tilt")
    with pytest.raises(ValueError):
        position(preset("one"), 5)
    with pytest.raises(ValueError):
        position(preset("one"), direction="left")
