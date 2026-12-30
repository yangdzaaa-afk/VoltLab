"""Legacy disconnected OCPT data must not pick up another sample's reference."""

import sqlite3
from contextlib import closing

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import sessions, worklist
from voltlab.workflow.pipeline import potential_shift, prepare


def save(folder, source="instrument", **kwargs):
    name = TraceName("OCPT · 空载检查")
    name.technique = "OCPT"
    name.metadata = {"方法": "OCPT", "来源": "CHI660E · 电极夹断开", "格式": "VoltLab USB"}
    items = [(name, ("V", np.arange(1, 7) / 4, np.arange(1, 7) * 0.2, None))]
    settings = dict(
        mode="raw", basis="raw", shift="", capture=dict(method="OCPT", origin="isolated", channel=0)
    )
    run = sessions.Session(items, dict(settings, **kwargs), 1, folder=folder)
    run.save_analysis(source=source)
    return run.path


def test_raw_restore_and_revisions(tmp_path):
    path = save(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "insert into revisions select 1,stamp,'[4]','采样标记',settings from revisions where seq=0"
        )
    before = path.read_bytes()
    api = Api()
    try:
        result = open_record(api, path)
        (rows, ids), options, state = result["record"]
        assert state == "complete" and rows[0][5] == "unscaled" and ids == [0]
        assert options["basis"] == "original" and "ref" not in options
        saved = sessions.Session(api._items, options, 1, folder=tmp_path)
        saved.save_analysis()
        assert sessions.load(saved.path)[1]["basis"] == "original"
        for revision, n in [(None, 6), (1, 4)]:
            items, o, _ = sessions.load(path, revision, cut=bool(revision))
            o["shift"] = "2"
            report = prepare(items, o)
            assert o["shift"] == "" and "RHE" not in report[0][1]
            assert any("未记录参比" in line for line in report.checks)
            np.testing.assert_array_equal(report[1][0][2], np.arange(1, n + 1) * 0.2)
            explicit = dict(o, basis="raw", ref={"kind": "total", "offset": "0.125"})
            np.testing.assert_allclose(
                prepare(items, explicit)[1][0][2], np.arange(1, n + 1) * 0.2 + 0.125
            )
        assert before == path.read_bytes()
    finally:
        api._shutdown()


def test_batch_keeps_original_without_inheriting_ph(tmp_path):
    items, _, _ = sessions.load(save(tmp_path))
    settings = worklist.normalize(
        None,
        dict(id=0, sample="空载"),
        items,
        worklist.new_group("g"),
        0,
        1,
        dict(ref=dict(kind="total", offset=3)),
        prepare,
    )["settings"]
    assert settings["basis"] == "original" and "ref" not in settings and settings["shift"] == ""


@pytest.mark.parametrize(
    "other",
    [
        dict(ref=None),
        dict(source="analysis"),
        dict(shift="0.2"),
        dict(capture=dict(origin="isolated", method="CP", channel=0)),
        dict(ref={}),
    ],
)
def test_unknown_or_incomplete_settings_require_review(tmp_path, other):
    items, settings, _ = sessions.load(save(tmp_path, **other))
    assert settings["basis"] == "raw" and "未记录参比" not in items[0][0].metadata
    with pytest.raises(ValueError, match="参比"):
        prepare(items, settings)


def test_recorded_reference_and_zero_offset_are_distinct(tmp_path):
    items, settings, _ = sessions.load(save(tmp_path, ref=dict(kind="total", offset="0")))
    assert "RHE" in prepare(items, settings)[0][1] and settings["shift"] == "0.0"
    assert potential_shift("V", dict(basis="rhe")) == "0"
    assert potential_shift("E", dict(basis="original")) == ""
    assert potential_shift("ZE", dict(basis="original")) == ""
    with pytest.raises(ValueError, match="标度"):
        potential_shift("Z", dict(basis="original"))
