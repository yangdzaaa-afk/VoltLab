"""One supervised, finite, local WE1 editor run. No automatic retry or sample mode."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

import numpy as np

from voltlab.acquisition import device_gate, link660
from voltlab.desktop.app import Api
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions

SCOPE = "external-we1-only"
# The interval in a sweep review is not a hardware clock. Use the real FFT grid.
CASES = {
    "mid": ("eis", dict(ei="0", low="100", high="1000", ppd="5")),
    "mixed": ("eis", dict(ei="0", low="100", high="5000", ppd="5")),
    "low": ("eis", dict(ei="0", low="1", high="1000", ppd="5")),
    "bias": ("impe", dict(ei="-.010", ef=".010", freq="2000", si="5")),
    "time": ("impt", dict(ei="0", freq="2000", zdt="1", duration="5")),
    "spaced": ("impt", dict(ei="0", freq="2000", zdt="3", duration="6")),
    "bias-2mv": ("impe", dict(ei="-.010", ef=".010", freq="2000", si="5", amp="2")),
    "time-2mv": ("impt", dict(ei="0", freq="2000", zdt="1", duration="5", amp="2")),
    "spaced-2mv": ("impt", dict(ei="0", freq="2000", zdt="3", duration="9", amp="2")),
    "longer-2mv": ("impt", dict(ei="0", freq="2000", zdt="1", duration="9", amp="2")),
    "be-ratio": (
        "be",
        dict(ei=".005", pre="0", preTime="0", dt=".1", duration="2", ratio="90", charge=".000005"),
    ),
    "be": (
        "be",
        dict(ei=".005", pre="0", preTime="0", dt=".1", duration="2", ratio="0", charge=".000005"),
    ),
    "be-negative": (
        "be",
        dict(ei="-.005", pre="0", preTime="0", dt=".1", duration="2", ratio="0", charge=".000005"),
    ),
    "charge": ("it", dict(ei=".005", dt=".05", duration="2", charge=".000005")),
    "asymmetric": ("cv", dict(ei=".002", el="-.008", eh=".010", pn="p", cl="3", v="50")),
    "linear": ("lsv", dict(ei=".007", ef="-.009", v="20")),
    "timed-cp": (
        "cp",
        dict(
            current="-.008",
            anodic=".010",
            cathTime=".4",
            anTime=".5",
            el="-.05",
            eh=".05",
            dt=".02",
            segments="3",
            initial="c",
        ),
    ),
}


def call(api, command, **payload):
    response = api.call(command, payload)
    if not response["ok"]:
        raise ValueError(response["error"])
    return response["value"]


def design(case):
    tech, overrides = CASES[case]
    fields = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    if "qt" in fields:
        fields["qt"] = "0"
    fields.update(overrides)
    return dict(name="WE1 " + case, version=2, tech=tech, fields=fields, basis="raw", area="", ref={})


def review(api, case):
    row = design(case)
    offer = call(api, "instrumentPlanReview", row=row, scope=SCOPE)
    if (
        offer["scope"] != SCOPE
        or offer["row"] != row
        or offer["coordinateAudit"]["operationalPlan"]["basis"] != "raw"
    ):
        raise ValueError("WE1 审核方案不一致")
    return offer


def check_record(path, case, stop, mark):
    items, settings, state = sessions.load(path)
    plan = settings["plannedDeviceCheck"]
    if (
        state != ("stopped" if stop else "complete")
        or plan["row"] != design(case)
        or plan["scope"] != SCOPE
    ):
        raise ValueError("WE1 记录与实验方案或终态不符")
    # A two-point BE endpoint may precede the first live frame. Require
    # independent raw verification instead of inventing a live bookmark.
    if case == "be-ratio" and not stop:
        from voltlab.acquisition.we1_record import verify

        [(name, (_, x, y, _))] = items
        endpoint = verify(name.metadata["WE1 原始记录"]).trace["series"]["endpoint"]
        if (
            endpoint != name.metadata["截止证据"]
            or endpoint["reasons"] != ["ratio"]
            or endpoint["index"] != len(x)
            or len(x) != len(y)
            or len(x) < 2
            or not np.isfinite([x, y]).all()
            or not 0 <= endpoint["ratio_pct"] < 90
            or abs(endpoint["charge_C"]) >= 5e-6
            or mark is not None
        ):
            raise ValueError("BE 电流比未独立触发或原码不符")
        return dict(
            file=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            state=state,
            points=len(x),
            marked=None,
            channels=1,
            planned=plan["program"]["points"],
            ratio_pct=endpoint["ratio_pct"],
        )
    cut, _, label = sessions.load(path, mark, cut=True)
    n, m = len(items[0][1][1]), len(cut[0][1][1])
    if label != "bookmark" or not 2 <= m <= n:
        raise ValueError("WE1 标记点数异常")
    for (name, data), (prefix, view) in zip(items, cut, strict=True):
        if len(data[1]) != n or data[0] != view[0]:
            raise ValueError("通道不同步")
        for a, b in zip(data[1:], view[1:], strict=True):
            if a is not None and (not np.all(np.isfinite(a)) or not np.array_equal(a[:m], b)):
                raise ValueError("实时分析标记与重开原始前缀不一致")
        if "externalImpedance" in plan["program"]:
            if (
                name.frames[:m] != prefix.frames
                or len(name.frames) != n
                or name.metadata.get("端口关闭") is not True
                or name.metadata.get("退出序列") != "已发送"
            ):
                raise ValueError("外接阻抗原码或退出存档不完整")
    return dict(
        file=path.name,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        state=state,
        points=n,
        marked=m,
        channels=len(items),
        planned=plan["program"]["points"],
    )


def measure(api, case, port, stop, folder):
    offer = review(api, case)
    if link660.candidates() != [port] or device_gate.blocked(port):
        raise ValueError("工作站端口不唯一或正在占用")
    link660.require_idle()
    started = call(
        api,
        "instrumentPlanStart",
        token=offer["token"],
        confirmed=True,
        scope=SCOPE,
        port=port,
        paper={},
        acceptNativeFrequencyGrid=offer["row"]["tech"] == "eis",
        acceptVariableEndpoint=offer["program"]["points"] is None,
    )
    run = api._session
    mark, frames = None, []
    terminal_only = case == "be-ratio" and not stop
    deadline = monotonic() + (75 if case == "low" else 40)
    try:
        while run.thread.is_alive():
            if monotonic() > deadline:
                raise TimeoutError("请求停止，等待在途采样退出")
            if (
                not terminal_only
                and run.accepting
                and run.counts[0] >= 2
                and (not frames or run.counts[0] > frames[-1])
            ):
                if mark is None:
                    mark = call(api, "pin", note="WE1 实时核对")
                status = call(api, "poll")
                if status.get("frame") and status["state"] == "running":
                    frames.append(status["points"])
                    if stop:
                        call(api, "end")
                        break
            sleep(0.012)
    finally:
        run.close()
        with (folder / "trace.json").open("x", encoding="utf-8") as fp:
            json.dump(run.trace, fp, allow_nan=False)
    terminal = call(api, "poll")
    if run.error or getattr(run, "message", ""):
        raise ValueError(run.error or run.message)
    if not (
        (terminal_only or (frames and mark))
        and run.path == folder / started["record"]
        and run.trace.get("closed") is True
        and run.trace.get("exit_sequence") == "sent"
        and not device_gate.blocked(port)
        and all(x["complete"] for x in run.trace["steps"])
    ):
        raise ValueError("实收帧、退出、记录或端口释放未确认")
    checked = check_record(run.path, case, stop, mark)
    if terminal["points"] != checked["points"] or terminal["state"] != checked["state"]:
        raise ValueError("实时终态与重开不符")
    return dict(**checked, frames=frames, mark=mark, closed=True, exit_sent=True, lock_released=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--case", choices=tuple(CASES), required=True)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--port", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--we1-connected", action="store_true", required=True)
    args = parser.parse_args(argv)
    if (
        not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port)
        or not args.output.is_absolute()
        or args.output.exists()
    ):
        parser.error("须指定有效端口与未使用的绝对路径")
    args.output.mkdir()
    with (
        patch.object(sessions, "home", return_value=args.output),
        (args.output / "result.json").open("x", encoding="utf-8") as log,
    ):
        api = Api()
        try:
            result = measure(api, args.case, args.port, args.stop, args.output)
        except Exception as exc:
            result = dict(error=str(exc) or type(exc).__name__, blocked=device_gate.blocked(args.port))
        finally:
            api._shutdown()
        line = json.dumps(dict(case=args.case, stop=args.stop, **result), allow_nan=False)
        print(line, file=log)
        print(line)
        return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
