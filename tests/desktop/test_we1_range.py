"""External passive fixture: review, exact wire settings, limits and durable readback."""

from copy import deepcopy
from dataclasses import replace

import pytest

from tests.desktop import test_it_charge_endpoint as endpoint
from tests.desktop.test_we1_plan import design
from tests.fixtures.we1 import COEFF, word
from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import we1_range
from voltlab.acquisition.we1_record import verify
from voltlab.experiments import we1_plan
from voltlab.workflow import sessions

api = endpoint.api


def simulate(monkeypatch, row, samples):
    wire, plan = endpoint.wirepoints(monkeypatch, row, samples)
    for i, (packet, _) in enumerate(wire.steps):
        if packet == b"\x55\xaa" + we1_check.CHECK:
            startup = round((32768 - plan.mv / 1000 * 32768 / 10) * 50000)
            wire.steps[i] = (packet, startup.to_bytes(4, "little"))
            return wire, plan
    raise AssertionError("missing startup query")


@pytest.mark.parametrize(
    "tech,fields,count,current,code",
    [
        ("cv", dict(el="-.2", eh=".2", cl="20", v="200"), 7800, 0.0001, 3),
        ("cv", dict(el="-.5", eh=".5", v="100"), 1500, 0.0004, 3),
        ("cv", dict(ei="-.4", el="-.4", eh=".4", cl="5", v="173"), 4000, 0.00036, 3),
        ("lsv", dict(ei="-.025", ef=".025", v="7"), 50, 0.00002, 3),
        ("lsv", dict(ei="0", ef="1", v="100"), 1000, 0.0009, 3),
        ("lsv", dict(ei="1", ef="-1.1", v="50"), 2100, -0.001, 2),
        ("it", dict(ei="-.5", dt=".5", duration="10"), 20, -0.00045, 3),
        ("it", dict(ei="1", dt=".05", duration="1"), 20, 0.0009, 2),
    ],
)
def test_external_range_reopen(api, monkeypatch, tmp_path, tech, fields, count, current, code):
    d = design(tech, sens=str(10.0**-code), **fields)
    wire, plan = simulate(monkeypatch, d, [current] * count)
    assert plan.setup[2][0][4:] == code.to_bytes(2, "little") == plan.request[18:20]
    assert plan.setup[6][0][4:] == (code == 2).to_bytes(2, "little")
    q = endpoint.review(api, d)
    assert q["loadLimits"] == we1_range.limits(plan)
    assert q["program"]["points"] == count
    r = endpoint.start(api, q)
    api._session.thread.join(10)
    status = endpoint.call(api, "poll")
    assert status["state"] == "complete", status.get("error")
    assert wire.stops == 2 and not wire.steps
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == count
    assert settings["plannedDeviceCheck"]["loadLimits"] == q["loadLimits"]
    assert y[-1] == pytest.approx(current, abs=1e-7)
    trace = name.metadata["WE1 原始记录"]
    assert verify(trace).summary()["expected_points"] == count
    assert endpoint.call(api, "restore", r["record"])[2] == "complete"
    bad = deepcopy(trace)
    bad["series"]["load_limits"]["steadyA"] *= 2
    with pytest.raises(ValueError):
        verify(bad)


@pytest.mark.parametrize("sens,mv", [(".001", 751), (".01", -1001), (".002", 500), (".0001", 500)])
def test_do_not_silently_switch_decade(sens, mv):
    with pytest.raises(ValueError):
        we1_plan.resolve(design("it", sens=sens, ei=str(mv / 1000)))


def test_range_and_startup_guard():
    d = design("it", sens=".001", ei=".5")
    config, _ = we1_plan.resolve(d)
    plan = we1_check.program(**we1_check.configuration(config))
    spec = plan.channel(COEFF)
    raw = word(spec, 0.002)
    assert we1_check._guard(spec, raw, 1, plan=plan) > 0.001
    with pytest.raises(IOError):
        we1_check._guard(spec, raw, 3, plan=plan)
    with pytest.raises(IOError):
        we1_check._guard(spec, word(spec, 0.007), 1, plan=plan)
    assert not we1_range.startup_ok(plan, 0, we1_check.LIMIT_V)
    assert not we1_range.startup_ok(plan, 0.56, we1_check.LIMIT_V)
    with pytest.raises(ValueError):
        replace(plan, range_code=2)
    with pytest.raises(ValueError):
        replace(plan, sensitivity=1e-4)


