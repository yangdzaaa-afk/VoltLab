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
METHODS = ("CV", "i-t", "CA", "CC", *PULSES)


def exercise(api, port, stop, with_spot, internal=None):
    evaluate, until, click = controls(api._window)
    loaded = "$('plot').naturalWidth > 0 && !$('plot').classList.contains('pending')"
    until(loaded + " && view === 'wave'", "实验设计")
    evaluate("method('cv'); true" if internal else "method('ocp'); true")
    click("#benchStart")
    until("$('benchTarget')?.value==='remote' && $('benchPort')", "实验电脑入口")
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
    if internal in PULSES:
        evaluate("""
            $('benchPulseWidth').value='15'
            $('benchPeriod').value='200'
            $('benchDirection').value='down'
            if ($('benchChannel')) $('benchChannel').value='1'
            $('benchDirection').onchange()
            true
        """)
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
    count = (
        30 if internal in PULSES else 200 if internal in ("CA", "CC") else 60 if internal == "CV" else 120
    )
    title = "内置电阻" if internal else "空载"
    click("#benchIsolated")
    until(
        f"$('benchTarget').value==='remote' && $('benchPlan').textContent.includes('{count} 点')"
        " && !$('benchBegin').disabled",
        "校验计划",
    )
    click("#benchBegin")
    until(loaded + " && playing && signalInput.device && livePointCount >= 4", "收到首帧")
    if evaluate("signalInput.internal") != bool(internal):
        raise ValueError("工作站检查来源不符")
    run = api._session
    if sessions.load(run.path)[2] != "incomplete":
        raise ValueError("实时记录状态异常")
    click("#snapshot")
    until("!paused && !$('box').open && $('live').textContent.includes('1 次')", "实时标记")
    if stop:
        click("#finish")
    until(loaded + f" && !playing && !signalInput.active && files.at(-1)[0].includes('{title}')", "结束")
    if internal:
        until(
            "files.at(-1)[5] === 'internal' && $('shift').textContent.includes('内置电阻')",
            "检查数据标记",
        )
        metric = (
            "最新"
            if internal in PULSES
            else "段均值"
            if internal in ("CA", "CC")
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
    if internal == "SWV":
        until("axes.bench?.label === '正向' && files.length >= 3", "方波实时通道")
        evaluate("selectFiles([files.length - 1]); schedule(); true")
        until(loaded + " && axes.bench?.label === '反向'", "切换方波反向通道")
    items, settings, state = sessions.load(run.path)
    if len(items) != (3 if internal == "SWV" else 1):
        raise ValueError("未恢复全部通道")
    if internal == "SWV" and settings["capture"]["channel"] != 1:
        raise ValueError("方波实时通道序号有误")
    name, (_, times, _, _) = items[0]
    (mark,) = [item for item in sessions.timeline(run.path) if item["note"]]
    history = sessions.load(run.path, mark["seq"], cut=True)[0][0][1][1]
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
