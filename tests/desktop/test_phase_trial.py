"""The CP/PSA desktop trial uses two independent clocks in one durable record."""

import sqlite3

import numpy as np
import pytest

from tests.acquisition.test_phase_trial import source
from voltlab.data.reference import reference
from voltlab.desktop.app import Api
from voltlab.workflow import sessions
from voltlab.workflow.streaming import Stream

from .test_capture import call, wait


def options(z):
    return dict(mode="raw", basis="raw", ref=z.design["ref"], paper={}, conditionsFrom=z.design)


@pytest.mark.parametrize(
    "z,expected,idx",
    [
        (source(), [100], 0),
        (source(segments=3, lowT=0.3, highT=0.6, anTime=0.4, cathTime=0.5), [14, 12], 1),
        (source("psa"), [150, 600], 1),
        (source("psa", deposit=0), [600], 0),
        (source("psa", deposit=0.001), [1, 600], 0),
        (source(lowT=0.1, cathTime=0.6), [6, 1], 0),
        (source(segments=1, cathTime=0.1, lowT=0.5, dt=0.1), [1, 5], 0),
        (source("psa", deposit=1, duration=0.1, dt=0.1), [5, 1], 0),
    ],
)
def test_public_commands_preserve_every_sample_and_original_conditions(
    tmp_path, monkeypatch, z, expected, idx
):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    config = call(api, "captureInspect", dict(source="phases", row=z.design))
    assert list(config["lengths"]) == expected and config["planned"] == sum(expected)
    assert config["origin"] == "synthetic" and config["phaseNote"]
    start = call(
        api,
        "captureStart",
        dict(
            token=config["token"],
            channel=0,
            mode="raw",
            followPhase=len(expected) > 1,
            seconds=0,
            options=dict(ref=dict(kind="total", offset=20)),
        ),
    )
    try:
        assert [t[5] for t in start["files"]] == ["phases"] * len(expected)
        info = wait(api, lambda s: s["state"] != "running")
        assert info["state"] == "complete" and not info.get("waiting")
        assert info["capture"]["counts"] == expected
        assert info["points"] == sum(expected)
        assert info["library"]["ids"] == [idx]
        selected = api._items[idx]
        assert info["library"]["options"]["conditionsFrom"] == dict(z.design, version=2)
        dest = tmp_path / "portable.vlt"
        run = api._session
        assert sessions.copy_record(run.path, dest)["points"] == sum(expected)
        items, settings, state = sessions.load(dest)
        assert settings["ref"] == z.design["ref"]
        assert settings["capture"]["channel"] == idx and state == "complete"
        assert [len(d[1]) for name, d in items] == [n for n in expected if n >= 2]
        if selected[1][0] == "t":
            assert "shift" not in settings
        else:
            assert float(settings["shift"]) == reference(z.design["ref"])
        for (name, d), (actual, columns) in zip(items, api._items, strict=True):
            assert np.array_equal(d[1], columns[1]) and np.array_equal(d[2], columns[2])
            assert all(np.array_equal(name.source[k], actual.source[k]) for k in name.source)
        if 1 in expected:
            single = items[0][0].metadata["单独读数"]
            assert (
                "ADC 计数" in single
                and single["接收序号"] == run.items[expected.index(1)][0].source["接收序号"][0]
            )
        (lib, ids), o, state = call(api, "restore", start["record"])
        assert state == "complete" and ids == [len(items) + idx]
        assert lib[ids[0]][-1]["trial"]
        assert o["conditionsFrom"] == dict(z.design, version=2)
    finally:
        api._session.close()