def test_real_calibration_near_rounding_tie():
    d = design("lsv", ei="0", ef="-1.1", v="100", sens=".001")
    config, _ = we1_plan.resolve(d)
    plan = we1_check.program(**we1_check.configuration(config))
    spec = plan.channel(dict(zero=0.007670312654227018, gain=0.9934057593345642))
    # Eighth 4-byte word of the WE1 run, independently converted by 21.02.
    assert spec.sample(bytes.fromhex("dbb7c209"), 7, 0).value == -1.2882215742138214e-05


@pytest.mark.parametrize("fault", ["stop", "guard", "short", "exit"])
def test_broad_scan_early_release(api, monkeypatch, tmp_path, fault):
    from tests.desktop import test_we1_plan
    from voltlab.acquisition.we1_record import verify_stopped

    d = design("cv", sens=".001", el="-1", eh="1", v="100")
    wire, _, plan = test_we1_plan.substitute(monkeypatch, d, fault)
    if fault == "guard":
        for i, (packet, payload) in enumerate(wire.steps):
            if packet == b"\x55\xaa" + plan.request:
                spec = plan.channel(COEFF)
                wire.steps[i] = (packet, payload[: -spec.size] + word(spec, 0.002))
                break
    r = endpoint.start(api, endpoint.review(api, d))
    if fault == "stop":
        assert wire.gate.wait(4)
        status = endpoint.call(api, "end", {"record": r["record"]})
    else:
        api._session.thread.join(10)
        status = endpoint.call(api, "poll")
    t = api._session.trace
    assert t["closed"] and wire.stops == 2
    assert (t["exit_sequence"] == "sent") == (fault != "exit")
    if fault == "stop":
        assert status["state"] == "stopped"
        assert len(verify_stopped(t).samples) == 4
        items, _, state = sessions.load(tmp_path / r["record"])
        assert state == "stopped" and len(items[0][1][1]) == 4
    else:
        assert status["state"] == "error"
        if fault == "short":
            assert t["series"]["partial_hex"] == "71"
        if fault == "guard":
            assert len(t["series"]["readings"]) == 5
            assert "value" not in t["series"]["readings"][-1]
        with pytest.raises(ValueError):
            verify(t)


@pytest.mark.parametrize("code", [2, 3])
def test_twenty_ms_native_filter(code):
    cfg, _ = we1_plan.resolve(design("it", ei=".5", sens=we1_range.CODES[code]))
    plan = we1_check.program(**we1_check.configuration(cfg))
    assert plan.setup[0][0].hex() == "06000300010006000500"


def test_wide_review_missing_guard_or_queued(api, monkeypatch):
    from voltlab.desktop.controllers import capture

    d = design("cv", sens=".001", el="-1", eh="1", v="100")
    result = api.call(
        "deviceQueueReview", dict(port="COM3", title="WE1", steps=[dict(row=d, scope=endpoint.SCOPE)])
    )
    assert not result["ok"] and "扩展量程" in result["error"]
    command = "instrumentWe1PlanReview"
    original = capture.COMMANDS[command]

    def incomplete(*args):
        response = original(*args)
        del response["loadLimits"]
        return response

    monkeypatch.setitem(capture.COMMANDS, command, incomplete)
    result = api.call("instrumentPlanReview", dict(row=d, scope=endpoint.SCOPE))
    assert not result["ok"] and "负载保护" in result["error"]


