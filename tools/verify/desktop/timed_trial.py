"""Verify the trial editor and resulting plots in a hidden WebView2 desktop."""


def start_trial(ev, until, click, loaded, tech, fields, key="timed", mode="raw"):
    ev(f"pick('{tech}');true")
    until(loaded + f" && tech==='{tech}' && view==='wave'", tech + " 参数页")
    for k, v in fields.items():
        ev(f"$('field_{k}').value='{v}';true")
    ev("schedule(0);true")
    until(loaded + " && document.querySelector('.planInfo')", "试读波形")
    click("#trySignal")
    until(f"$('inputSource')?.value==='{key}' && !$('inputBegin').disabled", tech + " 本次条件")
    assert ev(f"$('inputMode').value==='{mode}'")
    if mode in ("pulsePairs", "pulseCharge"):
        assert ev("!$('inputMode').disabled")
    ev("$('inputSpeed').value='0';true")
    click("#inputBegin")
    until(
        loaded + " && !playing && view==='curve' && !$('box').open && !$('reuseTrial').hidden",
        tech + " 试读",
    )
    assert ev(f"files[checked()[0]][4]===code('{tech}') && linked?.tech==='{tech}'")


def check_timed(ev, until, click, loaded):
    def run(tech, **fields):
        start_trial(ev, until, click, loaded, tech, fields)

    run("be", preTime=5, dt=0.035, duration=3, ratio=0)
    until("axes?.stages?.electrolysis?.net!=null", "正式电解和预电解")
    assert ev(
        "files.slice(-2).map(row=>row[2]).join()==='51,100' && axes.stages.electrolysis.points===10"
    )
    click('#modes [data-mode="netCharge"]')
    until(loaded + " && axes?.traces?.length===2 && !$('beReview').hidden", "净电量对照")
    assert ev("$('readout').innerText.includes('净电量') && $('notes').textContent.includes('背景电流')")
    ev(
        "const field=$('options').elements.beResidual;field.value='-7.5';field.dispatchEvent(new Event('input',{bubbles:true}));true"
    )
    until(loaded + " && $('notes').textContent.includes('手动输入')", "手动背景")
    ev("selectFiles([files.length-2]);true")
    until(loaded + " && axes.stages?.phase==='预电解电流'", "预电解曲线")
    assert ev("$('options').elements.beResidual.value==='' && $('mode').value==='raw'")
    click("#reuseTrial")
    until(loaded + " && view==='wave' && $('field_dt').value==='0.035'", "取回设定的 35 ms")
    run("it", dt=0.1, duration=20, charge=0.00001)
    assert ev("files.at(-1)[2]===200 && axes.checks.some(v=>v.includes('达限'))")
    click('#modes [data-mode="chargeTime"]')
    until(loaded + " && $('plotName').textContent==='时间–电量'", "i-t 电量")
    run("ocp", dt=0.1, duration=10, el=3, eh=4)
    assert ev("files.at(-1)[2]===100 && axes.checks.some(v=>v.includes('低限')) && activeKind==='V'")
    run("ecn", dt=0.2, duration=10, gain=100, signal="both")
    assert ev("axes?.noise?.paired && files.slice(-2).every(row=>row[2]===50)")
    ev("selectFiles([files.length-1]);true")
    until(loaded + " && axes?.noise?.paired && activeKind==='U'", "噪声电压与成对统计")