def test_mark_with_empty_channel_partial_stop_and_preserved_preview(tmp_path):
    z = source("psa", deposit=1, duration=1, dt=0.1)
    run = Stream(z, options(z), folder=tmp_path, channel=1, follow_phase=False)
    rec = sessions.Recorder(run.path, run.meta, run.initial, "capture")
    try:
        with z.open() as (fp, cap, _):
            assert cap.advance(fp) and cap.counts == [2, 0]
            run._write(rec, cap, None)
            shown, info, rows, cfg = run.view()
            assert info["capture"]["channel"] == 0 and info["capture"]["requested"] == 1
            assert len(rows) == 1 and shown[0][1][0] == "t"
            assert cfg["capture"]["channel"] == 0 and "shift" not in cfg
            with pytest.raises(ValueError, match="两个完整点"):
                run.change(run.settings, channel=1)
            first = run.change(run.settings, "沉积中")
            while not cap.voltage.count:
                assert cap.advance(fp)
            # The first voltage chunk may contain two points. Only complete
            # readings for the selected channel are ever promoted.
            run._write(rec, cap, None)
            while cap.voltage.count < 2:
                assert cap.advance(fp)
            run._write(rec, cap, None)
            shown, info, rows, cfg = run.view()
            assert shown[0][1][0] == "V" and info["capture"]["channel"] == 1
            assert len(rows) == 2 and float(cfg["shift"]) == reference(z.design["ref"])
            run.change(run.settings, channel=0)
            run._write(rec, cap, None)
            assert run.channel == 0
            with pytest.raises(ValueError, match="量纲"):
                run.change(dict(run.settings, mode="autopeak"), channel=1)
            run.change(run.settings, channel=-1)
            run._write(rec, cap, None)
            assert run.channel == 1
            second = run.change(run.settings, "已溶出")
            partial = cap.counts
            cap.finish("已手动结束离线接收")
            run._write(rec, cap, "stopped")
            assert cap.count < z.planned
    finally:
        rec.close()
    items, options_at, kind = sessions.load(run.path, first, cut=True)
    assert len(items) == 1 and len(items[0][1][1]) == 2 and kind == "bookmark"
    assert items[0][1][0] == "t" and "shift" not in options_at
    info = items[0][0].metadata
    assert info["分时总点数"] == 2 and "恢复提示" not in info
    assert info["接收状态"] == "标记时刻"
    saved, opts, s = sessions.load(run.path)
    assert s == "stopped" and [len(d[1]) for _, d in saved] == partial
    assert opts["capture"]["channel"] == 1 and opts["capture"]["followPhase"]
    assert sessions.describe(run.path)["finish"] == "手动停止"
    assert sessions.timeline(run.path)[0]["points"] == sum(partial)
    assert sessions.load(run.path, second, cut=True)[1]["capture"]["channel"] == 1
    with sqlite3.connect(run.path) as db:
        db.execute("update chunks set crc=crc+1 where series=1")
    with pytest.raises(ValueError, match="校验失败"):
        sessions.load(run.path)


def test_analysis_changes_lock_one_phase_and_never_apply_a_current_recipe_to_voltage(tmp_path):
    z = source(segments=3, cathTime=0.4, anTime=0.3, lowT=0.3, highT=0.2)
    run = Stream(z, options(z), folder=tmp_path, follow_phase=True)
    rec = sessions.Recorder(run.path, run.meta, run.initial, "capture")
    try:
        with z.open() as (fp, cap, _):
            while cap.current.count < 2:
                assert cap.advance(fp)
            run._write(rec, cap, None)
            assert run.channel == 1
            run.change(dict(run.settings, recipe=[dict(op="reverse")]))
            run._write(rec, cap, None)
            assert not run.published["capture"]["followPhase"]
            with pytest.raises(ValueError, match="跟随阶段"):
                run.change(run.settings, channel=-1)
            while cap.voltage.count <= 4:
                assert cap.advance(fp)
            run._write(rec, cap, None)
            assert run.channel == 1
            run.change(dict(run.settings, recipe=[]), channel=-1)
            run._write(rec, cap, None)
            assert run.channel == 0
            while cap.advance(fp):
                pass
            run._write(rec, cap, "complete")
    finally:
        rec.close()
    assert sessions.load(run.path)[1]["capture"]["channel"] == 1
