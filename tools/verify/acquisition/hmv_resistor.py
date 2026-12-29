"""HMV selector/connection comparisons in 21.02. No serial or motor operations."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks import hmv_resistor as hm
from voltlab.acquisition.decoders.adc import single

from .hydrodynamic import HydrodynamicHost, X, Y


def payload(p):
    data = bytearray()
    for j in range(1, p.count + 1):
        a = 32768 + (-1 if p.up else 1) * (33 * j) + 9
        for count in (a - 1, a + 3):
            data.extend((p.native.divider * count).to_bytes(5, "little"))
        data.append(0)
    return bytes(data)


def compare(vm, p, raw, *, zero, gain, check, response=87, internal=True, connection=True):
    rows = vm.compare(
        p.native,
        raw,
        selector=int(internal),
        response=response,
        connection=connection,
        zero=zero,
        gain=gain,
        check=check,
    )
    spec = p.channel(dict(zero=zero, gain=gain))
    records = [spec.sample(raw[j * 11 : j * 11 + 11], j + 1, 0.0) for j in range(rows)]
    assert vm.series(X, rows) == tuple(p.coordinates())[:rows]
    assert vm.series(Y, rows) == tuple(pkt.values[0] for pkt in records)
    slots = [int.from_bytes(tx[2:4], "little") for tx, echo in vm.records]
    assert slots.count(2) == int(not internal) and slots.count(12) == int(connection)
    assert slots.count(50) == slots.count(51) == 1
    assert p.native.table == b"\x00\x80" * 200 and slots.index(50) < slots.index(51)
    if connection:
        assert slots.index(12) < slots.index(50)
    if rows == p.count:
        assert slots[-2:] == [84, 145]
    return rows


def verify(exe):
    vm = HydrodynamicHost(exe)
    total = cases = 0
    for up in (True, False):
        for ratio in (single(0.985), single(1.0), single(1.00016), single(1.013)):
            p = hm.resolve(dict(method="HMV", up=up, rde_disconnected=True), ratio)
            assert p == hm.canonical(p) == hm.recheck(p, hm.verification(p))
            for zero, gain in ((0.0, 1.0), (single(0.00767), single(0.9934))):
                raw = payload(p)
                options = dict(
                    zero=zero, gain=gain, check=int(50000 * 32768 * (1 + zero / 10)).to_bytes(4, "little")
                )
                for internal in (True, False):
                    for connection in (True, False):
                        total += compare(vm, p, raw, internal=internal, connection=connection, **options)
                        cases += 1
                for cut in (1, 5, 9):
                    total += compare(vm, p, raw[: cut * 11], **options)
                    cases += 1
    print(f"HMV 零转速内阻条件核对 {cases} 组、{total} 点。四种选择与截断前缀均在内存核对。")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
