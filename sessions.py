"""Append-only experiment records. The producer never waits for the UI to render."""
from datetime import datetime
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import threading
import time
import uuid
import numpy as np
from dataio import TraceName


def home():
    return Path(os.environ['LOCALAPPDATA']) / 'VoltLab' / 'Sessions'


def load(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        state,settings,meta=db.execute('select state,settings,meta from run').fetchone()
        settings=json.loads(settings)
        result=[]
        for i,(label,rate,k,n,cols,*extra) in enumerate(json.loads(meta)):
            name=TraceName(label)
            name.scan=rate
            name.technique=extra[0] if extra else None
            name.metadata=extra[1] if len(extra)>1 and isinstance(extra[1],dict) else None
            labels=extra[2] if len(extra)>2 else []
            primary=3 if k=='Z' else 2
            if (not isinstance(labels,list) or len(labels)>128 or not all(isinstance(v,str) for v in labels)
                    or len(labels)!=len(set(labels)) or cols!=primary+len(labels) or not isinstance(n,int) or n<2):
                raise ValueError('记录通道或长度异常')
            buf=bytearray()
            for at,raw in db.execute('select pos,raw from chunks where series=? order by pos',(i,)):
                if at*cols*8!=len(buf):
                    raise ValueError('数据不连续')
                buf.extend(raw)
            if len(buf)<16*cols:
                raise ValueError('记录尚不足两个点')
            arr=np.frombuffer(buf,dtype='<f8').reshape(-1,cols)
            if not np.isfinite(arr).all():
                raise ValueError('记录包含非有限数值')
            if len(arr)>n or (state=='complete' and len(arr)!=n):
                raise ValueError('记录长度与清单不匹配')
            name.source={key:arr[:,j] for j,key in enumerate(labels,primary)}
            result.append((name,(k,arr[:,0],arr[:,1],arr[:,2] if k=='Z' else None)))
    return result,settings,state


def describe(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        source,state,settings,meta=db.execute('select * from run').fetchone()
        o=json.loads(settings)
        rows=json.loads(meta)
        return dict(file=path.name,source=source,state=state,first=rows[0][0],
                    count=len(rows),mode=o.get('mode','raw'),plan=(o.get('conditionsFrom') or {}).get('name',''))


class Session:
    def __init__(self,items,settings,seconds,folder=None):
        if not items or len({d[0] for _,d in items})!=1 or not 1<=seconds<=600:
            raise ValueError('请选择同类曲线')
        self.items=items
        folder=folder or home()
        folder.mkdir(exist_ok=True,parents=True)
        self.path=folder/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]+'.vlt')
        self.lock=threading.Lock()
        self.stop=threading.Event()
        self.paused=threading.Event()
        self.counts=[0]*len(items)
        self.total=sum(len(d[1]) for _,d in items)
        self.state='running'
        self.error=''
        self.settings=settings
        self.seconds=seconds
        self.thread=threading.Thread(target=self._work,daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join()

    def _commit(self,db,counts):
        with db:
            for i,((name,(_,x,y,f)),at,end) in enumerate(zip(self.items,self.counts,counts)):
                if end<=at:
                    continue
                cols=[x[at:end],y[at:end]]
                if f is not None:
                    cols.append(f[at:end])
                cols.extend(v[at:end] for v in (getattr(name,'source',None) or {}).values())
                raw=np.column_stack(cols).astype('<f8',copy=False).tobytes()
                db.execute('insert into chunks values (?,?,?)',(i,at,raw))
        with self.lock:
            self.counts=counts

    def save_analysis(self):
        self._work(instant=True)
        if self.state!='complete':
            raise IOError(self.error or '保存不完整')
        return self.path.name

    def _work(self,instant=False):
        db=None
        try:
            db=sqlite3.connect(self.path)
            db.execute('pragma synchronous=FULL')
            db.execute('create table run(source,state,settings,meta)')
            db.execute('create table chunks(series integer,pos integer,raw blob,primary key(series,pos))')
            meta=[]
            for n,(k,x,y,f) in self.items:
                extra=getattr(n,'source',None) or {}
                cols=(2 if f is None else 3)+len(extra)
                if len(extra)>128 or any(len(v)!=len(x) for v in extra.values()):
                    raise ValueError('原表附列数量或长度异常')
                meta.append((str(n),getattr(n,'scan',None),k,len(x),cols,getattr(n,'technique',None),
                             getattr(n,'metadata',None),list(extra)))
            db.execute('insert into run values(?,?,?,?)',('analysis' if instant else 'replay','incomplete',json.dumps(self.settings),json.dumps(meta)))
            db.commit()
            elapsed=0
            last=time.monotonic()
            while not self.stop.is_set():
                now=time.monotonic()
                if not self.paused.is_set():
                    elapsed+=now-last
                    ratio=1 if instant else min(1,elapsed/self.seconds)
                    self._commit(db,[max(2,int(m[3]*ratio)) for m in meta])
                    if ratio==1:
                        break
                last=now
                self.stop.wait(.10)
            state='complete' if sum(self.counts)==self.total else 'stopped'
            with db:
                db.execute('update run set state=?',(state,))
            self.state=state
        except Exception as exc:
            self.error=str(exc)
            self.state='error'
        finally:
            if db is not None:
                db.close()

    def snapshot(self):
        with self.lock:
            result=[]
            for (name,(k,x,y,f)),n in zip(self.items,self.counts):
                if n>=2:
                    result.append((name,(k,x[:n],y[:n],None if f is None else f[:n])))
            return result,dict(state=self.state,points=sum(self.counts),total=self.total,
                               file=str(self.path),error=self.error)
