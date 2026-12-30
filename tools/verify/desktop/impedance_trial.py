"""Exercise the live impedance controls and restored trial conditions."""

from .timed_trial import start_trial


def check_impedance(ev, until, click, loaded):
    def run(k, **fields):
        start_trial(ev, until, click, loaded, k, fields, "impedance", "raw")

    run("impe", ei=0.2, ef=0.22, si=3, freq=10)
    assert ev(
        "activeKind==='ZE' && files.slice(-3).every(r=>r[2]===7) && $('readout').innerText.includes('0.218 V vs. RHE')"
    )
    ev("selectFiles([files.length-1]);true")
    until(loaded + " && files[checked()[0]][6].channel==='Im'", "阻抗虚部")
    run("impt", freq=0.2, zcycles=2, zdt=2, duration=60)
    assert ev(
        "activeKind==='ZT' && files.slice(-3).every(r=>r[2]===6)"
        " && axes.timeAxis.unit==='min' && axes.timeAxis.divisor===60"
        " && axes.x[1]>=60 && $('readout').innerText.includes('1 min')"
    ), ev("JSON.stringify({time:axes.timeAxis,readout:$('readout').innerText})")
    click("#reuseTrial")
    until(
        loaded + " && view==='wave' && $('field_zdt').value==='2' && $('field_zcycles').value==='2'",
        "保留输入间隔和周期数",
    )
    run("eis", high=100000, low=0.1, ppd=10)
    assert ev("activeKind==='Z' && files.at(-1)[2]===61")
    for mode, unit in [("bode", "Hz"), ("phase", "°"), ("negative", "°"), ("raw", "Ω")]:
        title = {"bode": "Bode 幅值", "phase": "Bode 相位", "negative": "Bode 负相位", "raw": "Nyquist"}[
            mode
        ]
        click(f'#modes [data-mode="{mode}"]')
        until(
            loaded
            + f" && $('mode').value==='{mode}' && $('readout').innerText.includes('{unit}') && $('plotName').textContent==='{title}'",
            mode,
        )
