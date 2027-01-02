import json
import struct

import numpy as np
import pytest

from voltlab.experiments.macro_import import cv_limits, parse_macro
from voltlab.experiments.station import validate
from voltlab.experiments.thresholds import check_limit, crosses, differences
from voltlab.formats.dataio import TraceName
from voltlab.workflow.pipeline import prepare

REF = {"kind": "total", "offset": ".5"}


def read(text, template=None, mcr=False):
    data = text.encode("gb18030")
    if mcr:
        return parse_macro(struct.pack("<I", len(data)) + data, "试验.mcr", REF, template=template)
    return parse_macro(data, "试验.txt", REF, template=template)


def test_missing_cv_limit_and_consecutive_runs():
    m = read(
        "tech:CV\nei=.062\neh=.162\nel=.162\ncl=20\nsens=.0001\nv=.01\nrun\nsave:a\nv=.02\nrun\nsave:b"
    )
    a, b = [r["row"] for r in m["runs"]]
    assert not m["issues"] and m["bin"] == 2 and m["txt"] == 0
    assert a["fields"]["v"] == "10" and b["fields"]["v"] == "20"
    assert b["fields"]["eh"] == "0.162" and b["fields"]["el"] == "0.062"
    assert b["fields"]["pn"] == "p"
    assert "pn" not in b["macro"]["assumed"] and "qt" in b["macro"]["assumed"]
    assert b["macro"]["inputs"]["el"] == ".162"
    assert b["macro"]["saves"][0]["name"] == "b"
    assert validate([a, b])[0]["samples"] == 2000
    assert json.loads(json.dumps(m)) == m


def test_mcr_and_signs():
    m = read(
        "folder:C:\\somePath\ntech:i-t\nei=-.95\nsi=1\nst=500000\nqt=120\nsens=0.1\nabortq=965\nrun\nsave:-0.7V-965C",
        mcr=True,
    )
    r = m["runs"][0]["row"]
    assert r["fields"]["ei"] == "-0.95" and r["fields"]["charge"] == "965" and r["fields"]["dt"] == "1"
    assert r["basis"] == "raw" and r["macro"]["limit"]["mode"] == "charge"
    assert "somePath" not in json.dumps(m)
    assert m["folder"]
    with pytest.raises(ValueError):
        parse_macro(b"\x05\0\0\0run", "a.mcr", REF)


@pytest.mark.parametrize(
    "ei,eh,el,pn,want",
    [
        (0.162, -1.238, 0.162, "p", (0.162, 0.162, -1.238, "n")),
        (0.144, -1.156, -1.156, "p", (0.144, 0.144, -1.156, "n")),
        (0.1234, 0.31, 0.01, "n", (0.123, 0.31, 0.01, "n")),
        (0.062, 0.162, 0.162, "n", (0.062, 0.162, 0.062, "p")),
    ],
)
def test_limits(ei, eh, el, pn, want):
    result = cv_limits(ei, eh, el, pn)
    assert result[:3] == pytest.approx(want[:3])
    assert result[3] == want[3]


def test_for_save_and_terminator():
    m = read(
        " TECH = LsV \nEi=1\nEf=0\nv=.01 # 10 mV/s\nfor=3\n  run ;x\nsave=abcdefgh\ntsave:table\nnext\nend\nrun"
    )
    assert [r["name"] for r in m["runs"]] == ["abcde1", "abcde2", "abcde3"]
    assert m["bin"] == m["txt"] == 3
    assert all(r["row"]["fields"]["v"] == "10" for r in m["runs"])
    for bad in (
        "next",
        "for=2\nrun",
        "for=999999\nrun\nnext",
        "for=2\nfor=3\nrun\nnext\nnext",
        "sub:x\nrun",
    ):
        with pytest.raises(ValueError):
            read(bad)


