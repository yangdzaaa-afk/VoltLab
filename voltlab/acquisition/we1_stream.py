"""Transport for the fixed WE1 programs on an already configured lab PC."""

import json
import subprocess
from dataclasses import asdict
from queue import Empty, Queue
from threading import Thread
from time import monotonic

from voltlab import __version__

from . import we1_check
from .bench_stream import stdio
from .remote_stream import _pump

FORMAT = "voltlab.we1-stream/1"
# The largest output consists of the bounded raw words, command exchanges,
# calibration and the final drain. Stdout never accepts arbitrary raw commands.
LINE_LIMIT = 384 * 1024
GAP = 14


def _hello(port, config):
    return dict(
        event="hello",
        format=FORMAT,
        version=__version__,
        revision=we1_check.DRIVER_REVISION,
        port=port,
        config=config,
    )


def serve(port, config, *, control, emit):
    config = we1_check.selection(**config)
    if "profile" in config:
        raise ValueError("WE1 参数计划仅限本机 USB")
    trace = dict(opened=False)
    armed = False
    count = dict(point=0, monitor=0)

    def ready(firmware, ratio, calibration, spec):
        nonlocal armed
        if control.cancel():
            return False
        control.stage = "ready"
        emit("ready", firmware=firmware, ratio=ratio, calibration=calibration, spec=asdict(spec))
        armed = control.wait(control.arm)
        return armed

    def reading(channel, row):
        emit(channel, row=row)
        count[channel] += 1

    hello = _hello(port, config)
    hello.pop("event")
    emit("hello", **hello)
    error = ""
    stopped = False
    try:
        if control.wait(control.begin):
            we1_check.acquire(
                port,
                **config,
                we1_connected=True,
                trace=trace,
                cancel=control.cancel,
                on_ready=ready,
                on_point=lambda row: reading("point", row),
                on_monitor=lambda row: reading("monitor", row),
            )
            stopped = trace.get("series", {}).get("state") == "cancelled"
        else:
            stopped = True
            trace["closed"] = True
    except InterruptedError as exc:
        stopped = True
        if control.reason != "operator":
            error = str(exc)
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
        error = str(exc) or type(exc).__name__
    if control.reason not in ("", "operator"):
        error = error or "与主机的控制连接中断，已请求停止"
    if stopped and (
        control.reason != "operator"
        or trace.get("closed") is not True
        or (
            armed
            and trace.get("exit_sequence") != "sent"
            and trace.get("series", {}).get("state") != "cancelled"
        )
    ):
        error = error or "WE1 停止或串口关闭未确认"
    if not stopped and trace.get("series", {}).get("state") != "complete":
        error = error or "WE1 未收到正常结束条件"
    if error:
        trace["error"] = error
    emit("done", trace=trace, count=count, stopped=stopped and not error, reason=control.reason)
    return int(bool(error))


def stream(port, config):
    return stdio(serve, port, config)


def _unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("实验电脑 WE1 记录存在重复字段")
    return row


def _event(row):
    if row is None:
        raise IOError("与实验电脑的连接中断，未收到 WE1 退出结果")
    try:
        message = json.loads(row, object_pairs_hook=_unique)
        json.dumps(message, allow_nan=False)
    except (ValueError, RecursionError):
        raise ValueError("实验电脑返回的 WE1 数据格式异常") from None
    if type(message) is not dict or type(message.get("event")) is not str:
        raise ValueError("无法辨认实验电脑发来的 WE1 数据")
    return message


def _same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def receive(process, port, config, *, trace, on_ready, received, cancel):
    config = we1_check.selection(**config)
    limit = we1_check.MAX_STRIP + (500 if config["method"] == "PSA" else 0)
    inbox = Queue(maxsize=limit + 8)
    reader = Thread(
        target=_pump,
        args=(process.stdout, inbox, limit, LINE_LIMIT),
        kwargs=dict(strict=True),
        daemon=True,
    )
    reader.start()
    stage, stopped, finished = "hello", False, False
    problem = None
    deadline, heartbeat = monotonic() + 20, 0
    count = dict(point=0, monitor=0)

    def send(key):
        try:
            if process.stdin.write(key) != 1:
                raise BrokenPipeError
            process.stdin.flush()
        except OSError:
            raise IOError("无法向实验电脑发送 WE1 控制信号") from None

    try:
        while True:
            now = monotonic()
            if now > deadline:
                raise TimeoutError("实验电脑 WE1 响应超时，未确认退出")
            if not stopped:
                if cancel() or problem:
                    send(b"S")
                    stopped = True
                    deadline = now + GAP
                elif stage != "hello" and now >= heartbeat:
                    send(b"H")
                    heartbeat = now + 0.4
            try:
                row = inbox.get(timeout=0.04)
            except Empty:
                continue
            if row is None:
                error = "与实验电脑的连接中断，未收到 WE1 退出结果"
                raise IOError(f"{problem}。{error}" if problem else error) from problem
            try:
                m = _event(row)
                kind = m["event"]
                if kind == "done":
                    if stage == "hello" or m.keys() != {"event", "count", "trace", "reason", "stopped"}:
                        raise ValueError("实验电脑 WE1 结束事件无效")
                    result = m["trace"]
                    if type(result) is not dict or type(result.get("closed")) is not bool:
                        raise ValueError("实验电脑 WE1 串口关闭状态未确认")
                    trace.update(result)
                    finished = True
                    if problem:
                        raise problem
                    if not _same(m["count"], count) or type(m["stopped"]) is not bool:
                        raise ValueError("WE1 收点计数与最终报告不符")
                    if result.get("error"):
                        raise IOError(str(result["error"])[:300])
                    if not trace["closed"]:
                        raise IOError("实验电脑 WE1 串口关闭未确认")
                    if m["stopped"]:
                        if not (stopped and m["reason"] == "operator"):
                            raise IOError("WE1 意外停止")
                        trace["operator_stop"] = True
                    elif stage != "recording" or result.get("series", {}).get("state") != "complete":
                        raise IOError("WE1 未确认完整采集")
                    try:
                        if inbox.get(timeout=6) is not None or process.wait(timeout=3) != 0:
                            raise IOError("WE1 采集程序退出异常或有多余的采样数据")
                    except (Empty, subprocess.TimeoutExpired):
                        raise TimeoutError("实验电脑 WE1 采集程序未正常结束") from None
                    return
                if problem:
                    continue
                deadline = monotonic() + GAP
                if stage == "hello" and kind == "hello" and _same(m, _hello(port, config)):
                    stage = "opening"
                    if not stopped and not cancel():
                        send(b"B")
                        heartbeat = monotonic() + 0.4
                elif (
                    stage == "opening"
                    and kind == "ready"
                    and m.keys() == {"event", "firmware", "ratio", "calibration", "spec"}
                ):
                    if not stopped and not cancel():
                        if (
                            on_ready(m["firmware"], m["ratio"], m["calibration"], m["spec"])
                            and not cancel()
                        ):
                            trace["exit_sequence"] = "pending"
                            send(b"A")
                            stage = "recording"
                        elif not cancel():
                            raise IOError("本机记录未能就绪")
                elif stage == "recording" and kind in count and m.keys() == {"event", "row"}:
                    received(kind, m["row"])
                    count[kind] += 1
                else:
                    raise ValueError("实验电脑 WE1 版本、程序或采集事件顺序异常")
            except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
                if finished:
                    raise
                if problem is None:
                    problem = exc
    finally:
        if not finished and not stopped:
            try:
                send(b"S")
            except OSError:
                pass
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        reader.join(1)
