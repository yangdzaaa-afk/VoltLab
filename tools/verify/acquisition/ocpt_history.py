"""Compare synthetic OCPT inputs across original host routines and restored VLT files."""

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from tools.verify.acquisition.ocpt import Cycle
from voltlab.acquisition.framing import header, pack
from voltlab.acquisition.source import Source
from voltlab.workflow import sessions
from voltlab.workflow.streaming import Stream


def compare(exe):
    v = Cycle(exe)
    rows = []
    with TemporaryDirectory(prefix="ocpt-compare-") as tmp:
        for mode in (0, 1, 2, 4, 5):
            width = max(2, mode)
            for case, opts in [
                ("常规", {}),
                ("保持连接", dict(hold=1)),
                ("缓冲区满", dict(cap=8)),
                ("中途取消", dict(cut=width * 7)),
                ("中途缺一字节", dict(cut=width * 8 - 1)),
            ]:
                spec, x, y = v.sample(mode, n=23, **opts)
                data = v.raw[: v.used]
                raw = header(spec, {}, "synthetic") + b"".join(
                    pack(data[k : k + 7]) for k in range(0, len(data), 7)
                )
                src = Source(data=raw, title="OCPT 固定输入对比")
                s = Stream(src, {}, folder=Path(tmp))
                s.start()
                try:
                    s.thread.join(timeout=10)
                    assert not s.thread.is_alive()
                finally:
                    s.close()
                items, opts_saved, state = sessions.load(s.path)
                _, sx, sy, _ = items[0][1]
                assert len(sy) == len(data) // width and state == (
                    "complete" if len(sy) == 23 else "stopped"
                )
                recomputed = np.float32(sy)
                step = 1
                while len(recomputed) >= opts.get("cap", 32):
                    recomputed = (
                        recomputed[: len(recomputed) // 2 * 2 : 2] + recomputed[1::2]
                    ) / np.float32(2)
                    step *= 2
                assert len(recomputed) == len(y)
                assert np.array_equal(x, sx[step - 1 :: step])
                maxdiff = np.max(np.abs(recomputed - y))
                assert maxdiff == 0
                rows.append(
                    [
                        mode,
                        case,
                        len(data),
                        len(y),
                        len(sy),
                        step,
                        float(maxdiff),
                        state,
                        v.halted or "到达退出分支",
                    ]
                )

    return rows


def main():
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="核对合成 OCPT 的主机数组和本地重开值")
    parser.add_argument("exe", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    rows = compare(args.exe)
    with args.report.open("x", encoding="utf-8-sig", newline="") as fp:
        csv.writer(fp).writerows(
            [
                [
                    "模式",
                    "合成条件",
                    "输入字节",
                    "原厂数组点数",
                    "VoltLab 重开点数",
                    "对照合并倍数",
                    "最大差值 V",
                    "本地记录状态",
                    "原厂程序路径",
                ],
                *rows,
            ]
        )
    print(f"已核对 {len(rows)} 组开路电位数组和重开数据。未连接仪器。")


if __name__ == "__main__":
    main()
