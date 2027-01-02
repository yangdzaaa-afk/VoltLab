"""Bounded LOCAL device sequence. No durable authorization, automatic retries or remote fallback."""

from copy import deepcopy
from time import monotonic_ns
from uuid import uuid4
from weakref import ref

from voltlab.acquisition.sample_route import LocalBinding
from voltlab.desktop.controllers import capture, planned_capture, trial_batch
from voltlab.experiments import sample_route
from voltlab.experiments.methods import CODES
from voltlab.experiments.station import delay_before, wait_before
from voltlab.workflow import sequence_plan, sequence_receipt, worklist

INTERNAL, EXTERNAL = "internal-resistor-only", "external-we1-only"
SAMPLE = sample_route.SCOPE
METHODS = {
    SAMPLE: sample_route.METHODS_SUPPORTED,
    INTERNAL: frozenset(("it", "cv", "lsv", "eis")),
    EXTERNAL: frozenset(("it", "cv", "lsv", "cp", "be", "eis", "impt")),
}
_owner = None


def owner():
    return _owner() if _owner else None


def interlock(api, cmd):
    active = owner()
    if (
        active is not None
        and active is not api
        and cmd in capture.DEVICE_COMMANDS | {"deviceQueueConfirm", "instrumentInfo", "ports"}
    ):
        raise ValueError("另一采集窗口占用连续测量序列；未操作端口")
    if (
        api._batch.group
        and api._batch.group.get("deviceQueue")
        and api._batch.group["state"] in ("ready", "running")
        and cmd in {"batchConfirm", "batchNext", "batchFinish", "batchStop", "trialNext"}
    ):
        raise ValueError("连续测量序列只接受本次冻结的确认与单段操作")


def release(api):
    global _owner
    if owner() is api:
        _owner = None
    api._capture.sequence_slot = None
    api._batch.queue_authority = None


def stop_state(api, why):
    g = api._batch.group
    g["state"] = "stopped"
    g["stopReason"] = str(why)
    g.pop("waitingGate", None)
    try:
        worklist.save(g)
    finally:
        release(api)


def _phase_stop_note(method, trace):
    series = trace.get("series", {})
    if method == "BE" and series.get("phase") == "pre" and not series.get("main_started"):
        return f"预电解 {series['pre_received']} 点 · 正式电解未启动"
    if method == "PSA" and not series.get("launched") and series.get("deposited"):
        return f"沉积 {series['deposited']} 点 · 溶出未启动"
    return ""


def _settle_step(b, g, s):
    """Read the durable receipt after join. Never issue another command here."""
    if s["scope"] == SAMPLE and getattr(b.run, "quiet_stopped", False):
        # No acquisition command was sent. There is a diagnostic, not a
        # measurement database. Never count this step or open the next one.
        s.update(state="stopped", file="", points=0, note="静置已停止，正式采集未启动")
        return False
    if s["scope"] == SAMPLE and getattr(b.run, "empty_adc_stopped", False):
        note = _phase_stop_note(s["type"], b.run.trace)
        s.update(state="stopped", file="", points=0, note=note or "已停止，未收到完整采样点")
        return False
    if s["scope"] == SAMPLE and getattr(b.run, "empty_sweep_stopped", False):
        s.update(state="stopped", file="", points=0, note="扫频已停止，未收到完整频点")
        return False
    try:
        items, _, state = sequence_receipt.inspect(g, s, worklist.record_path(s))
        points = (
            sum(len(data[1]) for _, data in items)
            if s["scope"] == SAMPLE and s["type"] in ("CP", "PSA")
            else len(items[-1][1][1])
            if s["scope"] == SAMPLE and s["type"] == "BE"
            else len(items[0][1][1])
        )
        if state == "incomplete" and b.run.state == "error":
            # BE guard expiry or loss may save genuine complete words while
            # the procedure itself did not finish. Preserve access to that
            # prefix without classifying it as a completed step.
            s.update(state=state, points=points, error=b.run.error or "采集未达正常截止")
            return False
        else:
            if state != b.run.state or b.run.error or (state == "complete" and getattr(b.run, "message", "")):
                raise ValueError("采集终态与原始文件不一致")
            note = getattr(b.run, "message", "") or ""
            if s["scope"] == SAMPLE and state == "stopped" and s["type"] in ("BE", "PSA"):
                note = _phase_stop_note(s["type"], items[0][0].metadata["样品采集核查"]) or note
            s.update(state=state, points=points, note=note)
            return state == "complete"
    except Exception as exc:
        s.update(state="error", error=b.run.error or str(exc))
        return False