@pytest.mark.parametrize("queued_tail", [False, True])
def test_final_cv_notifications_follow_stop_and_preserve_raw_order(
    api, monkeypatch, tmp_path, queued_tail
):
    from tools.verify.acquisition.we1_editor import design as bench_design
    from voltlab.acquisition.we1_record import LiveEvidence

    d = bench_design("cv-tail")
    wire, plan = simulate(monkeypatch, d, [30e-6] * 1400)
    if queued_tail:
        # CHI660E 22.02: 9 bytes queued at the last read, 3 more after ESC.
        tail = bytes.fromhex("5912cb049975cc048c44cd04")
        i = next(i for i, (cmd, _) in enumerate(wire.steps) if cmd[2:] == wire.launch)
        packet, data = wire.steps[i]
        wire.steps[i] = packet, data + tail[:9]
        write = wire.write

        def inject(data):
            n = write(data)
            if data == b"\x1b" and wire.stops == 1:
                wire.rx += tail[9:]
            return n

        wire.write = inject
    seen = []
    accept = LiveEvidence.accept

    def observe(self, channel, row):
        seen.append((row["index"], wire.stops))
        return accept(self, channel, row)

    monkeypatch.setattr(LiveEvidence, "accept", observe)
    started = endpoint.start(api, endpoint.review(api, d))
    api._session.thread.join(6)
    assert api._session.state == ("error" if queued_tail else "complete"), api._session.error
    assert seen[-5:] == [(1396, 0), (1397, 2), (1398, 2), (1399, 2), (1400, 2)]
    [(name, _)], _, state = sessions.load(tmp_path / started["record"])
    trace = name.metadata["WE1 原始记录"]
    assert trace["series"]["last_read_to_stop_ms"] >= 0 and trace["stop"]["first_esc_write_ms"] >= 0
    if queued_tail:
        stop = trace["stop"]
        assert state == "incomplete" and trace["series"]["state"] == "review"
        assert len(name.source["接收序号"]) == trace["series"]["received"] == 1400
        assert stop["before_esc"] == 9 and stop["after_esc"] == [12, 23]
        assert bytes.fromhex(stop["tail_hex"]) == tail + we1_check.ocpt_run.MARKER
        assert "接收队列已有 9 字节" in name.metadata["恢复提示"]
        assert trace["closed"] and trace["exit_sequence"] == "sent"
        with pytest.raises(ValueError):
            verify(trace)
        # The production VLT reader (not a reader stub) must accept the
        # preserved failed record for an independent synthetic USB audit.
        import hashlib

        from tools.verify.acquisition import cv_usb_batches

        vlt = tmp_path / started["record"]
        digest = hashlib.sha256(vlt.read_bytes()).hexdigest()
        saved, saved_state = cv_usb_batches.read_vlt(vlt)
        raw = "".join(r["raw_hex"] for r in saved["series"]["readings"])
        capture = dict(
            schema=1,
            vlt_sha256=digest,
            esc=[
                dict(payload_hex="1b", submit_ns=10, complete_ns=11, submit_frame=2, complete_frame=3),
                dict(payload_hex="1b", submit_ns=20, complete_ns=21, submit_frame=5, complete_frame=6),
            ],
            in_complete=[
                dict(frame=1, complete_ns=9, payload_hex=raw + tail[:9].hex()),
                dict(frame=4, complete_ns=12, payload_hex=tail[9:].hex()),
                dict(frame=7, complete_ns=22, payload_hex=we1_check.ocpt_run.MARKER.hex()),
            ],
        )
        report = cv_usb_batches.correlate(saved, saved_state, capture, digest)
        assert report["vlt_state"] == "incomplete"
        assert report["usb_excess_completion_counts"]["before_first_submit"] == 9
        assert hashlib.sha256(vlt.read_bytes()).hexdigest() == digest
    else:
        assert state == "complete" and len(verify(trace).samples) == plan.count == 1400


