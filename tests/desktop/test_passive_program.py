"""External route, independent VLT reopen and rejected/torn ADC words."""

from contextlib import contextmanager
from itertools import count

import pytest

from tests.desktop import test_we1_plan as fixture
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import chi660, ocpt_run
from voltlab.acquisition import passive_program as adapter
from voltlab.desktop.controllers import capture, planned_capture
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = fixture.api
call = fixture.call


def frame(spec, i, high=False):
    f = spec.at(i)[0] if spec.method == "SSF" else spec
    widths = getattr(f, "widths", (f.size,))
    divisors = getattr(f, "divisors", ()) or (f.divider,) * len(widths)
    if spec.method in ("ACV", "SHACV"):
        divisors = (spec.divider * (spec.cycles >> 2),) * 4 + (1, 1)
    if spec.method == "IPAD":
        divisors = (1, 1, f.divider)
    return b"".join(
        ((32768 + (25000 if high else i % 13 + j)) * d).to_bytes(w, "little")
        for j, (w, d) in enumerate(zip(widths, divisors, strict=True))
    )


def run(api, monkeypatch, t, fault=""):
    row = design("pulse-" + t)
    scope = "external-we1-only"
    assert call(api, "instrumentPlanTargets", dict(method=t)) == ["internal-resistor-only", scope]
    offer = call(api, "instrumentPlanReview", dict(row=row, scope=scope))
    p = adapter.resolve(offer["program"]["externalProgram"])
    spec = p.channel(dict(zero=0.0, gain=1.0))
    # Reuse only the calibration & baseline of the known good CV peer.
    wire = fixture.Wire(fixture.dummy.sweep_check("CV", 10, 20, True), fault)
    del wire.steps[10:]
    hdr = b"\x55\xaa"
    ac = fixture.dummy.alternating
    if t == "ftacv":
        from tests.acquisition.test_calibration import full_record
        from tests.acquisition.test_ft_resistor import words

        wire.steps[1] = (wire.steps[1][0], full_record()[:4])
        wire.steps[2] = (wire.steps[2][0], full_record())
        p = fixture.dummy.ft_resistor.calibrated(p, 1.0, words())
    writes = []
    original = wire.write
    wire.write_timeout = 1

    def write(v):
        if v == b"\x00" and t in ("acv", "shacv"):
            writes.append(1)
            return 1
        if wire.phase == 0 and len(v) >= 4 and writes and isinstance(writes[0], bytes):
            assert writes.pop(0) == v
            return len(v)
        if t == "ftacv" and v == b"\x1b":
            wire.stops += 1
            wire.started = False
            if wire.stops == 2:
                wire.rx += bytes.fromhex("55" + "e0" * 15 + "5555")
            return 1
        return original(v)

    wire.write = write
    packets = [k for k, d in p.setup]
    packets.insert(
        21
        if t == "ftacv"
        else 19
        if t in ("step", "dnpv", "dpa", "ddpa", "tpa", "ipad", "ssf", "acv", "shacv")
        else 17,
        b"\x02\0\0\0",
    )
    for pkt in packets:
        pre = (32768 * 50000).to_bytes(4, "little")
        if pkt == ac.WAVE_QUERY:
            wire.steps.append((hdr + pkt, bytes(2)))
            for request, table in p.native.tables if t == "ftacv" else ac.tables(p):
                wire.steps.append((hdr + request, b"\x01"))
                writes.append(table)
            key = p.native.key if t == "ftacv" else ac.identifier(p)
            wire.steps.append((hdr + pkt, key.to_bytes(2, "little")))
        elif pkt == ac.PROFILE:
            wire.steps.append((hdr + pkt, bytes(1)))
        else:
            wire.steps.append((hdr + pkt, pre if pkt == fixture.dummy.CHECK else b""))
    wire.launch = p.request
    data = b"".join(
        frame(spec, i) for i in range(4 if fault in ("guard", "short", "stop") else spec.length)
    )
    if fault == "guard":
        data += frame(spec, 4, True)
    if fault in ("extra", "short", "stop"):
        data += b"\x71"
    wire.steps.append((hdr + p.request, data))
    wire.steps.extend((hdr + pkt, b"") for pkt, _ in p.finish)

    @contextmanager
    def fake(port, *, confirmed, trace):
        assert confirmed and port == "COM3"
        trace["firmware"] = dict(version="22.02", revision="2022-10-11")
        try:
            yield chi660.Link(wire, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(adapter, "isolated", fake)
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda t: None)
    clock = count()
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(clock) * 0.001)
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    launch = dict(token=offer["token"], confirmed=True, scope=scope, port="COM3", paper={})
    call(api, "instrumentPlanStart", launch)
    session = api._session
    if fault == "stop":
        assert wire.gate.wait(4)
        session.close()
    session.thread.join(4)
    assert not session.thread.is_alive()
    assert not wire.steps and session.trace.get("closed") and session.trace["exit_sequence"] == "sent", (
        session.error
    )
    assert not api.call("instrumentPlanStart", launch)["ok"]
    if t in ("acv", "shacv"):
        assert writes == [1] * p.count, session.error
    return session, wire


@pytest.mark.parametrize("method", sorted(adapter.METHODS))
def test_external(api, monkeypatch, method):
    session, wire = run(api, monkeypatch, method)
    assert not session.error, session.error
    assert wire.stops == (
        2 if method in ("tafel", "dnpv", "dpa", "ddpa", "tpa", "ipad", "acv", "shacv", "ftacv") else 0
    )
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    assert settings["capture"]["origin"] == "we1-program"
    assert len(items[0][1][1]) == session.check.count
    from voltlab.workflow.prefix import visible_name

    cut = [
        (visible_name(title, 2, bookmark=True), (k, x[:2], y[:2], None)) for title, (k, x, y, _) in items
    ]
    verify(cut, settings, "bookmark", prefix=True)
    assert "外接原码 SHA256" not in cut[0][0].metadata
    name = items[-1][0]
    if method == "ftacv":
        stop = name.metadata["停止通信"]
        assert adapter.ft_exit(session.check, "22.02", 8192, stop)
        for bad in [
            dict(stop, quiet_ms=399),
            dict(stop, tail_hex=stop["tail_hex"][:-2] + "56"),
            dict(stop, ft_exit_echo=[]),
            dict(stop, sent=1),
            dict(stop, partial_hex="01", partial_bytes=1),
        ]:
            assert not adapter.ft_exit(session.check, "22.02", 8192, bad)
        assert not adapter.ft_exit(session.check, "22.02", 8191, stop)
    key = next(k for k in name.source if k.startswith("原码"))
    name.source[key] = name.source[key] + 1
    with pytest.raises(ValueError):
        verify(items, settings, state)


@pytest.mark.parametrize("fault", ["short", "guard", "extra", "stop"])
def test_partial(api, monkeypatch, fault):
    session, wire = run(api, monkeypatch, "dpv", fault)
    if fault == "stop":
        assert session.trace["stop"]["partial_hex"] == "71" and wire.stops == 2
        assert sessions.load(session.path)[2] == "stopped"
    else:
        assert session.error and sessions.load(session.path)[2] != "complete"
    if fault == "guard":
        assert session.trace["series"]["rejected"]["index"] == 4
    if fault != "extra":
        assert session.count == 4


def test_reject_wrong_family():
    with pytest.raises(ValueError):
        adapter.resolve(dict(method="CV", width=10, rate=10, up=True))
    with pytest.raises(ValueError):
        planned_capture.passive(dict(tech="ca"))
