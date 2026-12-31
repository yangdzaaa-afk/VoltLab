"""Run the WE1 design, review, live and archive UI using only a synthetic port."""

import argparse
import json
import tempfile
import threading
import traceback
from pathlib import Path
from time import monotonic

from pytest import MonkeyPatch

from tests.desktop import test_be_endpoint, test_cp_switching, test_we1_plan
from tools.check_desktop import controls
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import station, we1_check
from voltlab.desktop.controllers import capture, files, planning
from voltlab.desktop.windows import Windows
from voltlab.workflow import sessions

PASSIVE_CASES = {
    "ftacv": (8192, 4128, "外接往返"),
    "ipad": (83, 10, "83 轮"),
    "ssf": (15, 10, "起始电位 5 mV"),
    "scv": (27, 9, "阶梯周期 125 ms"),
    "tafel": (25, 8, "扫速 2.5 mV/s"),
    "tafel-return": (50, 29, "首段退出确认"),
    "acv": (17, 5, "80 Hz"),
    "shacv": (10, 4, "50 Hz"),
    "ca": (85, 17, "17 点"),
    "cc": (44, 11, "11 点"),
    "step": (110, 10, "11 次循环"),
}


MODULATED = {"hmv": ([5], [3]), "psa": ([13, 127], [6, 127])}


def scenario(case):
    if case in MODULATED:
        from tests.desktop import test_modulated_capture

        return test_modulated_capture.scenario(case)
    if case in PASSIVE_CASES:
        from tests.desktop import (
            test_ac_sweep,
            test_linear_steps,
            test_phase_sequences,
            test_step_sequences,
        )

        row = design("pulse-" + case.removesuffix("-return"))
        fields = {
            "ipad": test_phase_sequences.IPAD,
            "ssf": test_phase_sequences.SSF,
            "scv": test_linear_steps.SCV,
            "tafel": test_linear_steps.TAFEL,
            "tafel-return": dict(test_linear_steps.TAFEL, segments="2"),
            "ftacv": dict(segments="2"),
            "acv": test_ac_sweep.UP,
            "shacv": test_ac_sweep.DOWN,
        }
        row["fields"].update(
            fields[case] if case in fields else getattr(test_step_sequences, case.upper())
        )
        return row
    return (
        test_cp_switching.switch_row()
        if case == "cp-potential"
        else design("pre-charge" if case == "pre-stop" else case)
    )


