"""Run the editable methods in order using generated inputs only.

Only a fresh, validated design can create a source. The durable sequence stores the
plan, channel layout and selected analysis, never paths to executable inputs.
"""

from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from voltlab.desktop.controllers import capture, frame_sequence, trials
from voltlab.experiments.station import validate, wait_before
from voltlab.workflow import coulometry, fourier, pulse_review, sequence_plan, worklist
from voltlab.workflow.incoming import can_find_peaks
from voltlab.workflow.streaming import Stream

FAMILIES = {
    "sweeps": "cv lsv scv tafel dpv npv dnpv swv acv shacv",
    "pulses": "dpa ddpa tpa ipad",
    "impedance": "eis impt impe",
    "timed": "it be ocp ecn",
    "phases": "cp psa",
    "stages": "ca cc step ssf",
    "drive": "istep cpcr",
    "modulation": "ftacv hmv",
}
SOURCES = {tech: key for key, names in FAMILIES.items() for tech in names.split()}


def _source(row):
    tech = row.get("tech")
    if tech not in SOURCES:
        raise ValueError("本项没有可用的参数试读")
    return trials.create(SOURCES[tech], row)


def _modes(source):
    name, data = source.items[0]
    tech = source.design["tech"]
    choices = ["raw"]
    if pulse := pulse_review.available(name, data[0]):
        choices.insert(0, pulse)
    elif fourier.available((name, data)):
        choices.insert(0, "fourier")
    elif data[0] == "Z":
        choices.extend(("bode", "phase", "negative"))
    elif getattr(source, "phased", False):
        return choices  # Phase changes may also change the units.
    elif SOURCES[tech] == "sweeps" and can_find_peaks(source.items[0]) and source.planned >= 16:
        choices.insert(1 if tech in ("tafel", "npv") else 0, "autopeak")
    elif source.method in ("i-t", "CA", "STEP"):
        choices.extend(coulometry.modes(source.method, data[0]))
    return choices


def _step(group, index, total, row, options):
    source = _source(row)
    choices = _modes(source)
    tags = dict(
        sample=source.design["name"],
        batch=dict(key=group["key"], title=group["title"], trial=True, step=index + 1, total=total),
    )
    request = dict(
        channel=0,
        seconds=0,
        mode=choices[0],
        ftView="all",
        followPhase=getattr(source, "phased", False),
        options=options,
    )
    run = capture.stream(source, request, tags=tags)
    return dict(
        sample=tags["sample"],
        plan=source.design,
        source="模拟信号 · " + source.method,
        type=source.method,
        kind=source.items[0][1][0],
        count=source.planned,
        channels=len(source.items),
        lengths=list(source.lengths) if run.phased else [source.planned] * len(source.items),
        labels=[name.metadata.get("通道") or f"通道 {j + 1}" for j, (name, _) in enumerate(source.items)],
        choices=choices,
        digest="",
        settings=run.settings,
        warnings=[],
        state="pending",
        file="",
        check=None,
    )


def review(api, p):
    capture._idle(api)
    batch = api._batch
    batch.ensure_idle()
    if (
        batch.group
        and batch.group.get("transport") == frame_sequence.MODE
        and batch.group["state"] == "ready"
    ):
        batch.group = None  # A failed replacement must not leave a stale review executable.
    if not isinstance(p, dict) or p.keys() - {"parent", "rows", "title", "options", "transport"}:
        raise ValueError("序列核对不接受端口或其他执行参数")
    if "transport" in p and p["transport"] != frame_sequence.MODE:
        raise ValueError("此序列不支持真实 USB 端口")
    previous = worklist.load(p["parent"]) if p.get("parent") else None
    if previous:
        if not previous.get("trial"):
            raise ValueError("请从配对回放继续已导入的数据")
        rows = [s["plan"] for s in previous["steps"]]
        title = previous["title"]
    else:
        rows = p.get("rows")
        title = p.get("title")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("请先编排 1 至 500 项实验")
    group = worklist.new_group(title)
    group["trial"] = True
    transport = previous.get("transport") if previous else p.get("transport")
    if (previous and "transport" in p and transport != p["transport"]) or transport not in (
        None,
        frame_sequence.MODE,
    ):
        raise ValueError("序列来源已变化，不能切换驱动")
    if transport:
        if len(rows) > sequence_plan.MAX_STEPS:
            raise ValueError(f"采集帧序列最多 {sequence_plan.MAX_STEPS} 项")
        group["transport"] = transport
    if previous:
        group["parent"] = previous["key"]
    errors = []
    for i, row in enumerate(rows):
        try:
            old = previous["steps"][i] if previous else None
            if old and old["state"] == "complete":
                worklist.prior(previous, old)
                old.setdefault("origin", previous["key"])
                group["steps"].append(old)
                continue
            validate([row])
            if row.get("delayBeforeS"):
                raise ValueError("宏延时仅在本机测量序列计时，离线试读不会跳过延时执行")
            options = old["settings"] if old else p.get("options", {})
            builder = frame_sequence.prepare if transport else _step
            step = builder(group, i, len(rows), row, options)
            if old:
                old_mode = old["settings"]["mode"]
                if old_mode in step["choices"]:
                    step["settings"]["mode"] = old_mode
            group["steps"].append(step)
        except (ValueError, ArithmeticError, KeyError, TypeError, IndexError, OSError) as exc:
            errors.append(dict(index=i, message=str(exc)))
    if errors:
        return dict(errors=errors)
    if all(s["state"] == "complete" for s in group["steps"]):
        raise ValueError("此序列已完成，全部记录可以直接打开")
    if transport:
        sequence_plan.budget(group["steps"])
    return batch.accept(group)


