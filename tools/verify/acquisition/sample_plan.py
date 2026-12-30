"""Prepare LSV / i-t JSON row(s) offline; optionally replay exact bench matches.

The optional executable is loaded by the existing in-memory native-host
harness; it is neither launched as a program nor used to open a device.
"""

import argparse
import json
from pathlib import Path

from voltlab.experiments.sample_plan import _bench_equivalent, compile_sample_plan


def compile_rows(rows, native_exe=None):
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("请选择 1 至 500 个 LSV/i-t 方案")
    output = []
    host = None
    for row in rows:
        result = compile_sample_plan(row)
        if native_exe is not None:
            plan = _bench_equivalent(row, result["rawFields"], result["nominal"]["sampleCount"])
            if plan is None:
                result["nativeReplay"] = "no-exact-bench-match"
            else:
                from tools.verify.acquisition.dummy import InternalHost

                if host is None:
                    host = InternalHost(native_exe)
                # Both were already covered by the native verification
                # harness. The external case is a *negative control*,
                # not an executable production sequence.
                assert host.verify(plan) == plan.count
                assert host.verify(plan, internal=False) == plan.count
                result["nativeReplay"] = "bounded-bench-and-external-negative-control-passed"
        else:
            result["nativeReplay"] = "not-requested"
        output.append(result)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="One offline plan row or a list of plan rows in JSON")
    parser.add_argument(
        "--native-exe", type=Path, help="Optional authorized 21.02 executable for Unicorn replay"
    )
    args = parser.parse_args()
    if args.native_exe and not __debug__:
        parser.error("原厂回放依赖断言，请勿使用 -O")
    if args.native_exe and not args.native_exe.is_file():
        parser.error("原厂可执行文件不存在")
    print(
        json.dumps(
            compile_rows(json.loads(args.plan.read_text(encoding="utf-8")), args.native_exe),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
