"""Charge stops on the sample path retain actual length and the original time budget."""

import pytest

from tests.desktop.test_sample_route import Replay, call, design
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments import sample_route
from voltlab.workflow import sessions


@pytest.mark.parametrize(("sign", "end"), [(1, 4), (-1, 4), (1, 12), (1, None)])
def test_actual_length_and_endpoint(monkeypatch, tmp_path, sign, end):
    row = design()
    native, _, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    words = [
        int((32768 + sign * d) * spec.divider).to_bytes(spec.size, "little")
        for d in [10, -10, 15, 20] + [20] * 8
    ]
    q = 0.0
    qs = []
    for i, b in enumerate(words):
        q = spec.sample(b, i, q).charge
        qs.append(q)
    row["fields"]["charge"] = str(abs(qs[end - 1])) if end else "1"
    peer = Replay(row, None)
    peer.wire.words = words
    api = Api(sample_binding=peer)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    try:
        payload = dict(row=row, scope="sample")
        offer = call(api, "instrumentPlanReview", payload)
        assert offer["maximumSamples"] == 12 and offer["ending"] == "host-it-charge-or-time"
        launch = dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={})
        assert not api.call("instrumentPlanStart", launch)["ok"]
        assert peer.wire.at == 0
        launch.update(
            token=call(api, "instrumentPlanReview", payload)["token"], acceptVariableEndpoint=True
        )
        call(api, "instrumentPlanStart", launch)
        run = api._session
        run.thread.join(7)
        n = end or 12
        assert run.state == "complete", run.error
        assert run.count == n and peer.wire.index == n
        assert run.trace["exit_sequence"] == "sent"
        items, _, state = sessions.load(run.path)
        name, (axis, x, y, _) = items[0]
        assert state == "complete" and len(x) == n and name.metadata["计划点数"] == 12
        assert name.metadata["截止原因"] == ((["charge"] if end else []) + (["time"] if n == 12 else []))
        assert name.metadata["截止电量 / C"] == qs[n - 1]
        assert list(name.source["接收累积电量 / C"]) == qs[:n]
    finally:
        api._shutdown()
