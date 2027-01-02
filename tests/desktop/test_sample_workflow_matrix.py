"""One ordinary sample queue to archive, independent desktop reopen and PNG per technique.

Only the instrument and save dialog are synthetic. No physical port or
network connection is available. Native WebView2 is exercised separately.
"""

from base64 import b64decode
from dataclasses import replace
from hashlib import sha256
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from tests.desktop.method_cases import example
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition import dummy
from voltlab.acquisition.sample_route import LocalBinding
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.experiments.methods import METHODS
from voltlab.workflow import sequence_receipt, worklist


def _capture(api, sample, tech):
    calls, rows = sample
    row = example(tech)
    rows[:] = [row]
    profile = api._capture.sample_binding.profile
    if tech == "ecn":
        profile = replace(profile, noise_wiring="reference", max_current=0.00002)
    if tech == "hmv":
        profile = replace(profile, rde_disconnected=True)
    if tech == "be":
        profile = replace(profile, max_current=0.0003)
    api._capture.sample_binding = LocalBinding(profile)
    review = ok(api, "deviceQueueReview", dict(title="Synthetic", samples=rows))
    assert not calls and review["steps"][0]["scope"] == "sample"
    body = dict(
        key=review["key"],
        port=review["port"],
        firstScope="sample",
        confirmed=True,
        recoveryConfirmed=False,
    )
    if tech == "impt":
        body["acceptTimedEndpoint"] = True
    permit = ok(api, "deviceQueueConfirm", body)
    report, ending = finished(api, permit, next_(api, permit), timeout=25)
    assert ending["state"] == "complete" and ending["done"] == 1, (ending, api._session.error)
    assert report["points"] > 0 and "frame" in report
    [wire] = calls
    assert wire.at == len(wire.events)
    group = worklist.load(review["key"])
    [step] = group["steps"]
    path = worklist.record_path(step)
    items, settings, state = sequence_receipt.inspect(group, step, path)
    assert state == step["state"] == "complete" and settings["conditionsFrom"] == row
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    return path, items


@pytest.mark.parametrize("tech", tuple(METHODS))
def test_sample_to_reopened_figure(api, sample, tech, tmp_path, monkeypatch):
    def no_fixture(*args, **kwargs):
        pytest.fail("Unexpected fallback to a diagnostic program")

    monkeypatch.setattr(dummy, "acquire", no_fixture)
    path, stored = _capture(api, sample, tech)
    original = sha256(path.read_bytes()).digest()
    image = tmp_path / "reopened.png"

    def save(name, content):
        assert name == "VoltLab.png"
        image.write_bytes(content)
        return "已保存"

    monkeypatch.setattr(dialogs, "save_as", save)
    reader = Api()
    try:
        (files, ids), opts, state = ok(reader, "restore", path.name)
        assert state == "complete" and ids and len(files) == len(stored)
        for (_, before), (_, after) in zip(stored, reader._items, strict=True):
            for x, y in zip(before, after, strict=True):
                np.testing.assert_array_equal(x, y)
        request = dict(ids=ids, o=opts)
        frame = ok(reader, "preview", request)
        assert b"<svg" in b64decode(frame[0]) and len(frame[4]) >= 2 and frame[2]
        ok(reader, "png", request)
        with Image.open(BytesIO(image.read_bytes())) as doc:
            assert doc.format == "PNG" and min(doc.size) > 200
            doc.load()
            assert doc.convert("L").getextrema()[0] < 100
        assert sha256(path.read_bytes()).digest() == original
    finally:
        reader._shutdown()
