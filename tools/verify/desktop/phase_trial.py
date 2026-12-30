"""Exercise both asynchronous trial modes through the actual desktop controls."""


def check_phases(ev, until, click, loaded):
    def start(tech, fields, speed):
        ev(f"pick('{tech}');true")
        until(loaded + f" && tech==='{tech}' && $('field_dt')", tech + " 方案")
        for k, v in fields.items():
            ev(f"$('field_{k}').value='{v}';true")
        ev("schedule(0);true")
        until(loaded + " && document.querySelector('.planInfo')", "分时试读参数")
        click("#trySignal")
        until("$('inputSource')?.value==='phases' && !$('inputBegin').disabled", "分时试读来源")
        assert ev("$('inputChannel').value==='-1' && $('inputMode').value==='raw'")
        ev(f"$('inputSpeed').value='{speed}';true")
        click("#inputBegin")

    def show(channel):
        ev(
            f"$('liveChannel').value='{channel}';$('liveChannel').dispatchEvent(new Event('change',{{bubbles:true}}));true"
        )

    start("cp", dict(segments=3, lowT=1, highT=1, cathTime=1, anTime=1, dt=0.1), 6)
    until(
        "playing && axes?.stages?.phase==='恒流段电位' && $('liveChannel').value==='-1'", "正在采集电位"
    )
    until(
        "playing && axes?.stages?.phase==='保持段电流' && !$('liveChannel').disabled",
        "从电位跟随到保持电流",
    )
    assert ev("activeKind==='t' && $('files').lastElementChild.innerText.includes('保持段电流')")
    show(0)
    until(
        "playing && !$('liveChannel').disabled && $('liveChannel').value==='0' && activeKind==='V' && axes?.stages?.voltage",
        "手动选择电位",
    )
    show(-1)
    until(
        "playing && $('liveChannel').value==='-1' && activeKind==='t' && axes?.stages?.phase==='保持段电流'",
        "恢复自动跟随",
    )
    until(loaded + " && !playing && axes?.stages?.complete===3 && activeKind==='t'", "收齐 CP 两路")
    assert ev(
        "files.slice(-2).every(row=>row[2]===30)"
        " && $('live').textContent.includes('点数符合计划')"
        " && ['恒流段电位 30 / 30 点','保持段电流 30 / 30 点'].every(s=>$('live').textContent.includes(s))"
        " && !document.querySelector('#notes tr.invalid')"
    ), ev("$('live').textContent")
    assert ev("axes.stages.rows.every((r,i)=>Math.abs(r.level-[0,.8,0][i])<.00001)")
    ev("selectFiles([files.length-2]);true")
    until(loaded + " && axes?.stages?.voltage && axes.stages.complete===3", "重新选择电位")
    assert ev("axes.stages.responseUnit==='V vs. RHE' && !$('reuseTrial').hidden")
    click("#reuseTrial")
    until(loaded + " && view==='wave' && tech==='cp' && $('field_segments').value==='3'", "取回恒流方案")
    start("psa", dict(deposit=4, qt=2, dt=0.1, duration=10), 0)
    until(loaded + " && !playing && axes?.stages?.method==='PSA' && axes.stages.voltage", "溶出电位")
    assert ev(
        "files.slice(-2).map(r=>r[2]).join()==='20,100' && Math.abs(axes.stages.rows[0].totalTime-16)<.001"
    )
    ev("selectFiles([files.length-2]);true")
    until(loaded + " && axes?.stages?.native!=null && activeKind==='t'", "沉积时钟")
    assert ev(
        "axes.stages.native!==axes.stages.rows[0].charge && $('notes').innerText.includes('原厂监测')"
    )
