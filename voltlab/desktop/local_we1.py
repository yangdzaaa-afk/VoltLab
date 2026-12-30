"""Local acceptance through the same desktop API and recording path used by the GUI.

This opt-in command is for a passive WE1 load. No SSH profile, open application,
vendor DLL or network connection is needed on the computer with the instrument.
"""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from time import monotonic, sleep

from voltlab import __version__
from voltlab.acquisition import link660, we1_check
from voltlab.acquisition.we1_record import verify
from voltlab.desktop.app import Api
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import sessions, we1_data


def _call(api, cmd, payload=None):
    reply = api.call(cmd, payload)
    if not reply["ok"]:
        raise ValueError(reply["error"])
    return reply["value"]


class CaseFailure(ValueError):
    def __init__(self, cause, run):
        super().__init__(str(cause) or type(cause).__name__)
        self.diagnostics = {}
        if run is not None:
            trace = run.trace
            self.diagnostics.update(
                opened=trace.get("opened") is True,
                closed=trace.get("closed") is True,
                exit_sequence=trace.get("exit_sequence"),
                received=trace.get("series", {}).get("received"),
                file=run.path.name if run.saved_file else None,
            )


def _case(port, case, *, stop):
    api = Api()
    try:
        return _execute(api, port, case, stop=stop)
    except Exception as exc:
        api._shutdown()
        raise CaseFailure(exc, api._session) from exc


def _execute(api, port, case, *, stop):
    method = case["method"]
    config = dict(
        target="local",
        port=port,
        we1Connected=True,
        method=method,
        reverse=case["reverse"],
        cpSegments=case["cp_segments"],
        rdeDisconnected=method == "HMV",
    )
    observed, mark = [], None
    start = _call(api, "instrumentWe1Start", config)
    run = api._session
    deadline = monotonic() + 25
    last = dict(points=0, revision=0)
    while True:
        if monotonic() >= deadline:
            raise TimeoutError("WE1 等待桌面采集超时")
        info = _call(api, "poll", last)
        if info["state"] != "running":
            break
        if info["points"] and info.get("frame"):
            observed.append(info["points"])
            if not mark and run.accepting:
                response = api.call("pin", dict(note="WE1 本机采集核查"))
                if response["ok"]:
                    mark = response["value"]
                elif run.accepting:
                    raise ValueError(response["error"])
            if stop:
                info = _call(api, "end", dict(record=start["record"]))
                break
        last = dict(points=info["points"], revision=info["revision"])
        sleep(0.04)
    api._shutdown()
    expected = "stopped" if stop else "complete"
    if info["state"] != expected:
        raise ValueError(info.get("error") or f"采集状态为 {info['state']}，预期 {expected}")
    if not info["capture"]["closed"] or not info["capture"]["exitSent"]:
        raise ValueError("未确认退出序列及端口关闭")
    items, settings, state = sessions.load(run.path)
    if (
        state != expected
        or settings["capture"]["origin"] != we1_data.LIVE
        or settings["basis"] != "original"
        or settings.get("shift")
        or any(n.metadata["连接位置"] != "本机 USB" for n, _ in items)
        or [len(d[1]) for _, d in items] != info["capture"]["counts"]
    ):
        raise ValueError("重开后的本机采集来源、通道或状态不符")
    trace = items[0][0].metadata["WE1 原始记录"]
    if not stop:
        v = verify(trace)
        if v.trace["configuration"] != case or v.trace["driver_revision"] != we1_check.DRIVER_REVISION:
            raise ValueError("实际采集的方向、参数或驱动修订不符")
    elif (
        not mark
        or not observed
        or not trace.get("operator_stop")
        or trace.get("exit_sequence") != "sent"
        or trace.get("closed") is not True
        or not 2 <= len(items[0][1][1]) < trace["series"]["expected_points"]
    ):
        raise ValueError("未在有效读数后提前停止")
    if mark:
        saved, _, kind = sessions.load(run.path, mark, cut=True)
        saved_count = sum(len(d[1]) for _, d in saved)
        if kind != "bookmark" or saved_count < 2 or saved_count > info["points"]:
            raise ValueError("运行中的标记未能还原")
    else:
        saved_count = None
    reopened = Api()
    try:
        (files, _), parsed, actual = open_record(reopened, run.path)["record"]
        if actual != state or len(files) != len(items):
            raise ValueError("未能在新窗口重开全部通道")
        for i in range(len(files)):
            payload = dict(ids=[i], o=dict(parsed))
            if not _call(reopened, "preview", payload)[0]:
                raise ValueError("历史记录预览失败")
    finally:
        reopened._shutdown()
    return dict(
        file=run.path.name,
        sha256=hashlib.sha256(run.path.read_bytes()).hexdigest(),
        status=state,
        firmware=trace["firmware"]["version"],
        counts=info["capture"]["counts"],
        preview_channels=len(items),
        live_frames=len(observed),
        mark_points=saved_count,
        closed=trace["closed"],
        exit_sent=trace["exit_sequence"] == "sent",
    )


