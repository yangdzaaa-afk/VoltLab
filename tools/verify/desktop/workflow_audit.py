"""Native Windows acceptance for plot editing, language and CSV provenance.

All windows, preferences, sources and exports belong to one TemporaryDirectory.
No hardware, SSH, user projects or desktop mouse events are used.
"""

import hashlib
import json
import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tools.check_desktop import controls
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import capture, files, planning
from voltlab.desktop.windows import Windows
from voltlab.formats.dataio import bundle
from voltlab.workflow import sessions


def double_click(target):
    """Dispatch at the actual renderer-reported text/legend box center."""
    return f"""
      const hit={target}, image=$('plot'), canvas=$('canvas')
      const rect=canvas.getBoundingClientRect()
      const scale=Math.min(rect.width/image.naturalWidth,rect.height/image.naturalHeight)
      const width=scale*image.naturalWidth, height=scale*image.naturalHeight
      const [x0,y0,w,h]=axes.box
      const x=x0+w*(hit[0]+hit[2]/2), y=y0+h*(hit[1]+hit[3]/2)
      canvas.dispatchEvent(new MouseEvent('dblclick',{{button:0,bubbles:true,
        clientX:rect.left+(rect.width-width)/2+x*width,
        clientY:rect.top+(rect.height-height)/2+(1-y)*height}}))
      true
    """


def export_csv(window, loaded):
    ev, until, click = controls(window)
    click("#gridOpen")
    until("$('gridView') && $('gridRaw').classList.contains('chosen')", "原始数据表")
    ev(
        "[...$('gridView').querySelectorAll('button')]"
        ".find(b=>b.textContent==='CSV（含条件）').click();true"
    )
    until("$('feedback').textContent.includes('已保存到')", "原始 CSV 导出")
    ev("$('box').close();true")
    until(loaded + " && !$('box').open", "返回原始曲线")


