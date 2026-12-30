"""Check interruption and reuse across different simulated acquisition methods."""


def check_trial_batch(ev, until, click, loaded):
    ev("replace([]); true")
    until("queue.length===0", "新的试读序列")
    for i, tech in enumerate(("cv", "ddpa", "eis")):
        ev(f"pick('{tech}');true")
        until(loaded + f" && tech==='{tech}' && view==='wave'", "设定 " + tech)
        ev(f"$('name').value='trial {tech}';true")
        click("#enqueue")
        until(f"queue.length==={i + 1}", "加入 " + tech)
    click("#trialQueue")
    until("$('startTrials')", "试读条件")
    assert ev(
        "[...document.querySelectorAll('.trialItem select')].map(s=>s.value).join()==='autopeak,pulsePairs,raw'"
    )
    ev("$('trialSpeed').value='15';document.querySelectorAll('.trialItem select')[2].value='phase';true")
    click("#startTrials")
    until(
        "trialQueue.active && playing && livePointCount>5 && $('finish').textContent==='停止序列'",
        "试读与自动分析",
    )
    click("#play")
    until("paused", "序列暂停")
    click("#finish")
    until("$('trialResults')&&!playing&&!document.body.inert", "试读中止")
    click("#trialResults")
    until("$('resumeTrial')", "保留片段")
    assert ev("document.querySelectorAll('.batchResult button').length===1")
    click("#resumeTrial")
    until("$('startTrials')", "重新核对未完成项")
    assert ev("document.querySelectorAll('.trialItem select')[2].value==='phase'")
    ev("$('trialSpeed').value='0';true")
    click("#startTrials")
    until(
        loaded
        + "&& $('trialResults') && $('live').textContent.includes('3 / 3') && !trialQueue.active && $('plotName').textContent==='Bode 相位'",
        "试读完成",
    )
    assert ev("files.slice(-6).map(r=>r[4]).join()==='CV,DDPA,DDPA,DDPA,DDPA,IMP'")
    click("#trialResults")
    until(
        "$('batchXlsx') && !$('resumeTrial') && document.querySelectorAll('.batchResult button').length===3",
        "查看完整序列",
    )
    click(".batchResult button")
    until(
        loaded + "&& !$('box').open && files[checked()[0]][4]==='CV' && $('mode').value==='autopeak'",
        "重开已完成曲线",
    )

    # The waiting action is authored in the actual queue, not injected into
    # the runtime. Closing the waiting prompt stops without starting row 2.
    ev("replace([]); true")
    until("queue.length===0", "人工等待序列")
    for tech in ("cv", "it"):
        ev(f"pick('{tech}');true")
        until(loaded + f" && tech==='{tech}'", "设置等待方案 " + tech)
        if tech == "it":
            ev("$('field_duration').value='2';true")
        click("#enqueue")
        until(f"queue.length==={1 if tech == 'cv' else 2}", "添加人工等待方案")
    ev(
        "[...$('queue').rows[2].querySelectorAll('button')].find(b=>b.textContent==='人工等待').click();true"
    )
    until("$('waitBeforeNote')", "人工等待配置")
    ev("$('waitBeforeNote').value='更换样品'; true")
    ev("[...$('body').querySelectorAll('button')].find(b=>b.textContent==='保存等待').click();true")
    until("!$('box').open && queue[1].waitBefore==='更换样品'", "保存等待")
    before = ev("files.length")
    click("#trialQueue")
    until("$('startTrials') && $('box').textContent.includes('先等待人工确认')", "试读显示等待")
    ev("$('trialSpeed').value='0';true")
    click("#startTrials")
    until(
        "$('trialWaitContinue') && trialQueue.active && !playing && !document.body.inert"
        f" && files.length==={before + 1}",
        "第一项完成后等待、下一项尚未启动",
    )
    ev("$('box').close();true")
    until(
        "$('trialResults') && !trialQueue.active && !playing && $('live').textContent.includes('1 / 2')"
        f" && files.length==={before + 1}",
        "关闭等待保留已完成项",
    )
    click("#trialResults")
    until("$('resumeTrial') && $('box').textContent.includes('更换样品')", "历史保留等待说明")
    click("#resumeTrial")
    until("$('startTrials')", "重新核对人工等待项")
    ev("$('trialSpeed').value='0';true")
    click("#startTrials")
    until(
        "$('trialWaitContinue') && trialQueue.active && !playing && !document.body.inert"
        f" && files.length==={before + 1}",
        "续做仍需重新确认",
    )
    click("#trialWaitContinue")
    until(
        loaded + " && $('trialResults') && $('live').textContent.includes('2 / 2')"
        f" && !trialQueue.active && files.length==={before + 2}",
        "明确确认后才完成下一项",
    )
