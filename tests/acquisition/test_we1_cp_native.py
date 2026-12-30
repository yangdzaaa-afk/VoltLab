"""Independent original tagged CP fixture, with physical current polarity and clock checks."""

import json
import struct
from pathlib import Path

import pytest

from voltlab.acquisition.checks import we1_cp
from voltlab.acquisition.decoders.adc import single

CASES = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "we1_cp_native.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES)
def test_original_full_cp_packets_and_timing(case):
    a,b,ct,at,n,dt,first = case["args"]
    p = we1_cp.build(dict(cath_ua=a,an_ua=b,cath_ms=ct,an_ms=at,sample_ms=dt), reverse=first=="a",segments=n)
    coeff = dict(channel=1, span=10.0, zero=single(.007), gain=single(.993), hold_gain=single(1.02564))
    assert p.voltage_count == case["count"] and list(p.counts) == case["counts"]
    request = p.request(coeff)
    assert list(struct.unpack_from("<37H",request,4)) == case["words"]
    expected = [*p.setup,(request,0),*p.finish]
    assert [(b"\x55\xaa"+packet).hex() for packet,_ in expected] == case["requests"]
    waits = [[i,delay] for i,(_,delay) in enumerate(expected,1) if delay]
    waits.insert(waits.index([21,5]),[21,5])
    assert waits == case["waits"]
    phases = list(we1_cp.phases(p))
    assert len(phases) == case["count"]
    assert phases[0][1] == int(first=="a")
    assert phases[-1][0] == n
    assert all(ma==(-a,b)[tag]/1000 for _,tag,ma in phases)
    # The source binary's request always has 1 in word 15. The existing
    # 22.02 correction is applied only by the actual external receiver.
    assert case["words"][15] == 1


def test_variable_phase_validation():
    profile=dict(cath_ua=8,an_ua=19,cath_ms=150,an_ms=350,sample_ms=50)
    p=we1_cp.build(profile,reverse=False,segments=3)
    assert p.counts==(3,7,0,0) and p.voltage_count==13
    assert list(we1_cp.phases(p))==[(1,0,-.008)]*3+[(2,1,.019)]*7+[(3,0,-.008)]*3
    for bad in (dict(cath_ua=True),dict(sample_ms=10),dict(cath_ms=105),dict(an_ms=50),dict(cath_ua=100),dict(foo=1)):
        with pytest.raises(ValueError):
            we1_cp.build(profile | bad,reverse=False,segments=3)


@pytest.mark.parametrize("fault", ["early-terminal", "wrong-tag", "potential-limit", "surplus-reading"])
def test_native_cp_fault_never_passes_and_preserves_raw(monkeypatch, fault):
    from tests.fixtures.we1 import COEFF, simulate, word
    from voltlab.acquisition import we1_check as w

    p = we1_cp.build(dict(cath_ua=8,an_ua=19,cath_ms=150,an_ms=350,sample_ms=50), reverse=False,segments=3)
    spec=p.channel(COEFF)
    words=[bytes([tag])+word(spec)[1:] for tag in w.cp_tags(p)]
    if fault=="early-terminal":
        words=words[:3]
    elif fault=="wrong-tag":
        words[3]=bytes([0])+words[3][1:]
    elif fault=="potential-limit":
        words[3]=bytes([1])+word(spec,.06)[1:]
    else:
        words.append(words[-1])
    make, stops=simulate(monkeypatch)
    link,_=make(b"".join(words)+b"\x63",short=True)
    link.trace.update(driver_revision=w.PLAN_REVISION, configuration=dict(method="CP",reverse=False,cp_segments=3,
                     profile=dict(cath_ua=8,an_ua=19,cath_ms=150,an_ms=350,sample_ms=50)))
    with pytest.raises(OSError):
        w.execute(link,p,COEFF)
    trace=link.trace
    assert trace["series"]["state"] in ("review","interrupted") and trace["exit_sequence"]=="sent"
    if fault!="early-terminal":
        assert stops==[True] and trace["series"]["readings"][-1]["raw_hex"]==words[3 if fault!="surplus-reading" else -1].hex()
    else:
        assert trace["series"]["received"]==3 and stops==[False]
