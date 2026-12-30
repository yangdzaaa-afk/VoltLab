"""Remember explicit synthetic fixture conditions across real WebView2 windows."""

import json

from tests.fixtures.projects import sample
from tools.verify.desktop.projects import wait_for


def check_confirmed_conditions(host, ui, controls, loaded):
    ev, until, click = controls(ui._window)
    until(
        loaded + " && view==='wave' && $('kind').value==='' && $('area').value==='' "
        "&& $('ph').value==='' && $('temp').value==='' && row().basis==='raw'",
        "首次启动未虚构参比、pH、温度与面积",
    )
    assert ui._dispatch("readPlanConditions", None) is None
    # Explicit synthetic fixture settings, not real sample information.
    ev(
        "applySettings({ref:{kind:'ag3',offset:'',ph:'6.25',temp:'24.5'},area:'0.37'},'wave');"
        "setBasis('rhe');schedule(0);true"
    )
    click("#rememberPlanConditions")
    until("$('confirmedPlanStatus').textContent.includes('已记住')", "明确确认实验条件")
    saved = ui._dispatch("readPlanConditions", None)
    assert saved["ref"]["ph"] == "6.25" and saved["area"] == "0.37" and saved["basis"] == "rhe"

    ev("$('ph').value='12';$('ph').dispatchEvent(new Event('input',{bubbles:true}));true")
    until("$('confirmedPlanStatus').textContent.includes('尚未记住')", "未确认编辑不覆盖偏好")
    assert ui._dispatch("readPlanConditions", None) == saved

    click("#project")
    click("#projectNew")
    wait_for(lambda: len(host.listing(ui)) == 2, "新建实验窗口")
    other = next(a for a in host._windows.values() if a is not ui)
    second = other._window
    try:
        read, wait, press = controls(second)
        wait(
            loaded + " && view==='wave' && row().basis==='rhe' && $('kind').value==='ag3' "
            "&& $('ph').value==='6.25' && $('temp').value==='24.5' && $('area').value==='0.37'",
            "新窗口载入上次确认值而不是未保存编辑",
        )
        all_rows, ids = other._add(sample(60)[:1])  # synthetic no reference/area metadata
        read(f"drawFiles({json.dumps(all_rows, ensure_ascii=False)},{json.dumps(ids)},[]);true")
        wait(
            loaded + " && view==='curve' && $('options').elements.basis.value==='original' "
            "&& payload().o.area==='' && !payload().o.ref && !$('kind').value",
            "旧样品分析不继承测量常用条件",
        )
        assert read("planConditions().ref.ph==='6.25' && planConditions().area==='0.37'")
        press("#wave")
        wait(
            loaded + " && view==='wave' && $('ph').value==='6.25' && $('area').value==='0.37'",
            "回到独立实验条件",
        )
        assert other._dispatch("readPlanConditions", None) == saved
    finally:
        second.destroy()
        wait_for(lambda: len(host.listing(ui)) == 1, "关闭独立测试窗口")
    assert ev("$('ph').value==='12'")
    assert ui._dispatch("readPlanConditions", None) == saved

    # Remaining desktop smoke tests intentionally use this known synthetic
    # Ag/AgCl fixture. Never rely on production startup inventing it.
    ev(
        "applySettings({ref:{kind:'ags',offset:'',ph:'7.00',temp:'25'},area:''},'wave');"
        "setBasis('rhe');schedule(0);true"
    )
    click("#rememberPlanConditions")
    until("$('confirmedPlanStatus').textContent.includes('已记住') && " + loaded, "后续模拟实验条件")