def test_no_hidden_instrument_actions():
    m = read(
        "folder:C:\\foo\nfileoverride\ntech:i-t\ndummyon\nrdeon\ncellon\ndelay=20\npurge=1\nrun\nforcequit:yesiamsure"
    )
    assert m["folder"] and m["delay"] == 20
    assert m["bin"] == m["txt"] == 0 and m["issues"]
    assert "cellon" in m["runs"][0]["row"]["macro"]["unmapped"]
    assert "没有明确" in " ".join(m["runs"][0]["notes"])


def test_explicit_template():
    raw = "run\nsave:LSV-11\nrun\nsave:LSV-12"
    missing = read(raw)
    assert missing["unresolved"] == 2
    assert missing["runs"][0]["row"] is None
    source = read("tech:lsv\nei=.2\nef=-.4\nv=.005\nrun")["runs"][0]["row"]
    source.update(basis="rhe")
    restored = read(raw, source)
    assert restored["unresolved"] == 0
    r = restored["runs"][0]["row"]
    assert r["fields"]["ei"] == "-0.3" and "ei" in r["macro"]["assumed"]
    assert r["name"] == "LSV-11"


@pytest.mark.parametrize(
    "tech,params,key,value",
    [
        ("lsv", "v=.005\nsi=.002", "si", "2"),
        ("ca", "si=.0001\ncl=4", "count", "4"),
        ("cc", "pw=.2\nsi=.01", "pulse", "0.2"),
        ("dpv", "incre=.005\namp=.030\nsw=.002", "amp", "30"),
        ("hmv", "incre=.005\nfreq=3\ncl=4", "cycles", "4"),
        ("imp", "fh=20000\nfl=.01", "high", "20000"),
        ("step", "es1=.1\nst1=3\nes2=.2\nst2=2", "steps", "0.1:3,0.2:2"),
        ("istep", "is1=.001\nst1=1\nis2=-.001\nst2=1", "currents", "1:1,-1:1"),
        ("ssf", "ei1=.1\nef1=.4\nv1=.02\nes1=.5\nst1=5", "sequence", "0.1:0.4:20:0.5:5"),
        ("ecn", "ecne\necngain10", "signal", "e"),
    ],
)
def test_method_specific_units(tech, params, key, value):
    report = read("tech:" + tech + "\n" + params + "\nrun")
    r = report["runs"][0]
    assert r["row"], r["error"]
    assert r["row"]["fields"][key] == value


def test_threshold_and_settings():
    for mode in ("charge", "above", "below"):
        assert crosses([-1.0, 1.0], 1, mode).all()
    assert crosses([-0.5, 1, 2], 1, "charge").tolist() == [False, True, True]
    assert crosses([-0.5, 1, 2], 1, "below").tolist() == [True, True, False]
    r = read("tech:i-t\nei=-.95\nsi=1\nqt=120\nabortq=3\nrun")["runs"][0]["row"]
    n = TraceName("x")
    n.technique = "i-t"
    n.metadata = {"Init E (V)": -1.126, "Quiet Time (sec)": 60}
    d = ("t", np.arange(1.0, 8.0), -np.ones(7), None)
    assert check_limit(n, d, r)["point"] == 3
    assert len(differences(n, r)) == 2
    n.source = {"原表电量 / C": -np.arange(7.0)}
    assert check_limit(n, d, r)["point"] == 4
    o = {"conditionsFrom": r}
    text = " ".join(prepare([(n, d)], o)[2])
    assert "离线试算" in text and "条件差异" in text
    assert check_limit(n, ("t", d[1][:3], d[2][:3], None), r).get("point") is None


