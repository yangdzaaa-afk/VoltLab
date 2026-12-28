"""Host-direction trace validation. No transport or native EXE is opened."""

import struct

import pytest

from voltlab.acquisition.requests import (
    SITES,
    WORDS,
    check_method_slot,
    inspect_request,
    open_circuit_fields,
)
from voltlab.formats.chi_archive import NUMBER

ECHO = b"\x55\xaa"


def test_shared_slot_needs_independent_method_context():
    assert set(SITES) == set(NUMBER)
    request = inspect_request(record(26, [0] * 37), ECHO)
    for method in ("OCPT", "i-t"):
        check_method_slot(method, request)
    for method in ("i-t", None, 26, "CV"):
        with pytest.raises(ValueError):
            open_circuit_fields(request, method=method)
    for method in (None, "CV", "26"):
        with pytest.raises(ValueError):
            check_method_slot(method, request)


def test_all_audited_slots_have_valid_layouts():
    for method, slots in SITES.items():
        for slot in slots:
            assert WORDS[slot] >= 0
            check_method_slot(method, inspect_request(record(slot, [0] * WORDS[slot]), ECHO))


def record(slot, args=()):
    return ECHO + struct.pack(f"<HH{len(args)}H", slot, len(args), *args)


def test_all_slots_have_explicit_lengths_or_are_rejected():
    assert len(WORDS) == 146 and WORDS.count(-1) == 32
    for slot, n in enumerate(WORDS):
        if n == -1:
            with pytest.raises(ValueError, match="槽位"):
                inspect_request(record(slot), ECHO)
            continue
        words = tuple(range(n))
        frame = record(slot, words)
        assert inspect_request(frame, ECHO).words == words
        for broken in (frame[:-1], frame + b"x", frame + frame, record(slot, words + (1,))):
            with pytest.raises(ValueError):
                inspect_request(broken, ECHO)


@pytest.mark.parametrize("echo", [b"", b"\x55", b"\xaa\x55", b"\x00" + ECHO, ECHO + b"\x00"])
def test_bad_echo(echo):
    with pytest.raises(ValueError):
        inspect_request(record(1), echo)


def test_never_resynchronize_on_numeric_data():
    for invalid in (b"", ECHO, b"noise" + record(1), record(146), record(65535), record(26)):
        with pytest.raises(ValueError):
            inspect_request(invalid, ECHO)
    with pytest.raises(TypeError):
        inspect_request("55AA", ECHO)
    with pytest.raises(ValueError, match="OCPT"):
        open_circuit_fields(inspect_request(record(13, [0] * 37), ECHO), method="OCPT")


@pytest.mark.parametrize("mode,width", [(0, 2), (1, 2), (2, 2), (4, 4), (5, 5), (3, None)])
def test_open_circuit(mode, width):
    args = [0] * 37
    args[15:17] = [0x5678, 0x1234]
    args[19] = mode
    request = inspect_request(record(26, args), ECHO)
    if width is None:
        with pytest.raises(ValueError, match="采样模式"):
            open_circuit_fields(request, method="OCPT")
    else:
        fields = open_circuit_fields(request, method="OCPT")
        assert (fields.count_field, fields.mode, fields.width) == (0x12345678, mode, width)
