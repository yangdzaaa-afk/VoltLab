"""Read-only comparison of saved internal or WE1 impedance records and 21.02."""

import argparse
from pathlib import Path

import numpy as np

from tools.verify.acquisition.frequency import SweepHost
from tools.verify.acquisition.spectral import SpectralHost
from voltlab.acquisition import dummy, external_impedance
from voltlab.workflow import sessions


def calibration(md, channel):
    return dict(zero=md[channel + "零点 / V"], gain=md[channel + "增益"])


def check(host, sweep, items, md, state):
    assert md["端口关闭"] is True and md["退出序列"] == "已发送"
    return compare_windows(host, sweep, items, md, state)


def compare_windows(host, sweep, items, md, state, *, external=False):
    """Check received windows only. This makes no statement about instrument exit."""
    if external:
        assert md["外接阻抗"] is True and md["外接切换证据"] == {"slot": 2, "wait_ms": 17}
        plan = external_impedance.resolve(md["检查设置"])
        assert plan.method in ("IMP", "IMPE"), "定时存点需独立回放时钟和未存窗口"
    else:
        plan = dummy.resolve(md["检查设置"])
    name, (kind, x, y, f) = items[0]
    n = len(x)
    if external and state == "incomplete":
        assert md.get("恢复提示")
    else:
        assert state in ("complete", "stopped") and (state == "stopped" or n == plan.count)
    assert md["方法"] == name.technique == plan.method
    assert md["内置电阻"] is (not external)
    assert md["有效点数"] == n == len(name.frames)
    raw = md["启动检查"]["raw"].to_bytes(4, "little")
    args = dict(frames=name.frames, check=raw, ratio=md["设备参考系数"])
    if external:
        args.update(internal=False)
    if plan.method == "IMP":
        em = sweep
        assert kind == "Z" and len(items) == 1
        args.update(
            current=calibration(md, "第一通道 10 V 档"),
            voltage=calibration(md, "第二通道 10 V 档"),
            narrow_i=calibration(md, "第一通道 2.5 V 档"),
            narrow_v=calibration(md, "第二通道 2.5 V 档"),
        )
    else:
        em = host
        assert [label.metadata["通道"] for label, _ in items] == ["|Z|", "Re", "Im"]
        assert all(
            label.frames == name.frames and np.array_equal(d[1], x) and d[0] == kind for label, d in items
        )
        args.update(current=calibration(md, "ADC "), voltage=calibration(md, "第二通道"))
    assert em.verify(plan, **args) == n
    if plan.method == "IMP":
        assert np.array_equal(np.array(em.original).T, np.asarray([f, x, -y]))
    else:
        assert np.array_equal(np.array(em.original).T, np.asarray([items[1][1][2], items[2][1][2], y]))
        if plan.method == "IMPE":
            assert np.array_equal(x, tuple(plan.positions())[:n])
        else:
            # The native emulator gives the planned second. Check VoltLab time
            # against actual window arrivals recorded on the experiment PC.
            assert np.all(np.diff(x) > 0) and np.array_equal(x, name.source["主机收到时间 / s"])
    print(f"{plan.method} · {state} · {n}/{plan.count} 点")
    return n


def compare(exe, paths, *, external=False):
    host = SpectralHost(exe)
    sweep = SweepHost(exe)
    total = 0
    for path in paths:
        items, _, state = sessions.load(path, single_input=True)
        md = items[0][0].metadata
        if external:
            total += compare_windows(host, sweep, items, md, state, external=True)
            print(f"退出序列{md['退出序列']}，端口关闭 {md['端口关闭']}。仅比对已接收的完整窗。")
        else:
            total += check(host, sweep, items, md, state)
    label = "WE1" if external else "内置电阻"
    print(f"{len(paths)} 份{label}记录，共 {total} 点与原厂阻抗核算一致。未连接设备。")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("records", nargs="+", type=Path)
    parser.add_argument("--we1", action="store_true", help="外接 IMP/IMPE，允许比较异常中断前的完整窗")
    args = parser.parse_args()
    compare(args.exe, args.records, external=args.we1)
