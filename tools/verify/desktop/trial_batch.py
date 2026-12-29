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
