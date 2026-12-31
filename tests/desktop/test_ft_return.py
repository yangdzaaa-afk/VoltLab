"""Synthetic WE1 turn, final receipt and VLT round trip. No turn repair."""

import pytest

from tests.desktop import test_passive_program as peer
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = peer.api


@pytest.mark.parametrize("end", ["0.012", "-0.012"])
def test_return(api, monkeypatch, end):
    session, wire = peer.run(api, monkeypatch, "ftacv", fields=dict(segments="2", ef=end))
    assert not session.error and wire.stops == 2, (session.error, session.trace["stop"])
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    x = items[0][1][1]
    assert len(x) == 8192 and x[0] == 0
    assert x[4096] == pytest.approx(float(end))
    assert x[4095] == pytest.approx(x[4097]) and abs(x[4095]) < abs(x[4096])
    m = items[0][0].metadata
    m["停止通信"]["replies"] = ["55", "55aa"]
    with pytest.raises(ValueError, match="往返收尾"):
        verify(items, settings, state)
    m["扫描段数"] = 1
    with pytest.raises(ValueError, match="往返参数"):
        verify(items, settings, state)


@pytest.mark.parametrize("fault", ["turn-extra", "single-tail", "missing-tail", "stop", "short"])
def test_return_not_clean(api, monkeypatch, fault):
    session, wire = peer.run(api, monkeypatch, "ftacv", fault, fields=dict(segments="2"))
    items, settings, state = sessions.load(session.path)
    assert state != "complete" and wire.stops == 2
    if fault == "stop":
        assert state == "stopped"
        verify(items, settings, state)
    else:
        assert session.error
    if fault in ("turn-extra", "single-tail", "missing-tail"):
        assert len(items[0][1][1]) == 8192
        assert items[0][0].metadata["停止通信"] == session.trace["stop"]
        with pytest.raises(ValueError, match="往返收尾"):
            verify(items, settings, "complete")
