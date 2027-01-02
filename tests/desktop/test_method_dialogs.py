"""Never turn unknown, truncated or wrong-model forms into coverage."""

import pytest

from tools.verify.acquisition import method_controls as controls
from tools.verify.acquisition import method_dialogs as dialogs


def test_bindings_keep_original_units_and_require_exact_control_set():
    controls.validate()
    expected = controls.DIALOGS["ocp"]
    edits = [(0xAAB9D5, [code]) for code in expected.controls]
    calls = [pair for edit in edits for pair in (edit, (0xAABB37, [3.5, -1.25]))]
    bound = dialogs.bindings("ocp", expected.resource, calls)
    assert [c.key for c in bound] == list(expected.controls.values())
    assert all(c.lower == -1.25 and c.upper == 3.5 for c in bound)
    with pytest.raises(ValueError, match="dialog"):
        dialogs.bindings("ocp", controls.DIALOGS["step"].resource, calls)
    for invalid in (
        calls[:-1],
        calls[:-2],
        calls + calls[:2],
        [(0xAAB9D5, [99999])] + calls[1:],
        [(0, [134])] + calls[1:],
        [edits[0], (0xAAB6E6, [1, 0])] + calls[2:],
        [edits[0], (0xAABB37, [0, 1])] + calls[2:],
        [edits[0], (0xAABB37, [float("nan"), 0])] + calls[2:],
    ):
        with pytest.raises(ValueError):
            dialogs.bindings("ocp", expected.resource, invalid)


def test_single_working_electrode_and_band_fields_are_distinct():
    step = controls.DIALOGS["step"]
    assert step.resource == 651
    assert list(step.controls.values()).count("steps") == 24
    assert "electrode" not in step.controls.values()
    assert controls.DIALOGS["eis"].resource == 826
    assert list(controls.DIALOGS["eis"].controls.values()).count("ppd") == 11