def exercise(api, case, home, release):
    ev, until, click = controls(api._window, timeout=8)
    plot = "$('plot').naturalWidth > 0 && !$('plot').classList.contains('pending')"
    until(plot + " && view==='wave'", "实验设计")
    row = scenario(case)
    fields, tech = row["fields"], row["tech"]
    ev(f"setBasis('raw');pick('{tech}');true")
    channels = 3 if case in ("acv", "shacv") else 1
    clock_field = (
        "modfreq"
        if case == "hmv"
        else "repeat"
        if case == "ipad"
        else "freq"
        if case == "ftacv"
        else "period"
        if channels == 3 or case == "scv"
        else "slow"
        if tech == "tafel"
        else "fast"
        if case in ("ca", "cc")
        else "dt"
    )
    until(f"tech==='{tech}' && $('field_{clock_field}')", "选择方法")
    ev(
        "for (const [k,v] of Object.entries("
        + json.dumps(fields)
        + ")) { $('field_'+k).value=v }; schedule(0);true"
    )
    until(plot + " && !$('runPlanBench').disabled", "参数检查")
    click("#runPlanBench")
    until("$('box').open && $('body').textContent.includes('WE1')", "核对台架")
    if not ev("$('body').querySelector('strong')?.textContent.includes('WE1')"):
        ev(
            "[...$('body').querySelectorAll('button')].find(b=>b.textContent.includes('WE1')).click();true"
        )
    until(
        "$('body').querySelector('button.primary') && $('body').querySelector('input[type=checkbox]')",
        "确认页",
    )
    note = ev("$('body').textContent")
    if case in MODULATED:
        assert "已实测部分参数组合" in note, note
        assert ("零转速" if case == "hmv" else "溶出采样间隔 10 ms") in note, note
    elif case in PASSIVE_CASES:
        assert PASSIVE_CASES[case][2] in note and "已实测部分参数组合" in note, note
    elif case in ("pre-charge", "pre-stop"):
        assert "无预电解" not in note and all(
            text in note
            for text in ("预电解", "6 点", "首个采样窗的平均电流", "60 µA", "12 µC", "正式段最多 40 点")
        ), note
    elif case == "cp-potential":
        assert all(
            text in note
            for text in (
                "保持段电流 35 点",
                "电位优先",
                "未采到限值",
                "±50 mV",
                "每段最多 40/30",
                "最多 145 点",
            )
        ), note
    else:
        assert ("保持段电流 25 点" if tech == "cp" else "60 点（19.98 s）") in note, note
    assert ev("$('body').querySelector('button.primary').disabled")
    ev("for (const b of $('body').querySelectorAll('input[type=checkbox]')) b.click();true")
    click("#body button.primary")
    until(plot + " && playing && signalInput.we1 && livePointCount>=2 && !$('snapshot').disabled", "采集")
    if case == "pre-stop":
        click("#finish")
        until(
            "!playing && $('live').textContent.includes('预电解已停止｜正式电解未启动')", "预电解单独停止"
        )
        (saved,) = home.glob("*.vlt")
        items, _, state = sessions.load(saved)
        assert state == "stopped" and [len(d[1]) for _, d in items] == [0, 3]
        assert items[1][0].metadata["阶段结果"] == "预电解已停止｜正式电解未启动"
        return dict(method=tech, channels=[0, 3], main=False)
    if tech == "cp":
        until("[...$('liveChannel').options].some(o=>o.value==='1' && !o.disabled)", "电流通道")
        until(
            "$('live').textContent.includes('I原始') && $('live').textContent.includes('E设定')"
            " && !$('live').textContent.includes('E原始')",
            "未切换图窗时显示最新实测电流和保持设定电位",
        )
        ev("$('liveChannel').value='1';$('liveChannel').dispatchEvent(new Event('change'));true")
        until(plot + " && activeKind==='t' && $('liveChannel').value==='1'", "切换至保持电流")
    click("#snapshot")
    if case in PASSIVE_CASES:
        # At a block boundary the marker may already be durable before the
        # first poll. Check its exact position on disk and in history below.
        until("/标记正在落盘|1 次已保存分析标记/.test($('live').textContent)", "实时标记")
    else:
        until("$('live').textContent.includes('1 次已保存分析标记')", "实时标记")
    release.set()
    until(plot + " && !playing && !signalInput.active && files.length>0", "采集完成")
    (saved,) = home.glob("*.vlt")
    items, settings, state = sessions.load(saved)
    assert state == "complete", state
    counts = [len(data[1]) for _, data in items]
    assert counts == (
        MODULATED[case][0]
        if case in MODULATED
        else [PASSIVE_CASES[case][0]] * channels
        if case in PASSIVE_CASES
        else [8, 6]
        if case == "pre-charge"
        else [31, 35]
        if case == "cp-potential"
        else [70, 25]
        if tech == "cp"
        else [25]
    ), counts
    assert settings["capture"]["channel"] == (1 if tech == "cp" else 0)
    click("#archive")
    until("$('recordPane')?.querySelector('.eventLink')", "归档")
    click("#recordPane .historyList > div:not([hidden]) .eventLink")
    until("$('eventPane')?.textContent.includes('WE1 采集标记')", "记录标记")
    ev("[...$('eventPane').querySelectorAll('button')].find(b=>b.textContent==='回到此时').click();true")
    until(plot + " && !$('box').open && $('live').textContent.includes('已恢复至标记点')", "重开标记")
    mark = sessions.timeline(saved)[0]["points"]
    prefix = (
        MODULATED[case][1]
        if case in MODULATED
        else [PASSIVE_CASES[case][1]] * channels
        if case in PASSIVE_CASES
        else [4, 6]
        if case == "pre-charge"
        else [10, 8]
        if case == "cp-potential"
        else [40, 7]
        if tech == "cp"
        else [10]
    )
    # Three simultaneous AC components are one acquired sample. Only
    # asynchronous phase channels (CP and BE) have additive lengths.
    assert mark == (prefix[0] if channels == 3 else sum(prefix)), (mark, prefix)
    if case in PASSIVE_CASES:
        from voltlab.workflow.passive_record import verify

        verify(items, settings, state)
        cut, _, kind = sessions.load(saved, sessions.timeline(saved)[0]["seq"], cut=True)
        assert kind == "bookmark" and [len(data[1]) for _, data in cut] == prefix
        verify(cut, settings, kind, prefix=True)
        if case == "ftacv":
            from voltlab.workflow import ft_alignment

            assert "傅里叶分析" in note
            assert not ft_alignment.review(cut[0])
            turn = ft_alignment.review(items[0])
            assert turn and turn.report["repeat_at"] == 4097
            assert ev("!files.at(-1)[6].turn")
    if case in MODULATED:
        from voltlab.workflow import we1_data

        we1_data.check_complete(items)
        assert settings["plannedDeviceCheck"]["row"]["fields"] == fields
        cut, _, kind = sessions.load(saved, sessions.timeline(saved)[0]["seq"], cut=True)
        assert kind == "bookmark" and [len(data[1]) for _, data in cut] == prefix
    if case in ("cp-potential", "pre-charge"):
        cut, _, kind = sessions.load(saved, sessions.timeline(saved)[0]["seq"], cut=True)
        assert kind == "bookmark" and "已到限段实收点数" not in cut[0][0].metadata
        from voltlab.workflow import we1_data

        we1_data.check_complete(items)
        if case == "cp-potential":
            assert items[0][0].metadata["未采到限值的保持切换段"] == [1]
            assert "未采到限值的保持切换段" not in cut[0][0].metadata
        else:
            frozen = settings["plannedDeviceCheck"]["row"]
            assert frozen["fields"] == fields and frozen["basis"] == "raw"
            assert "截止证据" not in cut[0][0].metadata
            assert items[0][0].metadata["截止证据"]["index"] == 8
    assert ev("files.slice(-" + str(len(prefix)) + ").map(f=>f[2])") == prefix
    click("#live .recordShortcut")
    until("$('eventPane')?.textContent.includes('查看整份记录')", "历史快捷入口")
    ev(
        "[...$('eventPane').querySelectorAll('button')].find(b=>b.textContent==='查看整份记录').click();true"
    )
    until(
        plot
        + " && !$('box').open && $('live').textContent.includes('已恢复') && !$('live').textContent.includes('标记点')",
        "重开整份",
    )
    assert ev("files.slice(-" + str(len(counts)) + ").map(f=>f[2])") == counts
    if case == "ftacv":
        assert ev("files.at(-1)[6].turn === true")
    return dict(method=tech, channels=counts, mark=mark)