def closed_window(api):
    # Called after normal device shutdown/join. A crash never starts a queued item;
    # recovery only reads stored records into a NEW review in a new window.
    if owner() is api:
        batch = api._batch
        step, run = batch.current, batch.run
        if step and step["state"] == "recording":
            if run is not None and run is api._session and not run.thread.is_alive():
                _settle_step(batch, batch.group, step)
            else:
                step.update(state="error", error="关闭时未能核对当前记录")
            batch.run = batch.current = None
        stop_state(api, "采集窗口关闭；请重新核对未完成项")


def clear_tokens(api):
    api._capture.plan_offer = None
    api._capture.we1_review = None


def _budget_points(offer):
    """Fixed points or a bounded read/window budget, never a guessed endpoint count."""
    program = offer["program"]
    if offer["scope"] == SAMPLE:
        # Each stream is independently sized by the vendor ADC compiler.
        return program["points"]
    if offer["row"]["tech"] == "be":
        from voltlab.desktop.controllers.planned_capture_targets import operational
        from voltlab.experiments import we1_plan

        _, local = we1_plan.resolve(operational(offer["row"]))
        if (offer["scope"] != EXTERNAL or program.get("points") is not None
                or program.get("we1", {}).get("method") != "BE"
                or any(data.get(key) != local.get(key)
                       for data in (program,offer)
                       for key in ("ending","endpointGuardPoints","endpointGuardSeconds","preElectrolysis"))):
            raise ValueError("BE 必须有已核对的可变截止与保护范围")
        return local["endpointGuardPoints"]
    if offer["row"]["tech"] == "impt":
        from voltlab.acquisition.checks import fft_clock, impt_clock

        config = program.get("externalImpedance", {})
        windows, elapsed = impt_clock.bounds(config.get("spacing_ms"), config.get("duration_ms"))
        if (offer["scope"] != EXTERNAL or program.get("points") is not None
                or program.get("we1", {}).get("method") != "IMPT"
                or config.get("method") != "IMPT" or not fft_clock.supported(config.get("frequency"))
                or program.get("ending") != "native-timed-window"
                or program.get("endpointGuardPoints") != windows
                or program.get("endpointGuardSeconds") != elapsed / 1000
                or program.get("spacingSeconds") != config["spacing_ms"] / 1000
                or program.get("durationSeconds") != config["duration_ms"] / 1000
                or any(offer.get(k) != program[k] for k in ("ending", "endpointGuardPoints",
                    "endpointGuardSeconds", "spacingSeconds", "durationSeconds", "nominalPoints"))):
            raise ValueError("IMPT 必须核对原厂定时、存点间隔及窗口保护范围")
        return windows  # maximum attempted complete windows, not plotted points
    if offer["row"]["tech"] == "it" and (
        program.get("ending") == "host-it-charge-or-time" or offer.get("ending") == "host-it-charge-or-time"
    ):
        from voltlab.acquisition.checks import it_endpoint

        n, duration, charge, interval = (program.get(k) for k in
            ("maximumSamples", "maximumDurationS", "chargeLimitC", "interval"))
        if (
            offer["scope"] != EXTERNAL or program.get("points") is not None
            or program.get("we1", {}).get("method") != "i-t"
            or program.get("ending") != "host-it-charge-or-time"
            or type(n) is not int or not 2 <= n <= it_endpoint.MAX_COUNT
            or not it_endpoint.valid_interval(interval)
            or type(duration) not in (int, float) or duration != interval * n
            or not 0 < duration <= it_endpoint.MAX_DURATION_MS / 1000
            or type(charge) not in (int, float) or not 0 < charge <= it_endpoint.LIMIT_CHARGE_PC / it_endpoint.CHARGE_SCALE
            or any(offer.get(k) != program[k] for k in ("ending", "maximumSamples", "maximumDurationS", "chargeLimitC"))
            or charge != float(offer["raw"]["charge"])
        ):
            raise ValueError("i-t 必须核对累计电量、最长采样时长及点数")
        return n  # planned upper bound, not a required actual endpoint count
    points = program.get("points")
    if type(points) is not int or not 2 <= points <= sequence_plan.MAX_POINTS:
        raise ValueError("未核实目标台架或点数")
    if offer["row"]["tech"] == "eis":
        grid = offer.get("frequencyHz")
        synth = offer.get("synthesizedHz")
        if (not isinstance(grid, list) or not isinstance(synth, list)
                or len(grid) != points or len(synth) != points):
            raise ValueError("EIS 必须显式核对实际原厂频率格")
    return points


