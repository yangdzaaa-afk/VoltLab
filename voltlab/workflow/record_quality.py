"""History evidence: record lifecycle, received points, known plan and device exit are distinct."""

TERMINAL = ("complete", "stopped")
VARIABLE_END = "包边界终止标记"


def be_ending(program):
    return ("运行时间/" if "timeLimitS" in program else "") + "实测电流比/累计电量截止"


def _be_endpoint(program, detail):
    if detail.get("结束方式") != be_ending(program):
        return False
    if "timeLimitS" not in program:
        return "正式电解运行时间 / s" not in detail
    seconds = program["timeLimitS"]
    return (
        type(seconds) in (int, float)
        and 10 <= seconds <= 100_000_000
        and seconds == detail.get("正式电解运行时间 / s")
        and _count(program.get("timeLimitPoints"), 1) is not None
    )


def _count(value, minimum=0):
    return value if type(value) is int and value >= minimum else None


def _details(row):
    return row[6] if len(row) > 6 and isinstance(row[6], dict) else {}


def _blocks(db, widths, *, inspect_all):
    """Read chunk lengths and positions, not raw payloads or computed curves.

    Terminal files can be scanned for contiguous stored rows. For an
    unfinished file (possibly recording right now), only use the indexed
    tail of each channel: a long read transaction could obstruct the writer.
    CRC and numeric validation still belong to normal restoration.
    """
    counts = [0] * len(widths)
    damage = [False] * len(widths)
    unexpected = False
    if inspect_all:
        for series, pos, size, kind in db.execute(
            "select series,pos,length(raw),typeof(raw) from chunks order by series,pos"
        ):
            if type(series) is not int or not 0 <= series < len(widths):
                unexpected = True
                continue
            width = widths[series]
            if (
                type(pos) is not int
                or pos != counts[series]
                or kind != "blob"
                or not size
                or size % width
            ):
                damage[series] = True
            else:
                counts[series] += size // width
    else:
        for series, width in enumerate(widths):
            last = db.execute(
                "select pos,length(raw),typeof(raw) from chunks where series=? order by pos desc limit 1",
                (series,),
            ).fetchone()
            if last is not None:
                pos, size, kind = last
                if type(pos) is not int or pos < 0 or kind != "blob" or not size or size % width:
                    damage[series] = True
                else:
                    counts[series] = pos + size // width
    return [None if hit else n for hit, n in zip(damage, counts, strict=True)], unexpected


def _device(source, details):
    if source != "instrument":
        return None

    def evidence(values, affirmed, expected):
        if all(affirmed(value) for value in values):
            return expected
        if any(value is not None and not affirmed(value) for value in values):
            return "unconfirmed"
        return "unknown"

    return dict(
        port=evidence([d.get("端口关闭") for d in details], lambda x: x is True, "closed"),
        exit=evidence([d.get("退出序列") for d in details], lambda x: x == "已发送", "sent"),
    )


def _common(values):
    return values[0] if values and all(value == values[0] for value in values) else None


