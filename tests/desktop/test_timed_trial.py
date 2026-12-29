"""Reload grouped and simultaneous channels using the public capture interface."""

import numpy as np
import pytest

from tests.acquisition.test_timed_trial import source
from voltlab.desktop.app import Api
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.streaming import Stream

from .test_capture import call, wait


@pytest.mark.parametrize(
    ("z", "channel", "mode", "idx"),
    [
        (source("it"), 0, "chargeTime", 0),
        (source("it"), 0, "currentRatio", 0),
        (source("ocp"), 0, "raw", 0),
        (source("ecn"), 1, "raw", 1),
        (source("ecn", signal="e", gain="100"), 0, "raw", 0),
        (source("ecn", signal="i"), 0, "raw", 0),
        (source("be", dt=0.035), 0, "currentRatio", 0),
        (source("be", preTime=0.001), -1, "raw", 0),
        (source("be", preTime=5, dt=0.035), -1, "raw", 1),
        (source("be", preTime=5), 0, "chargeTime", 0),
        (source("be", preTime=5), 1, "netCharge", 1),
    ],
)
def test_custom_record_uses_editor_values_keeps_every_channel_and_reopens(
    tmp_path, monkeypatch, z, channel, mode, idx
):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    z.design["name"] = "溶液 α"
    config = call(api, "captureInspect", dict(source="timed", row=z.design))
    assert config["origin"] == "synthetic" and config["planned"] == z.planned
    assert config["title"].startswith("溶液 α")
    assert config.get("phaseNote") or config.get("trialNote")
    result = call(
        api,
        "captureStart",
        dict(
            token=config["token"],
            channel=max(0, channel),
            followPhase=channel == -1,
            mode=mode,
            seconds=0,
            options=dict(ref=dict(kind="total", offset=3), beResidual="88"),
        ),
    )
    try:
        info = wait(api, lambda x: x["state"] != "running")
        assert info["state"] == "complete", info
        assert info["library"]["ids"] == [idx]
        dest = tmp_path / "exported.vlt"
        sessions.copy_record(api._session.path, dest)
        items, opts, state = sessions.load(dest)
        assert opts["conditionsFrom"] == dict(z.design, version=2)
        assert "beResidual" not in opts
        assert opts["ref"] == z.design["ref"] and opts["mode"] == mode
        assert state == "complete"
        assert len(items) == len(api._items)
        for (n, d), (original, data) in zip(items, api._items, strict=True):
            assert n.metadata["试读方案"] == dict(z.design, version=2)
            assert np.array_equal(d[1], data[1]) and np.array_equal(d[2], data[2])
            for key, vals in n.source.items():
                assert np.array_equal(vals, original.source[key])
        report = prepare([items[idx]], opts)
        if mode == "netCharge":
            assert len(report[1]) == 2
        if z.method == "ECN":
            assert report.noise
        if z.method == "BE" and 1 in z.lengths:
            assert items[idx][0].metadata["单独读数"]["量程码 1"] > 0
        (lib, ids), stored, state = call(api, "restore", result["record"])
        assert state == "complete" and ids == [len(items) + idx]
        assert lib[ids[0]][-1]["trial"] and stored["mode"] == mode
    finally:
        api._session.close()


def test_stopping_between_the_two_be_stages_and_inside_a_grouped_record(tmp_path):
    z = source(preTime=4, dt=0.035)
    opts = dict(mode="raw", basis="raw", ref=z.design["ref"], paper={}, conditionsFrom=z.design)
    run = Stream(z, opts, folder=tmp_path, channel=0, follow_phase=True)
    rec = sessions.Recorder(run.path, run.meta, run.initial, "capture")
    try:
        with z.open() as (fd, c, _):
            while c.count < 4:
                assert c.advance(fd)
            run._write(rec, c, None)
            pre = run.change(run.settings, "预电解初期")
            while c.counts[1] < 7:
                assert c.advance(fd)
            run._write(rec, c, None)
            assert run.channel == 1
            net = run.change(dict(run.settings, mode="netCharge"), "扣除背景")
            run._write(rec, c, None)
            with pytest.raises(ValueError, match="预电解"):
                run.change(run.settings, channel=0)
            c.finish("已手动结束离线接收")
            run._write(rec, c, "stopped")
    finally:
        rec.close()
    first, settings, state = sessions.load(run.path, pre, cut=True)
    assert state == "bookmark" and len(first) == 1 and len(first[0][1][1]) == 4
    assert settings["capture"]["channel"] == 0 and "净电量 / C" not in first[0][0].source
    data, settings, state = sessions.load(run.path, net, cut=True)
    assert state == "bookmark" and settings["mode"] == "netCharge" and settings["capture"]["channel"] == 1
    assert len(data[1][1][1]) == 7 and len(prepare([data[1]], settings)[1]) == 2
    again, _, state = sessions.load(run.path)
    assert state == "stopped" and len(again[1][1][1]) == 7
    assert sessions.describe(run.path)["finish"] == "手动停止"