def compile_step(api, row, scope, *, group=None):
    row = deepcopy(row)
    if (
        not isinstance(row, dict)
        or not isinstance(scope, str) or scope not in METHODS
        or not isinstance(row.get("tech"), str) or row["tech"] not in METHODS[scope]
    ):
        if scope == SAMPLE:
            names = "、".join(CODES.get(key, key.upper()) for key in sorted(METHODS[SAMPLE]))
            raise ValueError(f"该方法尚未接入样品序列。已接入的方法有 {names}")
        raise ValueError(
            "连续台架仅支持核对后的外接 WE1 CV/LSV/i–t/CP/BE/EIS/IMPT 或内阻 CV/LSV/i–t/EIS；不替代执行"
        )
    if scope == SAMPLE and type(api._capture.sample_binding) is not LocalBinding:
        raise ValueError("样品序列需要本机 USB 接线和保护设置")
    wait_before(row)
    row.pop("waitBefore", None)
    offer = planned_capture.review(
        api, "instrumentPlanReview", {"row": row, "scope": scope}, queue_owner=group
    )
    t = offer.pop("token")
    if offer["scope"] != scope:
        raise ValueError("未核实目标台架")
    if offer.get("nativeCP", {}).get("switch") == "potential":
        raise ValueError("电位优先 CP 须单项运行，连续换向尚未实测")
    if offer.get("nativeCP", {}).get("holdPoints"):
        raise ValueError("含保持电流的独立双通道记录仅支持单项采集")
    if "loadLimits" in offer:
        raise ValueError("WE1 扩展量程须单项运行，连续切换前需核实模拟池残余电压")
    if offer.get("nativeScan", {}).get("fullLegPoints") == 40:
        raise ValueError("±20 mV 无源台架资格检查须单项进行，尚未核对连续队列")
    _budget_points(offer)
    return t, offer


