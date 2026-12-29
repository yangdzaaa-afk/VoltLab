"""Rebuild recorded resistor frames and replay the complete measured prefix offline."""

import argparse
from itertools import islice
from pathlib import Path

import numpy as np

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import resistor
from voltlab.workflow import sessions
from voltlab.workflow.ft_alignment import review

from . import fourier
from .dummy import X, Y
from .resistor import Integrated, Step, Sweep

HOSTS = {"STEP": Step, "IPAD": Integrated, "SSF": Sweep}


def word(value, width):
    assert np.isfinite(value) and value == int(value) and 0 <= value < 1 << (8 * width)
    return int(value).to_bytes(width, "little")


def frames(p, source, n):
    for i in range(n):
        if p.method == "FTACV":
            yield word(source["原码字节 1–2 / LE"][i], 2)
        elif p.method == "SSF":
            reads = p.positions[i].reads
            assert source["原码个数"][i] == reads
            yield b"".join(word(source[f"原码 {j + 1} / uint32 LE"][i], 4) for j in range(reads))
        else:
            parts = ((1, 2), (3, 4), (5, 8)) if p.method == "IPAD" else ((1, 4),)
            yield b"".join(word(source[f"原码字节 {a}–{b} / LE"][i], b - a + 1) for a, b in parts)


def check(exe, path):
    items, _, state = sessions.load(path, single_input=True)
    ((label, (kind, x, y, _)),) = items
    md = label.metadata
    p = dummy.resolve(md["检查设置"])
    n = len(y)
    assert p.method == label.technique and md["内置电阻"] is True
    assert kind == ("E" if p.method == "FTACV" else "t")
    if "请求停止时已收点数" in md:
        at, tail = md["请求停止时已收点数"], md["停止后收齐点数"]
        assert min(at, tail) >= 0 and at + tail == n
    assert state in ("complete", "stopped") and (state == "stopped" or n == p.count)
    assert md["有效点数"] == n and md["退出序列"] == "已发送" and md["端口关闭"] is True
    zero, gain = md["ADC 零点 / V"], md["ADC 增益"]
    spec = p.channel(dict(zero=zero, gain=gain))
    proof = resistor.recheck(md["启动检查"], spec)
    assert proof["passed"]
    s = label.source
    data = b"".join(frames(p, s, n))
    if p.method == "FTACV":
        ft = dummy.ft_resistor
        real = ft.recheck(p, md["波形设置"], proof["words"])
        ft.check_wave(real, md["交流波形核对"])
        host = fourier.FourierHost(exe)
        assert (
            host.compare(
                real.native, data, selector=1, cached=False, check_external=False, zero=zero, gain=gain
            )
            == n
        )
        ax, ay = fourier.X, fourier.Y
    else:
        host = HOSTS[p.method](exe)
        host.measurement(p, data, zero=zero, gain=gain, count=n)
        ax, ay = X, Y
    native_x = s["原厂扫描坐标 / V"] + s["段内时间 / s"] * (1 - s["扫描标志"]) if p.method == "SSF" else x
    assert np.array_equal(host.series(ax, n), native_x)
    assert np.array_equal(host.series(ay, n), y)
    assert np.array_equal(list(islice(dummy.coordinates(p, spec), n)), x)
    if p.method == "FTACV":
        turn = review(items[0])
        if "ft_turn" in (md.get("停止通信") or {}):
            assert turn and state == "complete"
        if turn:
            original = data
            tail = bytes.fromhex(md["停止通信"]["tail_hex"])[:2]
            # This second replay verifies voltage conversion for the derived
            # order, not a claim that the native software reorders a trace.
            assert data[8190:8192] == data[8192:8194]
            aligned = data[:8192] + data[8194:] + tail
            assert (
                host.compare(
                    real.native,
                    aligned,
                    selector=1,
                    cached=False,
                    check_external=False,
                    zero=zero,
                    gain=gain,
                )
                == n
            )
            assert np.array_equal(host.series(ax, n), x)
            assert np.array_equal(host.series(ay, n), turn.aligned(y))
            assert data == original and data == b"".join(frames(p, s, n))
            print("分析副本 · " + turn.caption)
    marks = 0
    for m in sessions.timeline(path):
        if m["note"]:
            prefix = sessions.load(path, m["seq"], cut=True)[0][0][1]
            assert np.array_equal(prefix[1], x[: m["points"]])
            assert np.array_equal(prefix[2], y[: m["points"]])
            marks += 1
    print(
        f"{p.method} {state} · {n}/{p.count} 点 · {len(data)} 字节 · {marks} 个标记 · "
        f"{proof['resistance_ohm']:.2f} Ω · {proof['zero_current_uA']:+.4f} µA"
    )
    return n


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("record", nargs="+", type=Path)
    a = parser.parse_args()
    print(f"共 {sum(check(a.exe, path) for path in a.record)} 点与原程序的坐标和电流相同。未连接设备。")
