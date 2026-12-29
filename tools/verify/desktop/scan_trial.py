"""Check the actual editor, peak display and channel names in WebView2."""

from .timed_trial import start_trial


def check_scans(ev, until, click, loaded):
    def run(tech, **fields):
        start_trial(ev, until, click, loaded, tech, fields, "sweeps", "autopeak")
        until(loaded + " && $('mode').value==='autopeak' && axes?.metrics?.length>=1", tech + " 寻峰")

    run("cv", cl=2, si=2, ei=0.2, el=0, eh=0.8, pn="p", endE="")
    assert ev("files.at(-1)[2]===700 && axes.metrics.length===2")
    run("scv", ei=0.11, ef=0.31, si=3, segments=2)
    assert ev("files.at(-1)[2]===132 && axes.metrics.length===2")
    run("swv", ei=0.2, ef=0.7, si=3, freq=30)
    assert ev("files.slice(-3).every(r=>r[2]===166)")
    assert ev("""[...$('files').children].slice(-3).every((row,i)=>
        row.querySelector('strong').textContent.startsWith(['差值','正向','反向'][i]))""")
    click("#reuseTrial")
    until(loaded + " && view==='wave' && $('field_freq').value==='30'", "恢复方波频率")
