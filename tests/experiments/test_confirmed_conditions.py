"""A user's last confirmed conditions are preferences, not record metadata."""

from copy import deepcopy

import pytest

from tests.fixtures.projects import sample, state
from voltlab.desktop.app import Api
from voltlab.experiments.station import reference_offset
from voltlab.workflow import confirmed_conditions as conditions
from voltlab.workflow import projects, sessions


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "sessions"
    monkeypatch.setattr(sessions, "home", lambda: path)
    return path


def known():
    # Synthetic conditions used only for this test.
    return dict(basis="rhe", ref=dict(kind="ag3", ph="6.25", temp="24.5"), area="0.37")


def test_explicit_confirmation_survives_new_api_instance(home):
    first = Api()
    assert first._dispatch("readPlanConditions", None) is None
    assert not home.exists()
    saved = first._dispatch("confirmPlanConditions", known())
    assert saved["basis"] == "rhe"
    assert saved["ref"] == dict(kind="ag3", ph="6.25", temp="24.5", offset="")
    assert saved["area"] == "0.37" and saved["confirmedAt"]
    path = home / conditions.PREFERENCE_NAME
    assert path.is_file()
    second = Api()
    assert second._dispatch("readPlanConditions", None) == saved
    assert first._dispatch("readPlanConditions", None) == saved
    # A preference contains conditions only, never automatically saved
    # experimental voltages, mA/mA cm^-2 setpoints, or project names.
    assert set(saved) == {"basis", "ref", "area", "confirmedAt"}


def test_unconfirmed_queue_preview_project_load_and_import_never_overwrite(home, tmp_path):
    api = Api()
    api._dispatch("confirmPlanConditions", known())
    pref = home / conditions.PREFERENCE_NAME
    unchanged = pref.read_bytes()

    # A different draft can be previewed, validated, saved and reopened
    # independently; none of these read/plan operations confirms it globally.
    s = state(2)
    s["draft"]["ref"] = dict(kind="total", offset="0.12", ph="", temp="")
    s["draft"]["basis"] = "raw"
    s["draft"]["area"] = "1.25"
    s["draft"]["fields"]["ei"] = "-0.4"
    s["draft"]["fields"]["el"] = "-0.8"
    s["queue"] = [deepcopy(s["draft"])]
    api._dispatch("queue", s["queue"])
    assert api._dispatch("wave", s["draft"])["shift"] == pytest.approx(0.12)
    project_file = tmp_path / "old-project.vlproj"
    projects.save(project_file, sample(), s)
    original = project_file.read_bytes()
    loaded, restored, _ = projects.load(project_file)
    assert restored["draft"] == s["draft"]
    assert restored["draft"]["fields"]["ei"] == "-0.4"
    assert project_file.read_bytes() == original

    # A new workspace opens historical curves without applying preference
    # values to their source metadata. The merged conditionScope additionally
    # takes the raw/unknown settings from this metadata query.
    reader = Api()
    _, ids = reader._add(loaded)
    metadata = reader._dispatch("metadata", {"ids": ids[:1]})
    assert "测量条件" not in loaded[0][0].metadata
    assert "pH" not in loaded[0][0].metadata
    assert "面积 / cm²" not in loaded[0][0].metadata
    if "plot" in metadata:
        settings = metadata["plot"]["settings"]
        assert settings["basis"] == "original" and settings["area"] == ""
        assert not settings.get("ref")
    assert pref.read_bytes() == unchanged
    assert reader._dispatch("readPlanConditions", None)["area"] == "0.37"


def test_raw_incomplete_conditions_may_be_explicitly_confirmed(home):
    initial = conditions.confirm(dict(basis="raw", ref=dict(kind="", ph="7", temp="25"), area=""))
    assert initial["area"] == "" and initial["basis"] == "raw"
    assert initial["ref"]["kind"] == "" and initial["ref"]["ph"] == "7"
    assert reference_offset(initial) is None
    assert conditions.read() == initial
    path = home / conditions.PREFERENCE_NAME
    before = path.read_bytes()
    with pytest.raises(ValueError, match="RHE"):
        conditions.confirm(dict(basis="rhe", ref={}, area=""))
    assert path.read_bytes() == before
    zero = conditions.confirm(dict(basis="rhe", ref=dict(kind="total", offset=0), area=""))
    assert reference_offset(zero) == 0 and zero["basis"] == "rhe"
    assert zero["ref"]["ph"] == "" and zero["ref"]["temp"] == ""


@pytest.mark.parametrize(
    "bad",
    [
        dict(basis="rhe", ref=dict(kind="total", offset=True), area=""),
        dict(basis="raw", ref=dict(kind="ag3", temp=200, ph=""), area=""),
        dict(basis="raw", ref=dict(kind="", ph="invalid"), area=""),
        dict(basis="raw", ref={}, area="0"),
        dict(basis="raw", ref={}, area=False),
        dict(basis="raw", ref={}, area="nan"),
        dict(basis="raw", ref={}, area="", fields={"ei": "0.2"}),
        dict(basis="raw", ref=dict(kind="", leaked="bad"), area=""),
    ],
)
def test_invalid_or_unrelated_fields_do_not_replace_last_confirmation(home, bad):
    conditions.confirm(known())
    path = home / conditions.PREFERENCE_NAME
    before = path.read_bytes()
    with pytest.raises(ValueError):
        conditions.confirm(bad)
    assert path.read_bytes() == before


def test_interrupted_write_and_bad_file_preserve_original(home, monkeypatch):
    conditions.confirm(known())
    path = home / conditions.PREFERENCE_NAME
    before = path.read_bytes()

    def interrupted(*_a):
        raise OSError("synthetic interrupted replace")

    monkeypatch.setattr(conditions.os, "replace", interrupted)
    with pytest.raises(OSError):
        conditions.confirm(dict(basis="raw", ref={}, area=""))
    assert path.read_bytes() == before and list(home.iterdir()) == [path]
    path.write_bytes(b"{damaged")
    with pytest.raises(ValueError, match="原设置文件保持不变"):
        conditions.read()
    assert path.read_bytes() == b"{damaged"


def test_history_only_and_active_windows_cannot_change_preference(home):
    api = Api()
    api._dispatch("confirmPlanConditions", known())
    pref = home / conditions.PREFERENCE_NAME
    before = pref.read_bytes()
    # The integrated independent history window has this existing owner tag.
    history = Api()
    history._history_of = 1
    assert history._dispatch("readPlanConditions", None) is None
    with pytest.raises(ValueError, match="历史分析"):
        history._dispatch("confirmPlanConditions", dict(basis="raw", ref={}, area=""))
    api._capture.pending = True
    with pytest.raises(ValueError, match="结束当前记录"):
        api._dispatch("confirmPlanConditions", dict(basis="raw", ref={}, area=""))
    assert pref.read_bytes() == before
