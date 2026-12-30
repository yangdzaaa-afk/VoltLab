"""Synthetic pair tests cover math and refusal behavior, not vendor acceptance."""

import hashlib

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.formats.vendor_imp_pair import verify_pair


def synthetic_pair():
    bin_original = raw_record("IMP", n=7, cols=4)
    freq = np.array([1e4, 100, 100, 0.17, 0.01, 0.001, 0.0001], dtype=np.float32)
    real = np.array([3, -1, -1, 0, -3, 4, 5], dtype=np.float32)
    imag = np.array([-4, -2, 2, 1, 0, 0, 12], dtype=np.float32)
    packed = np.column_stack([freq, freq, real, imag])
    binary = bin_original[: -packed.nbytes] + packed.tobytes()
    phase = np.degrees(np.arctan2(imag.astype(float), real.astype(float)))
    mag = np.hypot(real.astype(float), imag.astype(float))
    rows = np.column_stack((freq, real, imag, mag, phase))
    # Only the known data columns are drawn from existing documentation.
    # The parameter line is a placeholder for *audit* tests, not a claimed
    # vendor setting and not authorization to produce a native header.
    template = "\r\n".join(
        [
            "March 1, 2026   17:54:12",
            "A.C. Impedance",
            "File: private sample name",
            "Data Source:  Experiment",
            "Instrument Model:  CHI660E",
            "Header: private header",
            "Note: private note",
            "",
            "Synthetic Setting = 123",
            "Results:",
            "stale private analysis",
            "",
            """Freq/Hz, Z'/ohm, Z"/ohm, Z/ohm, Phase/deg""",
            "",
            *(", ".join(format(float(v), ".9g") for v in row) for row in rows),
            "",
        ]
    ).encode("ascii")
    return binary, template


def test_full_complex_pair_proof_keeps_array_order_and_fingerprints():
    binary, template = synthetic_pair()
    proof = verify_pair(binary, template)
    assert proof.points == 7
    assert proof.model == "CHI660E"
    assert proof.timestamp == "2026-03-01 17:54:12"
    assert proof.parameters == (("Synthetic Setting", "123"),)
    assert proof.binary_sha256 == hashlib.sha256(binary).hexdigest()
    assert proof.template_sha256 == hashlib.sha256(template).hexdigest()
    assert max(proof.max_delta) < 5e-7
    assert "results" in proof.header_fields
    assert "private" not in repr(proof)


@pytest.mark.parametrize(
    "modify,reason",
    [
        (lambda b: b.replace(b"March 1", b"March 2"), "实验时间"),
        (lambda b: b.replace(b"CHI660E", b"unknown-model"), "型号"),
        (lambda b: b.replace(b"Experiment", b"Simulation"), "头部"),
        (lambda b: b.replace(b"A.C. Impedance", b"Impedance - Time"), "头部"),
        (lambda b: b.replace(b'Z"/ohm', b'-Z"/ohm'), "完整原厂"),
        (lambda b: b.replace(b"Phase/deg", b"Phase/rad"), "完整原厂"),
        (lambda b: b.replace(b"10000, 3, -4", b"10000, 3, 4"), "数值冲突"),
        (lambda b: b.replace(b"10000, 3, -4, 5", b"10000, 3, -4, 4"), "数值冲突"),
        (lambda b: b.replace(b"-53.1301024", b"53.1301024"), "数值冲突"),
        (lambda b: b.replace(b"10000, 3, -4", b"10001, 3, -4"), "数值冲突"),
        (lambda b: b.rsplit(b"\r\n", 2)[0], "完整点数"),
        (
            lambda b: b.replace(
                b"Synthetic Setting = 123", b"Synthetic Setting = 123\r\nSynthetic Setting = 3"
            ),
            "重复",
        ),
        (lambda b: b.replace(b"10000, 3, -4", b"10000, 3, NaN"), "五列有限"),
        (lambda b: b.replace(b"10000, 3, -4", b"10000, 3, 1e99999"), "精度异常"),
    ],
)
def test_pair_rejects_data_order_provenance_or_signed_impedance_conflict(modify, reason):
    binary, template = synthetic_pair()
    assert modify(template) != template
    with pytest.raises(ValueError, match=reason):
        verify_pair(binary, modify(template))


def test_pair_rejects_unknown_native_tail_before_candidate():
    binary, template = synthetic_pair()
    with pytest.raises(ValueError, match="附加区"):
        verify_pair(binary + b"\x00" * 5, template)


def test_pair_rejects_nearly_matching_duplicate_frequencies():
    binary, template = synthetic_pair()
    values = np.frombuffer(binary[-7 * 4 * 4 :], dtype="<f4").copy().reshape(-1, 4)
    values[1, 1] = np.nextafter(values[1, 0], np.float32(1100))
    changed = binary[: -values.nbytes] + values.tobytes()
    with pytest.raises(ValueError, match="不逐点一致"):
        verify_pair(changed, template)
