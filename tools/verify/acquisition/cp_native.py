"""Read-only original 21.02 CP memory replay. Never open an instrument."""

import hashlib
import json
import struct
import sys
from pathlib import Path

from tools.verify.acquisition.chronopotentiometry import TaggedHost
from tools.verify.acquisition.daily_native import forbid_serial
from voltlab.acquisition.checks.chronopotentiometry import cp

CASES = (
    (5, 20, 100, 300, 1, 20, "c"), (20, 5, 300, 100, 2, 20, "a"),
    (7, 13, 200, 400, 3, 20, "c"), (19, 11, 500, 500, 4, 20, "a"),
    (5, 5, 500, 500, 2, 50, "a"), (20, 20, 250, 750, 2, 50, "c"),
    (12, 8, 250, 500, 3, 50, "a"), (10, 10, 500, 500, 4, 20, "c"),
)


def full_payload(p):
    return b"".join(bytes([tag]) + (32768 * p.timing.low).to_bytes(4, "little")
                    for phase in range(p.segments)
                    for tag in [int(p.first == "a") ^ (phase % 2)] * p.counts[int(p.first == "a") ^ (phase % 2)]) + b"\x63"


def main():
    forbid_serial()
    exe = Path(sys.argv[1])
    host = TaggedHost(exe)
    for case in CASES:
        a, b, ct, at, n, dt, first = case
        try:
            p = cp(a / 1000, -b / 1000, ct / 1000, at / 1000, n, dt * 1000,
                   first=first, low=-.05, high=.05)
            raw = full_payload(p)
            count = host.compare(p, raw, selector=0)
            assert count == p.voltage_count
            primary = next(tx for tx, _ in host.records if tx[2:4] == b"\x1c\0")
            result = dict(args=case, count=count, counts=p.counts,
                          words=list(struct.unpack_from("<37H", primary, 6)),
                          requests=[tx.hex() for tx, _ in host.records], waits=host.waits,
                          raw_payload_sha256=hashlib.sha256(raw).hexdigest())
        except Exception as exc:
            result = dict(args=case, error=repr(exc))
        print(json.dumps(result), flush=True)
    print(json.dumps(dict(vendor_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                          scope="original Unicorn memory only")), flush=True)


if __name__ == "__main__":
    main()