@pytest.mark.parametrize("where", ["before", "during", "whole", "between-esc"])
@pytest.mark.parametrize("step", [1, 10])
def test_confirmed_post_stop_pending_only(api, monkeypatch, tmp_path, where, step):
    d = design("lsv", ei="0", ef=".1", sens=".001", v="173", si=str(step))
    wire, _ = simulate(monkeypatch, d, [0.00003] * 100)
    write = wire.write

    def inject(data):
        result = write(data)
        if data == b"\x1b" and wire.stops == 1 and where != "before":
            wire.rx += {
                "during": bytes.fromhex("017a"),
                "whole": bytes(4),
                "between-esc": bytes.fromhex("3c14cb04b977"),
            }[where]
        return result

    wire.write = inject
    if where == "before":
        i = next(j for j, (query, _) in enumerate(wire.steps) if query[2:] == wire.launch)
        pkt, payload = wire.steps[i]
        wire.steps[i] = (pkt, payload + b"\xef")
    started = endpoint.start(api, endpoint.review(api, d))
    api._session.thread.join(5)
    assert api._session.trace["closed"]
    if where != "during":
        assert api._session.error or api._session.message
        assert api._session.trace["series"]["state"] == "review"
        if where == "between-esc":
            [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / started["record"])
            assert state == "incomplete" and len(x) == 100 // step
            assert "6 个额外字节" in name.metadata["恢复提示"]
            assert "1 个完整转换另余 2 字节" in name.metadata["恢复提示"]
            trace = name.metadata["WE1 原始记录"]
            assert trace["stop"]["tail_hex"].startswith("3c14cb04b97755")
            with pytest.raises(ValueError):
                verify(trace)
        return
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / started["record"])
    assert state == "complete" and len(x) == 100 // step and "排空 2 字节" in name.metadata["结束方式"]
    trace = name.metadata["WE1 原始记录"]
    assert trace["stop"]["tail_hex"].startswith("017a55")
    for k, bad in (
        ("before_esc", 1),
        ("after_esc", [1, 13]),
        ("after_esc", [2, 14]),
        ("replies", ["55"]),
        ("quiet_ms", 0),
    ):
        altered = deepcopy(trace)
        altered["stop"][k] = bad
        with pytest.raises(ValueError):
            verify(altered)


@pytest.mark.parametrize(
    ("case", "count", "reads", "first", "x0"),
    [
        ("cv-window", 125, 10, 25, 0.005),
        ("lsv-window", 12, 5, 12, 0.028),
    ],
)
def test_grouped_reads_reopen_all_words(api, monkeypatch, tmp_path, case, count, reads, first, x0):
    from tools.verify.acquisition.we1_editor import design as editor

    d = editor(case)
    values = [(j % 9 - 4) * 1e-6 for j in range(count * reads)]
    wire, plan = simulate(monkeypatch, d, values)
    spec = plan.channel(COEFF)
    assert spec.reads == reads and spec.size == spec.mode * reads
    assert plan.segment(first - 1) == 1
    if count > first:
        assert plan.segment(first) == 2
    r = endpoint.start(api, endpoint.review(api, d))
    api._session.thread.join(6)
    status = endpoint.call(api, "poll")
    assert status["state"] == "complete", status.get("error")
    assert not wire.steps and wire.stops == 2
    [(name, (_, x, y, _))], _, state = sessions.load(tmp_path / r["record"])
    assert len(x) == count and x[0] == pytest.approx(x0) and state == "complete"
    assert name.metadata["每点原始读数"] == reads
    record = verify(name.metadata["WE1 原始记录"])
    check_scan_chunks(record, name, x, y)
    charge = 0.0
    for i, p in enumerate(record.samples):
        original = b"".join(word(spec, v) for v in values[i * reads : (i + 1) * reads])
        assert (
            original
            == p.raw
            == b"".join(
                int(name.source[f"原码字节 {a + 1}–{a + spec.mode} / LE"][i]).to_bytes(
                    spec.mode, "little"
                )
                for a in range(0, spec.size, spec.mode)
            )
        )
        point = spec.sample(original, i, charge)
        charge = point.charge
        assert y[i] == point.value and name.source["接收累积电量 / C"][i] == charge
    assert endpoint.call(api, "restore", r["record"])[2] == "complete"


def test_subread_trip_before_window_complete(api, monkeypatch):
    from tools.verify.acquisition.we1_editor import design as editor

    d = editor("cv-window")
    wire, plan = simulate(monkeypatch, d, [0.0] * 20 + [0.001])
    r = endpoint.start(api, endpoint.review(api, d))
    api._session.thread.join(6)
    status = endpoint.call(api, "poll")
    assert status["state"] == "error" and r["record"]
    trace = api._session.trace
    assert trace["closed"] and wire.stops == 2
    assert trace["series"]["received"] == 2
    assert trace["series"]["window_prefix_hex"] == word(plan.channel(COEFF), 0.001).hex()
    with pytest.raises(ValueError):
        verify(trace)


