"""Offline long input streams. Exercise real VLT boundaries with a small prefix."""

from types import SimpleNamespace

import numpy as np
import pytest

from tests.desktop.sample_ecn_peer import experiment as noise
from tests.desktop.sample_ocp_peer import experiment as potential
from voltlab.experiments import sample_ocp
from voltlab.reporting.time_axis import TIME_LABEL, fixed_time_end
from voltlab.workflow import sample_bytes, sessions
from voltlab.workflow.sample_live import SampleStream
from voltlab.workflow.storage import long_rows


@pytest.mark.parametrize("ecn", [False, True])
def test_paged_input_prefix_and_independent_reopen(tmp_path, monkeypatch, ecn):
    monkeypatch.setattr(long_rows, "BLOCK_BYTES", 64 * 1024)
    row = (noise if ecn else potential)(dt=".01", duration="100000")
    stream = SampleStream(
        row,
        SimpleNamespace(origin="sample-transport-replay"),
        "simulated",
        dict(maxCurrentA=0.001),
        settings={},
        folder=tmp_path,
    )
    coeff = [dict(channel=j, span=10, zero=0.0, gain=1.0) for j in (1, 2)]
    spec = stream.spec = stream.native.spec(coeff) if ecn else sample_ocp.channel(stream.native, coeff)
    assert spec.length == stream.total == 10_000_000
    storage = stream.noise if ecn else stream.ocp
    assert len(storage.data if ecn else storage.rows) <= 4096
    stream.recorder = None
    try:
        for i in range(4600):
            raw = int((32768 + i % 17) * spec.divider).to_bytes(stream.width, "little")
            if ecn:
                raw += int((32768 - i % 7) * spec.divider).to_bytes(5, "little")
            stream._point(raw, i * 0.01)
            if i == 4100:
                stream._save()
                old = stream.items
                mark = stream.change(stream.settings, "prefix")
            if i == 4598:
                stream._save()
        assert storage.growth.file is not None
        current = stream.items[0]
        assert fixed_time_end(([TIME_LABEL], [(current[0], *current[1][1:])], None)) == 100000
    finally:
        storage.growth.close()
        if stream.recorder is not None:
            stream.recorder.close()

    path = tmp_path / "independent.vlt"
    path.write_bytes(stream.path.read_bytes())
    items, settings, state = sessions.load(path)
    assert state == "incomplete" and settings["conditionsFrom"] == row
    assert all(len(d[1]) == 4599 for _, d in items)
    prefix, _, _ = sessions.load(path, revision=mark, cut=True)
    for (name, data), (saved, prior) in zip(prefix, old, strict=True):
        assert name.metadata["有效点数"] == len(data[1]) == 4101
        assert np.array_equal(data[1], prior[1]) and np.array_equal(data[2], prior[2])
        assert all(np.array_equal(name.source[k], v) for k, v in saved.source.items())
        if not ecn:
            assert name.metadata["电位提醒点数"] == name.source["累计提醒点数"][-1]
    if ecn:
        assert len(items) == 2
        from hashlib import sha256

        digest = sha256(sample_bytes._words(items[0][0], 4599, 10)).hexdigest()
        for name, _ in items:
            name.metadata[sample_bytes.FIELD] = digest
        sample_bytes.verify(items)
        items[1][0].source["原码字节 6–10 / LE"][-1] += 1
        with pytest.raises(ValueError, match="摘要"):
            sample_bytes.verify(items)
