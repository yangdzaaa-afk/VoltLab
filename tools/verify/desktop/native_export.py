"""Opt-in WebView2 → real Orglab → two private Origin sessions. Synthetic data only."""

import argparse
import hashlib
import json
import multiprocessing
import sys
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from tests.reporting.test_origin_specification import tafels
from tools.check_desktop import controls
from tools.verify.origin.reopen import isolated, trace
from tools.verify.origin.template import private_session
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import capture, files, planning
from voltlab.desktop.windows import Windows
from voltlab.reporting.origin import runtime, schema
from voltlab.workflow import sessions

READY = "$('plot').naturalWidth>0 && !$('plot').classList.contains('pending')"
CURVE = READY + " && view==='curve' && !$('preferredExport').disabled"


def language(window, value, expression):
    ev, until, click = controls(window)
    before = ev("JSON.stringify(" + expression + ")")
    click("#more")
    ev(
        "[...$('body').querySelectorAll('button')].find(b=>b.textContent.includes('Navigation language')).click();true"
    )
    until("$('body').querySelector('select[aria-label]')", "language dialog")
    ev(
        "$('body').querySelector('select[aria-label]').value="
        + json.dumps(value)
        + ";[...$('body').querySelectorAll('button')].find(b=>b.textContent==='保存 / Save').click();true"
    )
    label = "Experiment" if value.startswith("en") else "实验设计"
    until("$('wave').textContent.trim()===" + json.dumps(label), "language switched")
    ev("$('box').close();true")
    assert ev("JSON.stringify(" + expression + ")") == before, (
        "Language changed the experiment or analysis"
    )


def visible(window, selectors):
    result = window.evaluate_js(
        """(() => {
      const failures = %s.filter(s => {
        const e = document.querySelector(s)
        if(!e) return true
        const r=e.getBoundingClientRect()
        return !r.width || !r.height || r.left < -1 || r.top < -1 ||
          r.right > innerWidth+1 || r.bottom > innerHeight+1 ||
          !e.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2))
      })
      return [innerWidth,innerHeight,document.documentElement.scrollWidth,failures]
    })()"""
        % json.dumps(selectors)
    )
    print("WebView2 geometry", result, flush=True)
    width, _, scroll, failures = result
    assert not failures and scroll <= width + 1, result
    overflowing = window.evaluate_js(
        """[...document.querySelectorAll('header button, #form button, #lower .bar button, '
           + '#library button, #modes button, #analyze>.bar button, #export button, #middle>.bar button')]
          .filter(e => e.offsetWidth && e.offsetHeight &&
            (e.scrollWidth>e.clientWidth+2 || e.scrollHeight>e.clientHeight+2))
          .map(e => e.id || e.innerText)"""
    )
    assert not overflowing, overflowing


def export(window, target):
    ev, until, click = controls(window, timeout=195)
    assert ev("$('preferredExport').textContent.trim()==='Export defaults…'")
    ev("status('pending');true")
    click("#preferredExport")
    until(
        "!exportInProgress && ($('status').textContent.includes('OPJU') || $('status').classList.contains('error') || $('box').open)",
        "OPJU export",
    )
    assert target.is_file(), ev("[$('status').textContent, $('feedback').textContent]")
    assert list(target.parent.iterdir()) == [target] and target.read_bytes().startswith(b"CPYUA ")
    print(target.parent.name, "OPJU", target.stat().st_size, flush=True)


