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


@pytest.mark.parametrize("end,hz", [("0.012", "5"), ("-0.012", "10")])
def test_we1_turn_receipt_and_explicit_analysis_copy(api, monkeypatch, end, hz):
    from copy import deepcopy

    import numpy as np

    from voltlab.workflow import fourier, ft_alignment

    session, _ = peer.run(
        api, monkeypatch, "ftacv", "we1-repeat", fields=dict(segments="2", ef=end, freq=hz)
    )
    assert not session.error, (session.error, session.trace["stop"])
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    item = items[0]
    name, (_, _, y, _) = item
    assert fourier.available(item, check_turn=True)["turn"]
    meta = name.metadata
    stop = meta["停止通信"]
    report = stop["we1_ft_turn"]
    assert stop["excess_bytes"] == 20 and report["repeat_at"] == 4097
    assert report["tail"] == int.from_bytes(bytes.fromhex(stop["tail_hex"])[:2], "little")
    raw, _ = ft_alignment.signal(item, {})
    aligned, turn = ft_alignment.signal(item, dict(ftAlignment="aligned"))
    assert raw is y and y[4095] == y[4096]
    assert np.array_equal(aligned[:-1], np.delete(y, 4096)) and aligned[-1] == turn.current
    assert abs(report["aligned_lag"]) < 0.15
    if hz == "10":
        from voltlab.acquisition import passive_program

        words = name.source["原码字节 1–2 / LE"].astype(int).tolist()
        assert words[4097] - words[4096] == 15
        words[4097] -= 1
        plan = passive_program.resolve(meta["检查设置"])
        spec = plan.channel(dict(zero=meta["ADC 零点 / V"], gain=meta["ADC 增益"]))
        with pytest.raises(ValueError, match="同段相邻周期"):
            passive_program.ft_return_report(plan, spec, "22.02", stop, words)
    for part in ("tail", "evidence", "echo", "quiet", "words", "phase"):
        bad = deepcopy(items)
        m = bad[0][0].metadata
        receipt = m["停止通信"]
        if part == "tail":
            receipt["tail_hex"] = "0000" + receipt["tail_hex"][4:]
        elif part == "evidence":
            del receipt["we1_ft_turn"]
        elif part == "echo":
            receipt["ft_exit_echo"][1]["rx"] = "55"
        elif part == "quiet":
            receipt["quiet_ms"] = 1
        elif part == "words":
            bad[0][0].source["原码字节 1–2 / LE"][4096] += 1
        else:
            receipt["we1_ft_turn"]["aligned_lag"] = 1
        assert ft_alignment.review(bad[0]) is None
        with pytest.raises(ValueError):
            verify(bad, settings, state)
    assert sessions.load(session.path)[2] == "complete"
