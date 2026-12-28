"""Run a hidden, isolated Windows WebView2 smoke test with simulated CV curves only."""

import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import patch


def exercise(window):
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
    return "实验设计 → 三条模拟 CV → 六个峰与图中标注 → 保存、清空、重开，逐项结果相同"


def main():
    if sys.platform != "win32":
        raise SystemExit("此命令需要 Windows 和 Edge WebView2")
    import webview

    from voltlab.desktop.app import Api
    from voltlab.desktop.assets import index_path
    from voltlab.desktop.controllers import files
    from voltlab.workflow import sessions

    with (
        tempfile.TemporaryDirectory(prefix="voltlab-ui-") as temp,
        patch.object(sessions, "home", return_value=Path(temp)),
        patch.object(files, "example_files", return_value=[]),
    ):
        api = Api()
        window = webview.create_window(
            "VoltLab 自检", str(index_path()), js_api=api, width=1300, height=850, hidden=True
        )
        outcome = []

        def run():
            try:
                outcome.append(exercise(window))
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
        if not outcome or len(list(Path(temp).glob("*.vlt"))) != 1:
            raise SystemExit("桌面自检没有完成")
        print(outcome[0])


if __name__ == "__main__":
    main()