def review(api, p):
    b = api._batch
    capture._idle(api)
    b.ensure_idle()
    clear_tokens(api)
    b.queue_authority = None
    if b.group and b.group.get("deviceQueue"):
        b.group = None
    if api._retired or api._history_of is not None or api._capture.pending or not isinstance(p, dict):
        raise ValueError("请在空闲采集窗口使用")
    if p.keys() == {"parent"}:
        old = worklist.load(p["parent"])
        if not old.get("deviceQueue"):
            raise ValueError("不是同一类设备序列")
        if old.get("recoveryBlocked"):
            raise ValueError("此序列有无法核对的样品记录，不能续做。如需重新测量，请另建实验")
        port = old["port"]
        title = old["title"]
        specs = [dict(row=s["plan"], scope=s["scope"]) for s in old["steps"]]
    elif p.keys() == {"title", "samples"}:
        binding = api._capture.sample_binding
        if type(binding) is not LocalBinding or not isinstance(p["samples"], list):
            raise ValueError("请在样品测量中设置接线与保护，再核对序列")
        port = binding.profile.port
        title = p["title"]
        specs = [dict(row=row, scope=SAMPLE) for row in p["samples"]]
        old = None
    elif p.keys() == {"port", "title", "steps"}:
        port = p["port"]
        title = p["title"]
        specs = p["steps"]
        old = None
    else:
        raise ValueError("只接受本机端口、完整步骤与接线")
    if (
        not isinstance(port, str)
        or not port.startswith("COM")
        or not port[3:].isascii()
        or not port[3:].isdigit()
        or not 1 <= len(port[3:]) <= 4
    ):
        raise ValueError("请选择有效本机 COM 端口")
    if not isinstance(specs, list) or not 1 <= len(specs) <= sequence_plan.MAX_STEPS:
        raise ValueError(f"请选择 1 至 {sequence_plan.MAX_STEPS} 项实验")
    samples = any(isinstance(s, dict) and s.get("scope") == SAMPLE for s in specs)
    if samples and not all(isinstance(s, dict) and s.get("scope") == SAMPLE for s in specs):
        raise ValueError("样品与台架不能混在同一序列中")
    g = worklist.new_group(title)
    g.update(deviceQueue=True, port=port)
    if old:
        g["parent"] = old["key"]
    try:
        for i, s in enumerate(specs):
            if type(s) is not dict or s.keys() != {"row", "scope"}:
                raise ValueError("请逐项明确指定方案及接线")
            if old and old["steps"][i]["state"] == "complete":
                step = deepcopy(old["steps"][i])
                _, _, state = sequence_receipt.inspect(old, step, worklist.record_path(step))
                if state != "complete":
                    raise ValueError("已复核的原始记录状态发生变化，请重新打开序列")
                step.setdefault("origin", old["key"])
                g["steps"].append(step)
                continue
            row = deepcopy(s["row"])
            scope = s["scope"]
            if not isinstance(row, dict):
                raise ValueError("需要完整的实验方案")
            # Store the delay on the sequence step only. A recovery starts
            # the full delay again, never a saved deadline or old token.
            seconds = delay_before(old["steps"][i] if old else row)
            row.pop("delayBeforeS", None)
            _, f = compile_step(api, row, scope)
            prog = f["program"]
            if samples:
                method = prog["method"]
                if prog["sampleEnvelope"]["devicePort"] != port:
                    raise ValueError("样品序列端口与已核对的本机 USB 不符")
            else:
                method = (prog.get("internal") or prog["we1"])["method"]
            step = dict(
                ordinal=i,
                delayBeforeS=seconds,
                plan=row,
                frozen=f,
                scope=scope,
                count=_budget_points(f),
                source=port + " · " + scope,
                type=method,
                kind="U"
                if method == "ECN" and prog.get("noiseSignal") == "U"
                else "t"
                if method in ("i-t", "BE", "CA", "STEP", "DPA", "DDPA", "ECN")
                or method == "TPA"
                and not f["program"].get("incrementMV")
                else "C"
                if method == "CC"
                else "V"
                if method in ("CP", "CPCR", "ISTEP", "OCPT", "PSA")
                else "Z"
                if method == "IMP"
                else "ZT"
                if method == "IMPT"
                else "ZE"
                if method == "IMPE"
                else "E",
                sample=row["name"],
                settings={"mode": "raw"},
                warnings=[],
                file="",
                state="pending",
            )
            g["steps"].append(step)
        if samples:
            # A recovered run must not attach a former record to new leads or limits.
            envelopes = [s["frozen"]["program"]["sampleEnvelope"] for s in g["steps"]]
            if any(e != envelopes[0] for e in envelopes):
                raise ValueError("样品序列的接线、设备或保护条件已变化，请另建序列")
        else:
            # The worklist shows the main-stage guard. Both streams use space.
            sequence_plan.budget(
                [
                    {"count": s["count"] + s["frozen"].get("preElectrolysis", {}).get("points", 0)}
                    for s in g["steps"]
                ]
            )
        if all(s["state"] == "complete" for s in g["steps"]):
            raise ValueError("所有步骤已有核对完成的记录，无须再启动")
        b.accept(g)
        return dict(
            key=g["key"],
            port=port,
            parent=g.get("parent"),
            steps=[
                dict(
                    index=i,
                    scope=s["scope"],
                    state=s["state"],
                    wait=wait_before(s["plan"]),
                    delayBeforeS=delay_before(s),
                    plan=deepcopy(s["frozen"]),
                )
                for i, s in enumerate(g["steps"])
            ],
        )
    finally:
        clear_tokens(api)


