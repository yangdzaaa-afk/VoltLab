"""Exercise local sample sequences through the desktop bridge, never a physical port."""

from contextlib import contextmanager

import pytest

from tests.desktop.test_device_sequence import (
    I,
    confirmed,
    finished,
    gate,
    internal_plan,
    next_,
    ok,
    review,
)
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_sample_route import Replay, design
from tests.desktop.test_sample_scan import peer, scan
from voltlab.acquisition import chi660
from voltlab.acquisition import sample_route as bindings
from voltlab.acquisition.link660 import _firmware, exchange
from voltlab.workflow import sessions, worklist

S = "sample"


@pytest.fixture
def sample(api, monkeypatch, request):
    calls = []
    rows = [design(), dict(scan("cv", False), waitBefore="核实电极位置"), scan("lsv", True)]
    api._capture.sample_binding = bindings.LocalBinding(
        bindings.LocalProfile("COM3", "sample", "synthetic", 0.001, -0.5, 0.8, 0.05, "sim-only")
    )

    @contextmanager
    def local(port, *, trace, expected_usb_serial):
        assert (port, expected_usb_serial) == ("COM3", "sim-only")
        row = {k: v for k, v in rows[len(calls)].items() if k != "waitBefore"}
        from tests.desktop import sample_impedance_peer, sample_ocp_peer, sample_steps_peer
        from tests.desktop.sample_current_peer import transcript

        generator = {"it": Replay, "cv": peer, "lsv": peer, "ocp": sample_ocp_peer.transcript}.get(
            row["tech"], transcript
        )
        if row["tech"] in (
            "ca",
            "cc",
            "step",
            "dpv",
            "npv",
            "swv",
            "dnpv",
            "dpa",
            "ddpa",
            "tpa",
            "ipad",
            "ssf",
        ):
            generator = sample_steps_peer.transcript
        if row["tech"] == "ecn":
            from tests.desktop import sample_ecn_peer

            generator = sample_ecn_peer.transcript
        if row["tech"] == "psa":
            from tests.desktop import sample_psa_peer

            generator = sample_psa_peer.transcript
        if row["tech"] == "hmv":
            from tests.desktop import sample_hmv_peer

            generator = sample_hmv_peer.transcript
        if row["tech"] in ("acv", "shacv", "ftacv"):
            from tests.desktop import sample_sine_peer

            generator = sample_sine_peer.transcript
        if row["tech"] in ("scv", "tafel"):
            from tests.desktop import sample_linear_peer

            generator = sample_linear_peer.transcript
        if row["tech"] == "be":
            from tests.desktop import sample_be_peer

            generator = sample_be_peer.transcript
        if row["tech"] in ("eis", "impe", "impt"):
            from voltlab.acquisition.checks import spectral

            clock = [0.0]
            if row["tech"] == "impt":
                monkeypatch.setattr(spectral, "perf_counter", lambda: clock[0])
            wire = sample_impedance_peer.transcript(
                row, getattr(request, "param", None), clock=clock
            ).wire
        else:
            wire = generator(row, getattr(request, "param", None)).wire
        calls.append(wire)
        try:
            exchange(wire)
            trace["firmware"] = _firmware(wire)
            yield chi660.Link(wire, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(bindings, "_local_link", local)
    return calls, rows


def test_wait_and_resume_sample(api, sample, monkeypatch):
    from voltlab.desktop.controllers import planned_capture

    def forbidden(*args, **kwargs):
        pytest.fail("Sample sequence depended on the fixture list")

    monkeypatch.setattr(planned_capture, "_fixture_targets", forbidden)
    calls, rows = sample
    g = review(api, [(S, row) for row in rows])
    p = confirmed(api, g)
    first = next_(api, p)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == "running", receipt
    hold = next_(api, p)
    assert hold["waiting"]["instruction"] == "核实电极位置" and len(calls) == 1
    assert not api.call("deviceQueueAdvance", dict(p, waitAck={"index": 1, "token": "bad"}))["ok"]
    assert len(calls) == 1
    second = gate(api, p, hold)
    _, receipt = finished(api, p, second)
    assert receipt["state"] == "running", receipt
    _, receipt = finished(api, p, next_(api, p))
    assert receipt["state"] == "complete", receipt
    reopened = worklist.load(g["key"])
    assert len(calls) == 3 and len({s["file"] for s in reopened["steps"]}) == 3
    for i, s in enumerate(reopened["steps"]):
        assert s["state"] == "complete", s.get("error")
        items, settings, state = sessions.load(worklist.record_path(s))
        assert state == "complete" and len(items[0][1][1]) == [12, 160, 100][i]
        assert settings["deviceSequence"]["step"] == i
        assert settings["conditionsFrom"]["ref"] == rows[i]["ref"]


@pytest.mark.parametrize("direction,damage", [(1, False), (-1, False), (-1, True)])
def test_lsv_center_follows_actual_ocp_and_rejects_changed_reading(
    api, sample, monkeypatch, direction, damage
):
    import numpy as np

    calls, rows = sample
    row = scan("lsv", direction > 0)
    fields = row["fields"]
    fields["openCircuit"] = "on"
    if direction > 0:
        fields["ei"], fields["ef"] = fields["ef"], fields["ei"]
    rows[:] = [row, design()] if damage else [row]
    g = ok(api, "deviceQueueReview", dict(title="center", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    run = api._session
    run.thread.join(10)
    assert run.state == "complete", run.error
    items, settings, status = sessions.load(run.path)
    name, (_, x, y, _) = items[0]
    assert status == "complete" and len(x) == len(y) == 100 and run.trace["closed"]
    assert settings["conditionsFrom"] == row == name.metadata["实验方案"]
    assert name.metadata["实测开路电位 / V"] == pytest.approx(0.125)
    assert x[0] == pytest.approx(0.125 - direction * 0.099, abs=2e-7)
    assert np.all(np.diff(x) * direction > 0)
    np.testing.assert_allclose(name.source["方案折算电位 / V vs. RHE"], x + 0.300247)
    assert run.trace["exit_sequence"] == "sent" and len(calls) == 1
    if damage:
        load = sessions.load

        def forged(*args, **kwargs):
            items, config, state = load(*args, **kwargs)
            items[0][0].metadata["样品采集核查"]["steps"][11]["reply_hex"] = "01000000"
            return items, config, state

        monkeypatch.setattr(sessions, "load", forged)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == ("stopped" if damage else "complete"), receipt
    if damage:
        assert "开路" in receipt["error"] and not api.call("deviceQueueAdvance", p)["ok"]
        assert len(calls) == 1


def test_wait_cancel_and_separate_scope(api, sample):
    calls, rows = sample
    with pytest.raises(AssertionError, match="不能混"):
        review(api, [(S, rows[0]), (I, internal_plan("it"))])
    g = review(api, [(S, row) for row in rows])
    p = confirmed(api, g)
    _, receipt = finished(api, p, next_(api, p))
    assert receipt["state"] == "running", receipt
    assert next_(api, p)["waiting"]
    assert ok(api, "deviceQueueStop", dict(p, record=None))["done"] == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]
    assert len(calls) == 1
    assert [s["state"] for s in worklist.load(g["key"])["steps"]] == ["complete", "pending", "pending"]
    reopened = ok(api, "deviceQueueReview", dict(parent=g["key"]))
    assert not api.call("deviceQueueAdvance", p)["ok"]
    after = confirmed(api, reopened)
    assert after["index"] == 1 and len(calls) == 1
    waiting = next_(api, after)
    assert waiting["waiting"]["instruction"] == "核实电极位置" and len(calls) == 1
    assert ok(api, "deviceQueueStop", dict(after, record=None))["done"] == 1


@pytest.mark.parametrize("sample", ["stop", "overcurrent", "exit"], indirect=True)
def test_abort_never_advances(api, sample, request):
    from time import monotonic, sleep

    calls, rows = sample
    g = ok(api, "deviceQueueReview", dict(title="fault", samples=rows))
    p = confirmed(api, g)
    launched = next_(api, p)
    if request.node.callspec.params["sample"] == "stop":
        deadline = monotonic() + 5
        while not calls and monotonic() < deadline:
            sleep(0.01)
        assert calls and calls[0].ready.wait(5)
        api._session.request_stop()
    _, result = finished(api, p, launched)
    assert result["state"] == "stopped" and result["done"] == 0
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]
    assert all(s["state"] == "pending" for s in worklist.load(g["key"])["steps"][1:])
    if request.node.callspec.params["sample"] == "stop":
        from voltlab.workflow import sample_receipt

        group = worklist.load(g["key"])
        first = group["steps"][0]
        assert first["state"] == "stopped" and not result["error"], result
        path = worklist.record_path(first)
        items, settings, state = sessions.load(path)
        summary = sessions.describe(path)
        name = items[0][0]
        assert state == "stopped" and len(items[0][1][1]) == 4
        series = name.metadata["样品采集核查"]["series"]
        assert "endpoint" not in series
        for key in ("接收序号", "原厂累加时间 / s", "ADC 校正电压 / V", "方案折算电流密度 / (mA/cm²)"):
            original = name.source[key]
            name.source[key] = original.copy()
            name.source[key][-1] += 1
            with pytest.raises(ValueError):
                sample_receipt.inspect(group, first, items, settings, state, summary)
            name.source[key] = original
        series["endpoint"] = {"reasons": ["time"]}
        with pytest.raises(ValueError, match="截止"):
            sample_receipt.inspect(group, first, items, settings, state, summary)


def test_sample_charge_separate_consent_and_receipt(api, sample):
    calls, rows = sample
    rows[0]["fields"]["charge"] = "0.000003"
    g = ok(api, "deviceQueueReview", dict(title="Q", samples=rows))
    with pytest.raises(AssertionError, match="确认"):
        confirmed(api, g)
    p = ok(
        api,
        "deviceQueueConfirm",
        dict(
            key=g["key"],
            port="COM3",
            firstScope=S,
            confirmed=True,
            recoveryConfirmed=False,
            acceptChargeEndpoint=True,
        ),
    )
    _, result = finished(api, p, next_(api, p))
    assert result["state"] == "running", result
    first = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(first)
    summary = sessions.describe(path)
    assert summary["integrity"]["plan"] == "variable" and summary["points"] == 4
    assert len(calls) == 1 and next_(api, p)["waiting"]
    assert ok(api, "deviceQueueStop", dict(p, record=None))["done"] == 1


def test_sample_24h_plan_does_not_inherit_the_bench_buffer(api, sample):
    calls, rows = sample
    rows[0]["fields"].update(dt="1", duration="86400")
    g = ok(api, "deviceQueueReview", dict(title="long", samples=rows))
    assert g["steps"][0]["plan"]["program"]["points"] == 86400 and not calls


def test_sample_plan_change_does_not_rebind_to_another_device(api, sample):
    from dataclasses import replace

    calls, rows = sample
    g = ok(api, "deviceQueueReview", dict(title="binding", samples=rows))
    p = confirmed(api, g)
    binding = api._capture.sample_binding
    api._capture.sample_binding = bindings.LocalBinding(replace(binding.profile, usb_serial="changed"))
    assert not api.call("deviceQueueAdvance", p)["ok"] and not calls
    assert worklist.load(g["key"])["state"] == "stopped"


def test_changed_adc_column_cannot_authorize_next_step(api, sample, monkeypatch):
    calls, rows = sample
    g = ok(api, "deviceQueueReview", dict(title="receipt", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    api._session.thread.join(8)
    assert api._session.state == "complete"
    load = sessions.load

    def bad_column(*args, **kwargs):
        items, settings, state = load(*args, **kwargs)
        name = items[0][0]
        key = next(k for k in name.source if k.startswith("原码字节"))
        name.source[key] = name.source[key].copy()
        name.source[key][-1] = 0
        return items, settings, state

    monkeypatch.setattr(sessions, "load", bad_column)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == "stopped" and "原码" in receipt["error"]
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]


def test_cancel_during_bias_does_not_report_a_missing_measurement_or_launch_cv(api, sample):
    from time import monotonic, sleep

    calls, rows = sample
    rows[0]["fields"]["qt"] = "2"
    g = ok(api, "deviceQueueReview", dict(title="hold stop", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    deadline = monotonic() + 6
    while not calls and monotonic() < deadline:
        sleep(0.01)
    assert calls and calls[0].ready.wait(6)
    api._session.request_stop()
    view, receipt = finished(api, p, first, stop=True)
    assert view["capture"]["quietStopped"] is True
    assert receipt["state"] == "stopped" and receipt["done"] == 0 and not receipt["error"], receipt
    steps = worklist.load(g["key"])["steps"]
    assert steps[0]["state"] == "stopped" and not steps[0]["file"]
    assert "静置" in steps[0]["note"] and steps[0]["points"] == 0
    assert len(calls) == 1 and not calls[0].started
    assert all(s["state"] == "pending" for s in steps[1:])
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_missing_quiet_monitor_receipt_blocks_next_sample(api, sample, monkeypatch):
    calls, rows = sample
    rows[0]["fields"]["qt"] = "0.12"
    g = ok(api, "deviceQueueReview", dict(title="hold checks", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    api._session.thread.join(8)
    assert api._session.state == "complete", api._session.error
    load = sessions.load

    def missing(*args, **kwargs):
        items, settings, state = load(*args, **kwargs)
        phase = items[0][0].metadata["样品采集核查"]["quiet"]
        phase["readings_ms_adc_le"] = phase["readings_ms_adc_le"][:-16]
        return items, settings, state

    monkeypatch.setattr(sessions, "load", missing)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == "stopped" and "静置" in receipt["error"]
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize(
    "case",
    [
        "cv",
        "lsv",
        "wrong",
        "two",
        "late",
        "broken_exit",
        "changed_file",
        "forged_tag",
        "prior_trip",
        "fixed",
    ],
)
def test_auto_range_tail_requires_exact_last_conversion_and_idle_receipt(api, sample, monkeypatch, case):
    from tests.desktop import test_sample_sequence as suite
    from voltlab.acquisition import ocpt_run

    calls, rows = sample
    rows[:] = [scan("lsv" if case == "lsv" else "cv", case != "fixed"), design()]
    rows[0]["fields"]["qt"] = "0.12"
    original = peer

    def inject(row, fault):
        binding = original(row, fault)
        w = binding.wire
        i = w.finish_at - 2
        last = w.words[-1][:1]
        extra = last if case != "wrong" else w.words[-2][:1]
        if case == "two":
            extra += b"\x00"
        if case == "late":
            w.events[i + 1] = (bytes([27]), extra + ocpt_run.MARKER)
        else:
            w.events[i] = (bytes([27]), extra)
        if case == "broken_exit":
            w.events[-1] = (b"invalid", b"")
        w.events[w.finish_at] = (b"\x55", b"\xe0" * 5 + b"\x55")
        return binding

    monkeypatch.setattr(suite, "peer", inject)
    g = ok(api, "deviceQueueReview", dict(title="scan boundary", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    run = api._session
    run.thread.join(8)
    assert not run.thread.is_alive()
    trace = run.trace
    assert trace["closed"] and trace["stop"]["trailing_bytes"] == (13 if case == "two" else 12)
    valid = case in ("cv", "lsv", "changed_file", "forged_tag", "prior_trip")
    assert trace["exit_sequence"] == ("sent" if valid else "pending")
    assert run.state == ("complete" if valid else "error"), run.error
    items, _, state = sessions.load(run.path)
    name, (_, x, y, _) = items[0]
    assert len(x) == len(y) == run.total
    assert state == ("complete" if valid else "incomplete")
    if valid:
        code = int(name.source["量程码"][-1])
        assert code == calls[0].words[-1][0] == trace["series"]["post_stop_range"]
        assert (
            name.metadata["样品采集核查"]["stop"]["tail_hex"] == (bytes([code]) + ocpt_run.MARKER).hex()
        )
    if case in ("changed_file", "forged_tag", "prior_trip"):
        load = sessions.load

        def altered(*args, **kwargs):
            data, settings, status = load(*args, **kwargs)
            n = data[0][0]
            if case == "prior_trip":
                # A mode 14 plot shows the final sample of each window, but
                # the previous sample must also have respected the limit.
                n.source["原码字节 1–3 / LE"][0] = (40000 << 8) | 3
            elif case == "changed_file":
                n.source["原码字节 4–6 / LE"][-1] += 1
            else:
                tx = n.metadata["样品采集核查"]
                tx["series"]["post_stop_range"] = code + 1
                tx["stop"]["tail_hex"] = (bytes([code + 1]) + ocpt_run.MARKER).hex()
            return data, settings, status

        monkeypatch.setattr(sessions, "load", altered)
    _, receipt = finished(api, p, first)
    if case in ("cv", "lsv"):
        assert receipt["state"] == "running" and receipt["done"] == 1, receipt
        assert len(calls) == 1
        step = next_(api, p)
        _, last = finished(api, p, step)
        assert last["state"] == "complete" and last["done"] == len(calls) == 2
    else:
        assert receipt["state"] == "stopped" and len(calls) == 1 and receipt["error"]
        assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize(
    ("tech", "damage"),
    [("it", "all"), ("cv", "all"), ("lsv", "all"), ("it", "setup"), ("it", "altered")],
)
def test_slots_alone_allow_viewing_but_not_advancing(api, sample, tech, damage, monkeypatch):
    calls, rows = sample
    rows[:] = [design() if tech == "it" else scan(tech), design()]
    g = ok(api, "deviceQueueReview", dict(title="read-only", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    api._session.thread.join(10)
    assert api._session.state == "complete"
    original = sessions.load

    def slots_only(*args, **kwargs):
        items, settings, state = original(*args, **kwargs)
        steps = items[0][0].metadata["样品采集核查"]["steps"]
        if damage == "all":
            for step in steps:
                step.pop("request_hex", None)
        elif damage == "setup":
            del steps[11]["request_hex"]
        else:
            body = bytearray.fromhex(steps[11]["request_hex"])
            body[-1] ^= 1
            steps[11]["request_hex"] = body.hex()
        return items, settings, state

    monkeypatch.setattr(sessions, "load", slots_only)
    _, end = finished(api, p, first)
    expected = "缺少逐条请求" if damage != "altered" else "实际回读不一致"
    assert end["state"] == "stopped" and expected in end["error"], end
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]
    items, _, state = sessions.load(api._session.path)
    assert state == "complete" and len(items[0][1][1]) == api._session.count
