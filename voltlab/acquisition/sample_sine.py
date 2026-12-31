"""Apply a locally generated, calibrated AC table before connecting the cell."""

from time import sleep

from .checks import sine


def install(link, scan, wave, cancel):
    # The native ID is a truncated function of n and signed amplitude.
    # Several waveforms share it, including tables from older calibrations.
    # Always transmit both blocks, even when the old ID matches.
    info = link.trace["wave"] = dict(
        selected=scan.identifier,
        band=scan.band,
        sha256=wave.digest,
        factor=wave.factor,
        peak_V=wave.peak,
        replies=[],
    )
    info["previous"] = int.from_bytes(link.request(sine.QUERY, size=2), "little")
    for packet, raw in wave.tables:
        if cancel():
            return False
        reply = link.request(packet, table=raw, size=1, timeout=1.0 + len(raw) / 11520)
        info["replies"].append(reply[0])
    info["verified"] = int.from_bytes(link.request(sine.QUERY, size=2), "little")
    if info["verified"] != scan.identifier:
        raise IOError("交流波形编号回读不符，未接通样品")
    sleep(0.001)
    return not cancel()


def collect(link, ranger, received, cancel):
    """Slot 24, mode 1. Respond to trials immediately, pace only the final ACK."""
    from time import perf_counter

    port = link.port
    port.timeout = 0.05
    start = perf_counter()
    series = link.trace["series"]
    spec = ranger.spec
    trials = []
    series.update(
        range_code=ranger.code,
        range_trials=trials,
        decisions=0,
        conversions=0,
        acknowledged=0,
        trial_sha256=ranger.digest.hexdigest(),
    )
    ack_at = start + spec.interval
    for i in range(spec.length):
        while True:
            pending = bytearray()
            deadline = perf_counter() + (1 if i or trials else 2) * spec.interval + 0.55
            while len(pending) < spec.size:
                if cancel():
                    series.update(partial_bytes=len(pending), partial_hex=pending.hex())
                    return False
                prior = len(pending)
                chunk = port.read(spec.size - prior)
                pending.extend(chunk)
                now = perf_counter()
                if now > deadline:
                    series.update(partial_bytes=len(pending), partial_hex=pending.hex())
                    raise TimeoutError(f"交流自动档第 {i + 1} 点超时，已收到 {len(pending)} 字节")
                if not chunk:
                    continue
                elapsed = now - start
                try:
                    if len(pending) < spec.size:
                        ranger.protect(pending, prior)
                    else:
                        raw = bytes(pending)
                        change = ranger.decide(raw, i)
                except ValueError as exc:
                    rejected = series["rejected"] = dict(
                        index=i + 1,
                        code=ranger.code,
                        elapsed_s=elapsed,
                        raw_hex=pending.hex(),
                        range_sensitivity_A_V=ranger.spec.sensitivity,
                        complete_frame=len(pending) == spec.size,
                        reason=str(exc),
                    )
                    if hasattr(exc, "component"):
                        rejected["component"] = exc.component
                    raise
            if change == ranger.code:
                break
            trial = ranger.trial(raw, i, elapsed, change)
            trials.append(trial)
            if cancel():
                trial["control_hex"] = ""
                ranger.switch(trial, ranger.code)
                series["trial_sha256"] = ranger.digest.hexdigest()
                return False
            sent = port.write(bytes.fromhex(trial["control_hex"]))
            if sent != 2:
                trial["short_write"] = sent
                raise IOError("交流换档命令写入不完整")
            ranger.switch(trial, change)
            series.update(range_code=ranger.code, trial_sha256=ranger.digest.hexdigest())
        received(raw, elapsed)
        series.update(received=i + 1, conversions=(i + 1) * len(spec.widths))
        if cancel():
            return False
        if port.write(b"\0") != 1:
            raise IOError("交流量程确认未完整写入")
        series["decisions"] = i + 1
        while (left := ack_at - perf_counter()) > 0:
            if cancel():
                return False
            sleep(min(left, 0.01))
        if cancel():
            return False
        if port.write(b"\0") != 1:
            raise IOError("交流采样确认未完整写入")
        series["acknowledged"] = i + 1
        ack_at = perf_counter() + spec.interval
    return True
