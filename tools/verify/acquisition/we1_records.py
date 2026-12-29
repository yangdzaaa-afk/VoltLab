"""Offline WE1 JSON audit, optional VLT export and plain numeric CSV. Never opens USB."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from voltlab.acquisition.we1_record import verify
from voltlab.workflow.we1_import import convert_bytes


def preview(path):
    from voltlab.desktop.app import Api
    from voltlab.desktop.controllers.history import open_record

    api = Api()
    try:
        (_, ids), options, state = open_record(api, path)["record"]
        if state != "complete" or not ids:
            raise ValueError("不能恢复完整曲线")
        for i in range(len(api._items)):
            reply = api.call("preview", dict(ids=[i], o=options.copy()))
            if not reply["ok"]:
                raise ValueError(reply["error"])
        return len(api._items)
    finally:
        api._shutdown()


def inputs(paths):
    for source in paths:
        try:
            if source.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("WE1 输入超过读取上限")
            data = source.read_bytes()
        except (OSError, ValueError) as exc:
            yield source.name, b"", str(exc)
            continue
        if source.suffix.lower() in (".jsonl", ".ndjson"):
            lines = data.splitlines()
            if not lines:
                yield source.name, b"", "整组日志为空"
            for index, line in enumerate(lines, 1):
                yield source.stem + f"-{index:02}.json", line, ""
        else:
            yield source.name, data, ""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--vlt", action="store_true")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument(
        "--preview", action="store_true", help="Reopen each exported channel in the desktop controller"
    )
    parser.add_argument(
        "--require-pairs",
        action="store_true",
        help="Require the seven current WE1 methods in both directions",
    )
    args = parser.parse_args(argv)
    if (args.audit_only and args.vlt) or (args.preview and not args.vlt):
        parser.error("--preview requires --vlt, incompatible with --audit-only")
    args.output.mkdir(parents=True, exist_ok=False)
    report = []
    for label, raw, issue in inputs(args.inputs):
        row = dict(file=label)
        source = Path(label)
        try:
            if issue:
                raise ValueError(issue)
            row["sha256"] = hashlib.sha256(raw).hexdigest()
            v = verify(json.loads(raw.decode("utf-8-sig")))
            row.update(
                status="verified",
                revision=v.trace.get("driver_revision"),
                segments=v.plan.segments if v.plan.method == "CP" else None,
                **v.summary(),
            )
            if args.audit_only:
                report.append(row)
                continue
            target = args.output / (source.stem.replace(".", "_") + "-" + row["sha256"][:8])
            with target.with_suffix(".csv").open("x", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(
                    [
                        "index",
                        "sample_time_s",
                        "host_arrival_s",
                        "value_" + row["unit"],
                        "adc_V",
                        "tag",
                        "raw_hex",
                        *(["potential_V", "adc2_V"] if v.plan.method == "HMV" else []),
                    ]
                )
                writer.writerows(
                    [
                        p.index,
                        p.time,
                        p.arrival,
                        p.value,
                        p.voltage,
                        p.tag,
                        p.raw.hex(),
                        *(
                            [
                                v.plan.native.coordinate(p.index),
                                v.spec.sample(p.raw, p.index, 0.0).volts[1],
                            ]
                            if v.plan.method == "HMV"
                            else []
                        ),
                    ]
                    for p in v.samples
                )
            with target.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as stream:
                saved = list(csv.DictReader(stream))
            if len(saved) != len(v.samples):
                raise ValueError("CSV 点数回读不符")
            for row_copy, s in zip(saved, v.samples):
                expected = dict(
                    index=s.index, sample_time_s=s.time, host_arrival_s=s.arrival, adc_V=s.voltage
                )
                expected["value_" + row["unit"]] = s.value
                if v.plan.method == "HMV":
                    expected.update(
                        potential_V=v.plan.native.coordinate(s.index),
                        adc2_V=v.spec.sample(s.raw, s.index, 0.0).volts[1],
                    )
                if (
                    row_copy["raw_hex"] != s.raw.hex()
                    or row_copy["tag"] != ("" if s.tag is None else str(s.tag))
                    or any(float(row_copy[k]) != value for k, value in expected.items())
                ):
                    raise ValueError("CSV 原码或数值回读不符")
            row["csv_roundtrip"] = True
            if v.monitor:
                with (
                    target.with_name(target.name + "-monitor")
                    .with_suffix(".csv")
                    .open("x", encoding="utf-8-sig", newline="") as stream
                ):
                    writer = csv.writer(stream)
                    writer.writerow(["time_s", "current_A", "native_charge_C", "raw_hex"])
                    writer.writerows([p.time, p.value, p.native_charge, p.raw.hex()] for p in v.monitor)
                with (
                    target.with_name(target.name + "-monitor")
                    .with_suffix(".csv")
                    .open(encoding="utf-8-sig", newline="") as stream
                ):
                    saved = list(csv.DictReader(stream))
                if len(saved) != len(v.monitor) or any(
                    r["raw_hex"] != p.raw.hex()
                    or float(r["time_s"]) != p.time
                    or float(r["current_A"]) != p.value
                    or float(r["native_charge_C"]) != p.native_charge
                    for r, p in zip(saved, v.monitor)
                ):
                    raise ValueError("沉积 CSV 回读不符")
            if args.vlt:
                convert_bytes(raw, target.with_suffix(".vlt"), label=label)
                if args.preview:
                    row["preview_channels"] = preview(target.with_suffix(".vlt"))
        except (OSError, ValueError) as exc:
            row.update(status="review", reason=str(exc))
            if "sha256" in row:
                try:
                    parsed = json.loads(raw.decode("utf-8-sig"))
                    if isinstance(parsed, dict) and parsed.get("error"):
                        row.update(device_error=parsed["error"])
                except (ValueError, RecursionError):
                    pass
        report.append(row)
    if args.require_pairs:
        from voltlab.acquisition.we1_check import suite_cases

        seen = {
            (r["method"], r["reverse"])
            for r in report
            if r["status"] == "verified" and (r["revision"] or 0) >= 2 and r["segments"] in (None, 2)
        }
        for case in suite_cases(include_hmv=True):
            if (case["method"], case["reverse"]) not in seen:
                report.append(dict(**case, status="missing", reason="缺少当前方向的完整标准程序"))
    (args.output / "audit.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=True))
    return int(any(r["status"] != "verified" for r in report))


if __name__ == "__main__":
    raise SystemExit(main())
