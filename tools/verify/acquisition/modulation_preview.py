"""Replay non-default HMV and PSA editor settings with synthetic calibration and reads."""

import argparse
from hashlib import sha256
from pathlib import Path

from voltlab.acquisition.checks.hydrodynamic import hmv
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments.native_program import describe
from voltlab.experiments.station import resolve_phases

from .daily_native import forbid_serial
from .we1_editor import design


def examples():
    h = design("pulse-hmv")
    h["fields"].update(
        ei="-0.016", ef="0.014", si="2", rpm="400", modulation="100", modfreq="2.5", cycles="3"
    )
    p = design("strip")
    p["fields"].update(ei="0.016", ef="-0.014", current="0.020", dt="0.010", deposit="2", duration="4")
    return h, p


def compare(exe):
    forbid_serial()
    from . import hydrodynamic, stripping

    h, p = examples()
    wave = hmv(-0.016, 0.014, 0.002, 400, 100, 2.5, 3, ratio=single(0.994))
    info = describe(h, coeff={"ratio": wave.ratio})
    assert info["bodySha256"] == sha256(wave.request).hexdigest()
    assert info["waveformSha256"] == sha256(wave.table).hexdigest()
    raw = b"".join(
        ((32769 + i) * wave.divider).to_bytes(5, "little")
        + ((32768 - i) * wave.divider).to_bytes(5, "little")
        + b"\x00"
        for i in range(wave.count)
    )
    count = hydrodynamic.HydrodynamicHost(exe).compare(wave, raw, selector=0)
    assert count == info["points"] == 15
    plan = resolve_phases(p)[0]
    host = stripping.StrippingHost(exe)
    n, monitor = host.compare(plan, stripping.sample(plan, 13), selector=0)
    psa = describe(p, coeff=host.coeff)
    assert psa["bodySha256"] == sha256(plan.request(host.coeff)).hexdigest()
    assert psa["nominalPoints"] is None and n == 13 and monitor > 0
    print(
        f"HMV {count} points / {len(wave.table) // 2} words, PSA {monitor} deposition readings / {n} stripping readings"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    compare(parser.parse_args().exe)
