"""Native import acceptance evidence, simulated process and real parser only."""

import hashlib
import json
import struct
from tempfile import TemporaryDirectory

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from tests.formats.test_vendor_imp_template import fixture
from tools.verify.formats import vendor_imp_exchange as exchange
from voltlab.formats.chi_archive import prefix


def input_pair(tmp_path, monkeypatch):
    template, bin_item, _ = fixture(monkeypatch, tmp_path)
    _, (_, real, neg_imag, f) = bin_item
    values = np.column_stack((f, f, real, -neg_imag)).astype("<f4")
    raw = raw_record("IMP", n=60, cols=4)[: -values.nbytes] + values.tobytes()
    binary = tmp_path / "source.bin"
    binary.write_bytes(raw)
    return binary, template, values


def simulate(tmp_path, monkeypatch, values, *, bad_counts=False, open_error=False):
    result = {"events": []}
    j = np.arange(len(values))
    data = values.copy()
    data[:, 2] = np.asarray(20 + np.sin(j / 7) * 8, dtype=np.float32)
    data[:, 3] = np.asarray(np.cos(j / 5) * 13, dtype=np.float32)
    native = bytearray(raw_record("IMP", n=60, cols=4)[: -data.nbytes] + data.tobytes())
    if bad_counts:
        _, _, pos = prefix(native)
        # EXACT failure condition seen in the actual second Windows run;
        # these are synthetic integers, not guesses about the missing file.
        struct.pack_into("<I", native, pos + 97 * 4, 1)
    received_bytes = bytes(native)

    class FakeApp:
        def __init__(self, program):
            self.program = program

        def __enter__(self):
            self.tmp = TemporaryDirectory(dir=tmp_path)
            from pathlib import Path

            self.folder = Path(self.tmp.name)
            result["tmp"] = self.folder
            return self

        def open(self, incoming, *, text):
            assert text
            result["candidate"] = incoming.read_bytes()
            result["events"].append("import")
            if open_error:
                raise TimeoutError("simulated dialog failure")

        def save(self, outgoing):
            result["events"].append("save")
            outgoing.write_bytes(received_bytes)

        def close_document(self):
            result["events"].append("close")

        def __exit__(self, *_):
            self.tmp.cleanup()
            result["events"].append("cleanup")

    monkeypatch.setattr(exchange, "VendorApp", FakeApp)
    return result, received_bytes


def load_report(evidence):
    return json.loads((evidence / "report.json").read_text(encoding="utf-8"))


def test_bad_native_counts_still_fail_but_preserve_exact_native_bytes(tmp_path, monkeypatch):
    source, template, values = input_pair(tmp_path, monkeypatch)
    originals = source.read_bytes(), template.read_bytes()
    simulation, native = simulate(tmp_path, monkeypatch, values, bad_counts=True)
    evidence = tmp_path / "proof"
    with pytest.raises(ValueError, match="BIN 点数不一致或有附加记录") as exc:
        exchange.verify("fake.exe", source, template, evidence=evidence)
    assert str(evidence) in " ".join(exc.value.__notes__)
    assert not simulation["tmp"].exists()
    assert simulation["events"] == ["import", "save", "cleanup"]
    assert (evidence / "received.bin").read_bytes() == native
    assert (evidence / "candidate.txt").read_bytes() == simulation["candidate"]
    report = load_report(evidence)
    assert report["status"] == "failed" and report["stage"] == "strict-parse"
    assert report["received"] == exchange.digest(native)
    assert report["candidate"] == exchange.digest(simulation["candidate"])
    assert report["receivedHeader"]["knownLayoutWordsU32"]["97"] == 1
    assert report["receivedHeader"]["knownLayoutWordsU32"]["96"] == 60
    assert report["receivedHeader"]["knownLayoutWordsU32"]["98"] == 60
    assert report["receivedHeader"]["bytesAfterKnownHeader"] == 60 * 4 * 4
    assert report["error"]["message"] == str(exc.value)
    assert report["originalsUnchanged"] is True
    assert (source.read_bytes(), template.read_bytes()) == originals


def test_success_still_requires_all_raw_arrays_to_match(tmp_path, monkeypatch):
    source, template, values = input_pair(tmp_path, monkeypatch)
    simulation, native = simulate(tmp_path, monkeypatch, values)
    evidence = tmp_path / "proof"
    report = exchange.verify("fake.exe", source, template, evidence=evidence)
    assert report == load_report(evidence)
    assert report["status"] == "passed" and report["stage"] == "complete"
    assert report["fullFrequencyAndComplexValuesExactAfterFloat32"] is True
    assert report["receivedSha256"] == hashlib.sha256(native).hexdigest()
    assert (evidence / "received.bin").read_bytes() == native
    assert simulation["events"] == ["import", "save", "close", "cleanup"]


