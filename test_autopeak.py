import io
import json
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
import pytest

from app import Api,book,frame,prepare
from dataio import TraceName,bundle
from autopeak import detect,derivative
import sessions


def demo():
    x=np.arange(600)*.001
    y=-1e-5*np.exp(-((x-.29)/.035)**2)
    n=TraceName('linear.bin')
    n.technique='LSV'
    n.scan=100
    return n,('E',x,y,None)


@pytest.mark.parametrize('shape',['gaussian','diffusion'])
@pytest.mark.parametrize('sign',[-1,1])
def test_separated_peaks(shape,sign):
    x=np.arange(1200)*.001
    y=sign*(np.exp(-((x-.2)/.035)**2)+np.exp(-((x-.7)/.05)**2))*1e-5
    p=detect(x,y,.25,shape,'down' if sign<0 else 'up')
    assert [v.apex for v in p]==[200,700]
    assert all(v.left<v.half<v.apex<v.right for v in p)
    if shape=='gaussian':
        assert [v.trailing for v in p]==[229,742]
        assert p[0].area==pytest.approx(sign*6.20348089e-7,abs=1e-13)
    else:
        assert all(v.trailing is None for v in p)
        assert p[1].area==pytest.approx(sign*4.2400373e-7,abs=1e-13)


def test_quadratic_derivative_at_edges():
    t=np.linspace(-1,1,101)
    np.testing.assert_allclose(derivative(t*t,10),.04*t,atol=1e-7)


def test_no_peak_and_invalid_grid():
    _,(_,x,y,_)=demo()
    assert not detect(x,y*0)
    assert not detect(x,np.ones_like(y))
    with pytest.raises(ValueError):
        detect(x*x,y)
    with pytest.raises(ValueError):
        detect(x,y,-1)
    with pytest.raises(ValueError):
        detect(x,y,polarity='none')


def test_scaling_and_numeric_export():
    raw=[demo()]
    o=dict(mode='autopeak',basis='raw',ref=dict(kind='total',offset=.61),
           area='.2',peakShape='gaussian')
    result=prepare(raw,o)
    m=result[1].metrics[0][1]
    assert m['Ep / V']==pytest.approx(.9)
    assert m['原始 Ep / V']==pytest.approx(.29)
    assert m['净峰高 / mA cm⁻²']==pytest.approx(5000*m['ip / A'])
    assert m['电量 / C']==pytest.approx(10*m['面积 / (V A)'])
    assert m['半高宽 / V']==pytest.approx(.058)
    json.dumps(frame(result,o),allow_nan=False)
    wb=load_workbook(io.BytesIO(book(result,raw,o)))
    sheet=list(wb['自动寻峰'].values)
    assert sheet[1][sheet[0].index('ip / A')]==pytest.approx(m['ip / A'])
    assert wb['原始1']['A293'].value==pytest.approx(.29)


def test_snapshot_recalculates(tmp_path,monkeypatch):
    monkeypatch.setattr(sessions,'home',lambda:tmp_path)
    a=Api()
    a._add([demo()])
    opts=dict(mode='autopeak',searchWidth='.4',peakSign='down',basis='rhe')
    p=dict(ids=[0],o=opts)
    old=a._dispatch('preview',p)[5]['metrics']
    assert len(old)==1
    name=a._dispatch('snapshot',p)
    a._dispatch('clear',None)
    (_,ids),o,_=a._dispatch('restore',name)
    assert a._dispatch('preview',dict(ids=ids,o=o))[5]['metrics']==old


def test_original_text_example_if_available():
    path=Path.home()/'Desktop/chi660/chi660e/cv1.bin'
    if not path.exists():
        pytest.skip('Local manufacturer example is optional')
    rows=prepare(bundle(path),dict(mode='autopeak',basis='rhe'))[1]
    # Text printed by CHI File Conversion for the original cv1 example.
    assert [(f"{m['Ep / V']:.3f}",f"{m['ip / A']*1e6:.3f}",f"{m['电量 / C']*1e6:.3f}")
            for _,m in rows.metrics]==[('0.191','6.274','2.035'),('0.257','-5.910','-1.984')]
