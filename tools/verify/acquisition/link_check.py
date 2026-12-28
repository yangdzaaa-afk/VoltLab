"""One explicit CHI660E bench operation, without retries or background polling."""

import argparse
import json
from datetime import datetime, timezone
from time import perf_counter

from voltlab import __version__
from voltlab.acquisition.link660 import candidates, probe
from voltlab.acquisition.ocpt_run import acquire
from voltlab.acquisition.spot import isolated_spot


def main(argv=None):
    parser = argparse.ArgumentParser(description="List candidates or test one isolated CHI660E once.")
    parser.add_argument("--port", help="Verified CP210x port")
    parser.add_argument("--baud", type=int, choices=(19200, 115200))
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--ocpt", action="store_true", help="Isolated OCPT input series. Changes measurement paths."
    )
    parser.add_argument("--interval", type=float)
    parser.add_argument("--points", type=int)
    parser.add_argument(
        "--stream", action="store_true", help="Authenticated OCPT pipe, explicit handshake required."
    )
    parser.add_argument(
        "--stop-after", type=int, help="Exercise early stop after this many input readings."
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
    if args.stream and (not args.ocpt or args.stop_after is not None):
        parser.error("--stream requires --ocpt without --stop-after.")
    if args.ocpt:
        if (
            not args.isolated
            or args.baud != 115200
            or args.points is None
            or args.interval is None
            or not 2 <= args.points <= (3000 if args.stream else 300)
        ):
            parser.error("OCPT requires --isolated --baud 115200 --interval and --points (2 to 300).")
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

        return stream(args.port, args.interval, args.points)
    trace = dict(
        version=__version__,
        utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        port=args.port,
        baud=args.baud,
        ok=False,
    )
    start = perf_counter()
    try:
        if args.ocpt:
            points = trace["samples"] = []
            acquire(
                args.port,
                confirmed=args.isolated,
                interval=args.interval,
                points=args.points,
                trace=trace,
                ready=lambda spec: None,
                received=lambda raw, t: points.append(
                    (round(t * 1000, 3), int.from_bytes(raw, "little"))
                ),
                cancel=lambda: len(points) == args.stop_after,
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
