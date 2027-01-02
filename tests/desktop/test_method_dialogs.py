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


def test_bounds_match_numeric_control_units_without_counting_choices_as_numbers():
    from collections import Counter

    kinds = Counter(
        controls.reference(tech, code)[0]
        for tech, dialog in controls.DIALOGS.items()
        for code in dialog.controls
    )
    assert kinds == dict(float=283, int=33, choice=40, check=18, radio=5)
    assert controls.reference("cv", 138) == ("float", 0.1, 64)
    assert controls.reference("cv", 1461) == ("check",)
    assert controls.reference("cv", 135) == ("float", -10, 10)
    assert controls.reference("istep", 1072) == ("float", 0.001, 100000)
    assert controls.reference("step", 1072) == ("float", 0.001, 10000)
    controls.check_native("cv", [dialogs.Control(138, "si", "float", 0.0001, 0.064)])
    with pytest.raises(ValueError, match="cv/138"):
        controls.check_native("cv", [dialogs.Control(138, "si", "float", 0.1, 64)])


def test_commands_keep_resource_ids_and_per_method_update_conditions():
    import struct

    # Popup with a separator and an item, followed by a top-level command.
    menu = struct.pack("<14H", 0, 0, 0x10, 0, 0, 0, 0, 0x80, 7, 0, 0x80, 8, 65, 0)
    assert list(dialogs._menu_ids(menu)) == [0, 7, 8]
    conditions = {t: dialogs.routing(t) for t in controls.DIALOGS}
    assert all(all(row.values()) for row in conditions.values())
    assert [t for t, f in conditions.items() if f["reverse"] != "禁用"] == ["cv"]
    assert [t for t, f in conditions.items() if f["zero"] != "禁用"] == ["it"]
    assert conditions["it"]["pause"] == "采样条件"
    assert conditions["tafel"]["ir"] == "附加条件"
    assert conditions["cp"]["ir"] == "禁用"
    assert sum(f["strip"] != "禁用" for f in conditions.values()) == 10
