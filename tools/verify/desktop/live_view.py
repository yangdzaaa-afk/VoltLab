"""Hidden WebView2 acceptance for growing-file zoom, exports and archive move.

All input is synthetic. Wheel and double-click DOM events exercise the real
WebView handlers. No physical mouse, instrument, SSH or installation is used.
"""

import json
import sys
import tempfile
import traceback
from pathlib import Path
from struct import pack as numbers
from unittest.mock import patch

import numpy as np
from openpyxl import load_workbook

from tools.check_desktop import controls
from voltlab.acquisition.decoders.adc import Channel
from voltlab.acquisition.framing import header, pack
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import capture, files, planning
from voltlab.desktop.windows import Windows
from voltlab.formats.dataio import bundle
from voltlab.workflow import sessions


def event(kind):
    """Place the event at the center of the rendered plot's axes."""
    constructor = "WheelEvent" if kind == "wheel" else "MouseEvent"
    return f"""
      const canvas=$('canvas'), image=$('plot'), rect=canvas.getBoundingClientRect()
      const scale=Math.min(rect.width/image.naturalWidth,rect.height/image.naturalHeight)
      const width=scale*image.naturalWidth,height=scale*image.naturalHeight
      const [u,v,du,dv]=axes.box
      const clientX=rect.left+(rect.width-width)/2+(u+du/2)*width
      const clientY=rect.top+(rect.height-height)/2+(1-v-dv/2)*height
      canvas.dispatchEvent(new {constructor}('{kind}',{{
        clientX,clientY,deltaY:-120,button:0,bubbles:true,cancelable:true
      }}))
      true
    """


def exercise(host, active, source, root):
    evaluate, until, click = controls(active._window)
    loaded = "$('plot').naturalWidth>0 && !$('plot').classList.contains('pending')"
    until(loaded + " && view==='wave'", "初始实验设计")
    evaluate("signalInput.open(); true")
    until("$('inputBegin') && !$('inputBegin').disabled", "离线接收入口")
    evaluate("$('inputSource').value='file'; $('inputSource').onchange(); true")
    until("$('inputPane')?.textContent.includes('signal.vlrx') && !$('inputBegin').disabled", "文件输入")
    evaluate(
        "$('inputMode').value='raw'; $('inputSpeed').value='follow'; $('inputSpeed').onchange(); true"
    )
    click("#inputBegin")
    until(loaded + " && playing && livePointCount===2 && axes.x[1]===6", "首批点及计划 X 范围")
    assert evaluate("axes.labels[1]") == "Current (nA)"
    initial = evaluate("JSON.stringify([axes.x,axes.y])")
    evaluate(event("wheel"))
    until(
        loaded
        + " && paper().xmin!=='' && paper().ymin!==''"
        + " && JSON.stringify([axes.x,axes.y])!=="
        + json.dumps(initial),
        "滚轮缩放事件和重新绘图",
    )
    zoomed = evaluate("JSON.stringify([axes.x,axes.y])")
    assert zoomed != initial
    with source.open("ab") as stream:
        stream.write(pack(numbers("<2H", 40000, 40001)))
    until(loaded + " && playing && livePointCount===4", "追加毫安级数据")
    assert evaluate("JSON.stringify([axes.x,axes.y])") == zoomed
    assert evaluate("axes.labels[1]") == "Current (nA)"
    evaluate(event("dblclick"))
    until(
        loaded + " && paper().xmin==='' && paper().ymin==='' && axes.labels[1]==='Current (mA)'",
        "双击复位并自动选择显示单位",
    )
    assert evaluate("axes.x") == [0, 6]
    click("#gridOpen")
    until("$('gridView') && $('gridRaw').classList.contains('chosen')", "接收中的原始数据表")
    evaluate(
        "[...$('gridView').querySelectorAll('button')].find(b=>b.textContent==='CSV（含条件）').click(); true"
    )
    until("$('feedback').textContent.includes('已保存到')", "导出当前前缀 CSV")
    prefix = bundle(root / "export.csv")
    assert len(prefix) == 1 and len(prefix[0][1][1]) == 4
    evaluate("$('box').close(); true")
    with source.open("ab") as stream:
        stream.write(pack(numbers("<2H", 40002, 40003)))
    until(loaded + " && !playing && !signalInput.active && files.at(-1)[2]===6", "完整接收")
    original = active._session.path
    raw, _, state = sessions.load(original)
    assert state == "complete"
    for index in (1, 2):
        np.testing.assert_array_equal(prefix[0][1][index], raw[0][1][index][:4])
    click("#xlsx")
    until("$('status').textContent.includes('export.xlsx')", "Excel 导出")
    book = load_workbook(root / "export.xlsx", read_only=True, data_only=True)
    try:
        sheet = next(s for s in book if s.title.startswith("原始"))
        values = np.array(list(sheet.iter_rows(min_row=3, max_col=2, values_only=True)), dtype=float)
        np.testing.assert_allclose(values[:, 0], raw[0][1][1], rtol=1e-14)
        np.testing.assert_allclose(values[:, 1], raw[0][1][2], rtol=1e-14)
    finally:
        book.close()
    click("#archive")
    until("$('recordPane')?.querySelector('.recordCopy')", "已结束的自动归档")
    click("#recordPane .recordCopy")
    until("$('body').textContent.includes('归档另存（移动原件）')", "明确选择移动或复制")
    evaluate(
        "[...$('body').querySelectorAll('button')].find(b=>b.textContent==='归档另存（移动原件）').click(); true"
    )
    until("$('title').textContent==='归档另存成功'", "验证目标后移动原件")
    destination = root / "relocated.vlt"
    assert destination.is_file() and not original.exists()
    restored, _, state = sessions.load(destination)
    assert state == "complete"
    for index in (1, 2):
        np.testing.assert_array_equal(restored[0][1][index], raw[0][1][index])
    # A fresh native window resolves the moved file without a previous token.
    other = host.create()
    read, wait, _ = controls(other._window)
    wait(loaded + " && view==='wave'", "新窗口加载")
    read("historyList(); true")
    wait("$('recordPane')?.querySelector('.record')?.title==='relocated.vlt'", "新窗口定位已移动归档")
    read("$('recordPane').querySelector('.record').click(); true")
    wait(loaded + " && files.length===1 && files[0][2]===6", "重开归档")
    print(
        "WebView2 实时视图通过，滚轮事件缩放、追加数据保持、双击复位、CSV 前缀、Excel 全量列和归档移动重开一致。"
    )


