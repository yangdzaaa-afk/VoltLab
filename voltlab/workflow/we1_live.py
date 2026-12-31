"""Desktop recording of a fixed WE1 program, from calibration to durable history."""

from copy import deepcopy
from dataclasses import asdict
from threading import Event, Lock, Thread
from time import monotonic
from types import SimpleNamespace

from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import be_endpoint, it_endpoint
from voltlab.acquisition.we1_record import LiveEvidence, Verified
from voltlab.experiments import we1_plan

from . import we1_data
from .it_columns import CLOCK, ScanColumns, TimedColumns, storage_meta
from .sessions import Recorder, Recording, describe_items, load
from .streaming import Stream


def _stop_checked(trace):
    return trace.get("closed") is True and (
        trace.get("exit_sequence") == "sent"
        or trace.get("exit_sequence") is None
        and trace.get("series", {}).get("state") in (None, "cancelled")
    )


def _local(port, *, confirmed, config, trace, on_ready, received, cancel):
    try:
        we1_check.acquire(
            port,
            **config,
            we1_connected=confirmed,
            trace=trace,
            cancel=cancel,
            on_ready=lambda fw, ratio, cal, spec: on_ready(fw, ratio, cal, asdict(spec)),
            on_point=lambda row: received("point", row),
            on_monitor=lambda row: received("monitor", row),
        )
    except InterruptedError:
        if not (cancel() and _stop_checked(trace)):
            raise
        trace["operator_stop"] = True
    if cancel() and trace.get("series", {}).get("state") == "cancelled" and _stop_checked(trace):
        trace["operator_stop"] = True