def confirm(batch, p):
    group = batch.expect(p["key"])
    modes = p.get("modes")
    if (
        not group.get("trial")
        or group["state"] != "ready"
        or not isinstance(modes, list)
        or len(modes) != len(group["steps"])
    ):
        raise ValueError("请重新核对试读序列")
    title = str(p.get("title", group["title"])).strip()
    if not title or len(title) > 160:
        raise ValueError("请输入不超过 160 个字的组名")
    for s, mode in zip(group["steps"], modes, strict=True):
        if s["state"] == "pending" and mode not in s["choices"]:
            raise ValueError(s["sample"] + " 不支持所选分析")
    group["title"] = title
    for s, mode in zip(group["steps"], modes, strict=True):
        if s["state"] == "pending":
            s["settings"]["batch"]["title"] = title
            s["settings"]["mode"] = mode
    batch.start(p)


def _waiting_gate(group, step, position, ack):
    """No trial is started until this exact pending row is explicitly confirmed.

    The persisted gate contains a random token unique to this group and row.
    A resume creates a new group, so even identical row text cannot reuse it.
    """
    note = wait_before(step["plan"])
    gate = group.get("waitingGate")
    if ack is not None:
        if (
            not note
            or gate is None
            or not isinstance(ack, dict)
            or set(ack) != {"index", "token"}
            or type(ack["index"]) is not int
            or ack["index"] != position
            or gate["key"] != group["key"]
            or gate["index"] != position
            or gate["instruction"] != note
            or gate["sample"] != step["sample"]
            or ack["token"] != gate["token"]
        ):
            raise ValueError("人工等待确认已过期或不属于当前步骤，请重新核对")
        # Persist consumption before allocating a new source, so this token
        # can't be replayed even if subsequent source preparation fails.
        previous = step.get("waitConfirmed")
        step["waitConfirmed"] = dict(
            key=group["key"],
            index=position,
            instruction=note,
            time=datetime.now().isoformat(timespec="seconds"),
        )
        del group["waitingGate"]
        try:
            worklist.save(group)
        except Exception:
            group["waitingGate"] = gate
            if previous is None:
                step.pop("waitConfirmed", None)
            else:
                step["waitConfirmed"] = previous
            raise
        return None

    if not note:
        if gate is not None:
            raise ValueError("人工等待状态与当前步骤不一致，请重新核对")
        return None
    if gate is None:
        gate = dict(
            key=group["key"],
            index=position,
            token=uuid4().hex,
            instruction=note,
            sample=step["sample"],
        )
        group["waitingGate"] = gate
        try:
            worklist.save(group)
        except Exception:
            del group["waitingGate"]
            raise
    elif (
        gate["key"] != group["key"]
        or gate["index"] != position
        or gate["instruction"] != note
        or gate["sample"] != step["sample"]
    ):
        raise ValueError("人工等待状态与当前步骤不一致，请重新核对")
    return dict(index=position, waiting=gate.copy())


def begin(api, p):
    capture._idle(api)
    batch = api._batch
    group = batch.expect(p["key"])
    if not group.get("trial") or group["state"] != "running" or batch.current is not None:
        raise ValueError("当前不能开始下一项试读")
    if not 0 <= batch.position < len(group["steps"]):
        raise ValueError("序列没有待开始的试读")
    step = group["steps"][batch.position]
    if step["state"] != "pending":
        raise ValueError("当前试读已变化，请重新核对")
    framed = group.get("transport") == frame_sequence.MODE
    if framed and p.keys() - {"key", "seconds", "waitAck"}:
        raise ValueError("内存帧序列不接受端口、设备确认或临时替换程序")
    if (waiting := _waiting_gate(group, step, batch.position, p.get("waitAck"))) is not None:
        return waiting
    if framed:
        run = None
        try:
            run = frame_sequence.FrameRun(step, p["seconds"])
            return _attach(api, batch, group, step, run, framed=True)
        except Exception as exc:
            # No retry/advance, even from an API caller that never receives the UI error.
            if run is not None and run.thread.ident is not None:
                run.close()
            group["state"] = "stopped"
            step.update(state="error", error=str(exc) or "本项未能开始")
            worklist.save(group)
            raise
    source = _source(step["plan"])
    settings = deepcopy(step["settings"])
    if (
        source.origin != "synthetic"
        or source.planned != step["count"]
        or len(source.items) != step["channels"]
        or settings["mode"] not in _modes(source)
    ):
        raise ValueError("试读条件已变化，请重新核对序列")
    run = Stream(source, settings, seconds=p["seconds"], follow_phase=getattr(source, "phased", False))
    return _attach(api, batch, group, step, run)


def _attach(api, batch, group, step, run, *, framed=False):
    step.update(file=run.path.name, state="recording")
    batch.current, batch.run = step, run
    worklist.save(group)
    reply = capture._start_record(api, run)
    if framed:
        api._capture.instrument = False  # published library items belong to the offline source
    return dict(index=batch.position, **reply)
