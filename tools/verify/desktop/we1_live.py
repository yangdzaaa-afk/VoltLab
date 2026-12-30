"""Exercise local WE1 actions in a hidden WebView2 using synthetic serial readings."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from pytest import MonkeyPatch

from tests.fixtures.we1 import saved_driver, simulate, synthetic
from voltlab.acquisition import we1_check
from voltlab.workflow import sessions


def check_we1_live(inbox, ev, until, click, loaded):
    with TemporaryDirectory(dir=inbox, prefix="we1-live-") as temp:
        home = Path(temp) / "sessions"
        with MonkeyPatch.context() as m:
            record = synthetic(simulate(m), "PSA", True)
        waiting, finish = Event(), Event()
        driver = saved_driver(record, waiting=waiting, proceed=finish, target="COM8")
        with (
            patch.object(sessions, "home", return_value=home),
            patch.object(we1_check, "acquire", driver),
        ):
            try:
                ev("instrumentDialog('WE1/HMV');true")
                until("$('benchWE1Port')?.value==='COM8' && $('benchWE1Begin').disabled", "本机 WE1 入口")
                click("#benchWE1Connected")
                assert ev("$('benchWE1Begin').disabled && !$('benchWE1RDE').checked")
                click("#benchWE1RDE")
                assert ev("!$('benchWE1Begin').disabled")
                ev("$('benchMethod').value='WE1/PSA';$('benchMethod').onchange();true")
                until("$('benchWE1Begin')?.disabled && !$('benchWE1RDE')", "切换方法不复用接线确认")
                click("#benchWE1Connected")
                ev("$('benchWE1Direction').value='down';$('benchWE1Direction').onchange();true")
                assert ev("$('benchWE1Begin').disabled && !$('benchWE1Connected').checked")
                click("#benchWE1Connected")
                click("#benchWE1Begin")
                until(
                    loaded + " && playing && signalInput.we1 && livePointCount>=2 && activeKind==='t'"
                    " && $('live').textContent.includes('沉积') && $('liveChannel').value==='-1'"
                    " && !$('snapshot').disabled",
                    "实时显示 PSA 的沉积监测",
                )
                assert waiting.is_set()
                assert ev(
                    "!$('live').textContent.includes('/ 0 点') && $('finish').textContent==='停止采集'"
                )
                click("#snapshot")
                until("$('live').textContent.includes('1 次已保存分析标记')", "采集中保存一条标记")
                finish.set()
                until(
                    loaded + " && !playing && !signalInput.active && activeKind==='V'"
                    " && $('live').textContent.includes('流程已结束') && $('live').textContent.includes('变长记录') && files.length===2",
                    "完成后查看溶出电位",
                )
                (saved,) = home.glob("*.vlt")
                items, opts, state = sessions.load(saved)
                assert state == "complete" and [d[0] for _, d in items] == ["V", "t"]
                assert opts["basis"] == "original" and "ref" not in opts
                assert items[0][0].metadata["连接位置"] == "本机 USB"
                assert sessions.timeline(saved)[0]["points"] == len(items[1][1][1])
                click("#archive")
                until("$('recordPane')?.querySelector('.eventLink')", "本机采集归档")
                # Other scenarios explicitly opened external records. Select
                # this run by its actual filename before opening its timeline.
                ev(
                    "$('historyQuery').value="
                    + repr(saved.name)
                    + ";$('historyQuery').dispatchEvent(new Event('input'));true"
                )
                until(
                    "[...document.querySelectorAll('#recordPane .historyList > div')]"
                    ".filter(n=>!n.hidden).length===1",
                    "定位本次 WE1 采集记录",
                )
                click("#recordPane .historyList > div:not([hidden]) .eventLink")
                until("$('eventPane')?.textContent.includes('WE1 采集标记')", "从历史查看 WE1 标记")
                ev("$('box').close();true")
                click("#clear")
                until("files.length===0", "退出本机采集回归")
            finally:
                finish.set()
