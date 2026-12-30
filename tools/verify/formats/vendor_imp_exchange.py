"""Optional Windows IMP acceptance; only disconnected, isolated file operations."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from tools.verify.formats.vendor_app import VendorApp
from voltlab.formats.dataio import binary_bundle, bundle
from voltlab.formats.vendor_imp_pair import verify_pair
from voltlab.formats.vendor_imp_template import candidate, checked, match_template


def verify(program, source, template):
    binary = source.read_bytes()
    original = template.read_bytes()
    proof = verify_pair(binary, original)
    (item,) = binary_bundle(source.name, binary)
    settings = checked(item)
    observed = match_template(settings, original)
    # Non-experimental replacement with both signs and every frequency kept.
    j = np.arange(proof.points)
    real = np.asarray(20 + np.sin(j / 7) * 8, dtype=np.float32).astype(float)
    imaginary = np.asarray(np.cos(j / 5) * 13, dtype=np.float32).astype(float)
    data = candidate(settings, original, observed, synthetic=(real, imaginary))
    with VendorApp(program) as app:
        incoming = app.folder / "candidate.txt"
        outgoing = app.folder / "received.bin"
        incoming.write_bytes(data)
        app.open(incoming, text=True)
        app.save(outgoing)
        (actual,) = bundle(outgoing)
        n, (kind, actual_real, actual_negimag, frequency) = actual
        if kind != "Z" or n.technique != "IMP":
            raise ValueError("原厂另存文件不是 IMP")
        np.testing.assert_array_equal(frequency, settings.f.astype(np.float32).astype(float))
        np.testing.assert_array_equal(actual_real, real)
        np.testing.assert_array_equal(actual_negimag, -imaginary)
        if n.metadata["实验时间"] != settings.date.isoformat(sep=" "):
            raise ValueError("原厂另存实验时间变化")
        report = {
            "points": proof.points,
            "fullFrequencyAndComplexValuesExactAfterFloat32": True,
            "negativeImaginaryPoints": int(np.count_nonzero(imaginary < 0)),
            "positiveImaginaryPoints": int(np.count_nonzero(imaginary > 0)),
            "sourceSha256": proof.binary_sha256,
            "templateSha256": proof.template_sha256,
            "candidateSha256": hashlib.sha256(data).hexdigest(),
            "receivedSha256": n.metadata["SHA-256"],
        }
        app.close_document()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == proof.binary_sha256
    assert hashlib.sha256(template.read_bytes()).hexdigest() == proof.template_sha256
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("program", type=Path)
    ap.add_argument("source", type=Path)
    ap.add_argument("template", type=Path)
    args = ap.parse_args()
    print(json.dumps(verify(args.program, args.source, args.template), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