@pytest.mark.parametrize("mcr", [False, True])
def test_reviewable_plans_inherit_units_and_override_settings(mcr):
    result = read(
        "tech:lsv\nei=.1\nef=.3\nsi=.002\nv=.005\nautosens\nrun\n"
        "sens=.001\nfor=2\ndelay=2\ndelay=3\nrun\nsave=series\nnext\n"
        "tech:imp\nimpft\namp=.005\nrun\nimpsf\nrun\ntech:lsv\nrun",
        mcr=mcr,
    )
    a, b, c, d, e, f = [r.get("plan") for r in result["runs"]]
    assert a["fields"]["auto"] == "on" and b["fields"]["auto"] == "off"
    assert b["fields"] == c["fields"] == f["fields"]
    assert b["fields"]["si"] == "2" and f["fields"]["v"] == "5"
    assert b["name"] == "serie1" and c["name"] == "serie2"
    assert b["delayBeforeS"] == c["delayBeforeS"] == 5 and "delayBeforeS" not in f
    assert "waitBefore" not in b
    assert d is None and "201" in result["runs"][3]["blocked"]
    d = result["runs"][3]["draft"]
    assert d["fields"]["amp"] == "5" and d["fields"]["impedance"] == "multisine"
    assert e["fields"]["impedance"] == "single"
    legacy = dict(e, fields=dict(e["fields"], impedance="ft"))
    assert read("run", legacy)["runs"][0]["plan"]["fields"]["impedance"] == "ft"
    assert "macro" not in a and "macro" in result["runs"][0]["row"]


@pytest.mark.parametrize(
    "instruction",
    [
        "unknown=123",
        "macrotest",
        "purge=2",
        "stir=4",
        "eio",
        "abortigt=.001",
        "abort10s=.01\nabortchgt=30",
        "eiincr=.01",
        "cellon",
        "tech:lssv",
    ],
)
def test_unresolved_actions_cannot_become_ordinary_plans(instruction):
    entry = read("tech:lsv\n" + instruction + "\nrun")["runs"][0]
    assert entry["blocked"] and "plan" not in entry


def test_series_and_flow_fail_closed():
    for bad in ("for=2\nif=1\nrun\nnext", "run=other", "abortchgt=3601\nrun"):
        with pytest.raises(ValueError):
            read("tech:cv\n" + bad)
    for extra in ("es13=.2", "is1=.01", "st0=9"):
        row = read("tech:step\nes1=.2\nst1=1\n" + extra + "\nrun")["runs"][0]
        assert row["blocked"] and "plan" not in row
    for macro in ("tech:step\nst1=0\nrun", "ei=.4\ntech:cv\nrun", "tech:cv\nrun\ndelay=1"):
        assert read(macro)["runs"][0]["blocked"]


def test_absolute_potential_cancels_open_circuit_and_noabort_clears_template():
    a, b = read("tech:lsv\neio\nrun\nei=.2\nrun")["runs"]
    assert a["blocked"] and b["plan"]["fields"]["ei"] == "0.2"
    template = read("tech:i-t\nabortq=3\nrun")["runs"][0]["plan"]
    assert read("noabort\nrun", template)["runs"][0]["plan"]["fields"]["charge"] == ""


def test_common_auxiliary_and_per_method_flags():
    a, b, c, d = read(
        "auxon\ntech:i-t\nrun\ntech:ca\nrun\nauxoff\ntech:i-t\nrun\n"
        "tech:ecn\necn2\necne\necngain100\necngain10\nrun"
    )["runs"]
    assert a["plan"]["fields"]["aux"] == b["plan"]["fields"]["aux"] == "on"
    assert c["plan"]["fields"]["aux"] == "off"
    assert d["blocked"] and "auxoff" in d["blocked"]
    e = read("tech:ecn\necn2\necne\necngain100\necngain10\nrun")["runs"][0]
    assert e["plan"]["fields"]["gain"] == "10" and e["plan"]["fields"]["signal"] == "e"
    assert set(e["row"]["macro"]["inputs"]) == {"ecne", "ecngain10"}


def test_delay_uses_whole_seconds_once_per_next_run():
    m = read("tech:i-t\ndelay=1.9\nrun\nfor=2\ndelay=32000\nrun\nrun\nnext")
    assert [r["plan"].get("delayBeforeS", 0) for r in m["runs"]] == [1, 32000, 0, 32000, 0]
    assert m["issues"] and m["delay"] == 64001
    for value in (0, -1, 32001):
        with pytest.raises(ValueError):
            read(f"tech:i-t\ndelay={value}\nrun")
    for invalid in (True, "1", -1, 1.1, None):
        with pytest.raises(ValueError):
            validate([dict(m["runs"][0]["plan"], delayBeforeS=invalid)])
