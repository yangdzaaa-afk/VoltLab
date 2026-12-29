"""Exercise modulation settings and FTACV analysis entirely on synthetic frames."""


def check_fourier(evaluate, until, click, loaded):
    evaluate("pick('hmv');true")
    until(loaded + " && tech==='hmv' && $('notes').innerText.includes('2500 rpm')", "HMV 目标转速")
    evaluate("pick('ftacv');true")
    until(loaded + " && tech==='ftacv' && $('notes').innerText.includes('可分辨谐波')", "傅里叶设置")
    click("#trySignal")
    until("$('inputSource')?.value==='modulation' && !$('inputBegin').disabled", "已知谐波")
    assert evaluate("$('inputMode').value==='ft/all'")
    evaluate("$('inputSpeed').value='0';true")
    click("#inputBegin")
    until(loaded + " && !playing && axes?.harmonics?.orders?.length===6", "完整谐波")
    assert evaluate("files.at(-1)[2]===8192 && axes.harmonics.cycles===256")
    assert evaluate("document.querySelectorAll('#ftPicker button').length===6")
    click("#analysisTab")
    evaluate("""$('ftMethod').value='joint'
        $('ftMethod').dispatchEvent(new Event('input',{bubbles:true}))
        true""")
    until(loaded + " && axes?.ftMethod==='joint' && !!axes.harmonics.fit", "漂移与谐波联合拟合")
    assert evaluate("""$('source').getBoundingClientRect().top >= $('plotName').getBoundingClientRect().bottom
        && $('focus').getBoundingClientRect().right <= $('middle').getBoundingClientRect().right
        && $('plotName').title.includes('联合拟合')""")
    click("#ftPicker button:nth-child(3)")
    until(loaded + " && axes?.ftView==='h3' && axes.harmonics.orders[0].hz===30", "第三次谐波")
    for key in ("spectrum", "old6", "dc", "rms"):
        evaluate(f"""$('ftView').value='{key}'
            $('ftView').dispatchEvent(new Event('input',{{bubbles:true}}))
            true""")
        until(loaded + f" && axes?.ftView==='{key}'", f"切换 FTACV 分量 {key}")
        assert evaluate("!axes.ftMethod && !$('ftMethodLine').offsetHeight && !payload().o.ftMethod")