def exercise(active, targets):
    window = active._window
    ev, until, click = controls(window)
    until(READY + " && view==='wave'", "CV plan")
    ev(
        "applySettings({ref:{kind:'ag3',offset:'',ph:'6.25',temp:'24.5'},area:'0.37'},'wave');"
        "setBasis('rhe');$('name').value='合成 CV';schedule(0);true"
    )
    until(READY + " && row().basis==='rhe' && row().ref.ph==='6.25'", "draft settings")
    language(window, "en-navigation-preview", "row()")
    visible(
        window,
        [
            "#wave",
            "#curve",
            "#open",
            "#more",
            "#ports",
            "#kind",
            "#ph",
            "#temp",
            "#area",
            "#all",
            "#trySignal",
            "#rememberPlanConditions",
            "#trialQueue",
        ],
    )
    assert ev("$('experimentHeading').textContent==='Experiment settings'")
    assert ev("$('languagePreview').hidden") is False
    click("#more")
    ev(
        "[...$('body').querySelectorAll('button')].find(b=>b.textContent.startsWith('Default export formats')).click();true"
    )
    until("$('body').querySelector('input[aria-label^=OPJU]')", "export settings")
    assert ev(
        "[...$('body').querySelectorAll('input:checked')].map(e=>e.getAttribute('aria-label'))"
    ) == ["OPJU · Origin project"]
    assert not ev("$('body').textContent.includes('not available yet')")
    ev("$('box').close();true")
    click("#open")
    until(CURVE + " && files.length===2", "two synthetic traces")
    click("#same")
    until(CURVE + " && checked().length===2", "overlay")
    assert ev("document.querySelector('[data-mode=tafel]').textContent.trim()==='Tafel slope'")
    ev(
        "$('area').value='0.5';$('area').dispatchEvent(new Event('input',{bubbles:true}));"
        "$('kind').value='total';$('offset').value='0.2';$('options').elements.basis.value='raw';"
        "$('options').elements.basis.dispatchEvent(new Event('input',{bubbles:true}));true"
    )
    click("#modes [data-mode=tafel]")
    ev("formSet($('options'),{low:'0.035',high:'0.17',eq:'0.2'});schedule(0);true")
    until(
        CURVE + " && axes.labels[1]==='η (mV)' && $('notes').textContent.split('mV/dec').length===3",
        "two Tafel fits",
    )
    for value in ("zh-CN", "en-navigation-preview"):
        language(window, value, "[files,payload(),paper(),row()]")
    until(CURVE + " && checked().length===2 && payload().o.mode==='tafel'", "preserved analysis")
    visible(
        window,
        [
            "#curve",
            "#same",
            "#open",
            "#gridOpen",
            "#modes [data-mode=tafel]",
            "#preferredExport",
            "#xlsx",
            "#png",
            "#svg",
            "#pdf",
            "#vlt",
        ],
    )
    print("Tafel preview", ev("$('notes').textContent"), flush=True)
    export(window, targets[0])
    gap = trace("i-t", "t", [0, 1800, 3600, 5400, 7200], [1, 3, 2, 4, 3], name="间断.csv")
    gap[0].gap_indices = np.array([2])
    rows, ids = active._add([gap])
    ev(f"drawFiles({json.dumps(rows, ensure_ascii=False)},{json.dumps(ids)},[]);true")
    ev("formSet($('styleForm'),{timeUnit:'h',unit:'A',legend:'off'});schedule(0);true")
    until(
        CURVE + " && axes.labels[0]==='Time (s)' && axes.timeAxis.unit==='h' "
        "&& axes.timeAxis.divisor===3600 && payload().o.mode==='raw'",
        "time trace",
    )
    export(window, targets[1])


def desktop(root, targets):
    import webview

    sources = {}
    for name, (_, x, y, _) in tafels():
        path = root / str(name)
        text = "Potential/V,Current/A\n" + "".join(
            f"{a:.17g},{b:.17g}\n" for a, b in zip(x, y, strict=True)
        )
        sources[path] = text.encode("ascii")
        path.write_bytes(sources[path])
    with (
        patch.object(sessions, "home", return_value=root / "Sessions"),
        patch.object(capture.station, "configured", side_effect=RuntimeError("SSH disabled")),
        patch.object(capture, "candidates", return_value=[]),
        patch.object(planning, "candidates", return_value=[]),
        patch.object(planning, "probe", side_effect=RuntimeError("No physical ports")),
        patch.object(files, "example_files", return_value=[]),
        patch.object(dialogs, "open_files", return_value=list(sources)),
        patch.object(dialogs, "select_destination", side_effect=targets) as save,
        patch.object(dialogs, "save_as", side_effect=AssertionError("Unexpected fallback")),
    ):
        host = Windows(hidden=True)
        active = host.create()
        success = []

        def run():
            try:
                exercise(active, targets)
                success.append(True)
            except Exception:
                traceback.print_exc()
            finally:
                host.shutdown()
                for window in reversed(list(webview.windows)):
                    window.destroy()

        try:
            webview.start(run, gui="edgechromium", private_mode=True)
        finally:
            host.shutdown()
        assert success and [call.args for call in save.call_args_list] == [("VoltLab.opju",)] * 2
        assert all(path.read_bytes() == data for path, data in sources.items())


