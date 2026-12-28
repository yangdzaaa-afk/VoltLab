"""Run a hidden, isolated Windows WebView2 smoke test with simulated inputs only."""

import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import patch


def exercise(window, inbox):
    """Wait for observable UI changes, never infer success from a fixed delay."""
    if not window.events.loaded.wait(15):
        raise TimeoutError("窗口未加载")
    evaluate = window.evaluate_js

    def until(condition, step):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if evaluate(f"Boolean({condition})"):
                return
            time.sleep(0.06)
        status = evaluate("['status','live','empty'].map(id => document.getElementById(id)?.textContent)")
        raise TimeoutError(f"{step} 失败，窗口状态 {status}")

    def click(selector):
        evaluate(f"""document.querySelector("{selector}").click(); true""")

    loaded = "$('plot').naturalWidth > 0 && !$('plot').classList.contains('pending')"
    until(loaded + " && view === 'wave'", "实验设计")
    click("#demo")
    until(loaded + " && files.length === 3 && !$('snapshot').disabled", "模拟 CV")
    evaluate("[...$('modes').children].find(b => b.textContent.includes('自动寻峰')).click(); true")
    six_peaks = (
        loaded
        + " && $('mode').value === 'autopeak' && axes?.metrics?.length === 6 && !$('snapshot').disabled"
    )
    until(six_peaks, "自动寻峰")
    peaks = evaluate("JSON.stringify(axes.metrics)")
    click("#paperTab")
    click("#noteManager")
    click("#noteDirect")
    evaluate("$('noteText').value='CV test'; true")
    click("#noteSave")
    until(six_peaks + " && axes?.markBoxes?.length === 1", "坐标标注")
    click("#snapshot")
    until("$('live').textContent.includes('分析已保存')", "保存分析")
    click("#clear")
    until("files.length === 0", "清空当前工作区")
    click("#archive")
    until("$('box').open && $('body').querySelector('button')", "读取历史记录")
    click("#body button")
    until(six_peaks + " && files.length === 3 && !$('box').open", "重开记录")
    until(
        "axes?.markBoxes?.length === 1 && paper().annotations.items[0].text === 'CV test'", "恢复图中标注"
    )
    if evaluate("JSON.stringify(axes.metrics)") != peaks:
        raise RuntimeError("恢复后的寻峰结果不一致")
    check_folder_workflow(inbox, evaluate, until, click, loaded)
    return "模拟 CV → 六个峰与标注 → 保存、重开 → 监测新 BIN → 自动存档 → 转文本、回读，检查通过"


def check_folder_workflow(inbox, evaluate, until, click, loaded):
    from tests.fixtures.chi import raw_record
    from voltlab.formats.dataio import bundle
    from voltlab.workflow import sessions

    click("#clear")
    until("files.length === 0 && !$('box').open", "准备监测")
    click("#watch")
    until("$('monitorSave')", "监测设置")
    evaluate("$('monitorSave').value='autopeak'; true")
    click("#startMonitor")
    until("watching && !$('box').open", "开始监测")
    source = inbox / "样品.bin"
    sample = raw_record()
    source.write_bytes(sample)
    # The same tick exposed to the actual timer. Wait for two independent file checks.
    evaluate("tick().then(()=>tick()); true")
    until(loaded + " && files.length===1 && $('mode').value==='autopeak'", "监测导入")
    click("#watchLog")
    until("$('monitorLog')?.textContent.includes('已存 1 条记录')", "监测记录")
    evaluate("$('box').close(); true")
    click("#watch")
    until("!watching", "停止监测")
    saved = [p for p in sessions.home().glob("*.vlt") if sessions.describe(p)["source"] == "monitor"]
    if len(saved) != 1 or sessions.load(saved[0])[2] != "complete":
        raise RuntimeError("目录监测存档不完整")
    click("#more")
    evaluate(
        "[...$('body').querySelectorAll('button')].find(b=>b.textContent.includes('批量转换')).click(); true"
    )
    until("$('binConvert')?.querySelector('pre').textContent.includes('Potential/V')", "转换预览")
    click("#binConvert .primary")
    until("$('binConvert')?.textContent.includes('成功 1 份')", "转换结束")
    (exported,) = inbox.glob("*/样品.txt")
    curves = bundle(exported)
    raw = bundle(source)
    if source.read_bytes() != sample or len(curves) != 1 or curves[0][0].technique != "CV":
        raise RuntimeError("转换原件或曲线数异常")
    for ref, got in zip(raw[0][1][1:3], curves[0][1][1:3], strict=True):
        if not (ref == got).all():
            raise RuntimeError("原始数据与转换表不一致")


def main():
    if sys.platform != "win32":
        raise SystemExit("此命令需要 Windows 和 Edge WebView2")
    import webview

    from voltlab.desktop import dialogs
    from voltlab.desktop.app import Api
    from voltlab.desktop.assets import index_path
    from voltlab.desktop.controllers import files
    from voltlab.workflow import sessions

    with (
        tempfile.TemporaryDirectory(prefix="voltlab-ui-") as temp,
        patch.object(sessions, "home", return_value=Path(temp)),
        patch.object(files, "example_files", return_value=[]),
        patch.object(dialogs, "folder", return_value=Path(temp) / "inbox"),
        patch.object(dialogs, "open_files", return_value=[Path(temp) / "inbox" / "样品.bin"]),
    ):
        inbox = Path(temp) / "inbox"
        inbox.mkdir()
        api = Api()
        window = webview.create_window(
            "VoltLab 自检", str(index_path()), js_api=api, width=1300, height=850, hidden=True
        )
        outcome = []

        def run():
            try:
                outcome.append(exercise(window, inbox))
            except Exception:
                traceback.print_exc()
            finally:
                window.destroy()

        try:
            webview.start(run, gui="edgechromium", private_mode=True)
        finally:
            api._eis.stop()
            api._cv.stop()
            if api._session:
                api._session.close()
        if not outcome or len(list(Path(temp).glob("*.vlt"))) != 2:
            raise SystemExit("桌面自检没有完成")
        print(outcome[0])


if __name__ == "__main__":
    main()