def test_presubmission_failure_keeps_candidate_and_stage_but_no_fake_bin(tmp_path, monkeypatch):
    source, template, values = input_pair(tmp_path, monkeypatch)
    simulation, _ = simulate(tmp_path, monkeypatch, values, open_error=True)
    evidence = tmp_path / "proof"
    with pytest.raises(TimeoutError, match="simulated dialog failure"):
        exchange.verify("fake.exe", source, template, evidence=evidence)
    report = load_report(evidence)
    assert report["stage"] == "import-candidate" and report["error"]["type"] == "TimeoutError"
    assert not (evidence / "received.bin").exists()
    assert (evidence / "candidate.txt").read_bytes() == simulation["candidate"]
    assert simulation["events"] == ["import", "cleanup"]


def test_existing_directory_is_rejected_before_any_native_process(tmp_path, monkeypatch):
    source, template, values = input_pair(tmp_path, monkeypatch)
    simulation, _ = simulate(tmp_path, monkeypatch, values)
    evidence = tmp_path / "proof"
    evidence.mkdir()
    previous = evidence / "received.bin"
    previous.write_bytes(b"prior native evidence")
    with pytest.raises(FileExistsError):
        exchange.verify("fake.exe", source, template, evidence=evidence)
    assert previous.read_bytes() == b"prior native evidence"
    assert "tmp" not in simulation


def test_header_probe_rejects_unknown_and_truncated_prefixes():
    assert "prefixError" in exchange.header_probe(b"not a native file")
    raw = raw_record("IMP", n=60, cols=4)
    _, _, pos = prefix(raw)
    probe = exchange.header_probe(raw[: pos + 40])
    assert "numericHeaderError" in probe
    assert "knownLayoutWordsU32" not in probe


def test_report_write_failure_never_hides_original_error(tmp_path, monkeypatch):
    source, template, values = input_pair(tmp_path, monkeypatch)
    simulate(tmp_path, monkeypatch, values, bad_counts=True)
    evidence = tmp_path / "proof"
    previous = exchange.write_new

    def fail_report(path, data):
        if path.name == "report.json":
            raise OSError("report destination unavailable")
        previous(path, data)

    monkeypatch.setattr(exchange, "write_new", fail_report)
    with pytest.raises(ValueError, match="BIN 点数不一致或有附加记录") as exc:
        exchange.verify("fake.exe", source, template, evidence=evidence)
    assert any("report destination unavailable" in note for note in exc.value.__notes__)
    assert (evidence / "received.bin").exists()


def test_cleanup_failure_reports_original_strict_error_chain(tmp_path, monkeypatch):
    source, template, values = input_pair(tmp_path, monkeypatch)
    _, native = simulate(tmp_path, monkeypatch, values, bad_counts=True)
    original_exit = exchange.VendorApp.__exit__

    def fail_cleanup(self, *args):
        original_exit(self, *args)
        raise RuntimeError("simulated receiver cleanup error")

    monkeypatch.setattr(exchange.VendorApp, "__exit__", fail_cleanup)
    evidence = tmp_path / "proof"
    with pytest.raises(RuntimeError, match="simulated receiver cleanup error"):
        exchange.verify("fake.exe", source, template, evidence=evidence)
    report = load_report(evidence)
    assert report["stage"] == "strict-parse"
    assert report["errorChain"][0]["message"] == "BIN 点数不一致或有附加记录"
    assert (evidence / "received.bin").read_bytes() == native


def test_imported_data_exact_with_unverified_native_settings_is_partial(tmp_path, monkeypatch):
    from tests.formats.test_imp_native_text_import import imported_header
    from voltlab.formats import chi_archive

    source, template, values = input_pair(tmp_path, monkeypatch)
    _, native = simulate(tmp_path, monkeypatch, values)
    result = bytearray(imported_header(native))
    pos = prefix(result)[2]
    # This value is a raw header comparison, not a semantic mapping.
    struct.pack_into("<f", result, pos + 206 * 4, 10.0)
    monkeypatch.setattr(
        chi_archive,
        "IMP_TEXT_FREQ_SHA256",
        hashlib.sha256(values[:, 0].astype("<f4").tobytes()).hexdigest(),
    )
    monkeypatch.setattr(exchange.VendorApp, "save", lambda self, path: path.write_bytes(result))
    evidence = tmp_path / "proof"
    report = exchange.verify("fake.exe", source, template, evidence=evidence)
    assert report["status"] == "data-passed-parameters-unverified"
    assert report["fullFrequencyAndComplexValuesExactAfterFloat32"]
    assert report["nativeAcquisitionParametersVerified"] is False
    assert report["knownHeaderWordChanges"]["206"]["receivedU32"] == 0x41200000
    assert "采集参数未证" in report["nativeLayoutQualification"]
    assert (evidence / "received.bin").read_bytes() == result
