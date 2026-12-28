from pathlib import Path
import numpy as np
import pytest

from voltlab.desktop.app import Api
from voltlab.reporting.preview import waveform
from voltlab.acquisition.link660 import exchange
from voltlab.experiments.station import reference, program, validate
from voltlab.experiments.methods import METHODS, FIELDS
from voltlab.analysis.core import process
from voltlab.formats.dataio import read

REF = dict(kind="ags", temp=25, ph=7)


def setup_row(k):
    return dict(
        tech=k, name=k, ref=REF, basis="rhe", fields={key: FIELDS[key][1] for key in METHODS[k][1]}
    )


@pytest.mark.parametrize("key", list(METHODS))
def test_technique(key):
    row = setup_row(key)
    d = program(row)
    assert len(d["x"]) == len(d["y"]) and min(np.diff(d["x"])) >= 0
    assert validate([row])[0]["shift"] == pytest.approx(0.611115, abs=1e-5)
    assert waveform(row)["img"]


def test_reference():
    assert reference(dict(kind="total", offset=0.3)) == 0.3
    assert reference(dict(kind="she", offset=0.2, temp=25, ph=0)) == 0.2
    assert reference(dict(kind="sce", ph=0, temp=25)) == 0.2444
    assert reference(dict(kind="ag3", ph=0, temp=27.5)) == pytest.approx(0.2052)
    with pytest.raises(ValueError):
        reference(dict(REF, temp=61))
    row = setup_row("cv")
    a = program(row)
    row["basis"] = "raw"
    for k, (_, raw) in a["values"].items():
        row["fields"][k] = raw
    b = program(row)
    np.testing.assert_allclose(a["y"], b["y"], atol=1e-12)


def test_echo():
    class Port:
        in_waiting = 0
        sent = []

        def write(self, v):
            self.sent.append(v)
            return 1

        def read(self, n):
            return self.sent[-1]

    port = Port()
    exchange(port)
    assert port.sent == [b"U", b"\xaa"]
    port.read = lambda n: b""
    with pytest.raises(IOError):
        exchange(port)
    assert len(port.sent) == 3


def test_folder(tmp_path, monkeypatch):
    from voltlab.desktop import dialogs

    class Picker:
        def create_file_dialog(self, *a, **kw):
            return [str(tmp_path)]

    monkeypatch.setattr(dialogs.webview, "windows", [Picker()])
    api = Api()
    api._dispatch("watch", None)
    path = tmp_path / "test.bin"
    x = np.zeros(124 + 239 + 5, dtype="<f4")
    x.view("<u4")[124:128] = [5, 0, 5, 2025]
    x[213:215] = [1, 1.005]
    x[221] = 0.001
    x[-5:] = 0.002
    raw = bytes.fromhex("80f21c0003000000") + b"LSV" + x.tobytes()[11:]
    path.write_bytes(raw[:800])
    assert api._dispatch("tick", None) is None
    path.write_bytes(raw)
    assert api._dispatch("tick", None) is None
    assert api._dispatch("tick", None)[1] == [0]
    assert api._dispatch("tick", None) is None
    p = dict(ids=[0], o=dict(ref=REF, basis="raw", limit=60, scan=100))
    res = api._dispatch("preview", p)
    assert "3 点" in res[1][0] and "RHE" in res[4][0]
    assert res[3][0][0] == pytest.approx(1.002 + reference(REF))
    with pytest.raises(ValueError):
        api._dispatch("xlsx", p)
    assert path.read_bytes() == raw


def test_potential_time(tmp_path):
    f = tmp_path / "ocp.txt"
    f.write_text("Time/sec,Potential/V\n1,0.1\n2,0.2", encoding="utf8")
    z = process([("ocp", read(f))], dict(shift="0.3"))
    np.testing.assert_allclose(z[1][0][2], [0.4, 0.5])
    t = np.array([1.0, 2.0])
    for mode, v in [("bode", 5), ("phase", -53.130102)]:
        z = process([("imp", ("Z", t * 3, t * 4, t))], dict(mode=mode))
        assert z[1][0][2][0] == pytest.approx(v)
