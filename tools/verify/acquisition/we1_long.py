"""Accelerated live WE1 acceptance with a synthetic peer and a real process exit."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop import test_it_charge_endpoint as bench
from tests.desktop.test_we1_live import PORT, Api
from tests.fixtures.we1 import COEFF, word
from voltlab.acquisition import station, we1_check
from voltlab.desktop.controllers import capture
from voltlab.workflow import sessions


def produce(root, interrupted, ms):
    def forbidden(*args, **kwargs):
        raise AssertionError("No real connection allowed")

    n = 86_400_000 // ms
    row = bench.design(dt=str(ms / 1000), duration="86400")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(station, "configured", forbidden)
        mp.setattr(we1_check, "isolated", forbidden)
        mp.setattr(sessions, "home", lambda: root)
        mp.setattr(capture, "candidates", lambda: [PORT])
        wire, plan = bench.wirepoints(mp, row, [4e-6] * n)
        assert plan.count == n and int.from_bytes(plan.request[34:38], "little") == n
        spec = plan.channel(COEFF)
        assert spec.mode == 5
        # Coordinate only the synthetic peer. A zero-delay stream can
        # otherwise finish before Windows schedules the polling thread.
        resume = Event()
        finish = Event()
        read = wire.read

        def paced_read(size):
            if wire.started:
                left = wire.in_waiting
                if left == (n - 8192) * spec.size and not resume.wait(30):
                    raise TimeoutError("no bookmark")
                if interrupted and left == (n - 70000) * spec.size and not finish.wait(30):
                    raise TimeoutError("no interruption")
            return read(size)

        wire.read = paced_read
        api = Api()
        try:
            started = bench.start(api, bench.review(api, row))
            live = api._session
            assert live.path == root / started["record"]
            deadline = monotonic() + 180
            mark = None
            first = None
            while live.thread.is_alive():
                if monotonic() > deadline:
                    raise TimeoutError("synthetic measurement deadline")
                count = live.counts[0]
                if live.accepting and count == 8192 and mark is None:
                    status = bench.call(api, "poll")
                    assert status["state"] == "running" and status.get("frame")
                    mark = bench.call(api, "pin", dict(note="长测阶段"))
                    first = live.snapshot()[0][0][1][1]
                    resume.set()
                if interrupted and count == 70000 and live.accepting and live.saved_revision:
                    status = bench.call(api, "poll")
                    path = status["frame"][-1]["livePath"]
                    assert path["received"] == count and path["drawn"] <= 8192
                    assert status["stageFigure"]["counts"] == [count]
                    assert len(api._stage_figures[-1].result[1][0][1]) == count
                    print(json.dumps(dict(count=count, mark=mark, livePath=path)), flush=True)
                    os._exit(27)
                sleep(0.01)
            assert not interrupted and not wire.steps and wire.stops == 2
            assert live.state == "complete" and not live.error, live.error
            assert (
                mark
                and first is not None
                and np.array_equal(first, np.arange(1, len(first) + 1) * ms / 1000)
            )
            print(json.dumps(dict(count=n, mark=mark)), flush=True)
        finally:
            resume.set()
            finish.set()
            api._shutdown()


def verify(root, interrupted, ms):
    from tests.desktop.test_we1_plan import design
    from voltlab.experiments.we1_plan import resolve

    dt = str(ms / 1000)
    p = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", __spec__.name, str(root), str(int(interrupted)), str(ms)],
        capture_output=True,
        encoding="utf-8",
        timeout=205,
    )
    if p.returncode != (27 if interrupted else 0):
        raise RuntimeError(p.stderr[-1400:] or p.stdout[-300:])
    event = json.loads(p.stdout.strip().splitlines()[-1])
    if interrupted:
        print(event["livePath"])
    [path] = root.glob("*.vlt")
    [(name, (_, x, y, _))], _, status = sessions.load(path)
    assert status == ("incomplete" if interrupted else "complete")
    assert len(x) == event["count"] == (70000 if interrupted else 86_400_000 // ms)
    assert np.array_equal(x, np.arange(1, len(x) + 1) * ms / 1000)
    assert np.array_equal(x, name.source["仪器采样时间 / s"])
    assert np.array_equal(name.source["按设定间隔积分电量 / C"], np.cumsum(y * (ms / 1000)))
    native = np.cumsum(np.full(len(x), ms / 1000, dtype=np.float32))
    assert np.array_equal(name.source["原厂累加时间 / s"], native)
    print("last / s", x[-1], "original / s", float(native[-1]))
    row = design("it", dt=dt, duration="86400", ei=".005", charge="")
    config = resolve(row)[0]
    spec = we1_check.program(**we1_check.configuration(config)).channel(COEFF)
    payload = word(spec, 4e-6)
    codes = name.source["原码字节 1–5 / LE"]
    assert np.all(codes == int.from_bytes(payload, "little"))
    assert np.all(y == spec.sample(payload, 0, 0).value)
    assert np.all(np.diff(name.source["主机收到时间 / s"]) > 0)
    [(prefix, (_, t, _, _))], _, state = sessions.load(path, event["mark"], cut=True)
    assert state == "bookmark" and len(t) == 8192 < len(x)
    assert np.array_equal(t, x[: len(t)])
    for key, values in prefix.source.items():
        assert np.array_equal(values, name.source[key][: len(t)])
    print(status, "rows", len(x), "bookmark", len(t), "bytes", path.stat().st_size, flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires Python assertions")
    if len(sys.argv) == 4:
        produce(Path(sys.argv[1]), bool(int(sys.argv[2])), int(sys.argv[3]))
    else:
        for cut in (False, True):
            with tempfile.TemporaryDirectory(prefix="voltlab-clock-", dir=Path.cwd()) as folder:
                verify(Path(folder), cut, 500 if cut else (400 if "--fractional" in sys.argv else 1000))
