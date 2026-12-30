"""One shared queue, actual instrument decoder + recorder, no physical endpoint."""

from copy import deepcopy
from pathlib import Path
from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.test_planned_capture import call, plan
from voltlab.acquisition import dummy
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture, frame_sequence
from voltlab.workflow import sessions, worklist


@pytest.fixture
def api(tmp_path, monkeypatch):
    def forbidden(*args, **kw):
        pytest.fail("memory rehearsal must not enumerate, discover, open, or use an instrument")

    import serial

    monkeypatch.setattr(serial, "Serial", forbidden)
    monkeypatch.setattr(capture, "candidates", forbidden)
    monkeypatch.setattr(capture.station, "configured", forbidden)
    monkeypatch.setattr(dummy, "acquire", forbidden)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    obj = Api()
    yield obj
    obj._shutdown()


def review(api, rows):
    return call(api, "trialReview", dict(rows=rows, title="Offline sequence", transport="memory-usb"))


def start(api, g):
    q = dict(key=g["key"])
    call(api, "batchConfirm", dict(**q, modes=["raw"] * len(g["steps"])))
    return q


def next_step(api, q, **kw):
    return call(api, "trialNext", dict(q, seconds=0) | kw)


def finish(api, q):
    api._session.thread.join(6)
    assert not api._session.thread.is_alive()
    status = call(api, "poll")
    reply = call(api, "batchFinish", q)
    return status, reply


def test_real_workflow_and_gate(api, tmp_path):
    rows = [plan("it"), dict(plan("cv"), waitBefore="更换模拟样品后继续"), plan("lsv")]
    rows[0]["name"] = "first"
    saved = deepcopy(rows)
    g = review(api, rows)
    assert g["transport"] == "memory-usb" and not list(tmp_path.glob("*.vlt"))
    rows[0]["fields"]["ei"] = "-0.005"
    q = start(api, g)
    r = next_step(api, q)
    info, progress = finish(api, q)
    assert (info["state"], info["points"], progress["done"]) == ("complete", 12, 1), progress
    path = tmp_path / r["record"]
    initial = path.read_bytes()
    data, cfg, state = sessions.load(path)
    md = data[0][0].metadata
    assert state == "complete" and sessions.describe(path)["source"] == "capture"
    assert cfg["capture"]["origin"] == "synthetic" and md["核对的实验方案"]["row"] == saved[0]
    assert md["合成采集帧"] and md["模拟端已关闭"] and "端口关闭" not in md
    assert api._session_received[0] == "offline"
    vals = next(v for k, v in data[0][0].source.items() if k.startswith("原码字节"))
    assert np.all(vals == np.array([32768 + n % 29 - 14 for n in range(12)]) * md["累积除数"])
    assert not api.call("instrumentPlanReview", {"row": plan()})["ok"]
    gate = next_step(api, q)["waiting"]
    assert next_step(api, q)["waiting"] == gate
    assert len(list(tmp_path.glob("*.vlt"))) == 1
    assert not api.call("trialNext", dict(q, seconds=0, waitAck={"index": 1, "token": "stale"}))["ok"]
    a = {"index": 1, "token": gate["token"]}
    r2 = next_step(api, q, waitAck=a)
    s2, updated = finish(api, q)
    assert s2["points"] == 60 and updated["state"] == "running"
    assert not api.call("trialNext", dict(q, seconds=0, waitAck=a))["ok"]
    r3 = next_step(api, q)
    s3, end = finish(api, q)
    assert s3["points"] == 20 and end["state"] == "complete" and end["done"] == 3
    assert len({r["record"], r2["record"], r3["record"]}) == 3 and path.read_bytes() == initial
    assert len(api._items) == 3 and len(list(tmp_path.glob("*.vlt"))) == 3
    assert worklist.load(g["key"])["steps"][1]["waitConfirmed"]["instruction"] == saved[1]["waitBefore"]


def test_fault_preserves_prefix_resume_requires_fresh_confirmation(api, tmp_path, monkeypatch):
    rows = [plan("it"), plan("lsv"), plan("cv")]
    q = start(api, review(api, rows))
    first = next_step(api, q)
    finish(api, q)
    path = tmp_path / first["record"]
    orig = path.read_bytes()
    real = frame_sequence.memory_driver

    def broken(seconds):
        def go(port, *, received, **kw):
            n = 0

            def checked(raw, when):
                nonlocal n
                if n == 3:
                    raise OSError("synthetic frame transport interrupted")
                n += 1
                received(raw, when)

            real(0)(port, received=checked, **kw)

        return go

    monkeypatch.setattr(frame_sequence, "memory_driver", broken)
    second = next_step(api, q)
    status, group = finish(api, q)
    assert group["state"] == "stopped" and status["state"] != "complete"
    prior = worklist.load(q["key"])
    assert prior["steps"][2]["state"] == "pending" and path.read_bytes() == orig
    short = tmp_path / second["record"]
    its, cfg, st = sessions.load(short)
    assert len(its[0][1][1]) == 3 and st != "complete"
    assert not api.call("trialNext", dict(q, seconds=0))["ok"]
    monkeypatch.setattr(frame_sequence, "memory_driver", real)
    fresh = Api()
    try:
        renewed = call(fresh, "trialReview", {"parent": q["key"]})
        assert renewed["transport"] == "memory-usb" and renewed["steps"][0]["state"] == "complete"
        assert not fresh.call("trialNext", dict(key=renewed["key"], seconds=0))["ok"]
        q2 = start(fresh, renewed)
        r = next_step(fresh, q2)
        assert r["index"] == 1 and r["record"] != second["record"]
        finish(fresh, q2)
        next_step(fresh, q2)
        assert finish(fresh, q2)[1]["state"] == "complete"
        assert path.read_bytes() == orig and short.is_file()
    finally:
        fresh._shutdown()


