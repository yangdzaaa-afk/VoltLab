"""Real offline stream geometry and unit choices, never opening a device."""

from copy import deepcopy
from struct import pack as numbers

import numpy as np

from tests.desktop.test_capture import call, wait
from voltlab.acquisition.decoders.adc import Channel
from voltlab.acquisition.framing import header, pack
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting.preview import capture_bounds
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def test_live_fixed_time_and_manual_view_survive_new_amplitude(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    spec = Channel("i-t", 2, 6, 10.0, 0.0, 1.0, 9.8, 1.0, 1e-3, "anodic")
    groups = [(32769, 32770), (40000, 40001), (40002, 40003)]
    path = tmp_path / "signal.vlrx"
    path.write_bytes(header(spec, {}, "synthetic") + pack(numbers("<2H", *groups[0])))
    monkeypatch.setattr(dialogs, "open_file", lambda *_: path)
    api = Api()
    d = call(api, "captureInspect", dict(source="file"))
    start = call(
        api,
        "captureStart",
        dict(token=d["token"], options=dict(paper=dict(unit="auto")), channel=0, follow=True, seconds=0),
    )

    def view_at(points, revision=None):
        return wait(
            api,
            lambda s: (
                s["points"] == points
                and "frame" in s
                and (revision is None or s["revision"] == revision and s["saved"] == 0)
            ),
        )["frame"]

    try:
        first = view_at(2)
        assert first[4] == ("Time (s)", "Current (nA)")
        assert first[-1]["x"] == [0, 6]
        assert first[-1]["y"][1] < 1000
        p = dict(ids=start["ids"], o=deepcopy(start["options"]))
        p["o"]["paper"].update(
            unit="auto",
            rangeX="Time (s)",
            rangeY="Current (nA)",
            xmin="1",
            xmax="1.5",
            ymin="200",
            ymax="500",
        )
        rev = call(api, "configureLive", p)["revision"]
        zoomed = view_at(2, rev)
        assert zoomed[-1]["x"] == [1, 1.5]
        assert zoomed[-1]["y"] == [200, 500]
        with path.open("ab") as fp:
            fp.write(pack(numbers("<2H", *groups[1])))
        later = view_at(4, rev)
        assert later[4] == first[4]
        assert later[-1]["x"] == zoomed[-1]["x"]
        assert later[-1]["y"] == zoomed[-1]["y"]
        # The user chose automatic units, not an explicit nA preference.
        assert api._session.settings["paper"]["unit"] == "auto"
        # Reset removes manually entered ranges; the planned X and automatic
        # Y resume, seeing the new measured amplitude.
        p["o"]["paper"] = dict(unit="auto")
        rev = call(api, "configureLive", p)["revision"]
        reset = view_at(4, rev)
        assert reset[4] == ("Time (s)", "Current (mA)")
        assert reset[-1]["x"] == first[-1]["x"]
        assert reset[-1]["y"][1] > 2
        assert api._session.settings["paper"]["unit"] == "auto"
        # A genuinely manual unit must not be converted back to auto.
        p["o"]["paper"] = dict(unit="µA")
        rev = call(api, "configureLive", p)["revision"]
        assert view_at(4, rev)[4] == ("Time (s)", "Current (µA)")
        assert api._session.settings["paper"]["unit"] == "µA"
        with path.open("ab") as fp:
            fp.write(pack(numbers("<2H", *groups[2])))
        final = wait(api, lambda s: s["state"] == "complete")
    finally:
        api._session.close()

    saved, _, status = sessions.load(api._session.path)
    assert status == "complete" and final["points"] == 6
    np.testing.assert_array_equal(saved[0][1][1], np.arange(1, 7))
    np.testing.assert_allclose(
        saved[0][1][2],
        (np.array(groups).flatten() - 32768) * 10.0 / 32768 * 1e-3,
        rtol=1e-6,
    )


def test_no_fabricated_plan_bounds_for_unknown_or_nonuniform_time():
    from voltlab.data import TraceName

    name = TraceName("synthetic")
    name.technique = "i-t"
    name.metadata = {
        "格式": "VoltLab 接收记录 VLRX/1",
        "方法": "i-t",
        "计划点数": 100,
        "采样间隔 / s": 1.0,
        "有效点数": 2,
    }
    cfg = dict(mode="raw", paper=dict(unit="A"))
    valid = prepare([(name, ("t", np.array([1.0, 2.0]), np.ones(2), None))], cfg)
    assert capture_bounds(valid, cfg)[0][:2] == (0.0, 100.0)
    bad = prepare([(name, ("t", np.array([1.0, 2.8]), np.ones(2), None))], cfg)
    assert capture_bounds(bad, cfg) is None
    assert capture_bounds(valid, dict(cfg, recipe=[{}])) is None
    assert capture_bounds(valid, dict(cfg, paper=dict(xmin="1", xmax="3"))) is None
    name.metadata["计划点数"] = None
    assert capture_bounds(valid, cfg) is None


def test_live_it_sample_plan_uses_hours_but_charge_and_manual_views_follow_actual_data():
    from voltlab.data import TraceName
    from voltlab.reporting import time_axis

    name = TraceName("synthetic sample i-t")
    name.technique = "i-t"
    fields = {"dt": "1", "duration": "86400", "charge": ""}
    name.metadata = {
        "格式": "VoltLab 样品 USB",
        "原码来源": "sample-transport-replay",
        "实验方案": {"tech": "it", "fields": fields},
        "接收状态": "正在采集",
        "有效点数": 4,
        "计划点数": 86400,
        "采样间隔 / s": 1.0,
    }
    cfg = dict(mode="raw", paper=dict(unit="A"))
    x = np.arange(1.0, 5.0)
    result = prepare([(name, ("t", x, np.ones_like(x), None))], cfg, preview=True)
    assert capture_bounds(result, cfg)[0][:2] == (0.0, 86400.0)
    assert time_axis.choose(result).unit == "h"
    assert capture_bounds(result, dict(cfg, paper=dict(xmin="1", xmax="2"))) is None
    fields["charge"] = "0.1"
    assert capture_bounds(result, cfg) is None and time_axis.choose(result).unit == "s"
    fields["charge"] = ""
    name.metadata["运行中截止"] = {"edits": [dict(mode="below")]}
    assert capture_bounds(result, cfg) is None
    name.metadata["运行中截止"]["edits"].append(dict(mode="off"))
    assert capture_bounds(result, cfg)[0][:2] == (0.0, 86400.0)
    assert time_axis.choose(result).unit == "h"
    fields["charge"] = "1"
    assert capture_bounds(result, cfg) is None
    fields["charge"] = ""
    name.metadata["运行中截止"]["hit"] = {"index": 4}
    assert capture_bounds(result, cfg) is None
    del name.metadata["运行中截止"]
    name.metadata["接收状态"] = "stopped"
    assert capture_bounds(result, cfg) is None