def local_we1(argv):
    """Require a new log and explicit wiring flags before opening the port."""
    parser = argparse.ArgumentParser(prog="voltlab --local-we1", allow_abbrev=False)
    parser.add_argument("--port", required=True)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--we1-connected", required=True, action="store_true")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--suite", action="store_true")
    choice.add_argument("--method", choices=we1_check.METHODS)
    choice.add_argument(
        "--recover-after-power-cycle",
        action="store_true",
        help="After a confirmed power cycle, apply the idle sequence to a blocked port only.",
    )
    parser.add_argument("--rde-disconnected", action="store_true")
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--cp-segments", type=int, choices=(1, 2, 3, 4))
    parser.add_argument(
        "--stop", action="store_true", help="Stop one i-t program at the first live frame."
    )
    args = parser.parse_args(argv)
    if (
        not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port)
        or args.log.suffix.lower() != ".jsonl"
        or not args.log.is_absolute()
        or (args.suite and (args.reverse or args.stop))
        or (args.stop and args.method != "i-t")
        or (args.cp_segments is not None and args.method != "CP")
        or (not args.suite and (args.method == "HMV") != args.rde_disconnected)
        or (args.recover_after_power_cycle and args.reverse)
    ):
        return 2
    cases = (
        we1_check.suite_cases(include_hmv=args.rde_disconnected)
        if args.suite
        else [dict(method=args.method, reverse=args.reverse, cp_segments=args.cp_segments or 2)]
    )
    try:
        with args.log.open("x", encoding="utf-8") as f:

            def log(**row):
                f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

            log(
                event="start",
                version=__version__,
                driver_revision=we1_check.DRIVER_REVISION,
                connection="local-usb",
                port=args.port,
                cases=0 if args.recover_after_power_cycle else len(cases),
                stop=args.stop,
            )
            if args.recover_after_power_cycle:
                api = Api()
                try:
                    result = _call(
                        api,
                        "instrumentWe1Recover",
                        dict(port=args.port, powerCycled=True, we1Connected=True),
                    )
                except (OSError, ValueError) as exc:
                    log(event="failure", reason=str(exc) or type(exc).__name__)
                    return 1
                finally:
                    api._shutdown()
                log(event="recovery", ok=result["ok"], error=result["error"], trace=result["trace"])
                return 0 if result["ok"] else 1
            for case in cases:
                try:
                    if args.port not in link660.candidates():
                        raise ValueError("本机未识别指定的 CP210x 串口")
                    result = _case(args.port, case, stop=args.stop)
                except Exception as exc:
                    log(
                        event="failure",
                        **case,
                        reason=str(exc) or type(exc).__name__,
                        **(exc.diagnostics if isinstance(exc, CaseFailure) else {}),
                    )
                    return 1
                log(event="verified", **case, **result)
            log(event="finished", verified=len(cases))
    except OSError:
        return 1
    return 0
