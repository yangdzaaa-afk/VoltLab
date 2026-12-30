"""Offline live-acquisition benchmark; never connects to a device or uses user data.

Run manually: python -m tools.verify.desktop.live_performance
Optional: --million --history 60
Times cover Python bridge, storage and SVG generation, NOT Windows WebView2 painting.
"""

import argparse
import base64
import json
import logging
import platform
import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np

from voltlab.acquisition.decoders.adc import Channel
from voltlab.acquisition.framing import header, pack
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.workflow import sessions


def timed(action):
    start = time.perf_counter()
    value = action()
    return value, round((time.perf_counter() - start) * 1000, 2)


def call(api, cmd, payload=None):
    response = api.call(cmd, payload)
    if not response["ok"]:
        raise RuntimeError(f"{cmd}: {response['error']}")
    return response["value"]


def wait_count(run, count):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if run.error:
            raise RuntimeError(run.error)
        if run.counts == [count]:
            return
        time.sleep(0.02)
    raise TimeoutError(f"Expected {count}; received {run.counts}")


def validate_prefix(stage, whole, count, input_words):
    total = len(input_words)
    partial, _, status = sessions.load(stage, single_input=True)
    full, _, complete = sessions.load(whole, single_input=True)
    assert status == "incomplete" and complete == "complete"
    assert len(partial) == len(full) == 1
    (name, data), (source, raw) = partial[0], full[0]
    assert name.metadata["阶段快照"] is True
    assert name.metadata["快照已提交点数"] == count
    assert data[0] == raw[0] and len(data[1]) == count and len(raw[1]) == total
    for saved, values in zip(data[1:], raw[1:], strict=True):
        if values is None:
            assert saved is None
        else:
            np.testing.assert_array_equal(saved, values[:count])
    assert name.source.keys() == source.source.keys()
    np.testing.assert_array_equal(source.source["原码字节 1–2 / LE"], input_words)
    for key, values in source.source.items():
        assert len(values) == total
        np.testing.assert_array_equal(name.source[key], values[:count])


def benchmark(million=False, copies=0):
    if not 0 <= copies <= 60:
        raise ValueError("--history must be between 0 and 60")
    checkpoints = [30000, 100000, 500000, 1000000] if million else [30000, 100000, 110000, 120000]
    total = checkpoints[-1]
    spec = Channel(
        method="i-t",
        mode=2,
        length=total,
        full_scale=10.0,
        adc_zero=0.001,
        adc_gain=1.002,
        overflow_at=9.8,
        interval=0.72,
        positive="cathodic",
        sensitivity=1e-6,
    )
    rng = np.random.default_rng(901)
    # Include high-frequency noise and isolated extrema. Input is entirely
    # synthetic; a single VLRX block is appended for each checkpoint.
    values = np.rint(32768 * (1 + (-1.3 + 0.7 * rng.normal(size=total)) / 10)).clip(0, 65535)
    values = values.astype("<u2")
    values[45000], values[80543] = 65535, 0
    report = dict(
        platform=platform.platform(),
        scope="Python bridge/storage/SVG generation; no WebView2 paint or real hardware",
        points=total,
        history_copies=copies,
        checkpoints=[],
    )
    with tempfile.TemporaryDirectory(prefix="voltlab-offline-performance-") as temp:
        root = Path(temp)
        history = root / "records"
        history.mkdir()
        path, stage = root / "long.vlrx", root / "stage.vlt"
        path.write_bytes(header(spec, {}, "synthetic") + pack(values[: checkpoints[0]].tobytes()))
        with (
            patch.object(sessions, "home", lambda: history),
            patch.object(dialogs, "open_file", lambda *_: path),
            patch.object(dialogs, "select_destination", lambda _: stage),
        ):
            api = Api()
            try:
                descriptor = call(api, "captureInspect", {"source": "file"})
                started = call(
                    api,
                    "captureStart",
                    {
                        "token": descriptor["token"],
                        "seconds": 0,
                        "channel": 0,
                        "follow": True,
                        "options": {"mode": "raw", "basis": "original", "paper": {}},
                    },
                )
                run = api._session
                previous = 0
                for count in checkpoints:
                    if previous:
                        with path.open("ab") as fp:
                            fp.write(pack(values[previous:count].tobytes()))
                    _, receive_ms = timed(lambda: wait_count(run, count))
                    info, poll_ms = timed(lambda: call(api, "poll", {"points": previous, "revision": 0}))
                    assert info["points"] == count and info["frame"]
                    known = {"points": count, "revision": info["revision"]}
                    same, unchanged_ms = timed(lambda: call(api, "poll", known))
                    assert "frame" not in same
                    rows, list_ms = timed(lambda: call(api, "recordings"))
                    report["checkpoints"].append(
                        dict(
                            points=count,
                            state=info["state"],
                            receive_ms=receive_ms,
                            poll_ms=poll_ms,
                            unchanged_ms=unchanged_ms,
                            history_ms=list_ms,
                            history_records=len(rows),
                            svg_bytes=len(base64.b64decode(info["frame"][0])),
                        )
                    )
                    if count == 100000:
                        snap, duration = timed(
                            lambda: call(api, "snapshotLive", {"record": started["record"]})
                        )
                        assert snap["counts"] == [count] and snap["state"] == "incomplete"
                        assert run.thread.is_alive() and not run.stop.is_set()
                        report["snapshot"] = dict(
                            points=count, save_and_validate_ms=duration, bytes=stage.stat().st_size
                        )
                        if copies:
                            for i in range(copies):
                                shutil.copyfile(stage, history / f"historical-{i:03}.vlt")
                            report["history_stress"] = []
                            for _ in range(2):
                                rows, duration = timed(lambda: call(api, "recordings"))
                                assert len(rows) == copies + 1
                                report["history_stress"].append(dict(records=len(rows), list_ms=duration))
                    previous = count
                validate_prefix(stage, run.path, 100000, values)
                report["raw_prefix_verified"] = True
            finally:
                api._shutdown()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--million", action="store_true", help="Run 1,000,000 samples instead of 120,000")
    parser.add_argument(
        "--history",
        type=int,
        default=0,
        metavar="COPIES",
        help="Copy up to 60 synthetic 100k-point history files (about 6.4 MB each)",
    )
    args = parser.parse_args()
    if not 0 <= args.history <= 60:
        parser.error("--history must be between 0 and 60")
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    print(json.dumps(benchmark(args.million, args.history), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
