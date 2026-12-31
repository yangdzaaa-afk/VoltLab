"""Accelerate a full 86400-word run. No physical serial I/O or 24-hour endurance claim."""

import tempfile
import time
from pathlib import Path

import serial
from pytest import MonkeyPatch

from tests.desktop.test_sample_route import Replay, call, design
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments import sample_route
from voltlab.workflow import sessions


def check():
    def deny(*args, **kwargs):
        raise AssertionError("forbidden")

    row = design()
    row["fields"].update(dt="1", duration="86400", sens="0.001")
    with tempfile.TemporaryDirectory() as d, MonkeyPatch.context() as m:
        m.setattr(serial, "Serial", deny)
        m.setattr(sessions, "home", lambda: Path(d))
        m.setattr(capture, "candidates", lambda: ["COM8"])
        m.setattr(capture.device_gate, "blocked", lambda p: False)
        n, _, _ = sample_route.resolve(row)
        peer = Replay(row, None)
        div = n.timing.low + n.timing.high * 65536
        peer.wire.words = [
            int((32768 + i % 97 - 48) * div).to_bytes(n.timing.mode, "little") for i in range(86400)
        ]
        api = Api(sample_binding=peer)
        try:
            start = time.monotonic()
            offer = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
            call(
                api,
                "instrumentPlanStart",
                dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={}),
            )
            s = api._session
            s.thread.join(120)
            assert not s.thread.is_alive() and s.state == "complete", (s.state, s.error, s.count)
            items, info, state = sessions.load(s.path)
            name, (axis, x, y, _) = items[0]
            assert state == "complete" and len(x) == 86400 and x[-1] == 86400 and n.timing.mode == 5
            assert all(
                int(a).to_bytes(5, "little") == b
                for a, b in zip(name.source["原码字节 1–5 / LE"], peer.wire.words, strict=True)
            )
            assert (
                name.metadata["截止原因"] == ["time"]
                and len(y) == len(x)
                and info["conditionsFrom"] == row
                and axis == "t"
            )
            print(
                len(x),
                x[-1],
                state,
                n.timing.mode,
                s.path.stat().st_size,
                round(time.monotonic() - start, 2),
                s.trace["exit_sequence"],
            )
        finally:
            api._shutdown()


if __name__ == "__main__":
    check()