def exercise(host, active, source, saved):
    ev, until, click = controls(active._window)
    loaded = "$('plot').naturalWidth>0 && !$('plot').classList.contains('pending')"
    until(loaded + " && view==='wave'", "初始窗口")
    click("#open")
    until(loaded + " && view==='curve' && files.length===1", "导入合成原始 CSV")
    original = source.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    assert ev("files[0][0]") == source.name
    ev("formSet($('styleForm'),{unit:'mA',legend:'on'});schedule(0);true")
    until(loaded + " && axes.labels[1]==='Current (mA)'", "切换显示单位")
    ev(
        "formSet($('styleForm'),{xmin:'0.1',xmax:'0.9',ymin:'0',ymax:'0.012',"
        "xstep:'0.2',ystep:'0.003'});schedule(0);true"
    )
    until(loaded + " && axes?.axisHits?.x?.title && axes.legendBox && axes.x[0]===0.1", "固定范围")
    ranges = ev("JSON.stringify([axes.x,axes.y,paper().xmin,paper().ymax])")
    for axis, part, field in (
        ("x", "title", "xLabel"),
        ("y", "title", "yLabel"),
        ("x", "ticks[0]", "xmin"),
        ("y", "ticks[0]", "ymin"),
    ):
        ev(double_click(f"axes.axisHits.{axis}.{part}"))
        until(f"document.activeElement.name==='{field}'", "双击坐标文字进入 " + field)
        assert ev("JSON.stringify([axes.x,axes.y,paper().xmin,paper().ymax])") == ranges
    ev(double_click("axes.legendBox"))
    until("$('box').open && $('curveEdit')", "双击实际图例")
    assert ev("JSON.stringify([axes.x,axes.y,paper().xmin,paper().ymax])") == ranges
    ev("$('box').close();true")

    # The navigation dictionary must not translate a scientific sample that
    # happens to have the same spelling as a navigation word.
    before = ev("JSON.stringify([files,payload().o,paper()])")
    for value, wave in (("en-navigation-preview", "Experiment"), ("zh-CN", "实验设计")):
        ev("uiLanguage.settings();true")
        until("$('body').querySelector('select[aria-label]')", "语言设置")
        ev(
            "$('body').querySelector('select[aria-label]').value="
            + json.dumps(value)
            + ";[...$('body').querySelectorAll('button')]"
            ".find(b=>b.textContent==='保存 / Save').click();true"
        )
        until("$('wave').textContent.trim()===" + json.dumps(wave), "原生导航语言")
        assert ev("$('languagePreview').hidden") is (value == "zh-CN")
        assert ev("JSON.stringify([files,payload().o,paper()])") == before
        ev("$('box').close();true")

    export_csv(active._window, loaded)
    assert len(saved) == 1
    second = host.open_selected(saved[0])
    read, wait, _ = controls(second._window)
    wait(loaded + " && view==='curve' && files.length===1", "新原生窗口重开 CSV")
    export_csv(second._window, loaded)
    assert len(saved) == 2
    old = bundle(source)[0]
    for path in saved:
        name, data = bundle(path)[0]
        assert name.metadata["原始来源 SHA-256"] == digest
        assert name.metadata["SHA-256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        for expected, actual in zip(old[1][1:3], data[1:3], strict=True):
            np.testing.assert_array_equal(expected, actual)
    second._window.destroy()
    assert second._window.events.closed.wait(10)

    # Establish an actual Tafel fit, then change its potential coordinates.
    # A numerically plausible old interval must still be invalidated.
    ev(
        "formSet($('styleForm'),{xmin:'',xmax:'',ymin:'',ymax:'',xstep:'',ystep:''});"
        "$('area').value='1';$('area').dispatchEvent(new Event('input',{bubbles:true}));"
        "mode('tafel');formSet($('options'),{low:'0.2',high:'0.8',eq:'0'});schedule(0);true"
    )
    until(
        loaded
        + " && $('mode').value==='tafel' && axes.labels[1]==='η (mV)'"
        + " && $('notes').textContent.includes('1000 mV/dec')",
        "原始参比 Tafel 拟合",
    )
    first_fit = [(x.copy(), y.copy()) for _, x, y, _ in active._chart[0]]
    ev(
        "$('kind').value='total';$('offset').value='0.2';"
        "$('options').elements.basis.value='raw';"
        "$('options').elements.basis.dispatchEvent(new Event('input',{bubbles:true}));true"
    )
    until(
        "['low','high','eq'].every(k=>$('options').elements[k].value==='')"
        " && $('options').elements.eq.placeholder.includes('电位标度已改变')",
        "改变参比后清空旧拟合坐标",
    )
    ev("formSet($('options'),{low:'0.4',high:'1.0',eq:'0.2'});schedule(0);true")
    until(
        loaded + " && axes.labels[1]==='η (mV)' && $('notes').textContent.includes('1000 mV/dec')",
        "新标度重新拟合",
    )
    for expected, (_, x, y, _) in zip(first_fit, active._chart[0], strict=True):
        np.testing.assert_allclose(x, expected[0], rtol=1e-14, atol=1e-14)
        np.testing.assert_allclose(y, expected[1], rtol=1e-14, atol=1e-12)
    assert source.read_bytes() == original
    print(
        "WebView2 工作流核查通过，坐标轴与图例双击保留范围、导航语言可逆、两次 CSV 溯源、参比变更后重选拟合坐标。"
    )


def main():
    if sys.platform != "win32":
        raise SystemExit("此命令需要 Windows 和 Edge WebView2")
    import webview

    with tempfile.TemporaryDirectory(prefix="voltlab-workflow-audit-") as temporary:
        root = Path(temporary)
        source = root / "工具.csv"
        x = np.linspace(0, 1, 81)
        source.write_text(
            "Potential/V,Current/A\n"
            + "".join(f"{a:.17g},{b:.17g}\n" for a, b in zip(x, 1e-6 * 10**x, strict=True)),
            encoding="utf-8",
        )
        saved = []

        def save(_name, content):
            path = root / f"export-{len(saved) + 1}.csv"
            with path.open("xb") as stream:
                stream.write(content)
            saved.append(path)
            return "已保存到 " + str(path)

        with (
            patch.object(sessions, "home", return_value=root / "Sessions"),
            patch.object(capture.station, "configured", side_effect=RuntimeError("禁止 SSH")),
            patch.object(capture, "candidates", return_value=[]),
            patch.object(planning, "candidates", return_value=[]),
            patch.object(planning, "probe", side_effect=RuntimeError("禁止真实端口探测")),
            patch.object(files, "example_files", return_value=[]),
            patch.object(dialogs, "open_files", return_value=[source]),
            patch.object(dialogs, "save_as", side_effect=save),
        ):
            host = Windows(hidden=True)
            active = host.create()
            outcome = []

            def run():
                try:
                    exercise(host, active, source, saved)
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
                raise SystemExit("工作流原生核查未完成")


if __name__ == "__main__":
    main()
