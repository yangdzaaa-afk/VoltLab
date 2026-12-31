"""Supervised, finite local WE1 editor checks. No automatic retry or sample mode."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

import numpy as np

from voltlab.acquisition import device_gate, link660
from voltlab.desktop.app import Api
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions

SCOPE = "external-we1-only"
# The interval in a sweep review is not a hardware clock. Use the real FFT grid.
CASES = {
    "cv-window": ("cv", dict(ei="0", el="-.25", eh=".25", cl="3", pn="p", v="150", si="10", sens=".001")),
    "lsv-window": ("lsv", dict(ei=".03", ef="-.03", v="7", si="5", sens=".001")),
    "cv-rate": ("cv", dict(ei="-.4", el="-.4", eh=".4", cl="5", pn="p", v="173", sens=".001")),
    "lsv-slow": ("lsv", dict(ei="-.025", ef=".025", v="7", sens=".001")),
    "ramp": ("cpcr", dict(current="-.2", final=".3", rate=".1", el="-.5", eh=".5", dt=".01")),
    "steps": (
        "istep",
        dict(
            currents=".3:.4,-.2:.6,0:.2", cycles="3", el="-.5", eh=".5", dt=".01", controlRange="shared"
        ),
    ),
    "phases": (
        "cp",
        dict(
            current="-.3",
            anodic=".2",
            cathTime=".6",
            anTime=".4",
            segments="8",
            dt=".01",
            el="-.5",
            eh=".5",
            initial="c",
            lowT="0",
            highT="0",
            switch="time",
            controlRange="shared",
            aux="off",
        ),
    ),
    "cv-automatic": (
        "cv",
        dict(ei="0", el="-.1", eh=".1", pn="p", cl="2", v="10", si="2", sens=".001", auto="on"),
    ),
    "lsv-automatic": ("lsv", dict(ei="-.05", ef=".05", v="10", si="1", sens=".001", auto="on")),
    "cv-tail": (
        "cv",
        dict(ei="0", el="-.2", eh=".2", pn="p", cl="4", v="200", si="1", sens=".001", auto="off"),
    ),
    "cv-cycles": (
        "cv",
        dict(ei="0", el="-.2", eh=".2", pn="p", cl="20", v="200", si="1", sens=".001", auto="off"),
    ),
    "cv-volt": ("cv", dict(ei="0", el="-1", eh="1", pn="p", cl="2", v="100", si="1", sens=".001")),
    "lsv-volt": ("lsv", dict(ei="0", ef="-1.1", v="100", si="1", sens=".001")),
    "it-continuous": ("it", dict(ei=".30", dt=".101", duration="484.8", sens=".001")),
    "it-counter": ("it", dict(ei="-.30", dt=".012", duration="792", sens=".001", charge="")),
    "it-coulomb": ("it", dict(ei="-.35", dt=".333", duration="16.65", sens=".001", charge=".001")),
    "it-volt": ("it", dict(ei=".5", dt=".5", duration="10", sens=".01")),
    "upper-split": ("eis", dict(ei="0", low="11010", high="23120", ppd="11", amp="2")),
    "custom-mid": ("eis", dict(ei="0", low="250", high="850", ppd="7", amp="2")),
    "custom-split": ("eis", dict(ei="0", low="1680", high="7350", ppd="7", amp="2")),
    "custom-auto": ("eis", dict(ei="0", low="125", high="620", ppd="9", amp="2", auto="on")),
    "mid-auto": ("eis", dict(ei="0", low="100", high="1000", ppd="5", amp="2", auto="on")),
    "mid-rhe": ("eis", dict(ei=".306", low="100", high="1000", ppd="5")),
    "bias-rhe": ("impe", dict(ei=".308", ef=".296", freq="2000", si="3", amp="2")),
    "bias-range": ("impe", dict(ei="-.004", ef=".008", freq="2361", si="3", amp="2", sens="1e-3")),
    "time-sensitive": ("impt", dict(ei="0", freq="2361", zdt="1", duration="5", amp="1", sens="1e-5")),
    "time-auto": ("impt", dict(ei="0", freq="8192", zdt="1", duration="5", amp="2", auto="on")),
    "bias-frequency": ("impe", dict(ei=".008", ef="-.004", freq="2361", si="3", amp="2")),
    "time-frequency": ("impt", dict(ei="0", freq="8192", zdt="1", duration="5", amp="2")),
    "time-extended": ("impt", dict(ei="0", freq="2000", zdt="2.5", duration="48", amp="2")),
    "time-rhe": ("impt", dict(ei=".306", freq="2000", zdt="1", duration="5", amp="2")),
    "mid": ("eis", dict(ei="0", low="100", high="1000", ppd="5")),
    "mixed": ("eis", dict(ei="0", low="100", high="5000", ppd="5")),
    "low": ("eis", dict(ei="0", low="1", high="1000", ppd="5")),
    "bias": ("impe", dict(ei="-.010", ef=".010", freq="2000", si="5")),
    "time": ("impt", dict(ei="0", freq="2000", zdt="1", duration="5")),
    "spaced": ("impt", dict(ei="0", freq="2000", zdt="3", duration="6")),
    "bias-2mv": ("impe", dict(ei="-.010", ef=".010", freq="2000", si="5", amp="2")),
    "time-2mv": ("impt", dict(ei="0", freq="2000", zdt="1", duration="5", amp="2")),
    "spaced-2mv": ("impt", dict(ei="0", freq="2000", zdt="3", duration="9", amp="2")),
    "longer-2mv": ("impt", dict(ei="0", freq="2000", zdt="1", duration="9", amp="2")),
    "be-auto": (
        "be",
        dict(
            ei=".005",
            pre="0",
            preTime="0",
            dt=".2",
            duration="2",
            ratio="0",
            charge=".000012",
            beGuard="8",
            auto="on",
        ),
    ),
    "be-timed-charge": (
        "be",
        dict(
            ei="-.008",
            pre="0",
            preTime="0",
            dt=".333",
            duration=".666",
            ratio="0",
            charge=".00006",
            beGuard="19.98",
        ),
    ),
    "be-limit": (
        "be",
        dict(ei=".005", pre="0", preTime="0", dt=".1", duration="2", ratio="20", charge=""),
    ),
    "be-ratio": (
        "be",
        dict(ei=".005", pre="0", preTime="0", dt=".1", duration="2", ratio="90", charge=".000005"),
    ),
    "be": (
        "be",
        dict(ei=".005", pre="0", preTime="0", dt=".1", duration="2", ratio="0", charge=".000005"),
    ),
    "be-negative": (
        "be",
        dict(ei="-.005", pre="0", preTime="0", dt=".1", duration="2", ratio="0", charge=".000005"),
    ),
    "charge": ("it", dict(ei=".005", dt=".05", duration="2", charge=".000005")),
    "it-mode5": ("it", dict(ei="-.010", dt="1", duration="10", charge=".00006")),
    "it-extended": ("it", dict(ei=".010", dt=".5", duration="180", charge="")),
    "it-hour": ("it", dict(ei="-.010", dt="2", duration="3600", charge=".0001")),
    "negative-charge": ("it", dict(ei="-.005", dt=".125", duration="1.875", charge=".000005")),
    "zero-time": ("it", dict(ei="0", dt=".25", duration="1.5", charge=".000005")),
    "asymmetric": ("cv", dict(ei=".002", el="-.008", eh=".010", pn="p", cl="3", v="50")),
    "linear": ("lsv", dict(ei=".007", ef="-.009", v="20")),
    "timed-cp": (
        "cp",
        dict(
            current="-.008",
            anodic=".010",
            cathTime=".4",
            anTime=".5",
            el="-.05",
            eh=".05",
            dt=".02",
            segments="3",
            initial="c",
        ),
    ),
}


CASES.update(
    {
        "pulse-ca": ("ca", {"ei": "0", "el": "-0.01", "eh": "0.01", "pulse": "0.5", "fast": "0.005"}),
        "pulse-cc": ("cc", {"ei": "0", "ef": "0.015", "pulse": "0.5", "fast": "0.005"}),
        "pulse-ddpa": (
            "ddpa",
            {
                "ei": "0",
                "clean": "0",
                "cleanT": "0.05",
                "e1": "0.01",
                "t1": "0.05",
                "e2": "-0.01",
                "t2": "0.05",
                "clean2": "0",
                "cleanT2": "0.05",
                "e3": "-0.01",
                "t3": "0.05",
                "e4": "0.01",
                "t4": "0.05",
                "repeat": "10",
            },
        ),
        "pulse-dnpv": (
            "dnpv",
            {
                "ei": "-0.015",
                "ef": "0.015",
                "width1": "0.05",
                "width2": "0.05",
                "sample": "0.0167",
                "period": "0.2",
            },
        ),
        "pulse-dpa": (
            "dpa",
            {
                "ei": "0",
                "clean": "0",
                "cleanT": "0.05",
                "e1": "0.01",
                "t1": "0.05",
                "e2": "-0.01",
                "t2": "0.05",
                "repeat": "10",
            },
        ),
        "pulse-dpv": ("dpv", {"ei": "-0.015", "ef": "0.015", "sample": "0.0167", "period": "0.2"}),
        "pulse-ipad": (
            "ipad",
            {
                "ei": "0.005",
                "t1": "0.054",
                "peak": "-0.01",
                "forward": "0.15",
                "ret": "0",
                "backward": "0.184",
                "stay": "0.005",
                "stayT": "0.137",
                "ox": "0.01",
                "oxT": "0.068",
                "red": "-0.01",
                "redT": "0.099",
                "repeat": "6",
            },
        ),
        "pulse-npv": ("npv", {"ei": "0.015", "ef": "-0.015", "sample": "0.0167", "period": "0.2"}),
        "pulse-scv": (
            "scv",
            {"ei": "-0.01", "ef": "0.01", "si": "4", "period": "0.2", "sample": "0.0167"},
        ),
        "pulse-ssf": (
            "ssf",
            {
                "ei": "0",
                "sequence": "-0.01:0.01:20:0.005:0.15,0.01:-0.006:10:0:0.2",
                "si": "4",
                "dt": "0.05",
            },
        ),
        "pulse-step": (
            "step",
            {"ei": "0", "steps": "0.005:0.1,-0.005:0.15,0:0.05", "cycles": "3", "dt": "0.05"},
        ),
        "pulse-swv": ("swv", {"ei": "-0.015", "ef": "0.015", "freq": "5"}),
        "pulse-tafel": ("tafel", {"ei": "-0.01", "ef": "0.01", "slow": "10"}),
        "pulse-tpa": (
            "tpa",
            {
                "ei": "0",
                "e1": "0",
                "t1": "0.05",
                "e2": "-0.01",
                "t2": "0.05",
                "e3": "0.01",
                "t3": "0.05",
                "ef": "0.01",
                "repeat": "10",
            },
        ),
    }
)


CASES.update(
    {
        "pulse-acv": ("acv", {"ei": "-0.02", "ef": "0.02", "si": "2", "freq": "25", "period": "0.2"}),
        "pulse-shacv": ("shacv", {"ei": "0.01", "ef": "-0.01", "si": "2", "freq": "50", "period": "0.2"}),
        "pulse-fast": ("ftacv", {"ei": "0", "ef": "-0.012", "freq": "10", "points": "128"}),
        "pulse-ftacv": ("ftacv", {"ei": "0", "ef": "0.012", "freq": "5", "points": "128"}),
        "strip": (
            "psa",
            dict(ei=".010", ef="-.010", current=".010", deposit=".5", duration="3", dt=".020"),
        ),
        "pulse-hmv": ("hmv", {"ei": "0", "ef": "0.012", "rpm": "0", "modulation": "0"}),
        "pulse-hmv-reverse": ("hmv", {"ei": "0", "ef": "-0.012", "rpm": "0", "modulation": "0"}),
    }
)


def call(api, command, **payload):
    response = api.call(command, payload)
    if not response["ok"]:
        raise ValueError(response["error"])
    return response["value"]


CASES["hold"] = (
    "cp",
    dict(
        CASES["phases"][1],
        current="-.04",
        anodic=".04",
        el="-.05",
        eh=".05",
        segments="2",
        lowT=".1",
        highT=".15",
        cathTime=".4",
        anTime=".3",
    ),
)
CASES["hold-reverse"] = ("cp", dict(CASES["hold"][1], initial="a", highT="1", segments="3"))
CASES["density"] = ("cp", dict(CASES["phases"][1], current="-.15", anodic=".1", el="-.2", eh=".8"))


CASES["dual-width"] = (
    "dnpv",
    dict(CASES["pulse-dnpv"][1], ei="-.010", ef=".010", width1=".04", width2=".06"),
)
CASES["pre-charge"] = ("be", dict(CASES["be-auto"][1], pre=".003", preTime=".5"))
CASES["potential"] = (
    "cp",
    dict(CASES["hold"][1], switch="potential", el="-.025", eh=".021", segments="3", anodic=".038"),
)


def design(case):
    tech, overrides = CASES[case]
    fields = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    if "qt" in fields:
        fields["qt"] = "0"
    fields.update(overrides)
    row = dict(name="WE1 " + case, version=2, tech=tech, fields=fields, basis="raw", area="", ref={})
    if case in ("mid-rhe", "bias-rhe", "time-rhe"):
        row.update(basis="rhe", ref=dict(kind="total", offset=".3"))
    if case == "density":
        row.update(currentBasis="density", area="2", basis="rhe", ref=dict(kind="total", offset=".3"))
    return row


def scope_for(case):
    return "we1-dummy-only" if CASES[case][0] in ("cpcr", "istep", "hmv", "psa") else SCOPE


def review(api, case):
    row = design(case)
    offer = call(api, "instrumentPlanReview", row=row, scope=scope_for(case))
    if (
        offer["scope"] != scope_for(case)
        or offer["row"] != row
        or offer["coordinateAudit"]["operationalPlan"]["basis"] != "raw"
    ):
        raise ValueError("WE1 审核方案不一致")
    return offer


def check_record(path, case, stop, mark):
    items, settings, state = sessions.load(path)
    plan = settings["plannedDeviceCheck"]
    expected = design(case)
    if expected["tech"] == "be":
        # Old BE records predate both the optional guard and the range selector.
        for key, default in (("auto", "off"), ("beGuard", "")):
            if key not in plan["row"]["fields"] and expected["fields"].get(key) == default:
                expected["fields"].pop(key)
    if (
        state != ("stopped" if stop else "complete")
        or plan["row"] != expected
        or plan["scope"] != scope_for(case)
    ):
        raise ValueError("WE1 记录与实验方案或终态不符")
    if case == "dual-width":
        from voltlab.workflow import passive_record

        passive_record.verify(items, settings, state)
        if len(items[0][1][1]) != 20 or items[0][0].metadata["第二脉宽 / ms"] != 60:
            raise ValueError("双脉冲实收或第二脉宽与计划不符")
    if case == "pre-charge":
        from voltlab.workflow import we1_data

        we1_data.check_complete(items)
        [(main, (_, x, _, _)), (pre, (_, t, _, _))] = items
        charge = np.abs(main.source["接收累积电量 / C"])
        if not (
            len(t) == 6
            and len(x) > 1
            and np.all(charge[:-1] < np.float32(12e-6))
            and charge[-1] >= np.float32(12e-6)
            and main.metadata["截止证据"]["reasons"] == ["charge"]
            and np.all(np.isfinite(main.source["净电量 / C"]))
        ):
            raise ValueError("预电解或正式电解截止证据不符")
        cut, _, kind = sessions.load(path, mark, cut=True)
        if kind != "bookmark" or len(cut) != 2 or max(len(d[1]) for _, d in cut) < 2:
            raise ValueError("分段标记无有效读数")
        for (_, full), (_, prefix) in zip(items, cut, strict=True):
            if any(
                not np.array_equal(a[: len(b)], b) for a, b in zip(full[1:3], prefix[1:3], strict=True)
            ):
                raise ValueError("预电解或主段标记前缀异常")
        return dict(
            file=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            state=state,
            points=len(x),
            monitor=len(t),
            marked=sum(len(d[1]) for _, d in cut),
            channels=2,
            planned=plan["program"]["points"],
        )
    if case == "be-auto":
        from voltlab.workflow import we1_data

        we1_data.check_complete(items, stopped=stop)
        [(name, (_, x, _, _))] = items
        charge = np.abs(name.source["接收累积电量 / C"])
        if not stop and not (
            len(x) > 1
            and np.all(charge[:-1] < np.float32(12e-6))
            and charge[-1] >= np.float32(12e-6)
            and name.metadata["截止证据"]["reasons"] == ["charge"]
        ):
            raise ValueError("BE 自动量程未按首次实收电量截止")
    if CASES[case][0] == "hmv":
        from voltlab.workflow import we1_data

        we1_data.check_complete(items)
        [(name, (_, x, _, _))] = items
        tr = name.metadata["WE1 原始记录"]
        slots = [s["slot"] for s in tr["steps"]]
        fields = plan["coordinateAudit"]["operationalPlan"]["fields"]
        end = float(fields["ef"])
        sign = 1 if end > 0 else -1
        step = float(fields["si"]) / 1000
        count = plan["program"]["points"]
        if (
            len(x) != count
            or len(tr["series"]["readings"]) != count
            or abs(step * count - abs(end)) > 1e-12
            or not np.allclose(x, sign * np.arange(1, count + 1) * step, rtol=0, atol=2e-9)
            or tr["configuration"]["reverse"] is not (sign < 0)
            or not slots.index(50) < slots.index(2) < slots.index(51) < slots.index(84)
            or any(
                len(r["raw_hex"]) != 22 or not r["raw_hex"].endswith("00")
                for r in tr["series"]["readings"]
            )
        ):
            raise ValueError("HMV 方向、两路原码、状态或零转速退出顺序有误")
    if case in ("hold", "hold-reverse", "potential"):
        from voltlab.acquisition.we1_record import verify, verify_stopped
        from voltlab.workflow import we1_data

        we1_data.check_complete(items, stopped=stop)
        [(v, (_, x, _, _)), (i, (_, t, amps, _))] = items
        trace = v.metadata["WE1 原始记录"]
        record = verify_stopped(trace) if stop else verify(trace)
        complete = (
            (
                len(x) == sum(trace["series"]["cp_segment_points"])
                if case == "potential"
                else len(x) == record.plan.voltage_count
            )
            and len(t) == record.plan.current_count
            and trace["series"].get("terminal_hex") == "63"
        )
        if stop:
            if not (
                case == "hold-reverse"
                and len(x) == 30
                and 2 <= len(t) < 100
                and np.all(i.source["状态字节"] == 2)
            ):
                raise ValueError("未在首段高位保持期间停止")
        if not (
            (stop or complete)
            and np.all(amps * i.source["保持设定电位 / V vs. Ref."] > 0)
            and sorted(np.concatenate([v.source["接收序号"], i.source["接收序号"]]))
            == list(range(1, len(x) + len(t) + 1))
        ):
            raise ValueError("CP 保持通道或跨段接收序号不符")
        cut, _, label = sessions.load(path, mark, cut=True)
        if label != "bookmark" or not cut:
            raise ValueError("CP 实时阶段标记无法恢复")
        return dict(
            file=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            state=state,
            points=len(x),
            monitor=len(t),
            marked=len(cut[0][1][1]),
            channels=2,
            planned=plan["program"]["points"],
        )
    if case == "strip":
        from voltlab.acquisition.we1_record import verify
        from voltlab.workflow import we1_data

        we1_data.check_complete(items)
        record = verify(items[0][0].metadata["WE1 原始记录"])
        sizes = [len(x[1][1]) for x in items]
        cut, _, label = sessions.load(path, mark, cut=True)
        if (
            plan["ending"] != "device-tagged-end"
            or plan["program"]["points"] is not None
            or record.trace["series"]["terminal_hex"] != "63"
            or sizes != [len(record.samples), len(record.monitor)]
            or label != "bookmark"
            or not cut
        ):
            raise ValueError("PSA 沉积、溶出或包边界终止证据不符")
        originals = {name.metadata["通道"]: data for name, data in items}
        for name, (_, x, y, _) in cut:
            _, a, b, _ = originals[name.metadata["通道"]]
            if not (np.array_equal(x, a[: len(x)]) and np.array_equal(y, b[: len(y)])):
                raise ValueError("PSA 分阶段标记与原始点不符")
        return dict(
            file=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            state=state,
            points=sizes[0],
            monitor=sizes[1],
            marked=max(len(d[1]) for _, d in cut),
            channels=2,
            planned=None,
        )
    if stop and case in STOP_AT:
        if "externalProgram" in plan["program"]:
            from voltlab.workflow import passive_record

            passive_record.verify(items, settings, state)
            n = len(items[0][1][1])
        else:
            from voltlab.acquisition.we1_record import verify_stopped

            saved = items[0][0].metadata["WE1 原始记录"]
            n = len(verify_stopped(saved).samples)
        if not STOP_AT[case] <= n < plan["program"]["points"] or n != len(items[0][1][1]):
            raise ValueError("提前停止未包含指定的换向或分段读数")
    # A two-point BE endpoint may precede the first live frame. Require
    # independent raw verification instead of inventing a live bookmark.
    if case == "be-ratio" and not stop:
        from voltlab.acquisition.we1_record import verify

        [(name, (_, x, y, _))] = items
        endpoint = verify(name.metadata["WE1 原始记录"]).trace["series"]["endpoint"]
        if (
            endpoint != name.metadata["截止证据"]
            or endpoint["reasons"] != ["ratio"]
            or endpoint["index"] != len(x)
            or len(x) != len(y)
            or len(x) < 2
            or not np.isfinite([x, y]).all()
            or not 0 <= endpoint["ratio_pct"] < 90
            or abs(endpoint["charge_C"]) >= 5e-6
            or mark is not None
        ):
            raise ValueError("BE 电流比未独立触发或原码不符")
        return dict(
            file=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            state=state,
            points=len(x),
            marked=None,
            channels=1,
            planned=plan["program"]["points"],
            ratio_pct=endpoint["ratio_pct"],
        )
    cut, _, label = sessions.load(path, mark, cut=True)
    n, m = len(items[0][1][1]), len(cut[0][1][1])
    if label != "bookmark" or not 2 <= m <= n:
        raise ValueError("WE1 标记点数异常")
    for (name, data), (prefix, view) in zip(items, cut, strict=True):
        if len(data[1]) != n or data[0] != view[0]:
            raise ValueError("通道不同步")
        for a, b in zip(data[1:], view[1:], strict=True):
            if a is not None and (not np.all(np.isfinite(a)) or not np.array_equal(a[:m], b)):
                raise ValueError("实时分析标记与重开原始前缀不一致")
        if "externalImpedance" in plan["program"]:
            if (
                name.frames[:m] != prefix.frames
                or len(name.frames) != n
                or name.metadata.get("端口关闭") is not True
                or name.metadata.get("退出序列") != "已发送"
            ):
                raise ValueError("外接阻抗原码或退出存档不完整")
    return dict(
        file=path.name,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        state=state,
        points=n,
        marked=m,
        channels=len(items),
        planned=plan["program"]["points"],
    )


def measure(api, case, port, stop, folder):
    offer = review(api, case)
    if link660.candidates() != [port] or device_gate.blocked(port):
        raise ValueError("工作站端口不唯一或正在占用")
    link660.require_idle()
    started = call(
        api,
        "instrumentPlanStart",
        token=offer["token"],
        confirmed=True,
        scope=scope_for(case),
        port=port,
        paper={},
        acceptNativeFrequencyGrid=offer["row"]["tech"] == "eis",
        acceptRdeDisconnected=offer["row"]["tech"] == "hmv",
        acceptVariableEndpoint=offer["program"]["points"] is None,
    )
    return observe(api, case, port, stop, folder, started)


# Include the first reversal or segment switch in the retained prefix.
STOP_AT = {
    "asymmetric": 11,
    "linear": 9,
    "timed-cp": 24,
    "cv-volt": 1050,
    "steps": 125,
    "phases": 70,
    "hold-reverse": 52,
    "ramp": 220,
}


def observe(api, case, port, stop, folder, started, *, log="trace.json"):
    run = api._session
    mark, frames = None, []
    low_stop = case == "low" and stop
    pending = None
    terminal_only = case == "be-ratio" and not stop
    deadline = monotonic() + {
        "it-extended": 225,
        "it-continuous": 540,
        "it-counter": 850,
        "low": 75,
        "time-extended": 85,
        "cv-automatic": 60,
        "cv-cycles": 65,
    }.get(case, 40)
    try:
        while run.thread.is_alive():
            if monotonic() > deadline:
                raise TimeoutError("请求停止，等待在途采样退出")
            if low_stop and frames and run.count >= 7:
                # Window status opens only after the request body is on the wire.
                # End while receiving a 50-byte phase sum, never during setup.
                steps = run.trace.get("steps", ())
                if (
                    steps
                    and steps[-1]["slot"] == 53
                    and not steps[-1]["complete"]
                    and monotonic() < run._preview_until
                ):
                    pending = dict(step=len(steps), prior=run.count, slot=53)
                    call(api, "end")
                    break
            if (
                not terminal_only
                and run.accepting
                and max(run.counts) >= 2
                and (not frames or sum(run.counts) > frames[-1])
            ):
                if mark is None:
                    mark = call(api, "pin", note="WE1 实时核对")
                status = call(api, "poll")
                if status.get("frame") and status["state"] == "running":
                    frames.append(status["points"])
                    if stop and not low_stop and status["points"] >= STOP_AT.get(case, 2):
                        call(api, "end")
                        break
            sleep(0.75 if case == "it-counter" else 0.35 if case == "it-continuous" else 0.012)
    finally:
        # close() always signals operator cancellation. A natural end must
        # leave that signal untouched so the queue may validate its receipt.
        if run.thread.is_alive():
            run.close()
        else:
            run.thread.join()
        with (folder / log).open("x", encoding="utf-8") as fp:
            json.dump(run.trace, fp, allow_nan=False)
    terminal = call(api, "poll")
    if run.error or getattr(run, "message", ""):
        raise ValueError(run.error or run.message)
    if not (
        (terminal_only or (frames and mark))
        and run.path == folder / started["record"]
        and run.trace.get("closed") is True
        and run.trace.get("exit_sequence") == "sent"
        and not device_gate.blocked(port)
        and all(x["complete"] for x in run.trace["steps"])
    ):
        raise ValueError("实收帧、退出、记录或端口释放未确认")
    checked = check_record(run.path, case, stop, mark)
    if case in ("strip", "hold", "hold-reverse", "pre-charge", "potential"):
        if (
            terminal["capture"]["counts"] != [checked["points"], checked["monitor"]]
            or terminal["state"] != checked["state"]
        ):
            raise ValueError("双通道时间轴与重开不符")
    elif terminal["points"] != checked["points"] or terminal["state"] != checked["state"]:
        raise ValueError("实时终态与重开不符")
    if low_stop:
        if pending is None or checked["points"] != pending["prior"] + 1:
            raise ValueError("提前停止时未能确认在途相位窗已完整保存")
        steps = run.trace["steps"]
        if steps[pending["step"] - 1].get("bytes") != 50 or any(
            step["slot"] in (53, 99, 100) for step in steps[pending["step"] :]
        ):
            raise ValueError("低频窗接收长度或提前停止后的请求序列不符")
        checked["stopWindow"] = pending
    return dict(**checked, frames=frames, mark=mark, closed=True, exit_sent=True, lock_released=True)


QUEUE = ("negative-charge", "zero-time")


def check_cutoff(case, items):
    name, (_, x, _, _) = items[0]
    endpoint = name.metadata["截止证据"]
    q = name.source["接收累积电量 / C"]
    limit = float(np.float32(5e-6))
    if (
        len(q) != len(x)
        or endpoint["index"] != len(q)
        or endpoint["charge_C"] != q[-1]
        or np.any(abs(q[:-1]) >= limit)
        or (case == QUEUE[0] and (endpoint["reasons"] != ["charge"] or q[-1] > -limit))
        or (case == QUEUE[1] and (endpoint["reasons"] != ["time"] or len(q) != 6 or abs(q[-1]) >= limit))
    ):
        raise ValueError("连续 i-t 截止原因或原始带符号电量不符")
    return endpoint


def check_queue(folder, key, records):
    from voltlab.workflow import sequence_receipt, worklist

    with patch.object(sessions, "home", return_value=folder):
        group = worklist.load(key)
        if group["state"] != "complete" or len({r["file"] for r in records}) != len(QUEUE):
            raise ValueError("连续 i-t 未全部完成或文件重复")
        for case, step, record in zip(QUEUE, group["steps"], records, strict=True):
            path = worklist.record_path(step)
            items, _, state = sequence_receipt.inspect(group, step, path)
            if (
                state != "complete"
                or path.name != record["file"]
                or step["plan"] != design(case)
                or check_cutoff(case, items) != record["endpoint"]
                or check_record(path, case, False, record["mark"])["sha256"] != record["sha256"]
            ):
                raise ValueError("连续 i-t 重开记录不符")


def authorize_queue(api, port, cases):
    steps = [dict(row=design(case), scope=SCOPE) for case in cases]
    group = call(api, "deviceQueueReview", title="WE1 " + steps[0]["row"]["tech"], port=port, steps=steps)
    if (
        group["port"] != port
        or group["parent"]
        or [dict(row=s["plan"]["row"], scope=s["scope"]) for s in group["steps"]] != steps
    ):
        raise ValueError("WE1 队列审核计划不符")
    return call(
        api,
        "deviceQueueConfirm",
        key=group["key"],
        port=port,
        firstScope=SCOPE,
        confirmed=True,
        recoveryConfirmed=False,
        **(dict(acceptChargeEndpoint=True) if cases == QUEUE else {}),
    )


def queue(api, port, folder):
    auth = authorize_queue(api, port, QUEUE)
    records = []
    for i, case in enumerate(QUEUE):
        if auth["index"] != i or link660.candidates() != [port] or device_gate.blocked(port):
            raise ValueError("序号或设备状态异常，未启动下一段")
        link660.require_idle()
        started = call(api, "deviceQueueAdvance", **auth)
        result = observe(api, case, port, False, folder, started, log=f"{case}.json")
        items, _, _ = sessions.load(folder / result["file"])
        result["endpoint"] = check_cutoff(case, items)
        receipt = call(api, "deviceQueueFinish", **auth, record=result["file"])
        more = i + 1 < len(QUEUE)
        if receipt["state"] != ("running" if more else "complete") or receipt["done"] != i + 1:
            raise ValueError("连续 i-t 结束回执异常，未授权下一段")
        records.append(result)
        if more:
            auth.update(index=receipt["index"], permit=receipt["permit"])
    check_queue(folder, auth["key"], records)
    return dict(key=auth["key"], records=records)


def check_guard(folder, key):
    from voltlab.acquisition.trailer import MARKER
    from voltlab.workflow import sequence_receipt, worklist

    with patch.object(sessions, "home", return_value=folder):
        group = worklist.load(key)
        first, pending = group["steps"]
        path = worklist.record_path(first)
        items, _, state = sequence_receipt.inspect(group, first, path)
        [(name, (_, x, y, _))] = items
        trace = json.loads((folder / "trace.json").read_bytes())
        marker = trace["stop"]
        series = trace["series"]
        if (
            group["state"] != "stopped"
            or pending["state"] != "pending"
            or pending["file"]
            or pending["plan"] != design("be")
            or any(step["scope"] != SCOPE for step in group["steps"])
            or state != "incomplete"
            or first["state"] != state
            or first["plan"] != design("be-limit")
            or "20 点保护" not in first["error"]
            or list(folder.glob("*.vlt")) != [path]
            or "截止证据" in name.metadata
            or "endpoint" in series
            or len(x) != 20
            or series["received"] != 20
            or series["state"] != "interrupted"
            or not np.array_equal(y, [r["value"] for r in series["readings"]])
            or not y[0]
            or not np.all(abs(y / y[0]) >= 0.2)
            or marker["sent"] != 2
            or marker["format"] != 1
            or marker["marker_bytes"] != len(MARKER)
            or marker["excess_bytes"] != 0
            or trace["closed"] is not True
            or trace["exit_sequence"] != "sent"
            or not all(s["complete"] for s in trace["steps"])
        ):
            raise ValueError("BE 未达限保护、原始数据或队列暂停证据不完整")
        return dict(
            key=key,
            points=len(x),
            state=state,
            pending=True,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )


def guard_queue(api, port, folder):
    # Deliberately issue only one advance. A second pending BE row must not run.
    auth = authorize_queue(api, port, ("be-limit", "be"))
    if auth["index"] != 0 or link660.candidates() != [port] or device_gate.blocked(port):
        raise ValueError("BE 未达限核查的端口或计划异常")
    link660.require_idle()
    started = call(api, "deviceQueueAdvance", **auth)
    run = api._session
    try:
        run.thread.join(15)
        if run.thread.is_alive():
            run.close()
            raise TimeoutError("未能在规定时间内观察到 BE 保护")
    finally:
        with (folder / "trace.json").open("x", encoding="utf-8") as fp:
            json.dump(run.trace, fp, allow_nan=False)
    status = call(api, "poll")
    receipt = call(api, "deviceQueueFinish", **auth, record=started["record"])
    if (
        status["state"] != "error"
        or receipt["state"] != "stopped"
        or receipt["done"] != 0
        or "permit" in receipt
        or device_gate.blocked(port)
    ):
        raise ValueError("BE 未达限保护或队列停止未确认")
    return check_guard(folder, auth["key"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choices = [case for case in CASES if case != "be-limit"]
    parser.add_argument("--case", choices=(*choices, "it-queue", "be-guard-queue"), required=True)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--port", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--we1-connected", action="store_true", required=True)
    parser.add_argument("--rde-disconnected", action="store_true")
    args = parser.parse_args(argv)
    hmv = args.case in CASES and CASES[args.case][0] == "hmv"
    if args.case in ("hold", "hold-reverse") and args.stop != (args.case == "hold-reverse"):
        parser.error("hold is a full run, hold-reverse requires --stop")
    if hmv and args.stop:
        parser.error("HMV 零转速验收需收齐方案中的全部采样点")
    if hmv and not args.rde_disconnected:
        parser.error("零转速测试需明确核实工作站背面两个 RDE 口均空置")
    if (
        not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port)
        or not args.output.is_absolute()
        or args.output.exists()
    ):
        parser.error("须指定有效端口与未使用的绝对路径")
    if args.case == "it-hour" and not args.stop:
        parser.error("长计划前缀核查须指定提前停止")
    if (
        args.case
        in ("it-queue", "be-guard-queue", "be-ratio", "strip", "pre-charge", "potential", "dual-width")
        and args.stop
    ):
        parser.error("本项核查需要观察自动截止，不能指定提前停止")
    args.output.mkdir()
    with (
        patch.object(sessions, "home", return_value=args.output),
        (args.output / "result.json").open("x", encoding="utf-8") as log,
    ):
        api = Api()
        try:
            if args.case == "be-guard-queue":
                result = guard_queue(api, args.port, args.output)
            elif args.case == "it-queue":
                result = queue(api, args.port, args.output)
            else:
                result = measure(api, args.case, args.port, args.stop, args.output)
        except Exception as exc:
            result = dict(error=str(exc) or type(exc).__name__, blocked=device_gate.blocked(args.port))
        finally:
            api._shutdown()
        line = json.dumps(dict(case=args.case, stop=args.stop, **result), allow_nan=False)
        print(line, file=log)
        print(line)
        return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