def verify_tafel(op):
    raw = op.find_sheet("w", "[VoltLab]Raw")
    plotted = op.find_sheet("w", "[VoltLab]Plot")
    fit = op.find_sheet("w", "[VoltLab]Fit")
    assert fit.to_list(0) == ["first.csv", "second.csv"]
    for i, (_, (_, p, current, _)) in enumerate(tafels()):
        for j, v in enumerate((p, current)):
            np.testing.assert_array_equal(raw.to_list(2 * i + j), v)
        mask = (p >= -0.165) & (p <= -0.03)
        x, y = np.log10(abs(current[mask]) * 1000 / 0.5), p[mask] * 1000
        m, b = np.polyfit(x, y, 1)
        r2 = 1 - np.sum((m * x + b - y) ** 2) / np.sum((y - y.mean()) ** 2)
        np.testing.assert_allclose([fit.to_list(j)[i] for j in (1, 2, 3)], [m, b, r2])
        ends = np.array([x.min(), x.max()])
        for j, v in enumerate((ends, m * ends + b, x, y)):
            np.testing.assert_allclose(plotted.to_list(4 * i + j), v, atol=1e-12)
        print(f"Tafel {i + 1}: n={len(x)}, slope={m:.6f}, intercept={b:.6f}, R2={r2:.8f}", flush=True)


def verify_gap(op, layer):
    raw = op.find_sheet("w", "[VoltLab]Raw")
    plotted = op.find_sheet("w", "[VoltLab]Plot")
    assert layer.axis("x").title == "Time (h)"
    np.testing.assert_array_equal(op.find_sheet("w", "[VoltLab]Results").to_list(0), [0, 0.5, 1, 1.5, 2])
    np.testing.assert_array_equal(raw.to_list(0), [0, 1800, 3600, 5400, 7200])
    np.testing.assert_array_equal(raw.to_list(1), [1, 3, 2, 4, 3])
    for col, valid in enumerate(([0, 0.5, 1, 1.5, 2], [1, 3, 2, 4, 3])):
        values = np.asarray(plotted.to_list(col), dtype=float)
        assert np.isnan(values[2]) or values[2] == schema.MISSING, values
        np.testing.assert_array_equal(np.delete(values, 2), valid)
    print("i-t: 5 raw points, explicit X/Y gap before point 3", flush=True)


def native(paths, targets, review):
    with private_session() as op:
        print("Private Origin", int(op.lt_float("spi_private_pid()")), flush=True)
        op.new()
        for i, path in enumerate(paths):
            assert list(path.parent.iterdir()) == [path]
            assert op.open(str(path)) and Path(op.path("p")).resolve() == path.parent.resolve()
            assert (
                op.get_lt_str("%G") == path.stem
                and op.find_sheet("w", "[VoltLab]View").to_list(0)[1] == 1
            )
            (graph,) = op.pages("g")
            layer = graph[0]
            layer.activate()
            assert len(layer.plot_list()) == (4 if i == 0 else 1)
            for j in range(len(layer.plot_list())):
                assert layer.get_str(f"plot{j + 1}.name") == "VoltLab_" + chr(66 + 2 * j)
            if i == 0:
                verify_tafel(op)
            else:
                verify_gap(op, layer)
            if review:
                assert graph.save_fig(str(review / ("tafel.png" if not i else "gap.png")), width=900)
            if targets:
                assert not targets[i].exists() and op.save(str(targets[i]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", action="store_true", required=True)
    parser.add_argument(
        "--review", type=Path, help="New directory for two synthetic Origin graph previews"
    )
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("Requires Windows, private Origin and enabled Python assertions")
    if reason := runtime.unavailable():
        raise SystemExit(reason)
    review = args.review.resolve() if args.review else None
    if review:
        review.mkdir()
    with TemporaryDirectory(prefix="voltlab-native-export-") as tmp:
        root = Path(tmp)
        paths = [isolated(root, key) for key in ("Tafel-pair", "Time-gap")]
        saved = [isolated(root, key + "-saved") for key in ("Tafel-pair", "Time-gap")]
        desktop(root, paths)
        hashes = [hashlib.sha256(p.read_bytes()).digest() for p in paths]
        for batch in ((paths, saved, review), (saved, None, None)):
            proc = multiprocessing.get_context("spawn").Process(target=native, args=batch)
            proc.start()
            proc.join()
            assert proc.exitcode == 0, proc.exitcode
        assert hashes == [hashlib.sha256(p.read_bytes()).digest() for p in paths]
    print("Native export and fresh-process reopen verified.")


if __name__ == "__main__":
    main()