def summarize(db, source, state, rows, options):
    if state not in (*TERMINAL, "incomplete") or not isinstance(rows, list) or not rows:
        raise ValueError("记录清单或流程状态无效")
    details = [_details(row) for row in rows]
    declared = [_count(row[3], 1) for row in rows]
    cols = [_count(row[4], 2) for row in rows]
    if any(value is None or value > 131 for value in cols) or any(n is None for n in declared):
        raise ValueError("记录通道列数或长度无效")
    stage = all(d.get("阶段快照") is True for d in details)
    inspect_all = state in TERMINAL or stage
    counts, unexpected = _blocks(db, [8 * n for n in cols], inspect_all=inspect_all)
    context = options.get("capture")
    context = context if isinstance(context, dict) else {}
    independent = len(rows) > 1 and (
        context.get("phased") is True
        or any(_count(d.get("分时总点数")) is not None for d in details)
        or (context.get("origin") in ("we1", "we1-live") and context.get("method") == "PSA")
    )
    from voltlab.acquisition.checks import impt_clock

    guard = None
    if context.get("method") == "IMPT" and details:
        cfg = details[0].get("检查设置")
        if isinstance(cfg, dict):
            try:
                guard, _ = impt_clock.bounds(cfg.get("spacing_ms"), cfg.get("duration_ms"))
            except ValueError:
                pass
    timed_impedance = (
        source == "instrument" and context.get("origin") == "we1-impedance"
        and context.get("method") == "IMPT" and len(details) == 3
        and all(d.get("定时策略") == "native-timed-window" and guard is not None and d.get("保护窗数") == guard
                and d.get("计划点数") is None for d in details)
    )
    from voltlab.acquisition.checks.it_endpoint import CHARGE_SCALE, LIMIT_CHARGE_PC

    charge_endpoint = (
        source == "instrument" and context.get("origin") == "we1-live"
        and context.get("method") == "i-t" and len(details) == 1
        and details[0].get("结束方式") == "累计电量或最长时长截止"
        and _count(details[0].get("最长采样点数"), 2) is not None
        and type(details[0].get("累计电量截止 / C")) in (int, float)
        and 0 < details[0]["累计电量截止 / C"] <= LIMIT_CHARGE_PC / CHARGE_SCALE
    )
    sample = options.get("plannedDeviceCheck") or {}
    sample_charge = (
        context.get("origin") in ("sample-usb", "sample-transport-replay")
        and context.get("method") == "i-t"
        and len(details) == 1
        and isinstance(sample, dict)
        and sample.get("scope") == "sample"
        and isinstance(sample.get("program"), dict)
        and type(sample["program"].get("chargeLimitC")) in (int, float)
        and sample["program"]["chargeLimitC"] > 0
        and _count(details[0].get("计划点数"), 2) is not None
        and sample["program"].get("points") == details[0]["计划点数"]
    )
    sample_be = (
        context.get("origin") in ("sample-usb", "sample-transport-replay")
        and context.get("method") == "BE"
        and context.get("phased") is True
        and isinstance(sample, dict)
        and sample.get("scope") == "sample"
        and isinstance(sample.get("program"), dict)
        and sample["program"].get("control") == "electrolysis"
        and sample["program"].get("channels") == len(details)
        and len(details) in (1, 2)
        and details[-1].get("电解阶段") == "正式电解"
        and _be_endpoint(sample["program"], details[-1])
        and _count(details[-1].get("保护点数"), 2) is not None
        and details[-1]["保护点数"] == sample["program"].get("guardPoints")
        and details[-1].get("计划点数") is None
        and (
            len(details) == 1
            or details[0].get("电解阶段") == "预电解"
            and sample["program"].get("prePoints") == details[0].get("计划点数")
        )
    )
    sample_cp = (
        context.get("origin") in ("sample-usb", "sample-transport-replay")
        and context.get("method") == "CP"
        and isinstance(sample, dict)
        and sample.get("scope") == "sample"
        and isinstance(sample.get("program"), dict)
        and sample["program"].get("variable") is True
        and sample["program"].get("voltagePoints") == details[0].get("恒流段保护点数")
        and _count(details[0].get("恒流段保护点数"), 2) is not None
    )
    sample_timed = (
        context.get("origin") in ("sample-usb", "sample-transport-replay")
        and context.get("method") == "IMPT"
        and isinstance(sample, dict)
        and sample.get("scope") == "sample"
        and isinstance(sample.get("program"), dict)
        and sample["program"].get("ending") == "native-timed-window"
        and all(
            d.get("定时策略") == "native-timed-window"
            and d.get("保护窗数") == sample["program"].get("points")
            for d in details
        )
    )
    sample_sweep = (
        context.get("origin") in ("sample-usb", "sample-transport-replay")
        and context.get("method") == "IMP"
        and isinstance(sample, dict)
        and sample.get("scope") == "sample"
        and isinstance(sample.get("program"), dict)
        and sample["program"].get("adaptiveGrid") is True
        and len(details) == 1
        and details[0].get("自动量程") is True
        and details[0].get("计划点数") is None
        and _count(details[0].get("频点上限"), 2) is not None
        and details[0]["频点上限"] == sample["program"].get("points")
    )
    variable = (
        sample_sweep
        or sample_cp
        or sample_timed
        or sample_charge
        or charge_endpoint
        or timed_impedance
        or any(d.get("结束方式") == VARIABLE_END for d in details)
        or (context.get("origin") in ("we1", "we1-live") and context.get("method") == "PSA")
    )
    # A variable-termination record may write its final observed count to
    # 计划点数. It is not evidence of a fixed pre-acquisition point target.
    planned = [None if variable else _count(d.get("计划点数"), 1) for d in details]
    reported = [_count(d.get("有效点数")) for d in details]
    storage_bad = unexpected or any(
        actual is None or actual > maximum or (state == "complete" and actual != maximum)
        for actual, maximum in zip(counts, declared, strict=True)
    )
    metadata_bad = any(
        report is not None and actual is not None and report != actual
        for report, actual in zip(reported, counts, strict=True)
    )
    if independent and all(n is not None for n in counts):
        metadata_bad |= any(
            total is not None and total != sum(counts)
            for total in (_count(d.get("分时总点数")) for d in details)
        )
    short = any(n is not None and p is not None and n < p for n, p in zip(counts, planned, strict=True))
    excess = any(n is not None and p is not None and n > p for n, p in zip(counts, planned, strict=True))
    plan = (
        "mixed"
        if short and excess
        else "short"
        if short
        else "excess"
        if excess
        else "matched"
        if all(n is not None and p is not None for n, p in zip(counts, planned, strict=True))
        else "variable"
        if variable or sample_be
        else "unknown"
    )
    device = _device(source, details)
    channels = [
        dict(
            label=detail.get("通道") if isinstance(detail.get("通道"), str) else "",
            recorded=recorded,
            planned=target,
            declared=maximum,
            reported=report,
        )
        for detail, recorded, target, maximum, report in zip(
            details, counts, planned, declared, reported, strict=True
        )
    ]
    # Do not sum synchronous duplicate observations as if they were time
    # points. For unequal clocks only report totals when all channels are known.
    points = sum(counts) if independent and all(n is not None for n in counts) else _common(counts)
    expected = sum(planned) if independent and all(n is not None for n in planned) else _common(planned)
    return dict(
        points=points,
        expected=expected,
        closed=(device["port"] == "closed") if device else None,
        exitSent=(device["exit"] == "sent") if device else None,
        integrity=dict(
            storage="invalid" if storage_bad else "contiguous" if inspect_all else "prefix",
            metadata="conflict" if metadata_bad else "consistent",
            plan=plan,
            independent=independent,
            channels=channels,
            device=device,
        ),
    )
