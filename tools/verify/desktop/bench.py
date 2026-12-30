"""Opt-in end-to-end verification for an isolated lab station. Opens a real port.

Excluded from offline checks. Requires an operator-provided private station
profile, the exact remote COM port and explicit confirmation of disconnection.
"""

import argparse
import json
import traceback
from pathlib import Path
from unittest.mock import patch

from tools.check_desktop import controls
from voltlab.acquisition.station import configured
from voltlab.workflow import sessions

PULSES = ("DPV", "NPV", "SWV", "DNPV")
TIMED = ("DPA", "DDPA", "TPA")
ALTERNATING = ("ACV", "SHACV")
SPECTRAL = ("IMPE", "IMPT")
METHODS = ("CV", "i-t", "CA", "CC", "STEP", *PULSES, *TIMED, *ALTERNATING, *SPECTRAL, "IMP")


def exercise(api, port, stop, with_spot, internal=None):
    evaluate, until, click = controls(
        api._window, timeout=180 if internal == "IMP" else 35 if internal in SPECTRAL else 15
    )
    loaded = "$('plot').naturalWidth > 0 && !$('plot').classList.contains('pending')"
    until(loaded + " && view === 'wave'", "实验设计")
    evaluate("method('cv'); true" if internal else "method('ocp'); true")
    click("#benchStart")
    until("$('benchTarget')?.value==='local' && $('benchPort')", "本机 USB 为默认连接")
    evaluate("$('benchTarget').value='remote'; $('benchTarget').onchange(); true")
    until("$('benchTarget').value==='remote' && !$('benchTarget').disabled", "明确选择远程验收")
    if evaluate("$('benchPort').value") != port:
        issue = evaluate("$('benchIssue')?.textContent") or "实验电脑端口与预期不一致"
        raise ValueError(f"{issue}，未执行采集")
    if with_spot:
        click("#benchIsolated")
        click("#benchSpot")
        until("$('benchValue')?.textContent.includes('端口已关闭')", "单次空载读数")
        if evaluate("$('benchIsolated').checked"):
            raise ValueError("单次读数后没有清除确认状态")
    if internal:
        if with_spot or internal not in METHODS:
            raise ValueError("请核对待验收的内置电阻方法")
        click("#benchIsolated")
        evaluate(f"""
            $('benchMethod').value='{internal}'
            $('benchMethod').onchange()
            true
        """)
        until(
            "!$('benchIsolated').checked && $('benchSpot').hidden && $('benchBegin').disabled", "重新确认"
        )
    if internal == "IMP":
        upper = 1 if stop else 80000
        evaluate(f"""
            $('benchBand').value='{upper}-0.1'
            $('benchBand').onchange()
            $('benchDensity').value='10'
            $('benchPlot').value='bode'
            $('benchDensity').onchange()
            true
        """)
    elif internal in SPECTRAL:
        evaluate("""
            $('benchProbeFrequency').value='3000'
            if ($('benchProbeStep')) $('benchProbeStep').value='2'
            if ($('benchDirection')) $('benchDirection').value='down'
            if ($('benchProbeCount')) $('benchProbeCount').value='10'
            $('benchChannel').value='1'
            $('benchProbeFrequency').onchange()
            true
        """)
    elif internal in ALTERNATING:
        evaluate("""
            $('benchWidth').value='20'
            $('benchFrequency').value='50'
            $('benchDirection').value='down'
            $('benchChannel').value='1'
            $('benchFrequency').onchange()
            true
        """)
    elif internal in TIMED:
        evaluate("""
            $('benchPhaseWidth').value='10'
            $('benchCycles').value='20'
            $('benchPhase').value=$('benchMethod').value==='DDPA'?'50':'100'
            $('benchPolarity').value='up'
            if ($('benchChannel')) $('benchChannel').value='1'
            $('benchPolarity').onchange()
            true
        """)
    elif internal in PULSES:
        evaluate("""
            $('benchPulseWidth').value='15'
            $('benchPeriod').value='200'
            $('benchDirection').value='down'
            if ($('benchChannel')) $('benchChannel').value='1'
            $('benchDirection').onchange()
            true
        """)
    elif internal == "STEP":
        evaluate("""
            $('benchStepInterval').value='50'
            $('benchStepCycles').value='2'
            $('benchTimePlot').value='raw'
            $('benchStepInterval').onchange()
            true
        """)
        if not evaluate("""[5,-5,0].every((mv,i)=>+$('benchStepMv'+i).value===mv &&
            +$('benchStepMs'+i).value===[1000,1500,500][i])"""):
            raise ValueError("STEP 分步表与预期不符")
    elif internal in ("CA", "CC"):
        evaluate("""
            $('benchSegments').value='2'
            $('benchHold').value='2000'
            $('benchAmplitude').value='15'
            $('benchPolarity').value='down'
            $('benchPolarity').onchange()
            true
        """)
    elif internal == "CV":
        evaluate("""
            $('benchWidth').value='20'
            $('benchRate').value='10'
            $('benchRate').onchange()
            true
        """)
    else:
        evaluate("""
            if ($('benchLevel')) $('benchLevel').value='5'
            $('benchDuration').value='6'
            $('benchInterval').value='0.05'
            $('benchInterval').onchange()
            true
        """)
    if internal == "i-t":
        evaluate("$('benchTimePlot').value='chargeTime'; $('benchTimePlot').onchange(); true")
    count = (
        (11 if stop else 60)
        if internal == "IMP"
        else 11
        if internal == "IMPE"
        else 10
        if internal == "IMPT"
        else 20
        if internal in (*TIMED, *ALTERNATING)
        else 30
        if internal in PULSES
        else 200
        if internal in ("CA", "CC")
        else 60
        if internal == "CV"
        else 120
    )
    title = "内置电阻" if internal else "空载"
    click("#benchIsolated")
    until(
        f"$('benchTarget').value==='remote' && $('benchPlan').textContent.includes('{count} 点')"
        " && !$('benchBegin').disabled",
        "校验计划",
    )
    click("#benchBegin")
    failed = "!playing && /已保存单个|保留片段|未生成记录|写入异常/.test($('live').textContent)"
    until(
        loaded + " && playing && signalInput.device && livePointCount >= 4 || (" + failed + ")",
        "收到首帧",
    )
    if evaluate(failed):
        raise IOError(evaluate("$('live').title || $('live').textContent"))
    if evaluate("signalInput.internal") != bool(internal):
        raise ValueError("工作站检查来源不符")
    run = api._session
    if sessions.load(run.path)[2] != "incomplete":
        raise ValueError("实时记录状态异常")
    switched = internal in ("DPA", "DDPA", "SWV", *ALTERNATING, *SPECTRAL)
    if switched:
        expected = (
            "Im"
            if internal in SPECTRAL
            else "通道 3"
            if internal == "DDPA"
            else "正交"
            if internal in ALTERNATING
            else "反向"
        )
        until(
            "!$('liveChannel').hidden && !$('liveChannel').disabled && $('liveChannel').value==='1'",
            "首次显示通道",
        )
        evaluate("$('liveChannel').value='2'; $('liveChannel').onchange(); true")
        until(
            loaded
            + f" && playing && axes.bench?.label==='{expected}' && !$('snapshot').disabled && checked().join()==='2'",
            "采集中切换通道",
        )
    if internal == "IMP":
        until(
            "playing && $('mode').value==='bode' && !livePending && axes.bench?.impedance>0", "扫频幅值"
        )
        click("#modes [data-mode=phase]")
        until(
            loaded
            + " && playing && $('mode').value==='phase' && !livePending && axes.y[1]<10 && !$('snapshot').disabled",
            "边测边切到相位",
        )
        if not stop:
            until("playing && livePointCount >= 33 && !$('snapshot').disabled", "跨段标记")
    if internal in ("i-t", "CA", "STEP"):
        start_label = "Charge" if internal == "i-t" else "Current"
        until(
            f"playing && axes.labels?.[1].startsWith('{start_label} (') && !livePending", "时间曲线首图"
        )
        target = "currentRatio" if internal == "i-t" else "chargeTime"
        click(f"#modes [data-mode={target}]")
        label = "|I" if internal == "i-t" else "Charge"
        until(
            loaded
            + f" && playing && $('mode').value==='{target}' && !livePending && axes.labels?.[1].startsWith('{label}') && !$('snapshot').disabled",
            "切换时间曲线",
        )
    if internal == "STEP":
        until(
            "playing && axes.bench?.cycle===2 && axes.bench?.phase>=1 && !$('snapshot').disabled",
            "跨轮标记",
        )
    click("#snapshot")
    edits = 2 if switched or internal in ("IMP", "i-t", "CA", "STEP") else 1
    until(f"!paused && !$('box').open && $('live').textContent.includes('{edits} 次')", "实时标记")
    if stop:
        click("#finish")
    until(loaded + f" && !playing && !signalInput.active && files.at(-1)[0].includes('{title}')", "结束")
    if internal:
        until(
            "files.at(-1)[5] === 'internal' && $('shift').textContent.includes('内置电阻')",
            "检查数据标记",
        )
        metric = (
            "阻抗"
            if internal in (*SPECTRAL, "IMP")
            else "最新"
            if internal in (*PULSES, *TIMED, *ALTERNATING)
            else "段均值"
            if internal in ("CA", "CC", "STEP")
            else "拟合电阻"
            if internal == "CV"
            else "平均电流"
        )
        until(
            f"$('resistorStats').textContent.includes('{metric}') && axes.bench?.n===files.at(-1)[2]",
            "复核实时统计",
        )
        if internal == "CV" and evaluate("files.at(-1)[3]") != 10:
            raise ValueError("界面扫速单位错误")
    if switched:
        until(
            f"$('liveChannel').hidden && axes.bench?.label==='{expected}' && checked().join()==='2'",
            "保持选定通道",
        )
    items, settings, state = sessions.load(run.path)
    if len(items) != (4 if internal == "DDPA" else 3 if switched else 1):
        raise ValueError("未恢复全部通道")
    if switched and settings["capture"]["channel"] != 2:
        raise ValueError("实时通道序号有误")
    name, (_, times, _, _) = items[0]
    (mark,) = [item for item in sessions.timeline(run.path) if item["note"]]
    saved, opts, _ = sessions.load(run.path, mark["seq"], cut=True)
    history = saved[0][1][1]
    if internal in ("i-t", "CA", "STEP"):
        if settings["mode"] != target or opts["mode"] != target:
            raise ValueError("未恢复采集中选择的时间曲线")
        column = "接收累积电量 / C"
        if list(saved[0][0].source[column]) != list(name.source[column][: len(history)]):
            raise ValueError("电量标记点数或电量读数不匹配")
    if internal == "STEP":
        expected = [
            (i, j, v)
            for i in (1, 2)
            for j, v, n in ((1, 0.005, 20), (2, -0.005, 30), (3, 0, 10))
            for _ in range(n)
        ]
        fields = ("循环号", "阶跃号", "名义阶跃电位 / V")
        for record, size in ((name, len(times)), (saved[0][0], len(history))):
            if (
                size <= 60
                or list(zip(*(record.source[k] for k in fields), strict=True)) != expected[:size]
            ):
                raise ValueError("STEP 跨轮标记与原始分段不符")
    if internal == "IMP" and (
        settings["mode"] != "phase"
        or opts["mode"] != "phase"
        or set(map(len, name.frames)) != ({50} if stop else {12288, 6144, 50})
        or not name.source
        or not 0 < float(name.source["合成器频率 / Hz"][-1]) <= 1.01
        or len(name.source["幅值 / Ω"]) != len(times)
    ):
        raise ValueError("未恢复扫频图或频点")
    if internal in (*SPECTRAL, "IMP") and (
        len(name.frames) != len(times) or any(n.frames != name.frames[: len(history)] for n, _ in saved)
    ):
        raise ValueError("原始波形和标记点数不一致")
    if switched and opts["capture"]["channel"] != 2:
        raise ValueError("标记未恢复显示通道")
    if (
        state != ("stopped" if stop else "complete")
        or len(history) != mark["points"]
        or mark["note"] != ("内置电阻检查标记" if internal else "空载采集标记")
        or not 2 <= len(history) <= len(times) <= count
        or (len(times) == count) == stop
        or name.metadata.get("连接位置") != "实验电脑 USB"
        or name.metadata.get("退出序列") != "已发送"
        or name.metadata.get("端口关闭") is not True
        or name.metadata.get("恢复提示")
        or settings["capture"]["origin"] != ("internal" if internal else "isolated")
        or name.technique != (internal or "OCPT")
        or (internal and name.metadata.get("启动检查", {}).get("passed") is not True)
        or (internal and (settings.get("shift") or settings.get("area")))
    ):
        raise ValueError("恢复记录、实时标记、退出检查或点数与预期不符")
    return dict(
        record=run.path.name, marked=len(history), samples=len(times), state=state, port_closed=True
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--isolated", required=True, action="store_true")
    parser.add_argument("--stop", action="store_true", help="Stop after the first live bookmark.")
    parser.add_argument("--internal", choices=METHODS, help="Test only the built-in resistor.")
    parser.add_argument("--spot", action="store_true", help="First take a separate input reading.")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    remote = configured()
    if not remote or remote.port != args.port or not args.isolated or not args.folder.is_dir():
        parser.error("检查实验电脑配置、串口、断开确认和保存目录")
    import webview

    from voltlab.desktop.windows import Windows

    with patch.object(sessions, "home", return_value=args.folder.resolve()):
        host = Windows(hidden=True)
        api = host.create()
        outcome = []

        def verify():
            try:
                outcome.append(exercise(api, args.port, args.stop, args.spot, args.internal))
            except Exception:
                traceback.print_exc()
            finally:
                for window in reversed(list(webview.windows)):
                    window.destroy()

        try:
            webview.start(verify, gui="edgechromium", private_mode=True)
        finally:
            host.shutdown()
        if not outcome:
            raise SystemExit("未完成实机检查，请核对记录和仪器状态")
        print(json.dumps(outcome[0]))


if __name__ == "__main__":
    main()
