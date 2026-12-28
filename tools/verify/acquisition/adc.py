"""Differential checks of numerical decoding. The only byte source is a local byte array.

Never open a port, simulate an instrument handshake or use machine I/O here.
The allowed executable hash is checked by verify_archive.Archive.
"""
import csv
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX,UC_X86_REG_EIP,UC_X86_REG_ESP,UC_X86_REG_EBP,UC_X86_REG_FPCW
from voltlab.acquisition.decoders.adc import Channel,Receiver,WIDTH,single,word,sweep,timed
from tools.verify.formats.archive import Archive


# Entry, end, receiver local, overflow notification, end of notification
SCAN=(0x7168f3,0x716e23,0x84,0x716d0a,0x716d89)
PARTS={'CV':SCAN,'LSV':SCAN,
       'CA':(0x722a51,0x722d02,0x28,0x722c22,0x722c8f),
       'i-t':(0x7343e9,0x73466a,0x80,0x7345b7,0x734624),
       'TAFEL':(0x71e3be,0x71e64f,0x48,0x71e590,0x71e5fd),
       'SCV':(0x7286fb,0x7288eb,0x28,0x728835,0x7288a2),
       'OCPT':(0x7596b3,0x75987d,0x40,0,0)}


class Numerical(Archive):
    def __init__(self,exe):
        super().__init__(exe)
        image=pefile.PE(str(exe),fast_load=True).get_memory_mapped_image()
        em=self.em
        extra=[(0x431770,0x4317b0),(0x7c99f0,0x7c9fa0),(0x70dbe0,0x70dce8),
               (0x717488,0x717534),(0x722f08,0x722f20),(0x7354a8,0x7354c0),
               (0x728bb8,0x728bd0),(0x759de0,0x759df8),(0xc2b000,0xc2c000),
               (0xc39000,0xc3a000)]
        extra.extend([(0x716567,0x7166fe),(0x7172e0,0x7173c7),(0xc5b000,0xc5c000),
                      (0xc23000,0xc24000),(0x734329,0x734332),(0x7595f3,0x7595fc),(0x722a27,0x722a51)])
        pages=set()
        def allocate(x,y):
            for p in range(x&~4095,y,4096):
                if p not in pages:
                    pages.add(p)
                    em.mem_map(p,4096)
        def copy(x,y):
            allocate(x,y)
            em.mem_write(x,image[x-0x400000:y-0x400000])
        for x,y in extra:
            copy(x,y)
        allocate(0xe17000,0xe18000)
        for x,y,_,alert,resume in set(PARTS.values()):
            if alert:
                copy(x,alert)
                copy(resume,y)
                em.mem_write(alert,b'\x90')
                em.hook_add(UC_HOOK_CODE,self.alert,resume,alert,alert)
            else:
                copy(x,y)
            em.mem_write(y,b'\x90')
        for x in (0x431600,0x431670,0x70ce00,0x7c9770):
            allocate(x,x+4)
            em.mem_write(x,bytes.fromhex('c20400' if x==0x7c9770 else 'c3'))
        for x in (0x431600,0x431670):
            em.hook_add(UC_HOOK_CODE,self.next_byte,None,x,x)
        # Controlled 1 to 6-byte input, return to a local floating-point store.
        allocate(0x1000000,0x1001000)

    def start(self,entry,stop):
        em=self.em
        em.reg_write(UC_X86_REG_ESP,self.bp-0x2600)
        em.reg_write(UC_X86_REG_EBP,self.bp)
        em.reg_write(UC_X86_REG_FPCW,0x37f)
        em.emu_start(entry,stop,count=50000)
        assert em.reg_read(UC_X86_REG_EIP)==stop

    def axial(self,spec,pos,lo,hi,up):
        self.reset()
        self.set(self.bp-0x84,self.obj)
        self.set(self.bp-0x20,pos,'d')
        self.set(self.obj+0x19bc,int(up))
        self.set(self.obj+0x15dc,hi,'f')
        self.set(self.obj+0x15e0,lo,'f')
        self.set(self.obj+0x15fc,spec.step,'f')
        self.set(self.obj+0x1b94,spec.mode)
        self.start(0x716567,0x7166fe)
        for j in range(spec.length):
            yield single(struct.unpack('<d',self.em.mem_read(self.bp-0x20,8))[0])
            self.start(0x7172e0,0x7173c7)

    def clock(self,spec):
        self.reset()
        self.set(self.bp-0x28,spec.interval,'f')
        if spec.method=='CA':
            self.set(self.bp-0x28,self.obj)
            self.set(self.obj+0x15fc,spec.interval,'f')
            self.set(self.obj+0x197c,self.x)
        for j in range(spec.length):
            if spec.method=='CA':
                self.set(self.bp-0x1c,j)
                self.start(0x722a27,0x722a51)
                yield self.read(self.x+4*j-self.obj,'f')
            else:
                entry=0x734329 if spec.method=='i-t' else 0x7595f3
                self.start(entry,entry+9)
                yield self.read(self.bp-0x34-self.obj,'f')

    def alert(self,em,addr,size,resume):
        self.over=True
        em.reg_write(UC_X86_REG_EIP,resume)

    def next_byte(self,em,addr,size,_):
        if self.pos>=len(self.raw):
            raise ValueError('参考程序尝试读取超出输入的数据')
        em.reg_write(UC_X86_REG_EAX,self.raw[self.pos])
        self.pos+=1

    def combine(self,raw):
        self.reset()
        self.raw=bytes(raw)
        self.pos=0
        target=(0x7c99f0,0x7c9a80,0x7c9b30,0x7c9be0,0x7c9d00,0x7c9e40)[len(raw)-1]
        base=0x1000000+len(raw)*0x40
        code=bytes.fromhex('6a00b9')+struct.pack('<I',self.obj)+b'\xe8'+struct.pack('<i',target-(base+12))
        code+=bytes.fromhex('a3' if len(raw)==1 else 'd91d')+struct.pack('<I',self.x)
        self.em.mem_write(base,code)
        self.start(base,base+len(code))
        assert self.pos==len(raw)
        return self.read(self.x-self.obj,'I' if len(raw)==1 else 'f')

    def one(self,spec,raw,charge):
        self.reset()
        entry,end,receiver,alert,resume=PARTS[spec.method]
        self.raw=bytes(raw)
        self.pos=0
        self.over=False if alert else None
        self.set(self.bp-receiver,self.obj)
        self.set(self.obj+0x197c,self.x)
        self.set(self.obj+0x1980,self.y)
        self.set(self.obj+0x1b94,spec.mode)
        self.set(self.obj+0x1358,3 if spec.special_range else 0)
        self.set(self.obj+0xf18,int(spec.positive=='cathodic'))
        self.set(self.obj+0x18a0,spec.full_scale,'f')
        self.set(self.obj+0x18a8,spec.overflow_at,'f')
        self.set(self.obj+0x1820,spec.adc_zero,'f')
        self.set(self.obj+0x1828,spec.adc_gain,'f')
        self.set(self.obj+0x1e5c,spec.sensitivity or 0.,'f')
        self.set(self.obj+0x1e3c,spec.divider,'f')
        self.set(self.obj+0x15fc,spec.step or spec.interval,'f')
        self.set(self.obj+0x15e8,spec.rate or 1.,'f')
        self.set(self.obj+0x1814,charge or 0.,'f')
        self.set(self.bp-0x4c,spec.reads)
        if spec.method=='i-t':
            self.set(self.bp-0x28,spec.interval,'f')
        if spec.method=='OCPT':
            self.set(self.bp-0x24,1.,'f')
        self.start(entry,end)
        assert self.pos==len(raw)
        charge=self.read(0x1814,'f') if spec.method in ('CV','LSV','CA','i-t') else None
        out=self.bp-0x3c if spec.method in ('i-t','OCPT') else self.y
        return self.read(out-self.obj,'f'),self.over,charge,self.read(0x1e5c,'f') or None