def test_window_cancel_preserves_prefix_and_discards_partial():
    from io import BytesIO
    from time import perf_counter

    from tools.verify.acquisition.we1_editor import design as editor

    cfg, _ = we1_plan.resolve(editor("cv-window"))
    plan = we1_check.program(**we1_check.configuration(cfg))
    spec = plan.channel(COEFF)
    data = word(spec, 0) * 3
    port = BytesIO(data)
    receipt = {}
    with pytest.raises(InterruptedError):
        we1_check._read_window(
            port, spec, 0, plan, perf_counter() + 1, receipt, lambda: port.tell() >= len(data)
        )
    assert receipt["window_prefix_hex"] == data.hex() and receipt["partial_hex"] == ""
    # Opposite spikes must not cancel each other out in the safety check.
    raw = word(spec, 0.001) + word(spec, -0.001) + word(spec, 0) * 8
    assert abs(spec.sample(raw, 0, 0).value) < 1e-6
    with pytest.raises(IOError):
        we1_check._guard(spec, raw, 1, plan=plan)


@pytest.mark.parametrize("length", [0, 4, 5, 19, 24])
def test_grouped_stop_within_word(api, monkeypatch, tmp_path, length):
    from tools.verify.acquisition.we1_editor import design as editor
    from voltlab.acquisition.we1_record import verify_stopped

    d = editor("lsv-window")
    wire, plan = simulate(monkeypatch, d, [0.00002] * 15)
    wire.fault = "stop"
    spec = plan.channel(COEFF)
    for i, (query, data) in enumerate(wire.steps):
        if query[2:] == plan.request:
            chunk = data[2 * spec.size : 2 * spec.size + length]
            wire.steps[i] = (query, data[: 2 * spec.size] + chunk)
            break
    started = endpoint.start(api, endpoint.review(api, d))
    assert wire.gate.wait(4)
    status = endpoint.call(api, "end", {"record": started["record"]})
    trace = api._session.trace
    assert status["state"] == "stopped", status.get("error")
    assert trace["closed"] and wire.stops == 2
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / started["record"])
    assert state == "stopped" and len(x) == 2 and "未计入曲线" in name.metadata["收尾说明"]
    series = trace["series"]
    assert bytes.fromhex(series["window_prefix_hex"] + series["partial_hex"]) == chunk
    assert len(verify_stopped(trace).samples) == 2
    for group, key, value in [
        ("stop", "before_esc", 1),
        ("stop", "after_esc", [1, 12]),
        ("series", "expected_bytes", 4),
        ("series", "partial_hex", "ff"),
        ("series", "window_prefix_hex", "00" * 25),
    ]:
        altered = deepcopy(trace)
        altered[group][key] = value
        with pytest.raises(ValueError):
            verify_stopped(altered)


@pytest.mark.parametrize("case", ["cv-automatic", "lsv-automatic", "cv-cycles"])
def test_tagged_auto_range_is_recorded_and_checked(api, monkeypatch, tmp_path, case):
    from tools.verify.acquisition.we1_editor import design as example

    row = example(case)
    if case == "cv-cycles":
        row["fields"].update(auto="on", v="10")
    n = {"cv-automatic": 150, "lsv-automatic": 100, "cv-cycles": 7800}[case]
    wire, plan = simulate(monkeypatch, row, [0] * n)
    spec = plan.channel(COEFF)
    assert spec.mode == 14 and spec.size == 3 * spec.reads
    packets = [bytes([i % 3 + 3]) + (32788).to_bytes(2, "little") for i in range(n * spec.reads)]
    for j, (packet, _) in enumerate(wire.steps):
        if packet == b"\x55\xaa" + plan.request:
            wire.steps[j] = packet, b"".join(packets)
            break
    q = endpoint.review(api, row)
    assert q["loadLimits"]["automatic"] and q["loadLimits"]["initialRangeCode"] == 3
    started = endpoint.start(api, q)
    api._session.thread.join(10)
    status = endpoint.call(api, "poll")
    assert status["state"] == "complete", status.get("error")
    assert wire.stops == 2 and not wire.steps
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / started["record"])
    assert state == "complete" and len(x) == n
    trace = name.metadata["WE1 原始记录"]
    record = verify(trace)
    assert b"".join(p.raw for p in record.samples) == b"".join(packets)
    tags = [p[0] for p in packets[spec.reads - 1 :: spec.reads]]
    check_scan_chunks(record, name, x, y)
    assert name.source["量程码"].tolist() == tags
    assert name.source["实际灵敏度 / (A/V)"] == pytest.approx([10.0**-c for c in tags])
    assert y == pytest.approx([20 * 10 / 32768 * 10.0**-c for c in tags])
    for invalid in (b"\xff\0\x80", b"\x01\0\x90"):
        raw = invalid + packets[0] * (spec.reads - 1)
        with pytest.raises((OSError, ValueError)):
            we1_check._guard(spec, raw, 1, plan=plan)


