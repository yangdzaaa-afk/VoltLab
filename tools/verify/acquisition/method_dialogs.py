"""Inspect the 21.02 single-channel parameter dispatch and bound edit limits.

Developer-only static read of the supplied x86 PE. No execution, device or dump
files. MFC edit validation precedes OnOK, hardware capability and wire limits.
"""

import argparse
import json
import math
import struct
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from voltlab.experiments.methods import CODES
from voltlab.formats.chi_archive import NUMBER

from .method_controls import DIALOGS, validate

# Exact 21.02 dialog compiler profile. Fail on unrecognized bindings rather
# than borrowing another model's resources with the same dialog caption.
_DISPATCH = 0x6D3A4C
_BINDING = {
    0xAAB59B: "int",
    0xAAB539: "int",
    0xAAB9D5: "float",
    0xAAB311: "choice",
    0xAAB201: "check",
    0xAAB266: "radio",
}
_BOUND = {0xAAB6E6: "int", 0xAABB37: "float"}


@dataclass(frozen=True)
class Control:
    code: int
    key: str
    kind: str
    lower: float | int | None = None
    upper: float | int | None = None


def bindings(tech, resource, calls):
    """Require every numeric bind and its following validation pair."""
    ref = DIALOGS[tech]
    if resource != ref.resource:
        raise ValueError(f"{tech}: unexpected dialog {resource}")
    items = {}
    pending = None
    for function, values in calls:
        if pending is not None:
            code, key, kind = pending
            if _BOUND.get(function) != kind or len(values) != 2:
                raise ValueError(f"{tech}/{code}: missing {kind} limits")
            high, low = values
            if not math.isfinite(low) or not math.isfinite(high) or low > high:
                raise ValueError(f"{tech}/{code}: invalid limits")
            items[code] = Control(code, key, kind, low, high)
            pending = None
            continue
        if function not in _BINDING or len(values) != 1:
            raise ValueError(f"{tech}: unknown binding {function:#x}")
        code = values[0]
        if type(code) is not int or code not in ref.controls or code in items:
            raise ValueError(f"{tech}: invalid or duplicate field {code}")
        key = ref.controls[code]
        kind = _BINDING[function]
        if kind in ("int", "float"):
            pending = (code, key, kind)
        else:
            items[code] = Control(code, key, kind)
    if pending or set(items) != set(ref.controls):
        raise ValueError(f"{tech}: incomplete parameter dialog")
    return list(items.values())


class Reader:
    def __init__(self, exe):
        import capstone
        import pefile

        with pefile.PE(str(exe), fast_load=True) as pe:
            if pe.FILE_HEADER.Machine != 0x14C or pe.OPTIONAL_HEADER.ImageBase != 0x400000:
                raise ValueError("Expected an x86 21.02 executable")
            self.image = pe.get_memory_mapped_image()
        self.cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)

    def read(self, address, n=4):
        i = address - 0x400000
        if i < 0 or i + n > len(self.image):
            raise ValueError("Unexpected image address")
        return self.image[i : i + n]

    def u32(self, address):
        return int.from_bytes(self.read(address), "little")

    def ins(self, address, size):
        for _, _, op, arg in self.cs.disasm_lite(self.read(address, size), address):
            yield op, arg

    def dialog(self, method):
        branch = self.u32(_DISPATCH + NUMBER[method] * 4)
        # The dual-channel cases first switch on the number of electrodes.
        # Follow the == 1 branch explicitly, never search all dialogs by name.
        steps = list(self.ins(branch, 64))
        if steps[0] != ("push", "0"):
            if steps[2][0] != "cmp" or not steps[2][1].endswith(", 1") or steps[3][0] != "je":
                raise ValueError(f"{method}: unknown channel dispatch")
            steps = list(self.ins(int(steps[3][1], 0), 20))
        if [op for op, _ in steps[:3]] != ["push", "lea", "call"] or steps[0][1] != "0":
            raise ValueError(f"{method}: expected dialog constructor")
        resource = 0
        base = False
        for op, arg in self.ins(int(steps[2][1], 0), 96):
            if op == "push" and arg.startswith("0x"):
                resource = int(arg, 0)
            if op == "call":
                base = arg == "0xaa3ab9"
            if base and op == "mov" and "], 0x" in arg:
                table = int(arg.split(", ")[-1], 0)
                return resource, self.u32(table + 63 * 4)
        raise ValueError(f"{method}: missing parameter exchange")

    def calls(self, address):
        values = []
        started = False
        for op, arg in self.ins(address, 8192):
            if op == "ret" and started and not values:
                return
            if op == "call":
                function = int(arg, 0)
                if not started:
                    if function != 0x40B5F0 or values:
                        raise ValueError("Unexpected base parameter exchange")
                    started = True
                else:
                    yield function, values
                values = []
            elif op == "push" and arg[:1] in "-0123456789":
                values.append(int(arg, 0))
            elif op in ("fld1", "fldz"):
                values.append(float(op == "fld1"))
            elif op == "fld" and arg.startswith("dword ptr [0x"):
                values.append(struct.unpack("<f", self.read(int(arg[11:-1], 0)))[0])
            elif op.startswith("j"):
                raise ValueError("Conditional parameter exchange requires review")
        raise ValueError("Missing end of parameter exchange")

    def audit(self, tech):
        resource, address = self.dialog(CODES.get(tech, tech.upper()))
        return bindings(tech, resource, self.calls(address))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--method", choices=sorted(DIALOGS))
    parser.add_argument("--json", action="store_true", help="Show original edit limits in native units")
    args = parser.parse_args(argv)
    validate()
    reader = Reader(args.exe)
    data = {tech: reader.audit(tech) for tech in DIALOGS if not args.method or tech == args.method}
    if args.json:
        print(json.dumps({k: [asdict(v) for v in values] for k, values in data.items()}))
    else:
        kinds = Counter(field.kind for values in data.values() for field in values)
        print(len(data), "single-channel parameter dialogs", sum(kinds.values()), "bindings", dict(kinds))


if __name__ == "__main__":
    main()
