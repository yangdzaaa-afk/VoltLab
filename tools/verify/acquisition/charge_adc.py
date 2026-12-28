"""Check CHI 21.02 CC and SSF numerical slices, without I/O or a driver."""
import csv
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE

from voltlab.acquisition.decoders.adc import Receiver,single
from voltlab.acquisition.decoders.charge_adc import Charge,SweepStep,CC_WIDTH,SSF_WIDTH
from tools.verify.acquisition.adc import Numerical


SSF={
    ('sweep',False):[(0x748f3e,0x7491ed)],
    ('hold',False):[(0x749565,0x7497ce),(0x749804,0x749831)],
    ('sweep',True):[(0x74b802,0x74ba9e)],
    ('hold',True):[(0x74c223,0x74c4c4),(0x74c506,0x74c53f)]}
CC=[(0x725206,0x725294),(0x7252b8,0x725885)]
ALERTS={0x725604:0x725671,0x74912e:0x74919b,0x74970f:0x74977c,
        0x74b995:0x74ba14,0x74c3bb:0x74c43a}


class Check(Numerical):
    def __init__(self,exe):
        super().__init__(exe)
        im=pefile.PE(str(exe),fast_load=True).get_memory_mapped_image()
        em=self.em
        pages={start for start,_,_ in em.mem_regions()}
        def copy(x,y):
            for page in range(x&~4095,y,4096):
                if page not in pages:
                    em.mem_map(page,4096)
                    pages.add(page)
            em.mem_write(x,im[x-0x400000:y-0x400000])
        for ranges in [CC,*SSF.values()]:
            for x,y in ranges:
                for ad,resume in sorted(ALERTS.items()):
                    if x<ad<y:
                        copy(x,ad)
                        x=resume
                copy(x,y)
                em.mem_write(y,b'\x90')
        for ad,resume in ALERTS.items():
            em.mem_write(ad,b'\x90')
            em.hook_add(UC_HOOK_CODE,self.alert,resume,ad,ad)
        for x,y in [(0x725aa4,0x725af5),(0xc72000,0xc73000),(0xba3850,0xba386c)]:
            copy(x,y)

    def run(self,s,words):
        self.reset()
        self.pos=0
        ob,bp=self.obj,self.bp
        cc=s.method=='CC'
        local=0x44 if cc else 0xc4 if s.dual else 0x80
        self.set(bp-local,ob)
        for off,val in [(0x197c,self.x),(0x1980,self.y),(0x1348,256),(0x1b94,s.mode),(0xf18,int(s.positive=='cathodic'))]:
            self.set(ob+off,val)
        for off,v in [(0x18a0,s.full_scale),(0x1820,s.adc_zero),(0x1828,s.adc_gain),
                      (0x1e3c,s.divider),(0x18a8,s.overflow_at),(0x1e5c,s.sensitivity),
                      (0x1620,s.interval),(0x15fc,s.interval)]:
            self.set(ob+off,v,'f')
        if cc:
            self.set(0xd91660,s.calibration or 1.,'f')
            self.set(ob+0x1bf0,int(s.tagged))
            self.raw=b''.join(v.to_bytes(2,'little') for v in s.initial)+b''.join(words)
            if s.initial:
                self.start(*CC[0])
                assert self.pos==4
            ranges=[CC[1]]
        else:
            self.raw=b''.join(words)
            ranges=SSF[(s.phase,s.dual)]
            self.set(bp-(0x2c if s.dual else 0x24),s.reads)
            self.set(ob+0x1d18,s.mode)
            self.set(ob+0x1d48,s.divider//10 if s.dual and s.phase=='sweep' else s.divider)
            self.set(ob+0x1b98,1)
            if s.dual:
                self.set(ob+0x18a4,s.second_scale,'f')
                self.set(ob+0x1824,s.second_zero,'f')
                self.set(ob+0x182c,s.second_gain,'f')
        for i in range(s.length):
            self.over=False
            self.set(bp-(0x34 if cc else 0x40 if s.dual else 0x38),i)
            for x,y in ranges:
                self.start(x,y)
            yield (self.read(self.y+4*i-ob,'f'),self.over,
                   self.read(0x1814,'f') if s.charge else None,
                   self.read(self.y+512+4*i-ob,'f') if not cc and s.dual else None,
                   self.read(self.x+4*i-ob,'f') if cc else None)
        assert self.pos==len(self.raw)


def cases():
    rng=np.random.default_rng(40091)
    for key,phase,dual,mm in [('CC','',False,CC_WIDTH),*[
            ('SSF',p,d,({4:4} if d else SSF_WIDTH[p])) for p,d in SSF]]:
        for m,w in mm.items():
            for j in range(8):
                span=10. if j%2 else 2.5
                div={2:1,3:233,4:60000,5:14661819}[w]
                args=(key,m,64,span,.013,1.002,.0134,span*.84,1e-6,
                      'anodic' if j%2 else 'cathodic')
                if key=='CC':
                    s=Charge(*args,div,(31954,32738+30*j) if m>=10 else (),1.033 if m>=10 else None,m==12 and j>=2)
                else:
                    s=SweepStep(*args,phase,div,1+j if phase=='sweep' and m in (2,4) else 1,
                                (10. if span==2.5 else 2.5) if dual else None,
                                .0021 if dual else None,1.063 if dual else None)
                words=[]
                for i in range(s.length):
                    raw=bytearray()
                    for u in range(len(s.widths)):
                        v=([0,65535,32768,30111,64700][(i+u)%5]*div if i<5 else int(rng.integers(0,65536*div)))
                        if key=='CC' and s.tagged:
                            v=(v&~1)+int(i in (2,9,10,22,39,50,56))
                        raw+=v.to_bytes(w,'little')
                    words.append(bytes(raw))
                yield s,words


def compare(exe,dest):
    if not __debug__:
        raise RuntimeError('Verification requires assertions')
    em=Check(exe)
    rows=[]
    for s,words in cases():
        r=Receiver(s)
        points=[]
        raw=b''.join(words)
        for start in range(0,len(raw),9):
            points.extend(r.feed(raw[start:start+9]))
        assert r.close()=='payload' and r.count==s.length
        cc=s.method=='CC'
        for j,(p,ref) in enumerate(zip(points,em.run(s,words),strict=True)):
            got=(p.values[0],p.overflow,p.charge,p.auxiliary[0] if not cc and s.dual else None,
                 single((j+1)*single(s.interval)) if cc else None)
            assert got==ref,(s,j,ref,got)
        rows.append([s.method,s.mode,s.positive,s.divider,s.tagged if cc else s.phase,
                     False if cc else s.dual,s.size,r.count,r.overflows,r.charge,'OK'])
    with dest.open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.writer(fp)
        w.writerow(['method','mode','positive','divider','tagged_or_phase','dual','bytes',
                    'points','overflows','final_Q','compared'])
        w.writerows(rows)
    print(len(rows),'conditions',sum(r[7] for r in rows),'frames',sum(r[8] for r in rows),'overflow flags')


if __name__=='__main__':
    compare(Path(sys.argv[1]),Path(sys.argv[2]))
