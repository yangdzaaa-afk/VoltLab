"""Strict readers for selected CHI exports. SI units internally."""
import re
import numpy as np


from chi_archive import WIDTHS,unpack,sweep,accumulated


def block(raw):
    record=unpack(raw)
    return record.key,record.p,record.data


def channels(raw):
    r=unpack(raw)
    return decode_block(r.key,r.p,r.data,r.axis)


def decode_block(key,p,data,axis=None):
    n=len(data)
    step=abs(p[8])
    if not np.isfinite(p).all() or (step<=0 and axis is None and key not in ('IMP','IMPT','IMPE','HMV','TPA')):
        raise ValueError('采样参数异常')
    x=np.arange(n)
    y=data[:,0]
    t=step*(x+1) if axis is None else axis
    if axis is not None and (len(axis)!=n or not np.isfinite(axis).all()):
        raise ValueError('文件坐标列异常')
    if key=='ECN':
        mode=int(p[10])
        if mode==1:
            return [('电压',('U',t,y,None))]
        out=[('电流',('t',t,y,None))]
        if mode==2:
            out.append(('电压',('U',t,data[:,1],None)))
        return out
    if key=='TPA':
        if not p[5]:
            if axis is None and step<=0:
                raise ValueError('缺少 TPA 采样间隔')
            return [('',('t',t,y,None))]
        if axis is None:
            if p[10]==p[1] or p[5]<0:
                raise ValueError('TPA 电位范围或增量异常')
            axis=accumulated(p[10],np.sign(p[1]-p[10])*p[5],n)
        return [('',('E',axis,y,None))]
    if key=='FTACV':
        if p[7] not in (1,2) or p[10]!=n:
            raise ValueError('FTACV 点数或扫描段数不符')
        increments=np.full(n+1,p[8],dtype=np.float32)
        increments[0]=p[0]
        if p[7]==2:
            increments[1+n//2:]*=-1
        return [('',('E',np.cumsum(increments)[1:].astype(float),y,None))]
    if key=='HMV':
        if axis is None:
            if not p[5] or p[1]==p[0]:
                raise ValueError('缺少 HMV 电位范围或增量')
            axis=accumulated(p[0],np.sign(p[1]-p[0])*abs(p[5]),n)
        return [('',('E',axis,y,None))]
    if key=='SSF':
        # 6 alternating sweep/hold pairs. End counts include empty slots.
        if len(p)!=41 or p[-1]<=0 or p[21]!=n:
            raise ValueError('SSF 段表不完整')
        out=[]
        prev=0
        for j,stop in enumerate(p[10:22].astype(int)):
            if not prev<=stop<=n:
                raise ValueError('SSF 分段位置异常')
            if stop==prev:
                continue
            slot=j//2
            idx=np.arange(1,stop-prev+1)
            if j%2:
                axis=idx*p[-1]
                kind,label='t','阶跃'
            else:
                start,end=p[22+slot],p[28+slot]
                if not np.isclose(abs(end-start),len(idx)*step,rtol=2e-5):
                    raise ValueError('SSF 扫描段与点数不符')
                # SSF uses successive float32 additions, visible near zero.
                increments=np.full(len(idx)+1,np.sign(end-start)*step,dtype=np.float32)
                increments[0]=start
                axis=np.cumsum(increments)[1:].astype(float)
                kind,label='E','扫描'
            out.append((f'第 {j+1} 段 · {label}',(kind,axis,y[prev:stop],None)))
            prev=stop
        return out
    if key in ('IMP','IMPT','IMPE'):
        if not np.allclose(data[:,0],data[:,1]):
            raise ValueError('阻抗坐标列不一致')
        re_z,im_z=data[:,2],data[:,3]
        if key=='IMP':
            if min(y)<=0:
                raise ValueError('频率异常')
            return [('',('Z',re_z,-im_z,y))]
        kind='ZE' if key=='IMPE' else 'ZT'
        return [(label,(kind,y,v,None)) for label,v in [('|Z|',np.hypot(re_z,im_z)),('Re',re_z),('Im',im_z)]]
    if key in ('i-t','CP','OCPT','CA','CC','STEP','ISTEP','IPAD','PSA','CPCR'):
        kind={'CP':'V','OCPT':'V','CC':'C','ISTEP':'V','PSA':'V','CPCR':'V'}.get(key,'t')
        return [('',(kind,t,y,None))]
    if key=='BE':
        return [('首块 · 电流',('t',t,data[:,1],None)),('首块 · 电量',('C',t,y,None))]
    if key=='DPA':
        return [('差值',('t',t,y-data[:,1],None)),('正向',('t',t,y,None)),
                ('反向',('t',t,data[:,1],None))]
    if key=='DDPA':
        return [(f'通道 {j+1}',('t',t,v,None)) for j,v in enumerate(data.T)]
    start,end,high,low=p[:4]
    if axis is not None:
        e=axis
    elif key in ('CV','LSV','SCV','TAFEL'):
        e=sweep(key,p,n)
    else:
        if not np.isclose(abs(end-start),n*step,rtol=2e-5):
            raise ValueError('扫描区间与点数不符')
        # CHI pulse/AC files store the first measurement after one increment.
        offset=int(key in ('DPV','NPV','DNPV','SWV','ACV','SHACV'))
        e=start+np.sign(end-start)*step*(x+offset)
    if key in ('ACV','SHACV','SWV'):
        check=data[:,1]-data[:,2] if key=='SWV' else np.hypot(data[:,1],data[:,2])
        if not np.allclose(y,check,rtol=1e-4,atol=1e-12):
            raise ValueError('多通道关系不符合示例')
        labels=['差值','正向','反向'] if key=='SWV' else ['幅值','同相','正交']
        return [(label,('E',e,v,None)) for label,v in zip(labels,data.T)]
    return [('',('E',e,y,None))]


def binary(raw):
    return channels(raw)[0][1]


class TraceName(str):
    # Keep the captured scan rate with the trace even after the file is replaced.
    scan=None
    technique=None
    metadata=None


def bundle(path):
    if path.suffix.lower()!='.bin':
        return text_bundle(path)
    rec=unpack(path.read_bytes())
    key,p,data=rec.key,rec.p,rec.data
    out=[]
    for label,d in decode_block(key,p,data,rec.axis):
        name=TraceName(path.name+(' · '+label if label else ''))
        name.technique=key
        name.metadata=dict(rec.metadata)
        if label:
            name.metadata["通道"]=label
        if key in ('CV','LSV','TAFEL') and p[4]>0:
            name.scan=float(p[4])*1000
        out.append((name,d))
    return out


def read(path):
    return bundle(path)[0][1]


def text_bundle(path):
    raw = path.read_bytes()
    try:
        lines = raw.decode('utf-8-sig').splitlines()
    except UnicodeError:
        lines = raw.decode('gb18030').splitlines()
    extra={
        ('potential/v','total(i/a)','in-phase(i/a)','out-of-phase(i/a)'):('E',['幅值','同相','正交']),
        ('potential/v','diff(i/a)','for(i/a)','rev(i/a)'):('E',['差值','正向','反向']),
        ('time/s','diff(i/a)','for(i/a)','rev(i/a)'):('t',['差值','正向','反向']),
        ('time/s','i1/a','i2/a','i3/a','i4/a'):('t',[f'通道 {i}' for i in range(1,5)]),
        ('time/sec','charge/c','current/a'):('BE',[]),
    }
    labels=[]
    for i, line in enumerate(lines):
        h = re.sub(r'\s+', '', line.lower().replace('\t', ',')).split(',')
        if h==['potential/v','i/a__or__time/sec','i/a']:
            kind='SSF'
            break
        if tuple(h) in extra:
            kind,labels=extra[tuple(h)]
            break
        if h[0] in ('potential/v','time/s') and h[1:]==["z'/ohm",'z"/ohm','z/ohm','phase/deg']:
            kind='ZE' if h[0]=='potential/v' else 'ZT'
            labels=['Re','Im','|Z|']
            break
        if h[0] in ('potential/v','e/v','time/sec','time/s') and len(h)>1 and h[1] in ('current/a','i/a','current/ma','i/ma'):
            kind = 't' if h[0].startswith('time') else 'E'
            break
        if h[0] in ('time/sec','time/s','t/s') and len(h)>1 and h[1] in ('potential/v','e/v','charge/c','q/c'):
            kind='V' if h[1].endswith('/v') else 'C'
            break
        if h[0] in ('freq/hz','frequency/hz') and len(h)>=3 and h[1] in ("z'/ohm","zre/ohm") and h[2] in ("z''/ohm","-z''/ohm","zim/ohm",'z"/ohm'):
            kind = 'Z'
            break
        if h[:2] == ['time/sec','df/hz']:
            kind = 'Q'
            break
    else:
        raise ValueError('未找到支持的列名和单位，请检查原厂 TXT')
    rows = []
    n = len(h) if labels else (3 if kind in ('Z','BE') else 2)
    for j, line in enumerate(lines[i+1:], i+2):
        if not line.strip():
            continue
        try:
            row = [float(s) for s in re.split('[,\t]',line)[:n]]
            if len(row)!=n or not np.isfinite(row).all():
                raise ValueError
        except ValueError:
            raise ValueError(f'第 {j} 行异常或有多段表头，请分表导出') from None
        rows.append(row)
    if len(rows)<2:
        raise ValueError('有效点不足')
    a = np.asarray(rows).T
    if kind=='SSF':
        # The shared axis column changes units. Split only with exact counts.
        meta='\n'.join(lines[:i])
        def setting(title,body):
            match=re.search(re.escape(title)+r'\s*=\s*(\S+)',body)
            if not match:
                raise ValueError('SSF 分段参数不完整')
            return float(match[1])
        dv=setting('Sweep Smpl Int (V)',meta)
        dt=setting('Step Smpl Int (s)',meta)
        if min(dv,dt)<=0:
            raise ValueError('SSF 采样间隔异常')
        segments=re.split(r'(?m)^Segment = (\d+)\s*$',meta)[1:]
        parts=[]
        pos=0
        for no,body in zip(segments[::2],segments[1::2]):
            if 'Step Time (s)' in body:
                size=setting('Step Time (s)',body)/dt
                label,axis='阶跃','t'
            else:
                size=abs(setting('Final E (V)',body)-setting('Init E (V)',body))/dv
                label,axis='扫描','E'
            stop=pos+round(size)
            if not np.isclose(size,round(size)) or stop-pos<2 or stop>a.shape[1]:
                raise ValueError('SSF 分段点数不符')
            parts.append((f'{path.name} · 第 {no} 段 · {label}',(axis,a[0,pos:stop],a[1,pos:stop],None)))
            pos=stop
        if pos!=a.shape[1]:
            raise ValueError('SSF 分段与文件长度不符')
        return parts
    if kind=='Z':
        if min(a[0])<=0:
            raise ValueError('频率必须为正')
        return [(path.name,(kind,a[1],a[2] if h[2].startswith('-') else -a[2],a[0]))]
    if kind=='BE':
        return [(path.name+' · 电流',('t',a[0],a[2],None)),
                (path.name+' · 电量',('C',a[0],a[1],None))]
    if labels:
        order=[3,1,2] if kind in ('ZE','ZT') else range(1,len(labels)+1)
        parts=[]
        for j in order:
            name=TraceName(path.name+' · '+labels[j-1])
            if kind=='t':
                name.technique='DDPA' if len(labels)==4 else 'DPA'
            if kind=='E' and labels[0]=='差值':
                name.technique='SWV'
            parts.append((name,(kind,a[0],a[j],None)))
        return parts
    return [(path.name,(kind,a[0],a[1]*(.001 if h[1].endswith('/ma') else 1),None))]