class We1Stream(Stream):
    """Retain separate clocks and verify every raw word before displaying it."""

    phased = False
    independent = True

    def __init__(self, *, port, config, confirmed, settings, driver=None, folder=None, design=None):
        self.config = we1_check.selection(**config)
        config = self.config
        if confirmed is not True:
            raise ValueError("请确认只接 WE1 模拟电解池、仪器空闲且端口正确")
        self.port = port
        self.driver = driver or _local
        self.location = "本机 USB" if driver is None else "实验电脑 USB"
        if design is not None or "profile" in config:
            resolved, review = we1_plan.resolve_record(design)
            if driver is not None or resolved != config:
                raise ValueError("WE1 方案与本机 USB 采集设置不一致")
            design = review["inputPlan"]
        context = settings.get("plannedDeviceCheck", {})
        coordinates = context.get("coordinateAudit") if (
            context.get("scope") == "external-we1-only"
            or context.get("scope") == "we1-dummy-only" and design is not None and design["tech"] in ("cpcr", "istep", "hmv", "psa")
        ) else None
        if (
            config["method"] in ("HMV", "PSA")
            and "profile" in config
            and (
                not coordinates
                or context.get("scope") != "we1-dummy-only"
                or context.get("program", {}).get("we1") != config
            )
        ):
            raise ValueError("非默认 HMV/PSA 需经专用方案审核及接线确认")
        if coordinates is not None and coordinates.get("operationalPlan") != design:
            raise ValueError("原始参比编译与 WE1 方案不一致")
        params = we1_check.configuration(config)
        plan = we1_check.program(**params)
        spec = plan.channel(dict(channel=1, span=getattr(plan, "span", 10), gain=1.0, zero=0.0))
        self.trace, self.receipt, self.evidence = dict(opened=False), {}, None
        self.base = Verified(
            dict(
                reverse=config["reverse"],
                series=dict(load=we1_check.LOAD),
                firmware=dict(version="22.02"),
                driver_revision=we1_check.PLAN_REVISION
                if "profile" in params
                else we1_check.DRIVER_REVISION,
                configuration=params,
                **({"design": design} if design is not None else {}),
                **({"designCoordinates": deepcopy(coordinates)} if coordinates is not None else {}),
            ),
            plan,
            spec,
            (),
            (),
        )
        if plan.method == "i-t" and it_endpoint.extended(params.get("profile")):
            self.trace["time_axis"] = self.base.trace["time_axis"] = CLOCK
        self.cp_endpoint = plan.method == "CP" and not plan.timed
        self.holds = plan.method == "CP" and bool(plan.current_count)
        pre_points = be_endpoint.pre_points(params.get("profile")) if plan.method=="BE" else 0
        self.variable = plan.method == "PSA" or bool(pre_points)
        self.be_endpoint = plan.method == "BE" and "profile" in params
        self.it_endpoint = plan.method == "i-t" and it_endpoint.has_charge(params.get("profile"))
        if design is not None:
            self.trace.update(design=design, configuration=params)
            if coordinates is not None:
                self.trace["designCoordinates"] = deepcopy(coordinates)
        self.limits = (
            (we1_check.MAX_STRIP - 1, int(plan.duration * 1000)) if plan.method=="PSA" else (spec.length,pre_points) if pre_points else (spec.length,)
        )
        self.record_limits = (plan.voltage_count, plan.current_count) if self.holds else self.limits
        items = self._items(self.base, "等待连接")
        self.context = dict(
            method=plan.method, origin=we1_data.LIVE, channel=0, followPhase=self.variable
        )
        self.source = SimpleNamespace(items=items, method=plan.method, origin=we1_data.LIVE)
        self.waiting = "正在核对连接和标定"
        self.saved_file = False
        Recording.__init__(
            self,
            items,
            self._native(settings, self.context),
            self._meta(items),
            folder,
            capture=True,
        )

    @staticmethod
    def _native(settings, context):
        return dict(
            {k: v for k, v in settings.items() if k not in ("ref", "conditionsFrom")},
            basis="original",
            shift="",
            area="",
            r="",
            currentSign="record",
            limit=100,
            capture=context,
        )

    def _items(self, record, status, *, done=False):
        return we1_data.items(
            record,
            digest=we1_data.digest(record.trace) if done else None,
            status=status,
            live=True,
            retain=done,
            location=self.location,
        )

    def _meta(self, items):
        return describe_items(items, planned=self.record_limits)

    @property
    def channel(self):
        return we1_data.selected(self.counts, self.settings["capture"])[0]

    def _received(self):
        return max(self.counts)

    def can_switch(self, current, channel):
        return type(channel) is int and 0 <= channel < len(self.items)

    def change(self, settings, note="", *, channel=None, persist=True):
        context = self.settings["capture"].copy()
        selected = self.channel
        if channel is not None:
            if channel == -1 and self.variable:
                context["followPhase"] = True
            elif self.can_switch(selected, channel) and self.counts[channel] >= 2:
                context.update(channel=channel, followPhase=False)
            else:
                raise ValueError("该通道尚未收到两个完整点")
            if settings.get("mode", "raw") != "raw" or settings.get("recipe"):
                raise ValueError("请先切回原始曲线并取消处理步骤，再切换采样阶段")
        elif self.variable and (settings.get("mode", "raw") != "raw" or settings.get("recipe")):
            context.update(channel=selected, followPhase=False)
        return Recording.change(self, self._native(settings, context), note, persist=persist)

    def view(self):
        with self.lock:
            all_items, info = self._snapshot()
            options = self.settings.copy()
            context = options["capture"] = options["capture"].copy()
            requested = context["channel"]
            channel, present = we1_data.selected(self.counts, context)
            if present and self.state != "running":
                context["channel"] = present.index(channel)
            selected = [all_items[present.index(channel)]] if present else []
            info.update(
                savedFile=self.saved_file,
                variable=self.variable or self.be_endpoint or self.it_endpoint or self.cp_endpoint,
                total=(None if self.variable or self.be_endpoint or self.it_endpoint or self.cp_endpoint else self.total),
                capture=dict(
                    channel=channel,
                    channels=len(self.items),
                    independent=self.variable or self.holds,
                    counts=self.counts.copy(),
                    labels=[n.metadata["通道"] for n, _ in self.items],
                    origin=we1_data.LIVE,
                    method=self.source.method,
                    waiting=self.waiting,
                    requested=requested,
                    followPhase=context["followPhase"],
                    shift="" if self.items[channel][1][0] in ("V", "E") else None,
                    **self.receipt,
                ),
            )
            return selected, info, all_items, options

    def _work(self):
        rec = None
        last = 0
        evidence_lock = Lock()
        calibrated, armed, updated, done, abort = (Event() for _ in range(5))
        driver_error = None
        columns = None

        def current():
            with evidence_lock:
                if self.evidence is None:
                    return self.base
                e = self.evidence
                return Verified(
                    dict(self.base.trace, firmware=e.firmware),
                    e.plan,
                    e.spec,
                    tuple(e.points),
                    tuple(e.monitored),
                )

        def persist(record, label, state=None, *, done=False):
            items = self._items(record, label, done=done)
            counts = [len(d[1]) for _, d in items]
            meta = self._meta(items)
            if state in ("complete", "stopped"):
                meta = storage_meta(meta)
            self._commit(rec, counts, state, items=items, meta=meta, publish_state=False)

        def create(data):
            nonlocal rec
            rec = Recorder(
                self.path,
                self._meta(data),
                self.initial,
                "instrument",
                flexible=(0, 1) if self.variable else (0,) if self.be_endpoint or self.it_endpoint or self.cp_endpoint else (),
                temporary_id=self.temporary_id,
            )
            with self.lock:
                self.saved_file = True

        def cancel():
            return self.stop.is_set() or abort.is_set()

        def ready(fw, ratio, cal, observed):
            if cancel():
                return False
            evidence = LiveEvidence(self.config, fw, ratio, cal, observed)
            if evidence.limits != self.limits:
                raise IOError("工作站报告的采点上限与计划不符")
            with evidence_lock:
                self.evidence = evidence
            calibrated.set()
            updated.set()
            # Output starts only after the empty recording is on disk. If the
            # operator cancels while the disk is busy, do not wait on SQLite.
            while not armed.wait(0.025):
                if cancel():
                    return False
            return not cancel()

        def received(channel, row):
            if not armed.is_set() or self.evidence is None:
                raise IOError("WE1 记录尚未就绪")
            with evidence_lock:
                self.evidence.accept(channel, row)
            # Keep the serial callback independent of filesystem latency and
            # render work. The bounded evidence holds every accepted word.
            updated.set()

        def acquire():
            nonlocal driver_error
            try:
                self.driver(
                    self.port,
                    confirmed=True,
                    config=self.config,
                    trace=self.trace,
                    on_ready=ready,
                    received=received,
                    cancel=cancel,
                )
            except Exception as exc:
                driver_error = exc
            finally:
                done.set()
                updated.set()

        status, error = "complete", ""
        worker = Thread(target=acquire, name="VoltLab WE1 USB", daemon=True)
        try:
            worker.start()
            while not done.is_set():
                updated.wait(0.05)
                updated.clear()
                if rec is None and calibrated.is_set() and not cancel():
                    initial = current()
                    data = self._items(initial, "等待采样")
                    if initial.plan.method == "i-t" and it_endpoint.extended(self.config.get("profile")):
                        columns = TimedColumns(data, initial.spec)
                    elif initial.plan.method in ("CV", "LSV") and initial.spec.length > 4000:
                        columns = ScanColumns(data, initial.spec, initial.plan)
                    create(data)
                    with self.lock:
                        self.waiting = "等待第一组读数"
                    armed.set()
                if rec is None or monotonic() - last < 0.075:
                    continue
                if columns is not None:
                    # The USB callback never waits for a full-history copy,
                    # a numeric conversion, rendering or SQLite.
                    with evidence_lock:
                        fresh = self.evidence.points[columns.n : columns.n + 32768]
                    with self.lock:
                        changed = bool(fresh or self.pending)
                    if changed:
                        items = columns.append(fresh)
                        self._commit(rec, [columns.n], items=items, meta=self._meta(items))
                        last = monotonic()
                        with self.lock:
                            self.waiting = ""
                    continue
                record = current()
                counts = (
                    [len(record.samples), len(record.monitor)] if self.variable else [len(record.samples)]
                )
                with self.lock:
                    changed = (sum(counts) != sum(self.counts) if self.holds else counts != self.counts) or bool(self.pending)
                if changed:
                    persist(record, "正在接收")
                    last = monotonic()
                    with self.lock:
                        self.waiting = ""
            if driver_error is not None:
                raise driver_error
            if self.trace.get("operator_stop"):
                if not (self.stop.is_set() and _stop_checked(self.trace)):
                    raise IOError("WE1 停止或串口关闭未确认")
                if (
                    "design" in self.base.trace
                    and self.evidence is not None
                    and len(self.evidence.points) >= 2
                ):
                    self.evidence.verify(self.trace, stopped=True)
                status = "stopped"
            elif self.evidence is None:
                raise IOError("没有建立采样通道")
            else:
                self.evidence.verify(self.trace)
        except Exception as exc:
            abort.set()
            status, error = "error", str(exc) or type(exc).__name__
        finally:
            if worker.ident is not None:
                worker.join()
            with self.lock:
                self.accepting = False
        if status == "error" and self.trace.get("exit_sequence") == "pending":
            error += "。退出未确认，请保持模拟电解池接线并现场核实工作站状态"
        if error:
            self.trace.setdefault("error", error)
        try:
            raw = current()
            record = Verified(self.trace, raw.plan, raw.spec, raw.samples, raw.monitor)
            if (
                rec is None
                and status == "error"
                and (self.trace.get("opened") or self.trace.get("steps"))
            ):
                create(self._items(record, "连接中断"))
            if rec is not None:
                state = status if status in ("complete", "stopped") else None
                persist(
                    record,
                    {"complete": "已完成", "stopped": "已停止", "error": "需核对"}[status],
                    state,
                    done=True,
                )
                rec.close()
                rec = None
                _, _, found = load(self.path)
                if found != (state or "incomplete"):
                    raise IOError("WE1 记录结束状态回读不符")
        except Exception as exc:
            status = "error"
            error = (error + "。" if error else "") + f"记录写入或回读失败，{exc}"
        finally:
            if rec is not None:
                rec.close()
            with self.lock:
                self.accepting = False
                self.state, self.error, self.waiting = status, error, ""
                self.receipt = dict(
                    preStopped=status=="stopped" and we1_data.pre_stopped(self.trace),
                    closed=self.trace.get("closed") is True,
                    exitSent=self.trace.get("exit_sequence") == "sent",
                )
