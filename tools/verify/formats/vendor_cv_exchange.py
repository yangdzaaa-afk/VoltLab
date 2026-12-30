"""Optional Windows acceptance of the actual writer through the isolated CHI receiver.

Run only on a disconnected development PC with the exact verified 21.02 program
and the authorized native CV BIN/TXT example pair. No device access or originals
are modified. This command is not part of cloud or routine automatic tests.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from tools.verify.formats.vendor_app import VendorApp
from voltlab.formats.dataio import bundle
from voltlab.formats.vendor_cv import checked
from voltlab.formats.vendor_cv_template import (
    MAX_TEMPLATE,
    encode,
    matching,
    matching_model,
    template_items,
)


def verify(program, source, template):
    if source.suffix.lower() != ".bin" or template.suffix.lower() != ".txt":
        raise ValueError("需要同条件的原厂 CV BIN 和原厂 TXT 文件")
    source_bytes = source.read_bytes()
    with template.open("rb") as stream:
        template_bytes = stream.read(MAX_TEMPLATE + 1)
    snapshot = hashlib.sha256(source_bytes).hexdigest(), hashlib.sha256(template_bytes).hexdigest()
    # Perform a synthetic exchange from the original parameters and axes, with
    # no user sample current written to the temporary native receiver.
    from voltlab.formats.dataio import binary_bundle

    (original,) = binary_bundle(source.name, source_bytes)
    name, (kind, x, _, f) = original
    model = template_items(template_bytes, template.name)
    actual_source, actual_template = checked(original), checked(model)
    matching(actual_source, actual_template)
    target = matching_model(original, actual_source, model, actual_template)
    name.metadata = dict(name.metadata, **{"Instrument Model": target, "Data Source": "Experiment"})
    y = np.sin(np.arange(len(x)) / 11) * 1e-6
    item = name, (kind, x, y, f)
    expected = checked(item)
    data, _ = encode(item, template_bytes, template.name)
    with VendorApp(program) as app:
        incoming = app.folder / "candidate.txt"
        outgoing = app.folder / "received.bin"
        incoming.write_bytes(data)
        app.open(incoming, text=True)
        app.save(outgoing)
        (actual,) = bundle(outgoing)
        reacquired = checked(actual)
        # Verify the native reader did not truncate the last line, change the
        # sampling geometry, re-sign the current or reuse the template Y data.
        np.testing.assert_allclose(reacquired.x, expected.x, rtol=0, atol=1e-9)
        np.testing.assert_array_equal(reacquired.y, expected.y.astype(np.float32).astype(float))
        for key in ("initial", "high", "low", "step", "segments", "quiet", "sens", "rate", "positive"):
            np.testing.assert_allclose(
                getattr(reacquired, key), getattr(expected, key), rtol=2e-7, atol=0
            )
        assert reacquired.date.replace(tzinfo=None, microsecond=0) == expected.date.replace(
            tzinfo=None, microsecond=0
        )
        result = {
            "points": len(x),
            "maxPotentialDeltaV": float(np.max(np.abs(reacquired.x - x))),
            "maxCurrentDeltaA": float(np.max(np.abs(reacquired.y - y))),
            "currentExactAfterFloat32": True,
            "sourceSha256": snapshot[0],
            "templateSha256": snapshot[1],
            "candidateSha256": hashlib.sha256(data).hexdigest(),
        }
        app.close_document()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == snapshot[0]
    assert hashlib.sha256(template.read_bytes()).hexdigest() == snapshot[1]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("template", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.program, args.source, args.template), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