def cases():
    # All combinations below are synthetic payloads, not USB captures.
    rng=np.random.default_rng(66021)
    for key,modes in WIDTH.items():
        for mode,width in modes.items():
            for side in (0,1):
                n=39
                ss=mode==14
                count=3 if side and key in ('CV','LSV') and mode in (2,4,5,6,14) else 1
                is_scan=key in ('CV','LSV')
                divider=1
                if mode in (4,5,6) or (mode==3 and key in ('SCV','CA')):
                    divider=(233 if side else 144)<<(8*(width-3))
                cap=(10.,2.5)[side]
                spec=Channel(method=key,mode=mode,length=n,full_scale=cap,adc_zero=(0.,-.004672)[side],
                             adc_gain=(1.,1.00156)[side],overflow_at=single(cap*.98),
                             sensitivity=None if key=='OCPT' or ss else (1.e-6,.001)[side],
                             positive=None if key=='OCPT' else ('cathodic','anodic')[side],interval=.01,
                             divider=divider,reads=count,special_range=bool(side and ss),
                             step=.001 if is_scan else None,rate=.1 if is_scan else None)
                words=[]
                for j in range(n):
                    r=bytearray()
                    for k in range(count):
                        v=[0,1,65535,32768,65000,65534,32767][j] if j<7 else rng.integers(0,65535)
                        if ss:
                            r+=bytes([(j+k)%13])+int(v).to_bytes(2,'little')
                        else:
                            q=int(v*divider+rng.integers(0,divider)) if j>=7 else int(v*divider)
                            r+=q.to_bytes(width,'little')
                    words.append(bytes(r))
                yield spec,words


