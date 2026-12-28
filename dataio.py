"""Strict readers for selected CHI exports. SI units internally."""
import re
import numpy as np


WIDTHS={'CV':1,'LSV':1,'TAFEL':1,'SCV':1,'DPV':1,'NPV':1,'DNPV':1,
        'i-t':1,'CA':1,'CC':1,'CP':1,'OCPT':1,'SSF':1,'BE':2,
        'IMP':4,'IMPT':4,'IMPE':4,'ACV':3,'SHACV':3,'SWV':3,'DPA':2,'DDPA':4}


def block(raw):
    if raw[:4]!=bytes.fromhex('80f21c00'):
        raise ValueError('未验证的 BIN 版本')
    size=int.from_bytes(raw[4:8],'little')
    key=raw[8:8+size].decode('ascii','replace')
    if key not in WIDTHS:
        raise ValueError('未验证的 BIN 方法')
    matches=[]
    for align in range(4):
        a=np.frombuffer(raw,'<f4',count=(len(raw)-align)//4,offset=align)
        u=a.view('<u4')
        for i in range(100,min(190,len(a)-239)):
            n=int(u[i])
            if n<2 or u[i+1]!=0 or n!=u[i+2] or not 1990<=u[i+3]<=2100:
                continue
            end=i+239+n*WIDTHS[key]
            extra=len(raw)-align-end*4
            if extra==0 or (key=='IMP' and extra==5) or (key=='BE' and extra==8*n+1):
                matches.append((a,i,n,end))
    if len(matches)!=1:
        raise ValueError('点数、通道或文件长度不符')
    a,i,n,end=matches[0]
    y=a[i+239:end].astype(float).reshape(n,-1)
    if not np.isfinite(y).all():
        raise ValueError('记录中存在非法数值')
    return key,np.array([float(f'{v:.7g}') for v in a[i+89:i+99]]),y


def channels(raw):
    return decode_block(*block(raw))


def decode_block(key,p,data):
    n=len(data)
    step=abs(p[8])
    if not np.isfinite(p).all() or step<=0:
        raise ValueError('采样参数异常')
    x=np.arange(n)
    y=data[:,0]
    t=step*(x+1)
    if key=='SSF':
        return [('点序号 · 未还原混合时间轴',('index',x+1,y,None))]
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
    if key in ('i-t','CP','OCPT','CA','CC'):
        kind={'CP':'V','OCPT':'V','CC':'C'}.get(key,'t')
        return [('时间轴推算',(kind,t,y,None))]
    if key=='BE':
        return [('首块 · 电流',('t',t,data[:,1],None)),('首块 · 电量',('C',t,y,None))]
    if key in ('DPA','DDPA'):
        return [(f'通道 {j+1} · 时间轴推算',('t',t,v,None)) for j,v in enumerate(data.T)]
    start,end,high,low=p[:4]
    if key in ('CV','SCV','TAFEL'):
        span=high-low
        segments=round(p[7])
        if span<=0 or not np.isclose(segments*span,n*step,rtol=2e-5) or not (np.isclose(start,high) or np.isclose(start,low)):
            raise ValueError('仅支持从顶点起扫的等长完整扫描段')
        rise=span-abs(x*step%(2*span)-span)
        e=low+rise if np.isclose(start,low) else high-rise
    else:
        if not np.isclose(abs(end-start),n*step,rtol=2e-5):
            raise ValueError('扫描区间与点数不符')
        e=start+np.sign(end-start)*step*x
    if key in ('ACV','SHACV','SWV'):
        check=data[:,1]-data[:,2] if key=='SWV' else np.hypot(data[:,1],data[:,2])
        if not np.allclose(y,check,rtol=1e-4,atol=1e-12):
            raise ValueError('多通道关系不符合示例')
        labels=['差值' if key=='SWV' else '幅值','分量 1','分量 2']
        return [(label,('E',e,v,None)) for label,v in zip(labels,data.T)]
    return [('',('E',e,y,None))]


def binary(raw):
    return channels(raw)[0][1]


class TraceName(str):
    # Keep the captured scan rate with the trace even after the file is replaced.
    scan=None


def bundle(path):
    if path.suffix.lower()!='.bin':
        return [(path.name,read(path))]
    key,p,data=block(path.read_bytes())
    out=[]
    for label,d in decode_block(key,p,data):
        name=TraceName(path.name+(' · '+label if label else ''))
        if key in ('CV','LSV','TAFEL') and p[4]>0:
            name.scan=float(p[4])*1000
        out.append((name,d))
    return out


def read(path):
    raw = path.read_bytes()
    if path.suffix.lower() == '.bin':
        return binary(raw)
    try:
        lines = raw.decode('utf-8-sig').splitlines()
    except UnicodeError:
        lines = raw.decode('gb18030').splitlines()
    for i, line in enumerate(lines):
        h = re.sub(r'\s+', '', line.lower().replace('\t', ',')).split(',')
        if h[0] in ('potential/v','e/v','time/sec','time/s') and len(h)>1 and h[1] in ('current/a','i/a','current/ma','i/ma'):
            kind = 't' if h[0].startswith('time') else 'E'
            break
        if h[0] in ('time/sec','time/s','t/s') and len(h)>1 and h[1] in ('potential/v','e/v','charge/c','q/c'):
            kind='V' if h[1].endswith('/v') else 'C'
            break
        if h[0] in ('freq/hz','frequency/hz') and len(h)>=3 and h[1] in ("z'/ohm","zre/ohm") and h[2] in ("z''/ohm","-z''/ohm","zim/ohm"):
            kind = 'Z'
            break
        if h[:2] == ['time/sec','df/hz']:
            kind = 'Q'
            break
    else:
        raise ValueError('未找到支持的列名和单位，请检查原厂 TXT')
    rows = []
    n = 3 if kind == 'Z' else 2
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
    if kind=='Z':
        return kind,a[1],a[2] if h[2].startswith('-') else -a[2],a[0]
    return kind,a[0],a[1]*(.001 if h[1].endswith('/ma') else 1),None
