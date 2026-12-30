"""Local acceptance of one short editor design on the passive WE1 network.

Runs the desktop recorder on the USB host, without SSH, UI automation or a
vendor process. A fresh directory is mandatory. Never retry a failed run.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path
from time import monotonic, sleep

from voltlab.acquisition import device_gate, link660, trailer, we1_check
from voltlab.acquisition.we1_record import verify
from voltlab.experiments.we1_plan import resolve
from voltlab.workflow import sessions
from voltlab.workflow.we1_live import We1Stream


def design(method, reverse):
    if method not in ("CV", "LSV", "i-t", "CP") or type(reverse) is not bool:
        raise ValueError("请选择 WE1 短测方法及方向")
    if method == "CP":
        fields = dict(
            current="-.01",
            anodic=".01",
            el="-.05",
            eh=".05",
            dt=".02",
            segments="2",
            initial="a" if reverse else "c",
            cathTime=".5",
            anTime=".5",
            lowT="0",
            highT="0",
            switch="time",
            controlRange="shared",
            aux="off",
        )
    else:
        fields = dict(qt="0", sens="1e-4", aux="off")
        if method == "i-t":
            fields.update(
                ei="-.005" if reverse else ".005", dt=".02", duration="2", scales="1", charge=""
            )
        else:
            fields.update(si="1", v="20", auto="off")
            if method == "CV":
                fields.update(ei="0", el="-.01", eh=".01", cl="2", pn="n" if reverse else "p", endE="")
            else:
                fields.update(ei=".01" if reverse else "-.01", ef="-.01" if reverse else ".01")
    return dict(
        version=2,
        name="WE1 " + ("reverse" if reverse else "forward"),
        tech=method.lower().replace("-", ""),
        fields=fields,
        ref={},
        basis="raw",
        area="",
    )


def measure(port, row, config, folder, *, stop):
    run = We1Stream(
        port=port,
        confirmed=True,
        config=config,
        design=row,
        folder=folder,
        settings=dict(mode="raw", recipe=[]),
    )
    frames, mark = [], None
    deadline = monotonic() + 25
    run.start()
    try:
        while run.thread.is_alive():
            if monotonic() > deadline:
                raise TimeoutError("WE1 采集超时，已要求停止")
            if run.counts[0] >= 2 and run.accepting:
                items, live, _, settings = run.view()
                if items and live["state"] == "running" and live["points"] < run.total:
                    if not frames or frames[-1] != live["points"]:
                        frames.append(live["points"])
                    if not mark:
                        mark = run.change(settings, "WE1 采集中核对")
                        if stop:
                            run.request_stop()
            sleep(0.01)
    finally:
        run.close()
    if run.state != ("stopped" if stop else "complete") or run.error:
        raise ValueError(run.error or f"意外采集状态 {run.state}")
    items, settings, state = sessions.load(run.path)
    name, (kind, x, y, _) = items[0]
    trace = name.metadata["WE1 原始记录"]
    if (
        state != run.state
        or trace["design"] != row
        or name.metadata["实验方案"] != row
        or not run.receipt["closed"]
        or not run.receipt["exitSent"]
        or settings["basis"] != "original"
        or trace["configuration"] != we1_check.configuration(config)
        or device_gate.blocked(port)
        or not frames
        or not mark
    ):
        raise ValueError("实收帧、接线计划、退出、端口释放或记录核对失败")
    prefix, _, label = sessions.load(run.path, mark, cut=True)
    _, px, py, _ = prefix[0][1]
    if (
        label != "bookmark"
        or not 2 <= len(px) <= len(x)
        or px.tolist() != x[: len(px)].tolist()
        or py.tolist() != y[: len(px)].tolist()
    ):
        raise ValueError("实时分析标记与重开原始前缀不一致")
    if stop:
        termination = trailer.inspect(trace["stop"])
        if (
            not trace.get("operator_stop")
            or not 2 <= len(x) < run.total
            or trace["stop"]["sent"] != 2
            or termination.excess
            or termination.missing
        ):
            raise ValueError("提前停止缺少完整证据，需复核")
    else:
        verify(trace)
    return dict(
        file=run.path.name,
        sha256=hashlib.sha256(run.path.read_bytes()).hexdigest(),
        state=state,
        kind=kind,
        points=len(x),
        planned=run.total,
        frames=frames,
        marked=len(px),
        x_first=float(x[0]),
        x_last=float(x[-1]),
        minimum=float(min(y)),
        maximum=float(max(y)),
        stop_bytes=trace["stop"]["sent"],
        exit_sent=True,
        closed=True,
        lock_released=True,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--method", choices=("CV", "LSV", "i-t", "CP"), required=True)
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--port", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--we1-connected", action="store_true", required=True)
    args = parser.parse_args(argv)
    row = design(args.method, args.reverse)
    config, review = resolve(row)
    if not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port) or args.output.exists():
        parser.error("须指定有效的本机端口和未使用的证据目录")
    if link660.candidates() != [args.port] or device_gate.blocked(args.port):
        raise ValueError("本机工作站不唯一或仍在占用")
    link660.require_idle()
    args.output.mkdir()
    with (args.output / "result.jsonl").open("x", encoding="utf-8") as log:

        def emit(**event):
            line = json.dumps(event, allow_nan=False)
            print(line, file=log, flush=True)
            print(line, flush=True)

        emit(event="start", plan=review, stop=args.stop)
        try:
            result = measure(args.port, row, config, args.output, stop=args.stop)
        except Exception as exc:
            emit(event="failure", error=str(exc), blocked=device_gate.blocked(args.port))
            return 1
        emit(event="verified", **result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