def test_stop_does_not_advance(api, tmp_path):
    group = review(api, [plan("it"), plan("cv")])
    q = start(api, group)
    r = next_step(api, q, seconds=2)
    run = api._session
    deadline = monotonic() + 4
    while run.count < 3 and monotonic() < deadline:
        sleep(0.02)
    assert run.count >= 3
    info = call(api, "end", dict(record=r["record"]))
    result = call(api, "batchStop", q)
    assert result["state"] == "stopped" and info["state"] == "stopped" and 2 <= info["points"] < 12
    assert not api.call("trialNext", dict(q, seconds=0))["ok"] and len(list(tmp_path.glob("*.vlt"))) == 1


def test_boundaries_and_invalid_replacement(api, tmp_path):
    g = review(api, [plan("it")])
    bad = api.call("trialReview", dict(rows=[plan("it")] * 33, transport="memory-usb"))
    assert not bad["ok"] and not api.call("batchConfirm", dict(key=g["key"], modes=["raw"]))["ok"]
    assert not api.call("trialReview", dict(rows=[plan("it")], transport="real"))["ok"]
    assert not api.call("trialReview", dict(rows=[plan("it")], transport="memory-usb", port="COM18"))[
        "ok"
    ]
    unrelated = plan("it")
    unrelated["tech"] = "cp"
    assert review(api, [unrelated])["errors"]
    assert not list(tmp_path.glob("*.vlt"))
    # Even valid individual i–t rows cannot exceed the aggregate frame budget.
    big = plan("it")
    big["fields"].update(duration="1000", dt="0.1")
    response = api.call("trialReview", dict(rows=[big] * 10, transport="memory-usb"))
    assert not response["ok"] or response["value"].get("errors")
    # Frozen plan/compiler drift at launch after review closes the server-side queue.
    q = start(api, review(api, [plan("it"), plan("cv")]))
    api._batch.group["steps"][0]["frozen"]["program"]["internal"]["mv"] = 10
    assert not api.call("trialNext", dict(q, seconds=0))["ok"]
    assert api._batch.group["state"] == "stopped" and not api.call("trialNext", dict(q, seconds=0))["ok"]
    assert not list(tmp_path.glob("*.vlt"))


def test_ui_exposes_correct_transport():
    root = Path(__file__).resolve().parents[2] / "voltlab/ui"
    assert 'id="frameQueue"' in (root / "index.html").read_text(encoding="utf-8")
    assert "bind('frameQueue', () => trialQueue.open(null, true))" in (
        root / "scripts/workflow/worklist.js"
    ).read_text(encoding="utf-8")
    js = (root / "scripts/workflow/trial_batch.js").read_text(encoding="utf-8")
    assert (
        "{transport: 'memory-usb'}" in js
        and "await next()" in js
        and "if (state.state === 'running')" in js
    )


def test_frame_rehearsal_modal_requires_explicit_wait_and_auto_advances_only_after_finish():
    import subprocess

    from tests.desktop.test_trial_wait_ui import HARNESS, NODE, SCRIPT

    if not NODE:
        pytest.skip("Node required to drive the actual sequence modal")
    harness = (
        HARNESS.replace("await trialQueue.open()", "await trialQueue.open(null, true)")
        .replace(
            "if(cmd==='trialReview'){", "if(cmd==='trialReview'){assert.equal(p.transport,'memory-usb');"
        )
        .replace(
            "await $('startTrials').click()",
            "assert.equal(modal.title,'采集序列演练 · 离线'); await $('startTrials').click()",
        )
    )
    subprocess.run([NODE, "-e", harness, str(SCRIPT)], check=True, timeout=15)


def test_one_frame_failure_reopens_as_one_readout_not_a_curve(api, tmp_path, monkeypatch):
    q = start(api, review(api, [plan("it"), plan("lsv")]))
    original = frame_sequence.memory_driver

    def one(seconds):
        def receive(port, *, received, **kw):
            first = True

            def accept(word, elapsed):
                nonlocal first
                if not first:
                    raise OSError("fixture disconnected after first ADC frame")
                received(word, elapsed)
                first = False

            original(0)(port, received=accept, **kw)

        return receive

    monkeypatch.setattr(frame_sequence, "memory_driver", one)
    selected = next_step(api, q)
    result, group = finish(api, q)
    assert result["state"] == "incomplete" and result["points"] == 1 and group["state"] == "stopped"
    p = tmp_path / selected["record"]
    original_bytes = p.read_bytes()
    expect = worklist.load(q["key"])
    assert expect["steps"][0]["state"] == "incomplete" and expect["steps"][1]["state"] == "pending"
    assert sessions.describe(p)["points"] == 1
    reading = call(api, "restore", p.name)
    assert reading["frameRehearsal"] and "single" in reading
    saved, opts, state = sessions.load(p, single_input=True)
    assert state == "incomplete" and len(saved[0][1][1]) == 1 and opts["capture"]["origin"] == "synthetic"
    rawkey = next(k for k in saved[0][0].source if k.startswith("原码字节"))
    real_word = (32768 - 14) * saved[0][0].metadata["累积除数"]
    assert dict(reading["single"])[rawkey] == float(real_word)
    assert not result["library"]["ids"] and not api._items and len(list(tmp_path.glob("*.vlt"))) == 1
    assert p.read_bytes() == original_bytes
    assert not api.call("trialNext", dict(q, seconds=0))["ok"]