def _auth(api, p):
    b = api._batch
    if (
        not isinstance(p, dict)
        or not (g := b.expect(p.get("key"))).get("deviceQueue")
        or g["state"] != "running"
        or owner() is not api
    ):
        raise ValueError("此窗口没有运行中的测量序列")
    a = b.queue_authority
    if (
        not a
        or p.get("permit") != a["permit"]
        or p.get("index") != b.position
        or type(p.get("index")) is not int
    ):
        raise ValueError("单段授权已过期或不是当前步骤")
    return b, g, a


def confirm(api, p):
    global _owner
    b = api._batch
    g = b.expect(p.get("key") if isinstance(p, dict) else None)
    capture._idle(api)
    timed = g.get("deviceQueue") and any(
        s["state"] == "pending" and s.get("frozen", {}).get("ending") == "native-timed-window"
        for s in g["steps"]
    )
    charge = g.get("deviceQueue") and any(
        s["state"] == "pending" and s.get("frozen", {}).get("ending") == "host-it-charge-or-time"
        for s in g["steps"]
    )
    potential = g.get("deviceQueue") and any(
        s["state"] == "pending" and s.get("frozen", {}).get("ending") == "cp-potential"
        for s in g["steps"]
    )
    fields = {"key", "port", "firstScope", "confirmed", "recoveryConfirmed"}
    if potential:
        fields.add("acceptPotentialEndpoint")
    if charge:
        fields.add("acceptChargeEndpoint")
    if timed:
        fields.add("acceptTimedEndpoint")
    if (
        not g.get("deviceQueue")
        or g["state"] != "ready"
        or p.keys() != fields
        or timed
        and p.get("acceptTimedEndpoint") is not True
        or charge
        and p.get("acceptChargeEndpoint") is not True
        or potential
        and p.get("acceptPotentialEndpoint") is not True
        or p["confirmed"] is not True
        or p["recoveryConfirmed"] is not bool(g.get("parent"))
        or p["port"] != g["port"]
        or p["firstScope"] != g["steps"][b.position]["scope"]
        or api._history_of is not None
        or api._retired
        or api._capture.pending
        or owner() is not None
    ):
        raise ValueError("请重新确认全部步骤、本机端口、首项实际接线和未完成项；尚未启动")
    if capture.device_gate.blocked(g["port"]):
        raise ValueError(capture.device_gate.BLOCKED)
    delays = tuple(delay_before(step) for step in g["steps"])
    b.start({"key": g["key"]})
    _owner = ref(api)
    b.queue_authority = dict(
        permit=uuid4().hex,
        delays=delays,
        scope=p["firstScope"],
        timedAccepted=bool(timed),
        chargeAccepted=bool(charge),
        potentialAccepted=bool(potential),
    )
    return dict(key=g["key"], index=b.position, permit=b.queue_authority["permit"])


