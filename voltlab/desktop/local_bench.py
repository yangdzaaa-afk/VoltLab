"""Acceptance of detached inputs and the internal resistor through the desktop API."""

import argparse
import hashlib
import json
import os
import re
from copy import deepcopy
from pathlib import Path
from time import monotonic, sleep

import numpy as np

from voltlab import __version__
from voltlab.acquisition import device_gate, dummy, noise_input, ocpt_run
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import bench_methods
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import sessions
from voltlab.workflow.instrument import ARRIVAL

# These settings are taken from complete 22.02 bench VLTs. Keep the short
# methods first so the slow full-band impedance sweep cannot hide a basic failure.
INTERNAL = {
    "i-t": dict(mv=5),
    "CV": dict(width=20, rate=10, up=True),
    "LSV": dict(width=10, rate=20, up=True),
    "SCV": dict(width=10, rate=20, up=False),
    "TAFEL": dict(width=10, rate=20, up=True),
    "CA": dict(width=5, hold_ms=1000, segments=2, up=False),
    "CC": dict(width=15, hold_ms=2000, segments=2, up=False),
    "DPV": dict(width=10, period_ms=200, up=True),
    "NPV": dict(width=15, period_ms=200, up=False),
    "DNPV": dict(width=15, period_ms=200, up=False),
    "SWV": dict(width=15, period_ms=200, up=False),
    "DPA": dict(width=5, phase_ms=100, cycles=10, up=False),
    "DDPA": dict(width=10, phase_ms=50, cycles=20, up=True),
    "TPA": dict(width=10, phase_ms=50, cycles=20, up=False),
    "ACV": dict(width=20, frequency=50, up=False),
    "SHACV": dict(width=20, frequency=50, up=False),
    "STEP": dict(levels=[0, 5, -5, 0], durations_ms=[500, 1000, 1000, 500], sample_ms=50, cycles=2),
    "IPAD": dict(levels=[0, 5, 5, 0, -5, 0], durations_ms=[50, 150, 150, 50, 50, 50], cycles=10),
    "SSF": dict(pairs=[[-10, 10, 20, 5, 500], [10, -10, 20, -5, 500]], sample_ms=100, increment=4),
    "FTACV": dict(width=12, up=True, segments=2, frequency=5, period_points=128),
    "IMPE": dict(frequency=3000, step_mv=2, up=False),
    "IMPT": dict(frequency=3000, windows=10),
    "IMP": dict(low=0.1, high=80000, density=10),
}
METHODS = (*bench_methods.INPUTS, *INTERNAL)
MULTIPLE = dict(SWV=3, DPA=3, DDPA=4, ACV=3, SHACV=3, IMPE=3, IMPT=3)
MARK = "本机 USB 台架验收"


def _plan(method):
    """Resolve the same immutable driver settings that the desktop will use."""
    args = {}
    if method == "OCPT":
        args.update(interval=0.05, points=120)
        ocpt_run.plan(**args)
    elif method == "ECN":
        args.update(interval=0.25, points=40)
        noise_input.CurrentInput(args["interval"], args["points"])
        args["noiseCurrent"] = True
    else:
        internal = dict(method=method, **deepcopy(INTERNAL[method]))
        p = dummy.resolve(internal, *((0.05, 120) if method == "i-t" else (None, None)))
        args.update(internal=internal, interval=p.interval, points=p.count)
    return args


def _call(api, command, payload=None):
    reply = api.call(command, payload)
    if not reply["ok"]:
        raise ValueError(reply["error"])
    return reply["value"]


def _collect(api, port, method, args, *, stop):
    # A detached OCPT input has no sample reference. The zero offset here
    # applies to this check's display only.
    payload = dict(
        **args, target="local", port=port, confirmed=True, options=dict(ref=dict(kind="total", offset=0))
    )
    started = _call(api, "instrumentStart", payload)
    run = api._session
    deadline = monotonic() + (210 if method == "IMP" else 60)
    last = dict(points=0, revision=0)
    live_frames, mark = 0, None
    while True:
        if monotonic() >= deadline:
            raise TimeoutError("等待本机采集超时，已请求退出")
        info = _call(api, "poll", last)
        if info["state"] != "running":
            break
        if info.get("frame"):
            live_frames += 1
            if mark is None and run.accepting:
                response = api.call("pin", dict(note=MARK))
                if response["ok"]:
                    mark = response["value"]
                elif run.accepting:
                    raise ValueError(response["error"])
            if stop and mark is not None:
                info = _call(api, "end", dict(record=started["record"]))
                break
        # The last poll can render while a fast run finishes. Preserve the
        # observed live prefix but never fabricate a bookmark after completion.
        last = dict(points=info["points"], revision=info["revision"])
        sleep(0.06 if mark is None else 0.2)
    return info, live_frames, mark


def _prefix(full, short, n):
    for (name, (kind, *series)), (old_name, (old_kind, *old_series)) in zip(full, short, strict=True):
        if (
            kind != old_kind
            or getattr(name, "frames", ())[:n] != getattr(old_name, "frames", ())
            or name.source.keys() != old_name.source.keys()
        ):
            raise ValueError("标记的通道或原始采样窗与完整记录不一致")
        for a, b in zip(series, old_series, strict=True):
            if (a is None and b is not None) or (a is not None and not np.array_equal(a[:n], b)):
                raise ValueError("标记未恢复到原始曲线的对应位置")
        if any(not np.array_equal(a[:n], old_name.source[k]) for k, a in name.source.items()):
            raise ValueError("标记处的原码或辅助数列有误")