@pytest.mark.parametrize("late", [b"\x03", b"\x04", b"\x03\x00", b"\x03\x00\x80"])
def test_auto_range_tag_between_esc(api, monkeypatch, tmp_path, late):
    from tools.verify.acquisition.we1_editor import design as example

    row = example("cv-automatic")
    wire, _ = simulate(monkeypatch, row, [0] * 150)
    write = wire.write

    def inject(data):
        result = write(data)
        if data == b"\x1b" and wire.stops == 1:
            wire.rx += late
        return result

    wire.write = inject
    started = endpoint.start(api, endpoint.review(api, row))
    api._session.thread.join(5)
    trace = api._session.trace
    assert trace["closed"] and trace["stop"]["tail_hex"].startswith(late.hex())
    if late != b"\x03":
        assert trace["series"]["state"] == "review"
        with pytest.raises(ValueError):
            verify(trace)
        return
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / started["record"])
    assert state == "complete" and len(x) == 150 and "排空 1 字节" in name.metadata["结束方式"]
    assert len(verify(name.metadata["WE1 原始记录"]).samples) == 150


def test_full_scan_host_count_and_rounding_guard():
    from hashlib import sha256

    from voltlab.acquisition.checks import native_adc

    for a, legs, rate, step, auto, up, n, digest in [
        (
            200,
            20,
            200,
            1,
            False,
            True,
            7800,
            "ea67bd3fc0c94ede5e4ca72241676655817fd4933ae7f0147010b759c6d6fae3",
        ),
        (
            200,
            20,
            10,
            1,
            True,
            True,
            7800,
            "c8183f7a2a712212bb7147f63021cab5a02f04a746b7f22dd5e2330fe756c613",
        ),
        (
            535,
            64,
            200,
            1,
            False,
            False,
            67945,
            "51b95ba3fc42037d558e72b7dd246a7af20732159788b16fff798b38510cb54d",
        ),
        (
            500,
            25,
            150,
            2,
            False,
            True,
            12250,
            "968f150b97da614296671c996b1e9c241ec176da2f7c2c786ba7215291f52b9f",
        ),
    ]:
        p = native_adc.sweep("CV", 0, -a, a, legs, up, rate, step, 3, automatic=auto)
        assert int.from_bytes(p.request[34:38], "little") == p.timing.count == n
        assert sha256(p.request).hexdigest() == digest
    with pytest.raises(ValueError, match="78999.*79000"):
        native_adc.sweep("CV", 0, -1000, 1000, 40, True, 200, 1, 3)
    with pytest.raises(ValueError, match="缓冲区"):
        native_adc.sweep("CV", 0, -1000, 1000, 200, True, 200, 1, 3)


def check_scan_chunks(record, name, x, y):
    import numpy as np

    from voltlab.workflow import we1_data
    from voltlab.workflow.it_columns import ScanColumns

    initial = we1_data.items(replace(record, samples=()), status="正在接收", live=True, retain=False)
    buffer = ScanColumns(initial, record.spec, record.plan)
    [(prefix, (_, early, _, _))] = buffer.append(record.samples[:5])
    buffer.append(record.samples[5:-3])
    [(final, (_, ax, ay, _))] = buffer.append(record.samples[-3:])
    np.testing.assert_array_equal(early, x[:5])
    np.testing.assert_array_equal(ax, x)
    np.testing.assert_array_equal(ay, y)
    assert final.source.keys() == name.source.keys()
    for key, column in name.source.items():
        np.testing.assert_array_equal(prefix.source[key], column[:5])
        np.testing.assert_array_equal(final.source[key], column)
