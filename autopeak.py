"""Offline peak analysis for uniform linear sweeps, in acquisition order."""
from dataclasses import dataclass
from functools import lru_cache

import numpy as np


@dataclass(frozen=True)
class Peak:
    apex: int
    half: int
    trailing: int | None
    left: int
    right: int
    current: float
    area: float
    base_end: float


def rounded(x):
    return np.asarray(x,dtype=np.float32).astype(float)


@lru_cache(maxsize=24)
def derivative_weights(m):
    """Quadratic local polynomial derivative in the discrete Gram basis."""
    t=np.arange(-m,m+1,dtype=float)
    n=2*m
    p1=rounded(t/m)
    p2=rounded((3*t*t-m*(m+1))/(m*(n-1)))
    w1=3*n/((n+1)*(n+2))
    w2=5*n*(n-1)/((n+1)*(n+2)*(n+3))
    return rounded(rounded(w1*p1*rounded(1/m))+np.outer(rounded(6*t/(m*(n-1))),p2*w2))


def derivative(y,m):
    weights=derivative_weights(m)
    y=rounded(y)
    n=len(y)
    d=np.zeros(n,dtype=float)
    # One local polynomial per window, evaluated off-center at both ends.
    # Each accumulated term is stored at single precision in CHI.
    for j,c in enumerate(weights[m]):
        d[m:n-m]=rounded(d[m:n-m]+c*y[j:n-2*m+j])
        d[:m]=rounded(d[:m]+weights[:m,j]*y[j])
        d[n-m:]=rounded(d[n-m:]+weights[m+1:,j]*y[n-2*m-1+j])
    return d


def foot(d,at,bound,direction,sign):
    region=d[at:bound] if direction>0 else d[bound:at+1][::-1]
    if not len(region):
        return at
    cross=np.flatnonzero(sign*region<0)
    delta=int(cross[0])-1 if cross.size else int(np.argmin(sign*region))
    return at+delta*direction


def candidate(x,y,d,left,right,sign,step,shape):
    if not 0<=left<right<len(x):
        return
    xx=x[left:right+1]
    yy=y[left:right+1]
    dx=xx[-1]-xx[0]
    if shape=='diffusion':
        slope=float(np.float32(d[left]/step))*np.sign(dx)
        last=float(np.float32(yy[0]+dx*slope))
    else:
        last=yy[-1]
    baseline=rounded(yy[0]+(last-yy[0])*(xx-xx[0])/dx)
    residual=rounded(yy-baseline)
    # Choose the extreme raw current on the permitted side of the baseline.
    eligible=np.flatnonzero((sign*residual>0)&(sign*yy>0))
    if not eligible.size:
        # A zero-current candidate consumes its search interval, but is
        # omitted at the report stage (CHI 0x59B7B6 / 0x59C66D).
        return Peak(left,left,None,left,right,0.,0.,float(last))
    top=int(eligible[np.argmax(sign*yy[eligible])])
    ip=residual[top]
    half=int(np.argmin(abs(rounded(residual[:top+1]-ip/2))))
    if 2*(top-half)>top:
        return
    stop=top+1 if shape=='diffusion' else len(xx)
    trailing=None
    if shape=='gaussian':
        if top>=len(xx)-1:
            return
        trailing=left+top+int(np.argmin(abs(rounded(residual[top:-1]-ip/2))))
    h=abs(rounded(np.diff(xx)))
    area=0.
    for v,delta in zip(residual[:stop],np.r_[h,h[-1]]):
        if v*sign>0:
            area=float(np.float32(area+v*delta))
    return Peak(left+top,left+half,trailing,left,right,float(ip),area,float(last))


def detect(x,y,span=.5,shape='diffusion',polarity='scan',step=None):
    """Return individual peaks in V, A and V·A. No ordinate scaling or iR here."""
    if shape not in ('diffusion','gaussian') or polarity not in ('scan','up','down'):
        raise ValueError('请选择峰形和方向')
    if len(x)!=len(y) or len(x)<6 or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('需要至少 6 个有效采样点')
    if not np.isfinite(span) or span<=0:
        raise ValueError('搜索宽度必须大于零')
    if step is None:
        step=abs(float(x[-1]-x[0]))/(len(x)-1)
    if not np.isfinite(step) or step<=0 or not np.allclose(np.diff(x),np.sign(x[-1]-x[0])*step,rtol=2e-5,atol=1e-10):
        raise ValueError('自动寻峰需要单向等间隔的原始扫描段')
    step=float(np.float32(step))
    span=float(np.float32(span))
    if not step or not np.isfinite(span) or span/step>2e9:
        raise ValueError('搜索宽度或采样间隔超出范围')
    radius=max(1,int(span/step)//2)
    m=max(2,min(24,int(.04/step)//2))
    if len(x)<=2*m+1:
        return []
    sign=1 if (polarity=='up' or (polarity=='scan' and x[0]>x[-1])) else -1
    x,y=rounded(x),rounded(y)
    d=sign*derivative(y,m)
    # Every derivative on either side of the candidate must have the right sign.
    if not np.any(np.diff(y)):
        return []
    indices=np.arange(m,len(x)-m-1)
    wrong_left=np.r_[0,np.cumsum(d<0)]
    wrong_right=np.r_[0,np.cumsum(d>0)]
    valid=((wrong_left[indices]==wrong_left[indices-m])&
           (wrong_right[indices+1]==wrong_right[indices+m+1]))
    peaks=[]
    skip=-1
    offset=radius//4+1
    for index in indices[valid]:
        i=int(index)
        if i<=skip:
            continue
        left=foot(d,max(i-offset,0),max(i-radius,0),-1,1)
        right=foot(d,min(i+offset,len(x)-1),min(i+radius,len(x)),1,-1)
        if (shape=='diffusion' and 3*(i-left)<radius) or (shape=='gaussian' and 3*(right-left)<2*radius):
            continue
        peak=candidate(x,y,sign*d,left,right,sign,step,shape)
        if peak:
            if peak.current!=0:
                peaks.append(peak)
            skip=i+radius
    return peaks
