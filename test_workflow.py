import sqlite3

import numpy as np
import pytest

from app import Api,prepare
from dataio import TraceName
import sessions
from station import validate


def test_analysis_snapshot_roundtrip(tmp_path,monkeypatch):
    monkeypatch.setattr(sessions,'home',lambda:tmp_path)
    api=Api()
    n=TraceName('one.bin')
    n.technique='CV'
    n.scan=20
    x=np.array([.1,.2,.3,.2,.1])
    api._add([(n,('E',x,x*.0001,None))])
    o=dict(ref=dict(kind='total',offset='.6'),basis='raw',mode='raw',
           area='2',r='100',paper={'layout':'single'},conditionsFrom={'name':'plan1'})
    p=dict(ids=[0],o=o)
    before=prepare(api._items,o)[1][0]
    name=api._dispatch('snapshot',p)
    info=api._dispatch('recordings',None)[0]
    assert (info['plan'],info['source'],info['state'])==('plan1','analysis','complete')
    api._dispatch('clear',None)
    (data,ids),opts,state=api._dispatch('restore',name)
    assert data[0][3:]==(20,'CV') and ids==[0]
    assert opts==o and state=='complete'
    after=prepare(api._items,opts)[1][0]
    for i in [1,2]:
        np.testing.assert_array_equal(before[i],after[i])
    np.testing.assert_array_equal(api._items[0][1][1],x)
    o['limit']=80
    with pytest.raises(ValueError):
        api._dispatch('snapshot',p)


def test_spectrum_damaged_chunk(tmp_path):
    t=np.arange(1.,8.)
    run=sessions.Session([('imp',('Z',t,t,t))],{},1,tmp_path)
    run.save_analysis()
    with sqlite3.connect(run.path) as db:
        db.execute('update chunks set pos=1')
    db.close()
    with pytest.raises(ValueError,match='不连续'):
        sessions.load(run.path)


def test_saved_legacy_record(tmp_path):
    t=np.arange(1.,8.)
    run=sessions.Session([('test',('t',t,t,None))],{},1,tmp_path)
    run.save_analysis()
    with sqlite3.connect(run.path) as db:
        db.execute('update run set meta=?',('[["test",null,"t",7,2]]',))
    db.close()
    result,_,_=sessions.load(run.path)
    assert result[0][0].technique is None


def test_unknown_or_corrupt_history(tmp_path,monkeypatch):
    monkeypatch.setattr(sessions,'home',lambda:tmp_path)
    (tmp_path/'bad.vlt').write_bytes(b'not a database')
    assert Api()._dispatch('recordings',None)[0]['state']=='unavailable'


def test_forbid_cv_tools_on_pulse_data():
    n=TraceName('dpv.bin')
    n.technique='DPV'
    t=np.array([.1,.2,.3])
    for o in [dict(cycle='1'),dict(mode='cap'),dict(mode='tafel')]:
        with pytest.raises(ValueError):
            prepare([(n,('E',t,t,None))],o)


def test_no_disconnected_tafel_fit():
    x=np.array([0.,.1,.3,.12,.17])
    with pytest.raises(ValueError,match='多段'):
        prepare([('sample',('E',x,1+x,None))],
                dict(area='1',mode='tafel',low='0',high='.2',eq='0'))


def test_area_in_plan():
    with pytest.raises(ValueError,match='面积'):
        validate([dict(fields={},area='0',name='a')])
