"""Non-symmetric SCV and Tafel from the actual planner to a simulated link."""

import pytest

from tests.desktop import test_passive_program as peer
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import dummy, passive_program
from voltlab.experiments.bench_program import configuration
from voltlab.experiments.native_program import describe
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = peer.api
SCV = dict(ei="0.015", ef="-0.012", si="3", segments="3", period="0.125", sample="0.0167")
TAFEL = dict(ei="-0.011", ef="0.014", slow="2.5")


@pytest.mark.parametrize(
    ("method", "fields", "n", "slot"), [("scv", SCV, 27, 20), ("tafel", TAFEL, 25, 13)]
)
def test_round_trip(api, monkeypatch, method, fields, n, slot):
    row = design("pulse-" + method)
    row["fields"].update(fields)
    summary = describe(row)
    assert summary["primarySlots"] == [slot] and summary["points"] == n
    session, _ = peer.run(api, monkeypatch, method, fields=fields)
    assert not session.error, session.error
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    name, (_, x, y, _) = items[0]
    assert len(y) == n and x[0] == pytest.approx(float(fields["ei"]))
    if method == "scv":
        assert x[[9, 18, 26]] == pytest.approx([-0.012, 0.015, -0.009])
    else:
        assert x[-1] == pytest.approx(0.013)
    name.metadata["每段点数"] += 1
    with pytest.raises(ValueError, match="实际请求"):
        verify(items, settings, state)


@pytest.mark.parametrize(("method", "fields"), [("scv", SCV), ("tafel", TAFEL)])
@pytest.mark.parametrize("fault", ["guard", "stop", "short"])
def test_partial(api, monkeypatch, method, fields, fault):
    session, _ = peer.run(api, monkeypatch, method, fault, fields=fields)
    items, settings, state = sessions.load(session.path)
    assert state != "complete" and len(items[0][1][1]) == 4
    if fault == "stop":
        assert state == "stopped"
        verify(items, settings, state)
    else:
        assert session.error


@pytest.mark.parametrize("method", ["scv", "tafel"])
def test_fixture_is_not_request_limit(method):
    row = design("pulse-" + method)
    fields = row["fields"]
    assert "start_mv" not in configuration(method, fields)
    fields.update(ei="-0.15", ef="0.35")
    assert describe(row)["encoding"] == "primary"
    with pytest.raises(ValueError, match="夹具"):
        passive_program.resolve(configuration(method, fields))


def test_10_ms_sample_is_encoded():
    fields = design("pulse-scv")["fields"] | {"sample": "0.01"}
    p = passive_program.resolve(configuration("scv", fields))
    assert p.sample_us == 10000 and p.timing.low == 5000
    assert int.from_bytes(p.request[46:48], "little") == 5000


def test_two_requests_only_on_the_external_route():
    row = design("pulse-tafel")
    row["fields"].update(TAFEL, segments="2")
    status = describe(row)
    assert status["primarySlots"] == [13] and status["packetCount"] == 2 and status["points"] == 50
    with pytest.raises(ValueError, match="切换"):
        dummy.resolve(configuration("tafel", row["fields"]))


@pytest.mark.parametrize("tech", ["scv", "tafel"])
def test_short_span_cannot_reach_primary_request(tech):
    row = design("pulse-" + tech)
    row["fields"].update(ei="0", ef="0.010", si="1")
    with pytest.raises(ValueError, match="跨度"):
        passive_program.resolve(configuration(tech, row["fields"]))


def test_tafel_no_ignored_fields():
    row = design("pulse-tafel")
    for change in (dict(segments="2"), dict(hold="1"), dict(si="2")):
        with pytest.raises(ValueError):
            dummy.resolve(configuration("tafel", row["fields"] | TAFEL | change))


@pytest.mark.parametrize("sign", [1, -1])
def test_tafel_return(api, monkeypatch, sign):
    fields = dict(TAFEL, ei=str(sign * -0.011), ef=str(sign * 0.014), segments="2")
    session, wire = peer.run(api, monkeypatch, "tafel", fields=fields)
    assert not session.error, session.error
    items, settings, state = sessions.load(session.path)
    assert state == "complete" and wire.stops == 4
    verify(items, settings, state)
    name, (_, x, _, _) = items[0]
    assert len(x) == 50 and x[[0, 24, 25, 49]] == pytest.approx(
        [v * sign for v in [-0.011, 0.013, 0.014, -0.010]]
    )
    turn = name.metadata["Tafel 段间切换"]
    assert turn["at"] == 25 and [int(cmd[:2], 16) for cmd in turn["commands"]] == [3, 4, 13]
    turn["stop"]["replies"] = ["e0e0e0e0e055", "aa"]
    verify(items, settings, state)
    turn["stop"]["replies"] = ["e055", "aa"]
    with pytest.raises(ValueError, match="段间"):
        verify(items, settings, state)
    turn["stop"]["replies"] = ["55", "aa"]
    turn["commands"].pop()
    with pytest.raises(ValueError, match="段间"):
        verify(items, settings, state)


@pytest.mark.parametrize(
    ("fault", "n"), [("stop", 4), ("stop-turn", 25), ("stop-return", 29), ("turn-extra", 25)]
)
def test_tafel_interruption(api, monkeypatch, fault, n):
    session, wire = peer.run(api, monkeypatch, "tafel", fault, fields=dict(TAFEL, segments="2"))
    items, settings, state = sessions.load(session.path)
    assert len(items[0][1][1]) == n and wire.stops == (4 if n > 25 else 2)
    if n == 25:
        assert items[0][0].metadata["Tafel 段间切换"]["commands"] == []
    if fault == "turn-extra":
        assert state == "incomplete" and session.error
    else:
        assert state == "stopped" and not session.error
        verify(items, settings, state)
