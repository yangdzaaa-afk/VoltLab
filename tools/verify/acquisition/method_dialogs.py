"""Inspect the 21.02 single-channel parameter dispatch and bound edit limits.

Developer-only static read of the supplied x86 PE. No execution, device or dump
files. MFC edit validation precedes OnOK, hardware capability and wire limits.
"""

import argparse
import hashlib
import json
import math
import re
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


# Follow the method branch of the 21.02 command-update functions. The branch
# does not authorize running a command. Model, optional hardware, idle state
# and the method's live variables still apply.
_ROUTES = {
    "pause": (
        0x50F9C0,
        0x50F9AC,
        0,
        44,
        None,
        {
            0x50F8D5: "禁用",
            0x50F96D: "常规",
            0x50F913: "扫速条件",
            0x50F8E8: "采样条件",
            0x50F947: "采样条件",
        },
    ),
    "ir": (
        0x50FCD0,
        0x50FCC4,
        3,
        43,
        0x50FCBD,
        {
            0x50FCBD: "另核状态",
            0x50FC53: "附加条件",
            0x50FC65: "禁用",
        },
    ),
    "strip": (
        0x510140,
        0x510138,
        0,
        22,
        0x510124,
        {
            0x510114: "另核状态",
            0x510124: "禁用",
        },
    ),
}
_GROUPS = {
    "pause": {
        "禁用": "ca cc be eis cp psa impt dpa tpa ddpa cpcr impe istep ipad ecn ftacv",
        "常规": "scv tafel dpv npv swv acv shacv hmv dnpv ocp ssf",
        "扫速条件": "cv lsv",
        "采样条件": "it step",
    },
    "ir": {"禁用": "be eis cp psa cpcr ocp istep", "附加条件": "tafel"},
    "strip": {"另核状态": "cv lsv scv dpv npv swv acv shacv psa dnpv"},
}
# Update callbacks for pause/resume, reverse, iR, stripping and both zero actions.
_UPDATES = {
    0x801A: 0x50F870,
    0x801C: 0x50FA20,
    0x8021: 0x50FBE0,
    0x8026: 0x5100B0,
    0x80D5: 0x50FAE0,
    0x80D8: 0x50FB80,
}


def routing(tech):
    def state(key, default):
        return next((name for name, group in _GROUPS[key].items() if tech in group.split()), default)

    return dict(
        pause=state("pause", None),
        ir=state("ir", "另核状态"),
        strip=state("strip", "禁用"),
        reverse="附加条件" if tech == "cv" else "禁用",
        zero="附加条件" if tech == "it" else "禁用",
    )


def commands(page):
    """Reuse the existing per-command evidence, including repeated command IDs."""
    return [
        tuple(int(x, 16) for x in match)
        for match in re.findall(r"[|] (0x[0-9a-f]+) [|] (0x[0-9a-f]+) [|] (0x[0-9a-f]+) [|]$", page, re.M)
    ]


def _menu_ids(data):
    """Read classic Win32 menu resources without extracting vendor strings."""
    version, padding = struct.unpack_from("<HH", data)
    if version:
        raise ValueError("Unexpected menu format")
    offset = 4 + padding
    depth = 1
    while depth:
        flags = struct.unpack_from("<H", data, offset)[0]
        offset += 2
        if flags & 0x80:
            depth -= 1
        if flags & 0x10:
            depth += 1
        else:
            yield struct.unpack_from("<H", data, offset)[0]
            offset += 2
        while struct.unpack_from("<H", data, offset)[0]:
            offset += 2
        offset += 2


def _static_ids(path):
    import pefile

    ids = set()
    with pefile.PE(str(path), fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        for group in pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if group.id not in (4, 9, 241):
                continue
            for entry in group.directory.entries:
                for resource in entry.directory.entries:
                    info = resource.data.struct
                    data = pe.get_data(info.OffsetToData, info.Size)
                    if group.id == 4:
                        ids.update(_menu_ids(data))
                    elif group.id == 9:
                        ids.update(code for _, _, code, _ in struct.iter_unpack("<4H", data))
                    else:
                        ids.update(code for (code,) in struct.iter_unpack("<H", data[8:]))
    return ids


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

        from tools.inspect_chi import EXPECTED

        self.path = Path(exe)
        with self.path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != EXPECTED:
                raise ValueError("需要已核对的 21.02 文件")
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

    def check_commands(self, page):
        """Check existing command/handler pairs and the independent menu update tables."""
        from .method_controls import check_native

        rows = commands(page)
        if len(rows) != 164 or len({addr for _, _, addr in rows}) != len(rows):
            raise ValueError("原厂命令对照记录不完整")
        for code, target, addr in rows:
            if self.read(addr, 24) != struct.pack("<6I", 0x111, 0, code, code, 0x39, target):
                raise ValueError(f"原厂命令 0x{code:x} 入口不符")
        ids = {code for code, _, _ in rows}
        if len(ids) != 158 or len(ids & _static_ids(self.path)) != 149:
            raise ValueError("菜单、快捷键或工具栏命令索引变化")
        updates = set()
        for m in re.finditer(re.escape(struct.pack("<II", 0x111, 0xFFFFFFFF)), self.image):
            code, last, kind, handler = struct.unpack_from("<4I", self.image, m.end())
            if code in ids and code == last and kind == 0x41:
                updates.add((code, handler))
        if len({code for code, _ in updates}) != 127 or not _UPDATES.items() <= updates:
            raise ValueError("原厂状态更新入口不符")
        for tech in DIALOGS:
            check_native(tech, self.audit(tech))
            index = NUMBER[CODES.get(tech, tech.upper())]
            for name, (selector, table, low, high, default, destinations) in _ROUTES.items():
                target = default
                if low <= index <= high:
                    slot = self.read(selector + index - low, 1)[0]
                    target = self.u32(table + slot * 4)
                if target not in destinations or destinations[target] != routing(tech)[name]:
                    raise ValueError(f"{tech} 的 {name} 菜单条件与记录不符")
        # Reverse sweep and zero share no switch table: each has one method test.
        for handler, method in ((0x50FA70, "CV"), (0x50FB10, "i-t")):
            selector = hex(NUMBER[method]) if NUMBER[method] else "0"
            if ("cmp", f"dword ptr [ebp - 8], {selector}") not in self.ins(handler, 32):
                raise ValueError(f"{method} 专用运行命令与记录不符")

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
