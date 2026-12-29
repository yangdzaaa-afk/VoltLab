"""Offline sequences run the same readers and keep all channels through restarts."""

from io import BytesIO
from time import monotonic, sleep

import pytest
from openpyxl import load_workbook

from tests.experiments.test_station import setup_row
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture, trial_batch
from voltlab.experiments.methods import METHODS
from voltlab.reporting.worklist_report import export
from voltlab.workflow import sessions, worklist
from voltlab.workflow.pipeline import prepare


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)

    def no_io(*args, **kw):
        pytest.fail("a generated sequence must never access an instrument or open a file dialog")

    monkeypatch.setattr(capture.station, "configured", no_io)
    monkeypatch.setattr(capture, "candidates", no_io)
    monkeypatch.setattr(capture.dialogs, "open_file", no_io)
    instance = Api()
    yield instance
    instance._shutdown()


def review(api, *names, **kw):
    return api._dispatch("trialReview", dict(rows=[setup_row(n) for n in names], title="series", **kw))


def begin(api, group, **updates):
    modes = [step["mode"] for step in group["steps"]]
    inputs = dict(key=group["key"], modes=modes)
    api._dispatch("batchConfirm", inputs | updates)
    return {"key": group["key"]}


def run(api, key):
    reply = api._dispatch("trialNext", dict(key, seconds=0))
    api._session.thread.join(8)
    assert not api._session.thread.is_alive()
    with pytest.raises(ValueError, match="最后一批"):
        api._dispatch("batchFinish", key)
    info = api._dispatch("poll", {})
    assert info["state"] == "complete" and info["library"]["ids"] and not info["error"]
    result = api._dispatch("batchFinish", key)
    assert not result["error"]
    return reply, result


def test_all_editable_methods_complete_and_export(api, tmp_path):
    assert set(trial_batch.SOURCES) == set(METHODS)
    group = review(api, *METHODS)
    assert not list(tmp_path.rglob("*.vlt"))
    assert not (tmp_path / "Sequences").exists()
    key = begin(api, group, title="全方法试读")
    for i, tech in enumerate(METHODS):
        reply, result = run(api, key)
        assert reply["index"] == i
        assert result["done"] == i + 1
        assert reply["options"]["conditionsFrom"]["tech"] == tech
        assert reply["options"]["batch"]["title"] == "全方法试读"
    assert result["state"] == "complete"
    saved = worklist.load(key["key"])
    assert [s["state"] for s in saved["steps"]] == ["complete"] * len(METHODS)
    assert all(len(s["digest"]) == 64 for s in saved["steps"])
    assert worklist.index()[0]["trial"]
    assert sum(s["channels"] for s in saved["steps"]) == len(api._items)
    wb = load_workbook(BytesIO(export(saved, "xlsx", prepare)), read_only=True)
    rows = list(wb["试读通道"].values)[1:]
    assert len(rows) == len(api._items)
    assert all(row[2] == "模拟信号" for row in rows)
    assert sum(row[7] == "是" for row in rows) == len(METHODS)
    assert sum(row[6] for row in rows) == sum(len(d[1]) for _, d in api._items)
    assert set(row[6] for row in list(wb["实验序列"].values)[1:]) >= {
        "Nyquist",
        "自动寻峰",
        "谐波与频谱",
        "积分窗核对",
    }


def test_trial_preflight_cannot_skip_invalid_item_or_select_files(api, tmp_path):
    rows = [setup_row("cv"), setup_row("eis"), setup_row("it")]
    rows[0]["fields"]["v"] = "0"
    rows[1]["tech"] = "file"
    checked = api._dispatch("trialReview", dict(title=" invalid", rows=rows))
    assert [problem["index"] for problem in checked["errors"]] == [0, 1]
    assert api._session is None and not list(tmp_path.iterdir())
    group = review(api, "swv", "eis")
    with pytest.raises(ValueError, match="不支持"):
        begin(api, group, modes=["bode", "autopeak"])
    assert not list(tmp_path.iterdir())
    key = begin(api, group, modes=["raw", "negative"])
    with pytest.raises(ValueError, match="下一项"):
        api._dispatch("batchNext", dict(key, seconds=0))
    with pytest.raises(ValueError, match="试读"):
        api._dispatch("batchResume", key)
    with pytest.raises(ValueError, match="结束"):
        review(api, "ddpa")
    assert run(api, key)[0]["options"]["mode"] == "raw"
    assert run(api, key)[0]["options"]["mode"] == "negative"


