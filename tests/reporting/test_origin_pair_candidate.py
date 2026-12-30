"""Cloud-only contract checks; not native Origin verification."""

import hashlib

import numpy as np

from tools.verify.origin import pair as verification
from tools.verify.origin.template import SCRIPT
from voltlab.reporting.origin import pair, schema, transfer


def test_fixed_candidate_event_uses_own_slots_and_leaves_verified_template_intact():
    source = SCRIPT.read_text(encoding="ascii")
    candidate = verification.event_source()
    assert candidate.endswith(source[source.index("\n[BeforeCloseDoc]") :])
    entry, other = candidate.split("[VLFitGraph]\n", 1)
    calls, first = entry.split("[VLSourceGraph]\n", 1)
    second = other.split("[BeforeCloseDoc]", 1)[0]
    assert calls.count("run.section(ProjectEvents, VLSourceGraph);") == 1
    assert calls.count("run.section(ProjectEvents, VLFitGraph);") == 1
    for name, prefix, block in (("VLSource", "vl", first), ("VLFit", "v2", second)):
        assert f"plot:=$({prefix}P) ogl:=[<new name:={name}>];" in block
        assert f"plot:=$({prefix}P) ogl:=[{name}]1!;" in block
        assert f"win -a {name};" in block
        assert "ogl:=1!" not in block
        assert f"{prefix}View[2] = 1;" in block
    assert "[VoltLab]Plot2!" not in first
    for sheet in ("View", "Text", "Style", "Plot"):
        assert f"[VoltLab]{sheet}2!" in second
        assert f"[VoltLab]{sheet}!" not in second
    assert "if (v2View[1] == 1 && v2View[2] == 0)" in second
    assert "v2View[2] = 1;" in second
    assert "plotxy iy:=[VoltLab]Plot2!" in second
    assert "%(" not in second  # no dynamic string substitutions from input
    assert hashlib.sha256(transfer.TEMPLATE.read_bytes()).hexdigest() == transfer.TEMPLATE_HASH


def test_failed_native_graph_count_reports_both_render_markers(tmp_path):
    import pytest

    class Sheet:
        def __init__(self, values):
            self.values = values

        def to_list(self, _):
            return self.values

    class Layer:
        def plot_list(self):
            return [object()]

    class Graph:
        name = "VLSource"

        def __getitem__(self, _):
            return Layer()

    class Host:
        def open(self, _):
            return True

        def path(self, _):
            return str(tmp_path)

        def pages(self, kind):
            assert kind == "g"
            return [Graph()]

        def find_sheet(self, _, name):
            return Sheet([1, 1, 1] if name.endswith("View") else [1, 0, 2])

    path = tmp_path / "example.opju"
    path.touch()
    with pytest.raises(AssertionError, match=r"graphs=\{'VLSource': 1\}.*View2.*\[1, 0, 2\]"):
        verification.check(Host(), path, {})


def test_pair_data_reversible_round_trip(tmp_path):
    book = verification.fixture()
    assert tuple(book) == pair.SHEETS
    for first, second in zip(book["Raw"], book["Raw2"], strict=True):
        assert first[:3] == second[:3]
        np.testing.assert_array_equal(first[3], second[3])
    # Calculated fit is a different unit and set of artists, not copied source curves.
    assert book["View"][0][3][schema.ROWS["curves"] - 1] == 1
    assert book["View2"][0][3][schema.ROWS["curves"] - 1] == 2
    assert book["Text"][0][3][1:4] != book["Text2"][0][3][1:4]
    np.testing.assert_allclose([book["Fit2"][i][3][0] for i in (1, 2, 3)], [-60, -60, 1])
    transfer.write(tmp_path, book)
    read_back = transfer.read(tmp_path)
    assert tuple(read_back) == pair.SHEETS
    for name in book:
        for a, b in zip(book[name], read_back[name], strict=True):
            assert list(a[:3]) == b[:3]
            np.testing.assert_array_equal(a[3], b[3])


def test_multicolumn_fixture_is_opt_in_and_does_not_open_production():
    import pytest

    from tools.verify.origin import multicolumn, reopen
    from voltlab.reporting.origin import specification
    from voltlab.workflow.pipeline import prepare

    event = multicolumn.event_source()
    assert "if (vlView[46] > 1) label -al $(vlView[46]);" in event
    for count in (8, 15):
        data = multicolumn.fixture(count)
        assert data["View"][0][3][schema.ROWS["legendColumns"] - 1] == (2 if count == 8 else 3)
        assert data["View"][0][3][schema.ROWS["curves"] - 1] == count
    # The same ordinary runtime capture remains explicitly incompatible.
    x = np.linspace(0, 1, 11)
    items = [reopen.trace("LSV", "E", x, x + i, name=f"Sample {i}") for i in range(8)]
    o = dict(mode="raw", basis="original", paper=dict(legend="on"))
    with pytest.raises(ValueError, match="多栏图例"):
        specification.build(prepare(items, o), items, o)