def _countdown(api, authority):
    # Only the active window can renew this short lease. Sleep, stalled UI
    # or a lost bridge must never turn an old countdown into a launch.
    timer = authority["timer"]
    now = monotonic_ns()
    if not 0 <= now - timer["last"] <= 5_000_000_000:
        stop_state(api, "倒计时中断，请重新审核序列")
        raise ValueError("倒计时中断，序列已停止")
    timer["last"] = now
    left = max(0, timer["until"] - now)
    if left:
        return {"remainingMs": (left + 999_999) // 1_000_000}
    if "token" not in timer:
        timer["token"] = uuid4().hex
    return {"remainingMs": 0, "token": timer["token"]}


def advance(api, p):
    b, g, a = _auth(api, p)
    if (
        p.keys() - {"key", "index", "permit", "delayAck", "waitAck", "port", "scope", "confirmed"}
        or api._capture.pending
        or b.current
    ):
        raise ValueError("当前步骤仍在运行或已有保存动作")
    s = g["steps"][b.position]
    if s["state"] != "pending":
        raise ValueError("本项不是待启动状态")
    seconds = a["delays"][b.position]
    if seconds != delay_before(s) or api._retired or api._history_of is not None:
        stop_state(api, "窗口或延时已变化，未启动")
        raise ValueError("窗口或延时已变化，未启动")
    if seconds and a.get("elapsed") != b.position:
        if p.keys() == {"key", "index", "permit"}:
            if "timer" not in a:
                now = monotonic_ns()
                a["timer"] = dict(last=now, until=now + seconds * 1_000_000_000)
            return dict(countdown=_countdown(api, a))
        if p.keys() != {"key", "index", "permit", "delayAck"} or "timer" not in a:
            raise ValueError("须先完成本项倒计时")
        countdown = _countdown(api, a)
        if countdown["remainingMs"] or p["delayAck"] != countdown["token"]:
            raise ValueError("倒计时未完成或确认已失效")
        a.pop("timer")
        a["elapsed"] = b.position
        p = {k: v for k, v in p.items() if k != "delayAck"}
    elif "delayAck" in p:
        raise ValueError("本项不接受过期的延时确认")
    switched = s["scope"] != a["scope"]
    note = wait_before(s["plan"])
    if switched or note:
        # Reuse the existing durable, group+row+token gate, normalized solely as gate metadata.
        instructions = note or "核对本项接线并明确重新确认"
        gated = dict(s, plan=dict(s["plan"], waitBefore=instructions))
        if "waitAck" in p and (
            p.get("confirmed") is not True or p.get("scope") != s["scope"] or p.get("port") != g["port"]
        ):
            raise ValueError("请核对本项实际接线和原端口，不自动认可换线")
        waiting = trial_batch._waiting_gate(g, gated, b.position, p.get("waitAck"))
        if waiting:
            return dict(**waiting, port=g["port"], scope=s["scope"], changedFixture=switched)
        s["waitConfirmed"] = dict(gated["waitConfirmed"], port=g["port"], scope=s["scope"])
        try:
            worklist.save(g)
        except Exception:
            g["state"] = "stopped"
            release(api)
            raise
        a["scope"] = s["scope"]
    elif p.keys() != {"key", "index", "permit"}:
        raise ValueError("本项不接收重复等待确认")
    # Dispatch the real common review and start exactly once. No caller-supplied
    # program, inner token, fixture fallback, global 'confirmed' flag or port mutation.
    try:
        capture._idle(api)
        token, f = compile_step(api, s["plan"], s["scope"], group=g)
        if f.get("ending") == "native-timed-window" and a.get("timedAccepted") is not True:
            raise ValueError("未单独确认 IMPT 原厂定时，未启动")
        if f.get("ending") == "cp-potential" and a.get("potentialAccepted") is not True:
            raise ValueError("本次未核对 CP 电位换向条件，未启动")
        if f.get("ending") == "host-it-charge-or-time" and a.get("chargeAccepted") is not True:
            raise ValueError("未单独确认 i-t 实测累计电量或最长时长截止，未启动")
        if f != s["frozen"] or _budget_points(f) != s["count"]:
            raise ValueError("审核程序已变化，请停止并重建序列")

        def reserve(run):
            if run.port != g["port"] or run.settings.get("deviceSequence") != sequence_receipt.tag(g, s):
                raise ValueError("预留记录的实际端口或序列身份错误，未启动")
            s.update(file=run.path.name, state="recording")
            b.current = s
            b.run = run
            worklist.save(g)  # persist filename BEFORE acquisition thread may start

        api._capture.sequence_slot = (sequence_receipt.tag(g, s), reserve)
        out = planned_capture.start(
            api,
            "instrumentPlanStart",
            dict(
                token=token,
                port=g["port"],
                confirmed=True,
                scope=s["scope"],
                paper={},
                **(
                    {"acceptVariableEndpoint": True}
                    if f.get("ending")
                    in (
                        "host-be-threshold",
                        "sample-be-threshold",
                        "native-timed-window",
                        "host-it-charge-or-time",
                        "cp-potential",
                        "device-tagged-end",
                    )
                    else {}
                ),
                **({"acceptNativeFrequencyGrid": True} if f["row"]["tech"] == "eis" else {}),
                **({"acceptAlertOnly": True} if f["row"]["tech"] == "ocp" else {}),
                **(
                    {"acceptRdeDisconnected": True}
                    if f["row"]["tech"] == "hmv" and f["program"].get("requiresEmptyRDE") is True
                    else {}
                ),
            ),
        )
        if b.run is not api._session or out["record"] != s["file"]:
            raise ValueError("序列与采集记录没有正确绑定")
        return dict(index=b.position, **out)
    except Exception as exc:
        if b.run is not None and b.run.thread.ident is not None:
            b.run.close()
        s.update(state="error", error=str(exc))
        stop_state(api, exc)
        raise
    finally:
        clear_tokens(api)
        api._capture.sequence_slot = None


def finish(api, p, *, stop=False):
    b, g, a = _auth(api, p)
    if p.keys() != {"key", "index", "permit", "record"}:
        raise ValueError("缺少本项原始记录确认")
    s = b.current
    if not s:
        if not stop or p["record"] is not None:
            raise ValueError("没有可结束的步骤")
        stop_state(api, "手动停止，下一项未启动")
        return dict(state="stopped", done=sum(s["state"] == "complete" for s in g["steps"]))
    if (
        p["record"] != s["file"]
        or b.run is not api._session
        or api._capture.pending
        or b.run.thread.is_alive()
    ):
        raise ValueError("等待当前记录结束、保存并显示后才能继续")
    if not _settle_step(b, g, s):
        stop = True
    # An operator can stop while the last complete IMPT window is in flight.
    # The native timer may legitimately reach its endpoint on that window;
    # the resulting file stays valid, but a stop request never authorizes
    # the next sequence item even if a final poll races the stop button.
    if (s["scope"] == SAMPLE or s["type"] == "IMPT" or s["frozen"].get("ending") == "host-it-charge-or-time") and b.run.stop.is_set():
        stop = True
    b.run = b.current = None
    b.position = next((i for i, s in enumerate(g["steps"]) if s["state"] == "pending"), len(g["steps"]))
    done = sum(s["state"] == "complete" for s in g["steps"])
    if stop or done == len(g["steps"]):
        g["state"] = "stopped" if stop else "complete"
    try:
        worklist.save(g)
    except Exception:
        g["state"] = "stopped"
        release(api)
        raise
    result = dict(state=g["state"], done=done, index=b.position, error=s.get("error", ""))
    if g["state"] == "running":
        a["permit"] = uuid4().hex
        result["permit"] = a["permit"]
    else:
        release(api)
    return result


def dispatch(api, cmd, p):
    if cmd == "deviceQueueReview":
        return review(api, p)
    if cmd == "deviceQueueConfirm":
        return confirm(api, p)
    if cmd == "deviceQueueAdvance":
        return advance(api, p)
    if cmd == "deviceQueueCurrent":
        b, _, authority = _auth(api, p)
        if p.keys() != {"key", "index", "permit"}:
            raise ValueError("只能查看本次当前记录")
        if "timer" in authority:
            return {"record": None, "countdown": _countdown(api, authority)}
        return {"record": b.current["file"] if b.current and b.run is api._session else None}
    return finish(api, p, stop=cmd == "deviceQueueStop")


COMMANDS = dict.fromkeys(
    (
        "deviceQueueReview",
        "deviceQueueConfirm",
        "deviceQueueAdvance",
        "deviceQueueCurrent",
        "deviceQueueFinish",
        "deviceQueueStop",
    ),
    dispatch,
)