def _verify_record(run, info, method, args, live_frames, mark, *, stop):
    status = "stopped" if stop else "complete"
    if info["state"] != status or info["capture"]["issue"]:
        raise ValueError(info["capture"]["issue"] or info.get("error") or f"采集状态为 {info['state']}")
    count, planned = info["points"], args["points"]
    if not (2 <= count < planned if stop else count == planned):
        raise ValueError(f"读取 {count}/{planned} 点，点数与结束方式不符")
    if not live_frames or mark is None:
        raise ValueError("未同时取得采集中预览和标记")
    items, opts, state = sessions.load(run.path)
    origin = "internal" if method in INTERNAL else "isolated"
    if (
        state != status
        or len(items) != MULTIPLE.get(method, 1)
        or opts["capture"]["method"] != method
        or opts["capture"]["origin"] != origin
        or float(opts.get("shift") or 0) != 0
    ):
        raise ValueError("重开后的检查项目、端点或显示设置不符")
    for name, (_, x, y, f) in items:
        md, source = name.metadata, name.source
        frames = getattr(name, "frames", ())
        if (
            name.technique != method
            or md["连接位置"] != "本机 USB"
            or md["固件"] != "22.02"
            or md["计划点数"] != planned
            or md["有效点数"] != count
            or md["端口关闭"] is not True
            or md["退出序列"] != "已发送"
            or md.get("恢复提示")
            or md.get("溢出点数", 0)
            or (method != "OCPT" and md.get("启动检查", {}).get("passed") is not True)
            or (method in INTERNAL and md.get("检查设置") != args["internal"])
            or len(x) != count
            or len(y) != count
            or (f is not None and len(f) != count)
            or (method in ("IMP", "IMPE", "IMPT") and len(frames) != count)
            or (not frames and not any(k.startswith("原码") for k in source))
            or any(len(v) != count or not np.all(np.isfinite(v)) for v in source.values())
            or np.any(np.diff(source[ARRIVAL]) < 0)
            or not np.all(np.isfinite(x))
            or not np.all(np.isfinite(y))
        ):
            raise ValueError("记录的来源、原始数据、启动检查或退出状态有误")
    selected = [r for r in sessions.timeline(run.path) if r["seq"] == mark and r["note"] == MARK]
    if len(selected) != 1 or not 2 <= selected[0]["points"] <= count:
        raise ValueError("未在重开记录中找到采集标记")
    marked = selected[0]["points"]
    short, _, kind = sessions.load(run.path, mark, cut=True)
    if kind != "bookmark":
        raise ValueError("未能重开采集标记")
    _prefix(items, short, marked)

    reopened = Api()
    try:
        (files, _), views, actual = open_record(reopened, run.path)["record"]
        if len(files) != len(items) or actual != status:
            raise ValueError("未能通过桌面重开全部通道")
        for index in range(len(files)):
            if not _call(reopened, "preview", dict(ids=[index], o=dict(views)))[0]:
                raise ValueError("历史通道无法预览")
    finally:
        reopened._shutdown()

    with run.path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return dict(
        status=status,
        file=run.path.name,
        sha256=digest,
        counts=[count] * len(items),
        planned=planned,
        firmware=items[0][0].metadata["固件"],
        closed=True,
        exit_sent=True,
        live_frames=live_frames,
        mark_points=marked,
        preview_channels=len(items),
    )


def _run(api, port, method, args, *, stop):
    if device_gate.blocked(port):
        raise IOError(device_gate.BLOCKED)
    try:
        info, frames, mark = _collect(api, port, method, args, stop=stop)
    finally:
        api._shutdown()
    return _verify_record(api._session, info, method, args, frames, mark, stop=stop)


def _diagnostics(run):
    if run is None:
        return {}
    return dict(
        file=run.path.name if run.path.is_file() else None,
        diagnostic=Path(run.diagnostic["诊断文件"]).name
        if run.diagnostic and run.diagnostic["诊断文件"]
        else None,
        points=run.count,
        opened=run.trace.get("opened") is True,
        closed=run.trace.get("closed") is True,
        exit_sequence=run.trace.get("exit_sequence"),
    )


def local_bench(argv):
    """Explicitly opt into a disconnected station. No SSH or recovery override."""
    cli = argparse.ArgumentParser(prog="voltlab --local-bench", allow_abbrev=False)
    cli.add_argument("--port", required=True)
    cli.add_argument("--isolated", required=True, action="store_true")
    cli.add_argument("--log", required=True, type=Path)
    select = cli.add_mutually_exclusive_group(required=True)
    select.add_argument("--method", choices=METHODS)
    select.add_argument("--suite", action="store_true")
    cli.add_argument("--stop", action="store_true", help="Stop OCPT after a live mark.")
    args = cli.parse_args(argv)
    if (
        not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port)
        or args.log.suffix.lower() != ".jsonl"
        or not args.log.is_absolute()
        or (args.stop and args.method != "OCPT")
    ):
        return 2
    methods = METHODS if args.suite else (args.method,)
    plans = [(method, _plan(method)) for method in methods]
    try:
        with args.log.open("x", encoding="utf-8") as f:

            def log(**row):
                f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

            log(
                event="start",
                version=__version__,
                port=args.port,
                connection="local-usb",
                cases=len(plans),
            )
            for method, plan in plans:
                log(event="case", method=method, plan=plan, stop=args.stop)
                api = Api()
                try:
                    result = _run(api, args.port, method, plan, stop=args.stop)
                except Exception as exc:
                    log(
                        event="failure",
                        method=method,
                        reason=str(exc) or type(exc).__name__,
                        **_diagnostics(api._session),
                    )
                    return 1
                log(event="verified", method=method, **result)
            log(event="finished", verified=len(plans))
    except OSError:
        return 1
    return 0
