"""One hidden Windows operator workflow, driven by sample_window --daily.

Trigger acquisition only through the normal desktop controls. The parent
provides a finite memory USB transport, blocks serial and isolates preferences.
The destination picker and native setup (checked in the default run) are
substituted only for this hidden acceptance run.
"""

import hashlib
import io
import json
from threading import Event

import numpy as np
from PIL import Image

from tools.check_desktop import controls
from tools.verify.desktop.live_view import event
from tools.verify.desktop.projects import wait_for
from voltlab.desktop import dialogs, sample_setup
from voltlab.desktop.controllers import plotting
from voltlab.workflow import sessions, worklist

LOADED = "$('plot').naturalWidth>0 && $('plot').complete && !$('plot').classList.contains('pending')"


class Day:
    def __init__(self, mp, root):
        self.root = root
        self.stage = root / "stage.vlt"
        self.resume = Event()
        self.approved = Event()
        self.history = None
        self.output = None

        def choose(_owner, devices, previous):
            assert previous is None and devices == [("COM8", "SYNTHETIC-ONLY")]
            self.approved.set()
            return sample_setup.profile(devices[0], "Windows synthetic USB", "-0.5", "0.8", "1", "50")

        def target(name):
            if name.endswith("阶段快照.vlt"):
                return self.stage
            assert self.output and name.endswith(".png")
            return self.output

        mp.setattr(sample_setup, "prompt", choose)
        mp.setattr(dialogs, "select_destination", target)

    def pause_wire(self, wire):
        # Stop the synthetic source between complete frames, never inside
        # an ADC point, command, acknowledgement or the exit sequence.
        read = wire.read

        def gated(size):
            if getattr(wire, "streaming", False) and wire.index == 6 and not wire.data:
                assert self.resume.wait(55), "simulated read was never released"
            return read(size)

        wire.read = gated

    def cutoff(self, active, calls, fill):
        ev, wait, click = controls(active._window, timeout=15)
        wait(
            LOADED + " && playing && livePointCount===6 && !$('operatorStop').disabled", "运行中截止入口"
        )
        panel = "#operatorStopPanel"
        click("#operatorStop")
        wait("$('operatorStopPanel')", "运行中截止面板")
        assert ev("""(() => {
            const box = $('operatorStopPanel').getBoundingClientRect()
            const r = $('finish').getBoundingClientRect()
            return box.top>=0 && box.bottom<=innerHeight && box.left>=0 && box.right<=innerWidth &&
                   !$('finish').disabled && (box.bottom<=r.top || box.left>=r.right || box.right<=r.left)
        })()""")
        fill(panel + " select", "above")
        fill(panel + " input", "1")
        click(panel + " .primary")
        wait("$('operatorStopPanel')?.querySelector('[role=alert]').textContent", "拒绝覆盖原电流保护")
        fill(panel + " input", "0.3")
        click(panel + " .primary")
        wait("!$('operatorStopPanel') && $('operatorStop').textContent.includes('0.3 mA')", "已设置")
        click("#operatorStop")
        click(panel + " button:first-child")
        wait("!$('operatorStopPanel') && $('operatorStop').textContent.includes('运行截止')", "已撤销")
        click("#operatorStop")
        fill(panel + " select", "charge")
        fill(panel + " input", "0.0000001")
        click(panel + " .primary")
        wait("!$('operatorStopPanel') && $('operatorStop').textContent.includes('|Q|')", "已设电量")
        self.resume.set()
        wait("!playing && !livePending && $('live').innerText.includes('本次运行截止')", "下一完整点截止")
        s = active._session
        assert len(calls) == 1 and calls[0].at == len(calls[0].events)
        assert s.trace["closed"] and s.trace["exit_sequence"] == "sent" and s.trace["stop"]["sent"] == 2
        items, opts, state = sessions.load(s.path)
        assert state == "stopped" and len(items[0][1][1]) == 7
        assert not opts["conditionsFrom"]["fields"]["charge"]
        op = items[0][0].metadata["运行中截止"]
        assert op["hit"]["index"] == sessions.describe(s.path)["operatorStopIndex"] == 7
        assert [(x["mode"], x["after"]) for x in op["edits"]] == [("above", 6), ("off", 6), ("charge", 6)]
        print("Temporary limit changed at 6 and triggered at 7. VLT and exit verified.", flush=True)

    def during(self, host, active, previous):
        ev, wait, click = controls(active._window, timeout=15)
        wait(
            LOADED + " && playing && signalInput.device && livePointCount===6 && !$('snapshot').disabled",
            "队列中 i-t 的实时时刻",
        )
        assert ev("signalInput.sample && !signalInput.replay && !$('hint').textContent.includes('空载')")
        original = active._session
        assert original.thread.is_alive() and original.path != previous
        click('#modes [data-mode="chargeTime"]')
        wait(
            LOADED
            + " && playing && !livePending && !liveIssue && $('mode').value==='chargeTime' && $('live').textContent.includes('分析草稿未保存') && !$('snapshot').disabled",
            "实时积分分析",
        )
        assert not [c for c in sessions.timeline(original.path) if c["note"]]
        click("#snapshot")
        wait("$('live').textContent.includes('1 次已保存分析标记')", "分析标记落盘")
        (mark,) = [v for v in sessions.timeline(original.path) if v["note"]]
        print("Marked", mark["points"], mark["mode"], mark["note"], flush=True)
        assert mark["note"] == "样品测量标记" and mark["points"] == 6 and mark["mode"] == "chargeTime", (
            mark
        )
        wait("!$('vlt').disabled && $('vlt').textContent==='阶段 VLT'", "阶段记录入口")
        click("#vlt")
        wait("$('status').textContent.includes('阶段 VLT 已保存')", "保存阶段记录")
        items, _, state = sessions.load(self.stage)
        assert state == "incomplete" and len(items[0][1][1]) == 6
        assert items[0][0].metadata["快照来源记录"] == original.path.name
        click("#archive")
        wait_for(lambda: len(host.listing(active)) == 2, "独立历史窗口")
        self.history = next(a for a in host._windows.values() if a is not active)
        self.open(previous, 12, initial=True)
        assert ev("playing && livePointCount===6 && $('mode').value==='chargeTime' && deviceQueue.active")
        assert active._session is original and original.thread.is_alive()
        print("Stage saved and independent history opened during i-t", flush=True)
        self.resume.set()

    def open(self, path, count, initial=False):
        ev, wait, click = controls(self.history._window)
        if not initial:
            click("#archive")
        row = (
            "[...document.querySelectorAll('#recordPane .record')].find(b=>b.title==="
            + json.dumps(path.name)
            + ")"
        )
        wait(
            "document.body.classList.contains('historyAnalysis') && $('box').open && " + row,
            "历史记录按原文件名定位",
        )
        assert ev(row + ".innerText.includes('样品测量')")
        ev(row + ".click();true")
        wait(
            LOADED
            + f" && !$('box').open && !playing && checked().length===1 && files[checked()[0]][2]==={count} && !$('png').disabled",
            "打开完整记录",
        )
        return ev, wait, click

    def export(self, step, count):
        path = worklist.record_path(step)
        initial = hashlib.sha256(path.read_bytes()).digest()
        items, settings, status = sessions.load(path)
        name, (kind, x, y, _) = items[0]
        ev, wait, click = self.open(path, count)
        assert status == "complete" and len(x) == count
        assert ev("files[checked()[0]][4]") == name.technique
        if kind == "t":
            stage, _, _ = sessions.load(self.stage)
            for label, values in stage[0][0].source.items():
                np.testing.assert_array_equal(values, name.source[label][:6])
            (revision,) = [r for r in sessions.timeline(path) if r["note"]]
            _, old, state = sessions.load(path, revision["seq"], cut=True)
            assert old["mode"] == "chargeTime" and state == "bookmark"
            click('#modes [data-mode="raw"]')
            wait(
                LOADED
                + " && $('mode').value==='raw' && !$('png').disabled && axes.labels[1].includes('Current')",
                "从积分返回原始曲线",
            )
        elif name.technique == "CV":
            click('#modes [data-mode="autopeak"]')
            wait(LOADED + " && $('mode').value==='autopeak' && !$('png').disabled", "重开后自动寻峰")
        else:
            assert name.technique == "LSV"
            before = ev("axes.x")
            ev(event("wheel"))
            wait(
                LOADED + " && paper().xmin!=='' && paper().ymin!=='' && !$('png').disabled",
                "按当前缩放范围导出",
            )
            after = ev("axes.x")
            assert before[0] < after[0] < after[1] < before[1]
        p = ev("payload()")
        xlim, ylim, labels = ev("[axes.x,axes.y,axes.labels]")
        assert xlim[1] > xlim[0] and ylim[1] > ylim[0]
        assert (
            "Time" in labels[0] if kind == "t" else "RHE" in labels[0]
        ) and "Current density" in labels[1], labels
        self.output = self.root / (name.technique + ".png")
        click("#png")
        wait("$('status').textContent.includes(" + json.dumps(self.output.name) + ")", "桌面 PNG 导出")
        result = plotting.prepare(items, p["o"])
        geom = {}
        expected = plotting.chart(result, "png", p["o"]["paper"], geometry=geom)
        assert result[0][0] == labels[0] and result[0][1] == labels[1]
        np.testing.assert_allclose(geom["x"][:2], xlim[:2])
        np.testing.assert_allclose(geom["y"][:2], ylim[:2])
        with Image.open(self.output) as image, Image.open(io.BytesIO(expected)) as other:
            assert image.format == "PNG" and min(image.size) > 200
            np.testing.assert_array_equal(np.asarray(image), np.asarray(other))
            assert image.convert("L").getextrema()[0] < 120
            print("History PNG", name.technique, count, labels, xlim, ylim, image.size, flush=True)
        assert hashlib.sha256(path.read_bytes()).digest() == initial

    def finish(self, host, active, group, counts):
        for step, count in zip(group["steps"], counts, strict=True):
            self.export(step, count)
        self.history._window.destroy()
        wait_for(lambda: len(host.listing(active)) == 1, "关闭历史分析")
        assert active._session.path == worklist.record_path(group["steps"][-1])
