"""Development-only differential tests for a fixed offline CHI numerical routine.

python verify_autopeak.py <directory containing chi660e.exe and samples> <csv-path>
The desktop application never imports this module. No original code is bundled.
"""
import csv
import hashlib
from pathlib import Path
import struct
import sys

import numpy as np
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_ESP, UC_X86_REG_EIP, UC_X86_REG_FPCW
from inspect_chi import EXPECTED
from autopeak import detect
from dataio import bundle


class Reference:
    obj=0x2000000
    buffers=obj+0x10000
    stack=obj+0x1f0000
    done=stack+0x5000

    def __init__(self,exe):
        raw=exe.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=EXPECTED:
            raise ValueError('仅核对已检查的 21.02 文件')
        pe=pefile.PE(data=raw,fast_load=True)
        image=pe.get_memory_mapped_image()
        base=pe.OPTIONAL_HEADER.ImageBase
        em=self.em=Uc(UC_ARCH_X86,UC_MODE_32)
        em.mem_map(self.obj,0x200000)
        for addr,size in [(0x457000,0x4000),(0xc00000,0x20000),(0xba3000,0x1000)]:
            em.mem_map(addr,size)
            em.mem_write(addr,image[addr-base:addr-base+size])
        # Runtime helpers only. Use the SSE integer conversion path and a
        # local fabs(float) for finite values. No OS, I/O, imports or UI.
        em.mem_map(0x1095000,0x1000)
        em.mem_write(0x1095c70,struct.pack('<I',1))
        em.mem_map(0x41d000,0x1000)
        em.mem_write(0x41d500,bytes.fromhex('d9442404d9e1c3'))

    def read(self,offset,fmt='f'):
        return struct.unpack('<'+fmt,self.em.mem_read(self.obj+offset,4))[0]

    def run(self,x,y,shape,span,step,sign):
        if not 6<=len(x)==len(y)<=1500 or not np.isfinite([x,y]).all():
            raise ValueError('仅用于短数值测试')
        em=self.em
        em.mem_write(self.obj,bytes(0x10000))
        for i in range(6):
            addr=self.buffers+i*0x30000
            em.mem_write(self.obj+0xae8+i*4,struct.pack('<I',addr))
            em.mem_write(addr,bytes(0x30000))
        for offset,v in [(0x194,span),(0x184,step),(0x17c,int(sign<0))]:
            em.mem_write(self.obj+offset,struct.pack('<f',v))
        for offset,v in [(0x18,1),(0x60,int(shape=='diffusion'))]:
            em.mem_write(self.obj+offset,struct.pack('<I',v))
        for addr,src in [(self.buffers,x),(self.buffers+0x30000,y)]:
            em.mem_write(addr,np.asarray(src,dtype='<f4').tobytes())
        em.mem_write(self.stack,struct.pack('<III',self.done,0,len(x)))
        em.reg_write(UC_X86_REG_ECX,self.obj)
        em.reg_write(UC_X86_REG_ESP,self.stack)
        em.reg_write(UC_X86_REG_FPCW,0x37f)
        em.emu_start(0x457600,self.done,timeout=6000000,count=15000000)
        if em.reg_read(UC_X86_REG_EIP)!=self.done:
            raise RuntimeError('数值例程未正常返回')
        count=self.read(0x6c,'i')
        if not 0<=count<30:
            raise ValueError('峰数异常')
        offsets=[0x1f8,0x2e8,0x270,0x3d8]
        if shape=='gaussian':
            offsets.append(0x360)
        return [[self.read(t+4*i) for t in offsets] for i in range(count)]