def main():
    import serial
    import webview

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "case",
        choices=(
            *PASSIVE_CASES,
            *MODULATED,
            "hold",
            "be-timed-charge",
            "cp-potential",
            "pre-charge",
            "pre-stop",
        ),
    )
    case = parser.parse_args().case

    def forbidden(*args, **kwargs):
        raise AssertionError("no serial or SSH access allowed")

    release = threading.Event()
    with (
        tempfile.TemporaryDirectory(prefix="voltlab-plan-window-") as folder,
        MonkeyPatch.context() as mp,
    ):
        home = Path(folder)
        mp.setattr(station, "configured", forbidden)
        mp.setattr(serial, "Serial", forbidden)
        mp.setattr(we1_check, "isolated", forbidden)
        mp.setattr(sessions, "home", lambda: home)
        mp.setattr(files, "example_files", lambda: [])
        for mod in (capture, planning):
            mp.setattr(mod, "candidates", lambda: ["COM3"])
        mp.setattr(planning, "probe", forbidden)
        mp.setattr(planning, "port_report", lambda: "模拟串口")
        d = scenario(case)
        if case in MODULATED:
            from tests.desktop import test_modulated_capture

            wire = test_modulated_capture.install_peer(mp, d)
            remaining = 22 if case == "hmv" else 36
        elif case in PASSIVE_CASES:
            from tests.desktop.test_passive_program import install_peer
            from voltlab.acquisition import passive_program
            from voltlab.experiments.bench_program import configuration

            plan = passive_program.resolve(configuration(d["tech"], d["fields"]))
            wire, _ = install_peer(mp, d["tech"], plan, "we1-repeat" if case == "ftacv" else "")
            start = PASSIVE_CASES[case][1]
            spec = plan.channel(dict(zero=0.0, gain=1.0))
            remaining = (
                sum(spec.at(i)[0].size for i in range(start, plan.count))
                if case == "ssf"
                else (plan.count - start) * spec.size
            )
        elif case == "cp-potential":
            wire, _ = test_cp_switching.simulate(mp, d, fault="hold-first")
            remaining = (66 - 18) * 5 + 1
        elif case == "pre-stop":
            wire = test_be_endpoint.two_stage(mp, d, fault="cancel")
            remaining = -1
        elif case == "pre-charge":
            wire = test_be_endpoint.two_stage(mp, d, main_ua=[8] * 8)
            remaining = 4 * 6
        elif case == "hold":
            wire, _, _ = test_we1_plan.substitute(mp, d)
            remaining = 48 * 5 + 1
        else:
            wire, _ = test_be_endpoint.wirepoints(mp, d, [-7.3e-6] * 25)
            remaining = 15 * 5
        # Hold a synthetic prefix while WebView2 switches the live channel.
        read = wire.read

        def paced(size):
            if (
                wire.started
                and (case != "tafel-return" or wire.stops >= 2)
                and wire.in_waiting == remaining
                and not release.wait(20)
            ):
                raise TimeoutError("synthetic port release")
            return read(size)

        wire.read = paced
        if case not in MODULATED:
            mp.setattr(we1_check, "perf_counter", lambda: monotonic() / 10)
        host = Windows(hidden=True)
        api = host.create()
        result = []

        def run():
            try:
                result.append(exercise(api, case, home, release))
            except Exception:
                traceback.print_exc()
            finally:
                release.set()
                if not result and (session := api._session) and session.thread.is_alive():
                    session.close()
                for window in reversed(list(webview.windows)):
                    window.destroy()

        try:
            webview.start(run, gui="edgechromium", private_mode=True)
        finally:
            host.shutdown()
        if not result or wire.steps:
            raise SystemExit("WE1 window check failed")
        print(result[0])


if __name__ == "__main__":
    main()
