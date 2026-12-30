"""One explicit CHI660E bench operation, without retries or background polling."""

import argparse
import json
from datetime import datetime, timezone
from time import perf_counter

from voltlab import __version__
from voltlab.acquisition import dummy, noise_input, we1_check
from voltlab.acquisition.link660 import candidates, probe
from voltlab.acquisition.ocpt_run import acquire
from voltlab.acquisition.spot import isolated_spot


def _band_number(token):
    return 0.1 if token == "0.1" else int(token)


def main(argv=None):
    parser = argparse.ArgumentParser(description="List candidates or test one isolated CHI660E once.")
    parser.add_argument("--port", help="Verified CP210x port")
    parser.add_argument("--baud", type=int, choices=(19200, 115200))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--we1", choices=we1_check.METHODS, help="Fixed external WE1 stream only.")
    parser.add_argument(
        "--we1-connected", action="store_true", help="Confirm only the passive WE1 load is connected."
    )
    parser.add_argument("--reverse", action="store_true", help="Reverse the fixed WE1 program.")
    parser.add_argument(
        "--cp-segments", type=int, choices=(1, 2, 3, 4), help="Fixed WE1 CP segment count."
    )
    group.add_argument(
        "--ecn-current",
        action="store_true",
        help="ECN input only. Disconnected leads, no waveform. Requires --stream.",
    )
    group.add_argument(
        "--ocpt", action="store_true", help="Isolated OCPT input series. Changes measurement paths."
    )
    group.add_argument(
        "--internal",
        choices=(
            "i-t",
            *dummy.SWEEPS,
            *dummy.STEPS,
            "STEP",
            "IPAD",
            "SSF",
            "FTACV",
            "HMV",
            *dummy.pulses.PERIODS,
            *dummy.amperometric.MEASURED,
            *dummy.alternating.WAVE_COUNTS,
            *dummy.spectral.METHODS,
            "IMP",
        ),
        help="Internal resistor check only. Disconnect external leads.",
    )
    parser.add_argument(
        "--rde-disconnected",
        action="store_true",
        help="Both rear RDE sockets verified empty. Zero-speed HMV stream only.",
    )
    parser.add_argument("--millivolts", type=int, choices=dummy.LEVELS)
    parser.add_argument(
        "--ft",
        type=int,
        nargs=4,
        metavar=("HZ", "PERIOD_POINTS", "SEGMENTS", "END_MV"),
        help="FTACV internal resistor stream only",
    )
    parser.add_argument("--width", type=int)
    parser.add_argument("--hold-ms", type=int, choices=dummy.HOLD_MS)
    parser.add_argument("--period-ms", type=int)
    parser.add_argument(
        "--frequency", type=int, choices=(*dummy.alternating.AVERAGES, *dummy.spectral.CLOCKS)
    )
    parser.add_argument("--band", type=_band_number, nargs=3, metavar=("LOW_HZ", "HIGH_HZ", "PER_DECADE"))
    parser.add_argument("--step-mv", type=int, choices=dummy.spectral.STEPS)
    parser.add_argument(
        "--steps",
        type=int,
        nargs="+",
        metavar="N",
        help="STEP only: sample ms, cycles, then pairs of mV and duration ms",
    )
    parser.add_argument(
        "--ipad",
        type=int,
        nargs=13,
        metavar="N",
        help="IPAD cycles followed by six pairs of mV and duration ms",
    )
    parser.add_argument("--phase-ms", type=int, choices=dummy.amperometric.HOLD_MS)
    parser.add_argument("--segments", type=int, choices=(1, 2))
    parser.add_argument("--rate", type=int, choices=dummy.RATES)
    parser.add_argument("--direction", choices=("up", "down"))
    parser.add_argument(
        "--ssf",
        type=int,
        nargs="+",
        metavar="N",
        help="Hold sample ms, sweep increment mV, then groups of start mV, end mV, mV/s, hold mV, hold ms",
    )
    parser.add_argument("--interval", type=float)
    parser.add_argument("--points", type=int)
    parser.add_argument(
        "--stream", action="store_true", help="Authenticated bench pipe, explicit handshake required."
    )
    parser.add_argument(
        "--stop-after", type=int, help="Exercise early stop after this many input readings."
    )
    group.add_argument(
        "--offsets",
        action="store_true",
        help="Zero-offset diagnostic only. Detached leads. No gain test or calibration.",
    )
    group.add_argument(
        "--sensitivity",
        action="store_true",
        help="Detached hardware self-test first pair only. Check offsets first. No retries.",
    )
    group.add_argument(
        "--imp-check",
        action="store_true",
        help="Internal 0 mV IMP startup check and exit only. No frequency sweep. Disconnect external leads.",
    )
    group.add_argument(
        "--ocp",
        action="store_true",
        help="One isolated open circuit input check. Switches measurement paths. No cell connected.",
    )
    group.add_argument(
        "--adc",
        action="store_true",
        help="Read stored ADC calibration coefficients. Does not calibrate the instrument.",
    )
    group.add_argument(
        "--firmware", action="store_true", help="Also read firmware revision once after the echo test."
    )
    parser.add_argument(
        "--isolated",
        action="store_true",
        help="Confirm the cell is disconnected, instrument is idle, and the port and speed are verified.",
    )
    args = parser.parse_args(argv)
    if args.we1:
        allowed = {
            "we1",
            "we1_connected",
            "port",
            "baud",
            "stream",
            "reverse",
            "cp_segments",
            "rde_disconnected",
        }
        if (
            args.isolated
            or not args.stream
            or not args.we1_connected
            or not args.port
            or args.baud != 115200
            or any(v is not None and v is not False for k, v in vars(args).items() if k not in allowed)
            or (args.cp_segments is not None and args.we1 != "CP")
        ):
            parser.error(
                "WE1 requires --stream --we1-connected, without isolated or custom waveform parameters."
            )
        try:
            config = we1_check.selection(
                args.we1,
                reverse=args.reverse,
                cp_segments=args.cp_segments or 2,
                rde_disconnected=args.rde_disconnected,
            )
        except ValueError as exc:
            parser.error(str(exc))
        from voltlab.acquisition.we1_stream import stream

        return stream(args.port, config)
    if args.we1_connected or args.reverse or args.cp_segments is not None:
        parser.error("Use these options only with --we1.")
    if args.sensitivity and (not args.isolated or args.baud != 115200):
        parser.error("--sensitivity requires --isolated --baud 115200.")
    if args.offsets and (not args.isolated or args.baud != 115200):
        parser.error("--offsets requires --isolated --baud 115200.")
    if args.imp_check and (not args.isolated or args.baud != 115200):
        parser.error("--imp-check requires --isolated --baud 115200.")
    if args.ecn_current:
        if not args.stream:
            parser.error("--ecn-current requires --stream with a live controller.")
        try:
            noise_input.CurrentInput(args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
    if args.stream and (
        not (args.ocpt or args.internal or args.ecn_current) or args.stop_after is not None
    ):
        parser.error("--stream requires --ocpt, --ecn-current or --internal without --stop-after.")
    internal = None
    waveform = (args.width, args.rate, args.direction, args.segments, args.hold_ms)
    if (args.internal == "i-t") != (args.millivolts is not None):
        parser.error("Use --millivolts only with --internal i-t.")
    if (args.internal in dummy.amperometric.MEASURED) != (args.phase_ms is not None):
        parser.error("Use --phase-ms only for DPA, DDPA or TPA.")
    if (args.internal in (*dummy.alternating.WAVE_COUNTS, *dummy.spectral.METHODS)) != (
        args.frequency is not None
    ):
        parser.error("Use --frequency only for ACV, SHACV, IMPE or IMPT.")
    if (args.internal == "IMPE") != (args.step_mv is not None):
        parser.error("Only IMPE requires --step-mv.")
    if (args.internal in dummy.pulses.PERIODS) != (args.period_ms is not None):
        parser.error("Use --period-ms only with a pulse method.")
    if (args.internal == "IMP") != (args.band is not None):
        parser.error("Only IMP requires --band LOW_HZ HIGH_HZ PER_DECADE.")
    if (args.internal == "STEP") != (args.steps is not None):
        parser.error("Only STEP requires --steps.")
    if (args.internal == "IPAD") != (args.ipad is not None):
        parser.error("Only IPAD requires --ipad.")
    if (args.internal == "SSF") != (args.ssf is not None):
        parser.error("Only SSF requires --ssf.")
    if (args.internal == "FTACV") != (args.ft is not None):
        parser.error("Only FTACV requires --ft.")
    if (args.internal == "HMV") != args.rde_disconnected:
        parser.error("Only zero-speed HMV requires --rde-disconnected.")
    if args.internal == "HMV":
        if (
            not args.stream
            or args.direction is None
            or any(x is not None for x in (args.width, args.rate, args.segments, args.hold_ms))
        ):
            parser.error(
                "HMV requires --stream --direction up/down --rde-disconnected. No speed, current or potential overrides."
            )
        internal = dict(method="HMV", up=args.direction == "up", rde_disconnected=True)
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal == "FTACV":
        if not args.stream or any(x is not None for x in waveform):
            parser.error("FTACV requires --stream --ft HZ PERIOD_POINTS SEGMENTS END_MV.")
        hz, k, n, end = args.ft
        internal = dict(
            method="FTACV", width=abs(end), up=end > 0, frequency=hz, period_points=k, segments=n
        )
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal == "SSF":
        if (
            any(x is not None for x in waveform)
            or not 7 <= len(args.ssf) <= 32
            or (len(args.ssf) - 2) % 5
        ):
            parser.error(
                "Use --ssf MS INCREMENT START END RATE HOLD DURATION ... without other waveform settings."
            )
        internal = dict(
            method="SSF",
            sample_ms=args.ssf[0],
            increment=args.ssf[1],
            pairs=[args.ssf[i : i + 5] for i in range(2, len(args.ssf), 5)],
        )
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal == "IPAD":
        if any(x is not None for x in waveform):
            parser.error("Use --ipad CYCLES MV MS ... without other waveform settings.")
        internal = dict(
            method="IPAD", cycles=args.ipad[0], levels=args.ipad[1::2], durations_ms=args.ipad[2::2]
        )
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal == "STEP":
        if len(args.steps) < 4 or len(args.steps) % 2 or any(x is not None for x in waveform):
            parser.error(
                "Use --steps SAMPLE_MS CYCLES MV MS [MV MS ...] without other waveform settings."
            )
        internal = dict(
            method="STEP",
            sample_ms=args.steps[0],
            cycles=args.steps[1],
            levels=args.steps[2::2],
            durations_ms=args.steps[3::2],
        )
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal == "IMP":
        if any(x is not None for x in waveform):
            parser.error("Unexpected impedance sweep settings.")
        low, high, density = args.band
        internal = dict(method="IMP", low=low, high=high, density=density)
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal in dummy.spectral.METHODS:
        if any(x is not None for x in (args.width, args.rate, args.hold_ms, args.segments)):
            parser.error("Unexpected impedance settings.")
        internal = dict(method=args.internal, frequency=args.frequency)
        if args.internal == "IMPE":
            if args.direction is None:
                parser.error("Specify --direction.")
            internal.update(step_mv=args.step_mv, up=args.direction == "up")
        else:
            if args.points is None or args.direction is not None:
                parser.error("Use --points without --direction for IMPT.")
            internal.update(windows=args.points)
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif args.internal in (
        *dummy.SWEEPS,
        *dummy.STEPS,
        *dummy.pulses.PERIODS,
        *dummy.amperometric.MEASURED,
        *dummy.alternating.WAVE_COUNTS,
    ):
        if args.width is None or args.direction is None:
            parser.error("Specify --width and --direction.")
        internal = dict(method=args.internal, width=args.width, up=args.direction == "up")
        if args.internal in dummy.amperometric.MEASURED:
            if args.points is None or any(
                x is not None for x in (args.rate, args.hold_ms, args.segments)
            ):
                parser.error("Timed pulses require --points and --phase-ms without sweep settings.")
            internal.update(phase_ms=args.phase_ms, cycles=args.points)
        elif args.internal in dummy.alternating.WAVE_COUNTS:
            if any(x is not None for x in (args.rate, args.hold_ms, args.segments)):
                parser.error("Unexpected AC sweep parameters.")
            internal.update(frequency=args.frequency)
        elif args.internal in dummy.pulses.PERIODS:
            if any(x is not None for x in (args.rate, args.hold_ms, args.segments)):
                parser.error("Unexpected pulse parameters.")
            internal.update(period_ms=args.period_ms)
        elif args.internal in dummy.STEPS:
            if args.rate is not None or None in (args.hold_ms, args.segments):
                parser.error("CA and CC require --hold-ms and --segments, without --rate.")
            internal.update(hold_ms=args.hold_ms, segments=args.segments)
        else:
            if args.rate is None or args.hold_ms is not None or args.segments is not None:
                parser.error("Sweep requires --rate, without --hold-ms or --segments.")
            internal.update(rate=args.rate)
        try:
            selected = dummy.resolve(internal, args.interval, args.points)
        except ValueError as exc:
            parser.error(str(exc))
        args.interval, args.points = selected.interval, selected.count
    elif any(x is not None for x in waveform):
        parser.error("Waveform settings require a sweep or step check.")
    elif args.internal:
        internal = dict(method="i-t", mv=args.millivolts)
    if args.ocpt or args.internal or args.ecn_current:
        if (
            not args.isolated
            or args.baud != 115200
            or args.points is None
            or args.interval is None
            or not 2
            <= args.points
            <= (dummy.ft_resistor.TOTAL if args.internal == "FTACV" else 3000 if args.stream else 300)
        ):
            parser.error("Series requires --isolated --baud 115200 --interval and bounded --points.")
        if args.stop_after is not None and not 1 <= args.stop_after < args.points:
            parser.error("--stop-after must be positive and smaller than --points.")
    elif any(x is not None for x in (args.points, args.interval, args.stop_after)):
        parser.error("Time settings require --ocpt.")
    if not args.isolated:
        if args.port is not None or args.baud is not None or args.firmware or args.adc or args.ocp:
            parser.error("Testing requires --isolated. No port opened.")
        print(json.dumps({"candidates": candidates(), "opened": False}))
        return 0
    if not args.port or not args.baud:
        parser.error("Specify both --port and --baud. No port opened.")
    if args.ocp and args.baud != 115200:
        parser.error("The isolated input check requires 115200 baud.")
    if args.stream:
        from voltlab.acquisition.bench_stream import stream

        return stream(
            args.port,
            args.interval,
            args.points,
            internal=internal,
            **(dict(noise_current=True) if args.ecn_current else {}),
        )
    trace = dict(
        version=__version__,
        utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        port=args.port,
        baud=args.baud,
        ok=False,
    )
    start = perf_counter()
    try:
        if args.ocpt or args.internal:
            points = trace["samples"] = []
            driver = dummy.acquire if args.internal else acquire
            extra = dict(internal=internal) if args.internal else {}
            driver(
                args.port,
                confirmed=args.isolated,
                interval=args.interval,
                points=args.points,
                trace=trace,
                ready=lambda spec: None,
                received=lambda raw, t: points.append(
                    (round(t * 1000, 3), raw.hex() if len(raw) > 5 else int.from_bytes(raw, "little"))
                ),
                cancel=lambda: len(points) == args.stop_after,
                **extra,
            )
        elif args.offsets or args.sensitivity:
            from voltlab.acquisition.checks import offsets

            extra = dict(low_pair=True) if args.sensitivity else {}
            offsets.check(args.port, confirmed=args.isolated, trace=trace, **extra)
        elif args.imp_check:
            trace["internal_check_only"] = True
            with dummy.isolated(args.port, confirmed=args.isolated, trace=trace) as link:
                ratio, rows = link.read_calibration()
                if link.profile() != 0:
                    raise ValueError("当前硬件配置与内置电阻检查不匹配")
                dummy.spectral.connection_test(
                    link,
                    dummy.frequency.Sweep(1, 100, 10),
                    ratio,
                    rows,
                    preflight=dummy.preflight,
                    check=dummy.CHECK,
                )
        elif args.ocp:
            isolated_spot(args.port, confirmed=args.isolated, trace=trace)
        else:
            probe(
                dict(
                    port=args.port, baud=args.baud, confirmed=True, firmware=args.firmware, adc=args.adc
                ),
                trace=trace,
            )
        trace["ok"] = True
    except (ValueError, RuntimeError, OSError, KeyboardInterrupt) as error:
        trace["error"] = str(error)
    trace["total_ms"] = round((perf_counter() - start) * 1000, 3)
    print(json.dumps(trace, separators=(",", ":")))
    return 0 if trace["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