def generated(ref):
    rng=np.random.default_rng(91)
    for step in [.0005,.001,.002,.004,.005,.01]:
        x=np.arange(0,.6,step)
        for j in range(3):
            y=1e-5*(.04+.1*x+np.exp(-((x-.14)/.031)**2)+np.exp(-((x-.41)/.04)**2)
                    +rng.normal(0,j*.002,len(x)))
            for shape in ('gaussian','diffusion'):
                for sign in (-1,1):
                    ref_rows=ref.run(x,y*sign,shape,.24,step,sign)
                    expected=[r for r in ref_rows if r[2]!=0]
                    actual=detect(x,y*sign,.24,shape,'up' if sign>0 else 'down')
                    equal=len(expected)==len(actual)
                    for peak,(ep,eh,ip,area,*_) in zip(actual,expected):
                        if (abs(ep-x[peak.apex])>1e-7 or abs(eh-x[peak.half])>1e-7 or
                                abs(ip-peak.current)>1e-11 or abs(area-peak.area)>1e-12):
                            equal=False
                    yield [step,j*.002,shape,sign,len(expected),len(actual),'通过' if equal else '差异']


def check(folder,dest):
    ref=Reference(folder/'chi660e.exe')
    rows=[]
    files=['cv'+str(i) for i in range(1,7)]
    files+='lsv1 dpv1 dpv2 dnpv1 swv1 swv2 acv1 acv2 shacv1 shacv2'.split()
    for file in files:
        n,(_,xx,yy,_)=bundle(folder/(file+'.bin'))[0]
        count=2 if n.technique=='CV' else 1
        for s,(x,y) in enumerate(zip(np.split(xx,count),np.split(yy,count)),1):
            step=abs(x[1]-x[0])
            default='diffusion' if n.technique in ('CV','LSV') else 'gaussian'
            for shape in ('diffusion','gaussian'):
                for width in (.1,.2,.3,.4,.5,.6):
                    expected=ref.run(x,y,shape,width,step,1 if x[0]>x[-1] else -1)
                    internal_count=len(expected)
                    # Both report branches skip ip == 0 before printing Ep.
                    expected=[row for row in expected if row[2]!=0.]
                    actual=detect(x,y,width,shape,step=step)
                    vals=[]
                    for p in actual:
                        nums=[x[p.apex],x[p.half],p.current,p.area]
                        if p.trailing is not None:
                            nums.append(abs(x[p.half]-x[p.trailing]))
                        vals.append(nums)
                    equal=len(vals)==len(expected)
                    diffs=[]
                    if equal and vals:
                        diffs=np.max(abs(np.array(vals)-np.array(expected)),axis=0)
                        equal=all(diffs[[0,1]]<=1e-7) and diffs[2]<=1e-11 and diffs[3]<=1e-12
                        if len(diffs)>4:
                            equal=equal and diffs[4]<=1e-7
                    rows.append([file,s,shape,width,'是' if width==.5 and shape==default else '',
                                 internal_count,len(expected),len(vals),'通过' if equal else '差异',
                                 *[float(v) for v in diffs]])
    with dest.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['示例','段','峰形','搜索宽度 V','新版推荐组合','内部候选数','原厂非零峰数','新版峰数','对照',
                    'Ep 最大差 V','Eh 最大差 V','ip 最大差 A','面积最大差 V·A','半高宽最大差 V'])
        w.writerows(rows)
    bad=[r for r in rows if r[8]!='通过']
    print('cases',len(rows),'with peaks',sum(r[6]>0 for r in rows),'peaks',sum(r[6] for r in rows),'mismatch',len(bad))
    for row in bad[:8]:
        print(row)
    synthetic=list(generated(ref))
    with dest.with_name(dest.stem+'-双峰.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['步长 V','噪声标准差相对幅度','峰形','方向','原厂非零峰数','新版峰数','对照'])
        w.writerows(synthetic)
    failures=sum(r[-1]!='通过' for r in synthetic)
    print('generated',len(synthetic),'peaks',sum(r[4] for r in synthetic),'mismatch',failures)
    return len(bad)+failures


if __name__=='__main__':
    sys.exit(int(bool(check(Path(sys.argv[1]),Path(sys.argv[2])))))
