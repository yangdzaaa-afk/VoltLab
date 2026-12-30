"""Original CHI 21.02 memory-only i-t and scan wire probe; never uses serial."""

import hashlib
import json
import struct
import sys
from pathlib import Path

from tools.verify.acquisition.dummy import OBJ, InternalHost, X
from voltlab.acquisition import dummy


def forbid_serial():
    # Stand-alone probe only. Do not change imports in general processes.
    try:
        import serial
    except ImportError:
        return

    def forbidden(*args, **kwargs):
        raise AssertionError("physical port access forbidden")
    serial.Serial = forbidden


class Scan(InternalHost):
    def settings_boundary(self):
        super().settings_boundary()
        self.floats({
            0x15CC: self.a / 1000,
            0x15D8: (self.hi if self.up else self.lo) / 1000,
            0x15DC: self.hi / 1000,
            0x15E0: self.lo / 1000,
            0x15F0: int(self.up),
            0x15F4: self.legs,
            0x15F8: self.legs,
            0x15E8: self.rate / 1000,
            0x15FC: getattr(self.plan,"step_mv",1)/1000,
            0x1604: getattr(self.plan,"step_mv",1)/1000,
        })

    def measure(self, method, a, lo, hi, legs, up, rate):
        self.a, self.lo, self.hi, self.legs, self.up, self.rate = a, lo, hi, legs, up, rate
        nominal = dummy.sweep_check(method, 10, rate, up)
        self.replay(nominal, zero=0, gain=1, internal=False)
        count = self.get(OBJ + 0x1340)
        assert self.cursor == len(self.rx) and not self.halted and count > 0
        requests = [tx.hex() for tx, _ in self.records]
        primary = next(tx for tx, _ in self.records if tx[2:4] == b"\x0d\x00")
        return dict(method=method,start_mv=a,low_mv=lo,high_mv=hi,legs=legs,up=up,
                    rate_mv_s=rate,count=count,x=list(self.series(X,count)),
                    request_words=list(struct.unpack_from("<37H", primary, 6)),
                    requests=requests, waits=self.waits, setup_start_V=self.start_V,
                    raw_payload_sha256=hashlib.sha256(self.raw).hexdigest())


def main():
    forbid_serial()
    path = Path(sys.argv[1])
    h = InternalHost(path)
    for mv, dt, n in [(5,.02,17),(-5,.05,19),(0,.125,7),(5,.125,16),
                      (-5,.25,7),(0,.25,8),(5,.5,4),(-5,.1,19),(5,.2,6)]:
        p = dummy.amperometry(mv,dt,n)
        assert h.verify(p, internal=False) == n
        print(json.dumps(dict(method="i-t",mv=mv,interval=dt,count=n,
                              request_sha256=hashlib.sha256(p.request).hexdigest(),
                              slots=[s for s,_ in h.frames],waits=h.waits)),flush=True)
    scan = Scan(path)
    for args in [
        ("CV",0,-5,7,2,True,20),("CV",3,-7,8,3,False,50),
        ("CV",-4,-10,5,1,True,100),("CV",-2,-6,5,4,True,50),
        ("CV",0,-2,2,3,False,20),("LSV",-8,-8,4,1,True,20),
        ("LSV",4,-8,4,1,False,50),("LSV",0,0,7,1,True,100),
        ("LSV",5,0,5,1,False,10),
        ("CV",0,-5,5,2,True,20),("CV",0,-4,5,2,True,20),
        ("CV",-9,-10,1,2,False,50),("CV",9,-1,10,2,True,50),
        ("LSV",-5,-5,5,1,True,10),("LSV",-4,-4,5,1,True,20),
        ("LSV",0,0,10,1,True,100),("LSV",5,-5,5,1,False,10),
    ]:
        try:
            result = scan.measure(*args)
        except Exception as exc:
            result = dict(args=args,error=repr(exc))
        print(json.dumps(result),flush=True)
    print(json.dumps(dict(vendor_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          source="Unicorn synthetic memory only")),flush=True)


if __name__ == "__main__":
    main()
