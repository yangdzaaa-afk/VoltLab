"""Optional Windows IMP acceptance; only disconnected, isolated file operations."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

import numpy as np

from tools.verify.formats.vendor_app import VendorApp
from voltlab.formats import chi_archive
from voltlab.formats.dataio import binary_bundle
from voltlab.formats.vendor_cv_template import MAX_TEMPLATE
from voltlab.formats.vendor_imp_pair import verify_pair
from voltlab.formats.vendor_imp_template import candidate, checked, match_template


def digest(data):
    return {"sizeBytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def write_new(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def copy_received(source, target):
    """Persist EXACT native bytes before invoking any parser."""
    h = hashlib.sha256()
    size = 0
    with source.open("rb") as src, target.open("xb") as dst:
        while block := src.read(1024 * 1024):
            dst.write(block)
            h.update(block)
            size += len(block)
    return {"sizeBytes": size, "sha256": h.hexdigest()}


def header_probe(raw):
    """Report fixed, previously documented offsets without interpreting bad data.

    Never skip guards in unpack(), scan for a plausible data offset, infer new
    structure or declare the received file readable. These are observed words
    under the already implemented prefix, not a new format specification.
    """
    report = {"magicHex": raw[:4].hex()}
    try:
        key, fields, pos = chi_archive.prefix(raw)
    except (ValueError, struct.error) as exc:
        report["prefixError"] = str(exc)
        return report
    report.update(
        {
            "methodTag": key,
            "hasMethodTitle": bool(fields[1]),
            "numericHeaderOffset": pos,
            "knownLayoutNumericHeaderWords": chi_archive.NWORDS,
        }
    )
    end = pos + chi_archive.NWORDS * 4
    if len(raw) < end:
        report["numericHeaderError"] = "已知布局数值头不完整"
        report["bytesAfterPrefix"] = len(raw) - pos
        return report
    indices = (
        2,
        17,
        24,
        27,
        32,
        42,
        45,
        48,
        49,
        73,
        77,
        84,
        86,
        91,
        96,
        97,
        98,
        99,
        100,
        101,
        102,
        103,
        104,
        124,
        125,
        126,
        127,
        183,
        196,
        200,
        201,
        202,
        206,
        207,
        326,
    )
    report["knownLayoutWordsU32"] = {
        str(i): struct.unpack_from("<I", raw, pos + 4 * i)[0] for i in indices
    }
    report["knownLayoutPayloadOffset"] = end
    report["bytesAfterKnownHeader"] = len(raw) - end
    return report


def verify(program, source, template, *, evidence):
    # Require a new directory OUTSIDE the private program's disposable folder.
    # No existing evidence directory or files are overwritten, even on failure.
    evidence = Path(evidence)
    if evidence.is_symlink():
        raise FileExistsError("证据目录不能是符号链接")
    evidence = evidence.resolve()
    evidence.mkdir(exist_ok=False)
    report = {"status": "failed", "stage": "source-pair", "evidenceDirectory": str(evidence)}
    source_digest = template_digest = None
    try:
        binary = source.read_bytes()
        original = template.read_bytes()
        source_digest, template_digest = digest(binary), digest(original)
        report.update({"source": source_digest, "template": template_digest})
        proof = verify_pair(binary, original)
        (item,) = binary_bundle(source.name, binary)
        settings = checked(item)
        observed = match_template(settings, original)
        report["sourceHeader"] = header_probe(binary)
        report["expectedPoints"] = proof.points
        # Non-experimental replacement with both signs and every frequency kept.
        j = np.arange(proof.points)
        real = np.asarray(20 + np.sin(j / 7) * 8, dtype=np.float32).astype(float)
        imaginary = np.asarray(np.cos(j / 5) * 13, dtype=np.float32).astype(float)
        report["stage"] = "candidate"
        data = candidate(settings, original, observed, synthetic=(real, imaginary))
        write_new(evidence / "candidate.txt", data)
        report["candidate"] = digest(data)
        report["stage"] = "launch-private-app"
        with VendorApp(program) as app:
            incoming = app.folder / "candidate.txt"
            outgoing = app.folder / "received.bin"
            write_new(incoming, data)
            report["stage"] = "import-candidate"
            app.open(incoming, text=True)
            report["stage"] = "save-native-bin"
            app.save(outgoing)
            # Save succeeded. The context manager cleans private files even if
            # strict parsing later raises, so preserve before parsing.
            report["stage"] = "preserve-received"
            received = evidence / "received.bin"
            report["received"] = copy_received(outgoing, received)
            if report["received"]["sizeBytes"] > MAX_TEMPLATE:
                raise ValueError("原厂另存文件异常大，已保留实际文件，拒绝载入解析")
            native_bytes = received.read_bytes()
            if digest(native_bytes) != report["received"]:
                raise ValueError("留存原厂另存文件的字节或哈希不一致")
            report["receivedHeader"] = header_probe(native_bytes)
            report["stage"] = "strict-parse"
            (actual,) = binary_bundle(received.name, native_bytes)
            report["stage"] = "verify-values"
            n, (kind, actual_real, actual_negimag, frequency) = actual
            if kind != "Z" or n.technique != "IMP":
                raise ValueError("原厂另存文件不是 IMP")
            np.testing.assert_array_equal(frequency, settings.f.astype(np.float32).astype(float))
            np.testing.assert_array_equal(actual_real, real)
            np.testing.assert_array_equal(actual_negimag, -imaginary)
            if n.metadata["实验时间"] != settings.date.isoformat(sep=" "):
                raise ValueError("原厂另存实验时间变化")
            report.update(
                {
                    "points": proof.points,
                    "fullFrequencyAndComplexValuesExactAfterFloat32": True,
                    "negativeImaginaryPoints": int(np.count_nonzero(imaginary < 0)),
                    "positiveImaginaryPoints": int(np.count_nonzero(imaginary > 0)),
                    "sourceSha256": proof.binary_sha256,
                    "templateSha256": proof.template_sha256,
                    "candidateSha256": hashlib.sha256(data).hexdigest(),
                    "receivedSha256": n.metadata["SHA-256"],
                }
            )
            # The native receiver preserved all raw points, but observed
            # acquisition-setting words can differ. No independent mapping
            # establishes which settings the native import actually retains.
            report["nativeAcquisitionParametersVerified"] = False
            report["knownHeaderWordChanges"] = {
                str(i): {"sourceU32": before, "receivedU32": after}
                for i in (196, 200, 201, 202, 206, 207)
                if (before := report["sourceHeader"]["knownLayoutWordsU32"][str(i)])
                != (after := report["receivedHeader"]["knownLayoutWordsU32"][str(i)])
            }
            if n.metadata.get("原厂点数校验槽") == 0:
                report["nativeLayoutQualification"] = n.metadata["核验范围"]
            report["stage"] = "close-private-document"
            app.close_document()
            report["stage"] = "cleanup-private-app"
        report["stage"] = "check-originals"
        if (
            digest(source.read_bytes()) != source_digest
            or digest(template.read_bytes()) != template_digest
        ):
            raise RuntimeError("原始输入文件发生变化")
        report["originalsUnchanged"] = True
    except BaseException as exc:
        # Do not replace the original strict parser/receiver exception with a
        # report-write exception. The evidence holds an independent byte copy.
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        # A cleanup failure can become the outer exception. Retain the parse
        # or receiver failure in its causal chain as well as the CLI traceback.
        chain, visited, current = [], {id(exc)}, exc
        while (
            (cause := current.__cause__ or current.__context__) is not None
            and id(cause) not in visited
            and len(chain) < 8
        ):
            visited.add(id(cause))
            chain.append({"type": type(cause).__name__, "message": str(cause)})
            current = cause
        if chain:
            report["errorChain"] = chain
        if source_digest is not None and template_digest is not None:
            try:
                report["originalsUnchanged"] = (
                    digest(source.read_bytes()) == source_digest
                    and digest(template.read_bytes()) == template_digest
                )
            except OSError as check_error:
                report["originalsCheckError"] = str(check_error)
        try:
            write_new(
                evidence / "report.json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
            )
        except Exception as report_error:
            exc.add_note("无法保存独立验收报告：" + str(report_error))
        exc.add_note("本次独立验收证据目录：" + str(evidence))
        raise
    # Do not report full original-parameter preservation for the observed
    # zero validation-slot import or whenever the setting words differ.
    partial = bool(report.get("nativeLayoutQualification") or report.get("knownHeaderWordChanges"))
    report.update(status="data-passed-parameters-unverified" if partial else "passed", stage="complete")
    write_new(evidence / "report.json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("program", type=Path)
    ap.add_argument("source", type=Path)
    ap.add_argument("template", type=Path)
    ap.add_argument("--evidence", type=Path, required=True, help="新的独立证据目录（不能已存在）")
    args = ap.parse_args()
    report = verify(args.program, args.source, args.template, evidence=args.evidence)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "data-passed-parameters-unverified":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