def test_resume_in_new_window_after_partial_trial_keeps_all_revisions(api):
    group = review(api, "ddpa", "cv", "impt", options=dict(paper=dict(lineWidth="2.2"), r=100))
    key = begin(api, group)
    first, _ = run(api, key)
    second = api._dispatch("trialNext", dict(key, seconds=4))
    with pytest.raises(ValueError, match="离线接收"):
        api._dispatch("trialNext", dict(key, seconds=0))
    deadline = monotonic() + 5
    while api._session.counts[0] < 30:
        assert monotonic() < deadline
        sleep(0.01)
    api._dispatch("pause", True)
    opts = dict(second["options"], mode="raw")
    for tag in ("batch", "conditionsFrom", "sample"):
        opts.pop(tag)
    api._dispatch("configureLive", dict(o=opts))
    api._dispatch("pin", dict(note="片段"))
    stopped = api._dispatch("end", None)
    assert 0 < stopped["points"] < stopped["total"]
    assert api._dispatch("batchStop", key)["state"] == "stopped"
    old = worklist.load(key["key"])
    original = worklist.location(key["key"]).read_bytes()
    checks = [worklist.record_path(s).read_bytes() for s in old["steps"][:2]]
    assert sessions.describe(worklist.record_path(old["steps"][1]))["marks"] == 1
    assert [s["state"] for s in old["steps"]] == ["complete", "stopped", "pending"]
    assert old["steps"][1]["mode"] == "raw"
    fresh = Api()
    try:
        preview = review(fresh, parent=key["key"])
        new = begin(fresh, preview)
        reply, result = run(fresh, new)
        assert reply["index"] == 1 and reply["record"] != second["record"]
        assert reply["options"]["paper"]["lineWidth"] == "2.2"
        assert "r" not in reply["options"]
        assert result["done"] == 2
        _, result = run(fresh, new)
        assert result["state"] == "complete"
        current = worklist.load(new["key"])
        assert current["steps"][0]["file"] == first["record"]
        assert len(worklist.prior(current, current["steps"][0])[0]) == 4
        assert export(current, "pdf", prepare).startswith(b"%PDF")
        assert worklist.location(key["key"]).read_bytes() == original
        assert [worklist.record_path(s).read_bytes() for s in old["steps"][:2]] == checks
    finally:
        fresh._shutdown()


def test_recover_post_commit_pre_index_and_reject_swapped_records(api):
    group = review(api, "ddpa", "ddpa")
    key = begin(api, group)
    api._dispatch("trialNext", dict(key, seconds=0))
    api._session.thread.join(5)
    fresh = Api()
    try:
        preview = review(fresh, parent=key["key"])
        assert preview["steps"][0]["state"] == "complete"
        resumed = begin(fresh, preview)
        run(fresh, resumed)
        saved = worklist.load(resumed["key"])
        a, b = saved["steps"]
        assert a["digest"] and b["digest"]
        with pytest.raises(ValueError, match="编号"):
            worklist.prior(saved, dict(b, file=a["file"]))
        with pytest.raises(ValueError, match="不一致"):
            worklist.prior(saved, dict(a, digest="0" * 64))
        with pytest.raises(ValueError, match="数量"):
            worklist.prior(saved, dict(a, lengths=[10, 10, 10, 10]))
        with pytest.raises(ValueError, match="文件名"):
            worklist.prior(saved, dict(a, file="../" + a["file"]))
    finally:
        fresh._shutdown()


def test_singleton_on_second_clock_is_a_saved_point_not_a_curve(api):
    row = setup_row("psa")
    row["fields"].update(deposit="1", duration="0.1", dt="0.1")
    group = api._dispatch("trialReview", dict(title="单点", rows=[row]))
    assert group["steps"][0]["lengths"] == [5, 1]
    key = begin(api, group)
    _, result = run(api, key)
    assert result["state"] == "complete" and len(api._items) == 1
    saved = worklist.load(key["key"])
    wb = load_workbook(BytesIO(export(saved, "xlsx", prepare)), read_only=True)
    channels = list(wb["试读通道"].values)
    assert channels[1][5:8] == ("沉积电流", 5, "是")
    assert channels[2][5:8] == ("溶出电位", 1, "单点")
