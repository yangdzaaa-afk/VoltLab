"""Verify the numeric editor inside Studio, without accessing the system clipboard."""

import json


def check_steps(evaluate, until, click, loaded):
    def paste(content):
        evaluate(f"""
        const data=new DataTransfer()
        data.setData('text/plain',{json.dumps(content)})
        document.querySelector('.stepEditor input').dispatchEvent(new ClipboardEvent(
            'paste',{{clipboardData:data,cancelable:true,bubbles:true}}))
        true
        """)

    ready = "document.querySelector('.stepEstimate strong') && !document.querySelector('.stepActions .primary').disabled"
    first = "document.querySelector('.stepEditor input').value"
    evaluate("pick('istep');true")
    until(loaded + " && tech==='istep' && document.querySelector('.planRecording')", "多电流阶跃")
    click(".editSteps")
    until(ready, "表格时序")
    paste("2\t5\r\n-1\t2\r\n5\t0.5\r\n0\t2\r\n−0.2\t3\r\n")
    until(
        ready + " && document.querySelector('.stepEstimate').innerText.includes('125 点')", "五步时序核对"
    )
    paste("1\t2\t3")
    until("$('feedback').innerText.includes('未粘贴') && " + first + "==='2'", "拒绝超宽粘贴")
    paste("1\t2\n" * 13)
    until("$('feedback').innerText.includes('最多') && " + first + "==='2'", "拒绝超长粘贴")
    click(".stepEditor tbody button:nth-child(2)")
    until(first + "==='-1'", "下移")
    click(".stepEditor tbody button:nth-child(3)")
    until("document.querySelector('.stepEditor tbody').rows.length===6", "复制")
    click(".stepEditor tbody button:nth-child(4)")
    click(".stepActions button:nth-last-child(2)")
    until(
        ready + " && " + first + "==='1' && document.querySelector('.stepEditor tbody').rows.length===2",
        "恢复编辑前状态",
    )
    click(".stepActions button")
    until(
        "document.querySelector('.stepEditor [aria-invalid=true]') && document.querySelector('.stepActions .primary').disabled",
        "空白行不能应用",
    )
    paste("2,5\n-1,2\n5,.5\n0,2\n-.2,3")
    until(ready, "逗号分隔数据")
    click(".stepActions .primary")
    until(
        loaded
        + " && !$('box').open && $('field_currents').value==='2:5,-1:2,5:.5,0:2,-.2:3' && $('notes').innerText.includes('125 点')",
        "应用表格并重绘",
    )
    evaluate("pick('ssf');true")
    until(loaded + " && tech==='ssf' && $('field_sequence')", "扫描与阶跃")
    click(".editSteps")
    paste("0\t0.2\t20\t0.2\t2\n0.2\t0.205\t50\t0.3\t1")
    until(
        ready + " && document.querySelector('.stepEstimate').innerText.includes('230 点')", "五列参数核对"
    )
    evaluate("$('box').close();true")
    assert evaluate("$('field_sequence').value") != "0:0.2:20:0.2:2,0.2:0.205:50:0.3:1"

    evaluate("pick('istep');true")
    until(loaded + " && tech==='istep' && $('field_currents').value.includes('5:.5')", "恢复阶跃草稿")
    click("#trySignal")
    until("$('inputSource')?.value==='drive' && !$('inputBegin').disabled", "按当前时序试读")
    evaluate("$('inputSource').value='driveLimit';$('inputSource').onchange();true")
    until("!$('inputBegin').disabled && $('inputPane').innerText.includes('模拟越限')", "试读越限")
    evaluate("$('inputSpeed').value='0';true")
    click("#inputBegin")
    until(
        loaded + " && !playing && document.querySelector('.driveTrip')?.innerText.includes('第 84 点')",
        "受控电流越限结果",
    )
    assert evaluate("files.at(-1)[2]===83 && axes.drive.segments===4 && axes.drive.trip.index===84")
    click("#resultTab")
    until("document.querySelector('.driveResults').innerText.includes('10.5 mC')", "设定净电量")
