"""Independent selected original-host byte/clock/coordinate fixture."""

import json
import struct
from pathlib import Path

import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import we1_scan

CASES = json.loads((Path(__file__).resolve().parents[1]/"fixtures"/"we1_scan_native.json").read_text())["cases"]


def profile(case):
    return dict(start_mv=case["start_mv"],low_mv=case["low_mv"],high_mv=case["high_mv"],
                legs=case["legs"],rate=case["rate_mv_s"])


@pytest.mark.parametrize("case", CASES)
def test_original_asymmetric_scan_full_request_setup_exit_and_axis(case):
    p = we1_scan.build(case["method"], profile(case), up=case["up"])
    assert p.count == case["count"]
    # Full native captured packet, all 37 words and the independently observed
    # relay placement and waits. Not a candidate digest fabricated by the builder.
    assert list(struct.unpack_from("<37H",p.request,4)) == case["request_words"]
    expected = [*p.setup,(p.request,0),*p.finish]
    expected.insert(17,(b"\x02\x00\x00\x00",17))
    assert [(b"\x55\xaa"+packet).hex() for packet,_ in expected] == case["requests"]
    waits = []
    launch = len(p.setup) + 2
    for i, (_, delay) in enumerate(expected, 1):
        if delay:
            waits.append([i,delay])
        if i in (17,18):
            waits.append([i,1])
        if i == launch:
            waits.extend([[i,100],[i,100]])
    assert waits == case["waits"]
    spec = p.channel(dict(zero=0,gain=1))
    assert list(dummy.coordinates(p,spec)) == case["x"]
    labels = [p.segment(i) for i in range(p.count)]
    assert labels[0] == 1 and labels[-1] == p.segments
    assert len(labels) == len(case["x"])


def test_interpolation_is_formula_not_fixed_examples():
    p = we1_scan.build("CV",dict(start_mv=1,low_mv=-7,high_mv=6,legs=2,rate=20),up=True)
    q = we1_scan.build("CV",dict(start_mv=-1,low_mv=-7,high_mv=6,legs=2,rate=50),up=False)
    assert p.count == 5+13 and q.count == 6+13
    assert p.request != q.request


@pytest.mark.parametrize('method,rate', [('CV',50),('CV',100),('LSV',20),('LSV',50),('LSV',100)])
@pytest.mark.parametrize('up', [True, False])
def test_twenty_mv_symmetric_native_reference_match(method, rate, up):
    reference = dummy.sweep_check(method, 20, rate, up)
    start = 0 if method == 'CV' else (-20 if up else 20)
    p = we1_scan.build(method, dict(start_mv=start, low_mv=-20, high_mv=20,
                                   legs=2 if method == 'CV' else 1, rate=rate), up=up)
    # Existing independently replayed native reference; identical packet,
    # timing, filter settings and exit, not an extrapolated larger DAC word.
    assert (p.request, p.setup, p.finish, p.timing) == (reference.request, reference.setup, reference.finish, reference.timing)
    coeff = dict(zero=0., gain=1.)
    assert list(dummy.coordinates(p,p.channel(coeff))) == list(dummy.coordinates(reference,reference.channel(coeff)))
