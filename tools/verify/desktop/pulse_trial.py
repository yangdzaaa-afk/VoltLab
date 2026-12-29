"""Run editable pulse programs through the real WebView2 controls and archive."""

from .timed_trial import start_trial


def check_pulses(ev, until, click, loaded):
    def run(key, mode="raw", **fields):
        start_trial(ev, until, click, loaded, key, fields, "pulses", mode)
        assert ev(f"$('mode').value==='{mode}'")
        if mode != "raw":
            assert ev("axes.traces.length===2")

    run("ddpa", "pulsePairs", repeat=20)
    assert ev("files.slice(-4).every(r=>r[2]===20) && $('readout').innerText.includes('3−4')")
    ev("selectFiles([files.length-1]);true")
    until(loaded + " && files[checked()[0]][6].channel==='通道 4'", "切换双差分通道")
    click('#modes [data-mode="pulsePairs"]')
    until(loaded + " && $('mode').value==='pulsePairs' && axes.traces.length===2", "最后一通道核对")
    run("ipad", "pulseCharge", repeat=10)
    assert ev("$('readout').innerText.includes('整周期') && $('notes').textContent.includes('0.42 s')")
    click('#modes [data-mode="raw"]')
    until(loaded + " && $('mode').value==='raw' && axes.traces.length===1", "返回积分平均电流")
    run("tpa", incr=3, ef=0.12, e3=0.1)
    assert ev("files.at(-1)[2]===6 && activeKind==='E' && $('readout').innerText.includes('0.118 V')")
    run("dpa", repeat=20)
    assert ev(
        "activeKind==='t' && files.slice(-3).every(r=>r[2]===20) && files[checked()[0]][6].channel==='差值'"
    )