def main():
    if sys.platform != "win32":
        raise SystemExit("此命令需要 Windows 和 Edge WebView2")
    import webview

    with tempfile.TemporaryDirectory(prefix="voltlab-live-view-") as temp:
        root = Path(temp)
        home = root / "Sessions"
        home.mkdir()
        source = root / "signal.vlrx"
        spec = Channel("i-t", 2, 6, 10.0, 0.0, 1.0, 9.8, 1.0, 1e-3, "anodic")
        source.write_bytes(header(spec, {}, "synthetic") + pack(numbers("<2H", 32769, 32770)))

        def save(name, content):
            path = root / ("export" + Path(name).suffix)
            with path.open("xb") as stream:
                stream.write(content)
            return "已保存到 " + str(path)

        with (
            patch.object(sessions, "home", return_value=home),
            patch.object(capture.station, "configured", side_effect=RuntimeError("禁止 SSH")),
            patch.object(capture, "candidates", return_value=[]),
            patch.object(planning, "candidates", return_value=[]),
            patch.object(planning, "probe", side_effect=RuntimeError("禁止真实端口探测")),
            patch.object(files, "example_files", return_value=[]),
            patch.object(dialogs, "open_file", return_value=source),
            patch.object(dialogs, "save_as", side_effect=save),
            patch.object(dialogs, "select_destination", return_value=root / "relocated.vlt"),
        ):
            host = Windows(hidden=True)
            active = host.create()
            outcome = []

            def run():
                try:
                    exercise(host, active, source, root)
                    outcome.append(True)
                except Exception:
                    traceback.print_exc()
                finally:
                    host.shutdown()
                    for window in reversed(list(webview.windows)):
                        window.destroy()

            try:
                webview.start(run, gui="edgechromium", private_mode=True)
            finally:
                host.shutdown()
            if not outcome:
                raise SystemExit("实时视图自检未完成")


if __name__ == "__main__":
    main()