def axes(em):
    from dataclasses import replace
    total=0
    for s,_ in cases():
        if s.method in ('CV','LSV'):
            for step in [.0001,.001,.002,.003,.005]:
                c=replace(s,length=83,step=step,interval=step/s.rate)
                args=(0.,-.003,.003,s.positive=='anodic')
                assert list(em.axial(c,*args))==list(sweep(c,*args)),(c,args)
                total+=c.length
        if s.method in ('i-t','CA','OCPT'):
            assert list(em.clock(s))==list(timed(s)),s
            total+=s.length
    print(total,'coordinates')

def compare(exe,dest):
    if not __debug__:
        raise RuntimeError('Verification requires assertions')
    em=Numerical(exe)
    axes(em)
    rng=np.random.default_rng(728)
    groups=[]
    for i in range(1,7):
        for r in [bytes(i),bytes([255]*i)]+[rng.bytes(i) for j in range(98)]:
            assert em.combine(r)==word(r)
    print(600,'word conversions')
    for spec,words in cases():
        q=0.
        receiver=Receiver(spec)
        points=[]
        payload=b''.join(words)
        pos=0
        while pos<len(payload):
            amount=int(rng.integers(1,11))
            points.extend(receiver.feed(payload[pos:pos+amount]))
            pos+=amount
        assert receiver.close()=='payload' and receiver.count==len(words)
        for i,(r,p) in enumerate(zip(words,points,strict=True)):
            expect=em.one(spec,r,q)
            got=(p.value,p.overflow,p.charge,p.sensitivity)
            assert got==expect,(spec,i,r.hex(),got,expect)
            q=p.charge
        groups.append([spec.method,spec.mode,spec.positive,spec.full_scale,spec.adc_zero,spec.adc_gain,spec.divider,
                       spec.reads,spec.size,len(points),len(payload),receiver.overflows,q,'OK'])
    print(len(groups),'configurations,',sum(r[9] for r in groups),'points,',sum(r[11] for r in groups),'overflow flags')
    with dest.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['method','mode','positive','range_V','offset_V','gain','divider','reads','bytes_per_point',
                    'synthetic_points','total_bytes','overflow_count','final_Q','native_comparison'])
        w.writerows(groups)


if __name__=='__main__':
    compare(Path(sys.argv[1]),Path(sys.argv[2]))
