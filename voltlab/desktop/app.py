from pathlib import Path
from copy import deepcopy
import base64
import io
import numpy as np
import json
import threading

import webview
import matplotlib
matplotlib.use('Agg')
from openpyxl import Workbook
from voltlab.analysis.core import process
from voltlab.formats.dataio import bundle
from voltlab.acquisition.usb_info import port_report
from voltlab.acquisition.link660 import candidates, probe
from voltlab.experiments.methods import GROUPS, METHODS, FIELDS, CODES, OPTIONS, LABELS
from voltlab.experiments.station import reference, program, validate, rebase, upgrade_plan

from voltlab.reporting.paper import chart,get_bounds,scale_current
from voltlab.workflow import sessions
from voltlab.reporting import appearance
from voltlab.reporting import panels
from voltlab.analysis.peaks import manual as manual_studio
from voltlab.workflow import worklist
from voltlab.analysis.impedance import studio as eis_studio
from voltlab.analysis.quantitation import studio as quant_studio
from voltlab.analysis import corrosion
from voltlab.analysis.peaks import plots as graph_studio
from voltlab.analysis import convention
from voltlab.analysis.simulation import studio as cv_studio
from voltlab.experiments.macro_import import parse_macro
from voltlab.experiments.thresholds import check_limit,differences
from voltlab.reporting.datagrid import choose,columns,delimited,literal,page,table_of
from voltlab.analysis.measure import measure,automatic
from voltlab.analysis.processing import derive,transform,NAMES

lock=threading.Lock()


def select_destination(name):
    paths=webview.windows[0].create_file_dialog(webview.FileDialog.SAVE,save_filename=name)
    if not paths:
        return None
    path=Path(paths if isinstance(paths,str) else paths[0])
    ext=Path(name).suffix
    if path.suffix.lower()!=ext:
        path=Path(str(path)+ext)
    return path


def save_as(name,content):
    path=select_destination(name)
    if path is None:
        return '已取消'
    with path.open('xb') as fp:
        fp.write(content)
    return '已保存到 '+str(path)


def book(result,items,o):
    labels,rows,notes=result
    wb=Workbook(write_only=True)
    summary=wb.create_sheet('分析记录')
    from openpyxl.cell import WriteOnlyCell
    params=json.dumps(o,ensure_ascii=False)
    for i in range(0,len(params),15000):
        chunk=WriteOnlyCell(summary,value=params[i:i+15000])
        chunk.data_type='s'
        summary.append(['参数' if not i else '续',chunk])
    for msg in notes:
        summary.append(["'"+str(msg) if str(msg).startswith(('=','+','-','@')) else msg])
    if any(getattr(n,'metadata',None) for n,_ in items):
        meta=wb.create_sheet('采集条件')
        meta.freeze_panes='B2'
        for col,width in zip('ABC',[32,28,74]):
            meta.column_dimensions[col].width=width
        meta.append(['文件','项目','原始设置或来源'])
        for n,_ in items:
            for title,value in (getattr(n,'metadata',None) or {}).items():
                meta.append([literal(str(n)),literal(title),literal(value)])
    if o.get('recipe'):
        steps=wb.create_sheet('处理步骤')
        steps.column_dimensions['B'].width=24
        steps.column_dimensions['C'].width=85
        steps.append(['顺序','操作','参数 · 原始单位'])
        for i,p in enumerate(o['recipe'],1):
            steps.append([i,NAMES[p['op']],json.dumps(p,ensure_ascii=False)])

    if hasattr(rows,'cv'):
        cv_studio.spreadsheet(wb,rows)
    if hasattr(rows,'corrosion'):
        corrosion.spreadsheet(wb,rows)
    if hasattr(rows,'entries'):
        quant_studio.spreadsheet(wb,result)
    if hasattr(rows,'spectra'):
        eis_studio.spreadsheet(wb,rows)
    if hasattr(rows,'special'):
        detail=wb.create_sheet('特征图逐点')
        detail.freeze_panes='A2'
        detail.append([*labels,'拟合值','残差'])
        for point in rows.points:
            detail.append(point)
        if rows.native_line:
            detail.append(['以下为偏移与显示缩放前的系数，单位见下一行'])
            detail.append(['斜率','截距','Pearson r',rows.special['nativeUnit']])
            detail.append(list(rows.native_line))
    if getattr(rows,'metrics',None):
        sheet=wb.create_sheet('特征图' if hasattr(rows,'special') else '手动画线' if hasattr(rows,'hand') else '自动寻峰' if hasattr(rows,'peaks') else '区间测量')
        sheet.freeze_panes='B2'
        keys=list(dict.fromkeys(k for _,stats in rows.metrics for k in stats))
        from openpyxl.utils import get_column_letter
        for index in range(1,len(keys)+2):
            sheet.column_dimensions[get_column_letter(index)].width=28 if index==1 else 22
        sheet.append(['文件']+keys)
        for name,stats in rows.metrics:
            sheet.append(["'"+name]+[stats.get(k) for k in keys])
        if rows.fit:
            sheet.append(['X',labels[0],'Y',labels[1]])
            sheet.append(['斜率','截距','R²'])
            sheet.append(list(rows.fit))
    for group,data in [('结果',rows),('原始',[(name,x,y,f) for name,(k,x,y,f) in items])]:
        for i,(name,x,y,f) in enumerate(data,1):
            ws=wb.create_sheet(group+str(i))
            ws.append(['文件',"'"+name]+(['文件扫速 / mV/s',name.scan] if getattr(name,'scan',None) else []))
            headers,arrays=columns(name,x,y,f,kind=items[i-1][1][0] if group=='原始' else None,labels=labels)
            ws.append([literal(key) for key in headers])
            for row in zip(*arrays):
                ws.append(list(row))
    buf=io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def waveform(row):
    d=program(row)
    class PlanRows(list):
        pass
    rows=PlanRows([('plan',d.pop('x'),d.pop('y'),None)])
    rows.gaps=d.pop('gaps')
    rows.windows=d.pop('windows')
    data=((d['unit'],d['axis']),rows,[])
    d['geometry']={}
    d['img']=base64.b64encode(chart(data,'svg',row.get('paper'),geometry=d['geometry'])).decode()
    return d


def portion(items,percent):
    out=[]
    for name,(k,x,y,f) in items:
        n=max(2,len(x)*percent//100)
        out.append((name,(k,x[:n],y[:n],None if f is None else f[:n])))
    return out


def raw_view(o):
    return dict(o,mode='raw',recipe=[],cycle='',scan='',r='',limit=100,
                paper={k:v for k,v in o.get('paper',{}).items() if k in ('unit','chargeUnit','layout','theme')})


class Prepared(tuple):
    def __new__(cls,result,checks):
        labels,rows,notes=result
        value=super().__new__(cls,(labels,rows,[*notes,*checks]))
        value.checks=checks
        return value


def prepare(items,o,preview=False):
    if not items:
        raise ValueError('请选择曲线')
    if items[0][1][0] in ('E','V','ZE') and 'basis' in o:
        o['shift']=str(reference(o['ref'])) if o['basis']=='raw' else '0'
    plan=o.get('conditionsFrom')
    events=[(name,check_limit(name,d,plan),differences(name,plan)) for name,d in items]
    checks=[]
    for (name,_),(_,event,diff) in zip(items,events,strict=True):
        info=getattr(name,'metadata',None) or {}
        if info.get('核验范围'):
            checks.append(str(name)+' · '+info['核验范围'])
        if diff:
            checks.append(str(name)+'  ·  条件差异 · '+' · '.join(diff))
        if event:
            checks.append('离线试算 · '+str(name)+'  ·  '+event['text'])
    return Prepared(analyze(items,o,preview),checks)


def analyze(items,o,preview):
    if o.get('recipe'):
        items=derive(items,o)
    if items[0][1][0]=='E' and (o.get('mode') in ('autopeak','special') or (o.get('r') and o.get('mode','raw') in ('raw','window','tafel'))):
        o['currentRule']=convention.describe(items,o)
    else:
        o.pop('currentRule',None)
    if o.get('mode')=='cvmodel':
        return cv_studio.calculate(items,o)
    if o.get('mode')=='special':
        return graph_studio.calculate(items,o)
    if o.get('mode')=='corrosion':
        return corrosion.calculate(items,o)
    if o.get('mode')=='report':
        return quant_studio.calculate(items,o)
    if o.get('mode')=='circuit':
        return eis_studio.evaluate(items,o['circuit'],preview)
    if o.get('mode')=='transform':
        return transform(items,o)
    if o.get('mode')=='autopeak':
        return automatic(items,o)
    if o.get('mode')=='manual':
        return manual_studio.calculate(items,o,preview)
    if o.get('mode')=='window':
        return measure(items,o,preview)
    return scale_current(process(items,o),o.setdefault('paper',{}))


def frame(result,o,bounds=None):
    geom=dict(currentRule=o.get('currentRule',''),checks=getattr(result,'checks',[]))
    if hasattr(result[1],'cv'):
        geom['cvmodel']=result[1].summary
    if hasattr(result[1],'special'):
        geom['special']=result[1].special
    if hasattr(result[1],'corrosion'):
        geom['corrosion']=result[1].corrosion
    if hasattr(result[1],'entries'):
        geom.update(report=result[1].entries)
    if hasattr(result[1],'spectra'):
        geom.update(circuits=result[1].details,fitted=result[1].fitted,styles=result[1].styles)
    if hasattr(result[1],'hand'):
        geom.update(hand=result[1].hand)
    if hasattr(result[1],'metrics'):
        geom['metrics']=[{key:(float(value) if isinstance(value,np.number) else value)
                          for key,value in stats.items()} for _,stats in result[1].metrics]
    return [base64.b64encode(chart(result,'svg',o.get('paper'),bounds,geom)).decode(),
            result[2][:-len(geom['checks'])] if geom['checks'] else result[2],[row[0] for row in result[1]],
            [[float(row[1][-1]),float(row[2][-1])] for row in result[1]],result[0],geom]


class Api:
    def __init__(self):
        self._items=[]
        self._batch=worklist.Workspace()
        self._examples=None
        self._session=None
        self._imported_macro=None
        self._eis=eis_studio.Workspace()
        self._cv=cv_studio.Workspace()
        self._chart=None
        self._watch=None


    def _list(self):
        return [(name,d[0],len(d[1]),getattr(name,'scan',None),getattr(name,'technique',None)) for name,d in self._items]

    def _add(self,items):
        n=len(self._items)
        self._items.extend(items)
        return [self._list(),list(range(n,len(self._items)))]

    def call(self,cmd,p):
        with lock:
            try:
                return dict(ok=True,value=self._dispatch(cmd,p))
            except FileExistsError:
                return dict(ok=False,error='已有同名文件，请另取名称，原件已保留')
            except Exception as e:
                return dict(ok=False,error=str(e) or type(e).__name__)

    def _dispatch(self,cmd,p):
        if cmd=='panels':
            return panels.dispatch(p,self._items,prepare,save_as)
        if cmd=='plotClipboard':
            return appearance.clipboard(p)
        if cmd in ('readPlotStyle','savePlotStyle'):
            return appearance.profile(cmd,p)
        if cmd.startswith('batch'):
            return self._batch.dispatch(cmd,p,self,prepare,get_bounds,save_as)
        if cmd.startswith('quant'):
            return quant_studio.dispatch(cmd,p,self,frame,save_as)
        if cmd.startswith('cv'):
            return self._cv.call(cmd,p,self,frame,save_as,book)
        if cmd.startswith('eis'):
            return self._eis.call(cmd,p,self,frame,save_as)
        if cmd=='point':
            if self._chart is None:
                return None
            rows,geom=self._chart
            best=None
            dx=np.log10(geom['x']) if geom['log'] else geom['x']
            dy=geom['y']
            for n,(name,x,y,f) in enumerate(rows,1):
                u=((np.log10(x) if geom['log'] else x)-dx[0])/(dx[1]-dx[0])
                v=(y-dy[0])/(dy[1]-dy[0])
                dist=((u-p['x'])*p['w'])**2+((v-p['y'])*p['h'])**2
                dist[(u<0)|(u>1)|(v<0)|(v>1)]=np.inf
                j=int(dist.argmin())
                if dist[j]<=24**2 and (best is None or dist[j]<best[0]):
                    best=[float(dist[j]),n,j+1,float(x[j]),float(y[j]),float(u[j]),float(v[j])]
            return best
        if cmd in ('dataTable','csv','tsv'):
            if p.get('live'):
                if not self._session:
                    raise ValueError('没有正在采集的记录')
                items,info=self._session.snapshot()
            else:
                items=[self._items[i] for i in p['ids']]
                limit=int(p['o'].get('limit') or 100)
                if not 1<=limit<=100:
                    raise ValueError('回放范围超出限制')
                if limit<100:
                    items=portion(items,limit)
            if not items:
                raise ValueError('尚无可用数据')
            result=prepare(items,p['o'],preview=True) if p.get('derived') else None
            tables=table_of(items,result)
            index=int(p.get('index',0))
            if cmd=='dataTable':
                return page(tables,index,int(p.get('start',0)),int(p.get('size',100)))
            label=('结果' if result else '原始')+'-'+str(index+1)
            if p.get('live') or int(p['o'].get('limit') or 100)<100:
                label+='-片段'
            return save_as('VoltLab-'+label+'.'+cmd,delimited(choose(tables,index),'\t' if cmd=='tsv' else ','))
        if cmd=='metadata':
            return [getattr(self._items[i][0],'metadata',None) or {} for i in p]
        if cmd=='examples':
            if self._examples is not None:
                return self._list(),self._examples
            root=Path.home()/'Desktop/chi660/chi660e'
            files=[root/f'cv{i}.bin' for i in (4,5,6)]
            if all(f.is_file() for f in files):
                samples=[entry for f in files for entry in bundle(f)]
            else:
                samples=[]
                for speed in (20,50,100):
                    cfg=cv_studio.preset('E')
                    cfg.update(name=f'{speed} mV/s',rate=speed/1000)
                    samples.append(cv_studio.trace(cv_studio.simulate(cfg)))
            rows,self._examples=self._add(samples)
            return rows,self._examples
        if cmd=='recordings':
            records=[]
            for path in sorted(sessions.home().glob('*.vlt'),reverse=True):
                try:
                    records.append(sessions.describe(path))
                except Exception:
                    records.append(dict(file=path.name,state='unavailable'))
            return records
        if cmd=='exportRecord':
            if int(p['o'].get('limit') or 100)!=100:
                raise ValueError('请先回到 100% 再导出')
            items=[self._items[i] for i in p['ids']]
            prepare(items,p['o'])
            path=select_destination('VoltLab.vlt')
            if path is None:
                return '已取消'
            if path.exists():
                raise FileExistsError
            run=sessions.Session(items,p['o'],1,folder=path.parent,destination=path)
            run.save_analysis()
            return '已保存到 '+str(path)
        if cmd=='snapshot':
            if int(p['o'].get('limit') or 100)!=100:
                raise ValueError('请先回到 100% 再保存分析')
            items=[self._items[i] for i in p['ids']]
            prepare(items,p['o'])
            return sessions.Session(items,p['o'],1).save_analysis()
        if cmd in ('restore','timeline','importRecord'):
            if cmd=='importRecord':
                selected=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,file_types=('VoltLab 记录 (*.vlt)',))
                if not selected:
                    return
                path=Path(selected[0])
                options={}
            else:
                options=p if isinstance(p,dict) else {'file':p}
                path=sessions.home()/Path(options['file']).name
            if path.suffix.lower()!='.vlt' or not path.is_file():
                raise ValueError('找不到实验记录')
            if cmd=='timeline':
                return sessions.timeline(path)
            items,o,state=sessions.load(path,options.get('revision'),options.get('cut',False))
            if state!='complete':
                try:
                    prepare(items,deepcopy(o),preview=True)
                except (ValueError,ArithmeticError):
                    o=raw_view(o)
            return self._add(items),o,state
        if cmd=='begin':
            if self._session and self._session.thread.is_alive():
                raise ValueError('已有回放')
            items=[self._items[i] for i in p['ids']]
            o=deepcopy(p['o'])
            o['limit']=100
            result=prepare(items,o,preview=True)
            self._bounds=get_bounds(result,o.get("paper"))
            self._session=sessions.Session(items,o,float(p['seconds']))
            self._session.start()
            return self._session.path.name
        if cmd in ('configureLive','pin'):
            run=self._session
            if not run:
                raise ValueError('没有正在进行的回放')
            if cmd=='pin':
                note=str(p.get('note','')).strip()
                return run.change(run.settings,note or '数据标记')
            # Validate against the full source before changing the replay.
            # Only the committed prefix is drawn by poll.
            o=deepcopy(p['o'])
            if run is self._batch.run:
                for k in ('sample','batch','conditionsFrom'):
                    if k in run.settings:
                        o[k]=deepcopy(run.settings[k])
            o['limit']=100
            result=prepare(run.items,o,preview=True)
            bounds=get_bounds(result,o.get('paper'))
            seq=run.change(o)
            self._bounds=bounds
            return dict(revision=seq,shift=o.get('shift'))
        if cmd in ('poll','pause','end'):
            run=self._session
            if not run:
                raise ValueError('没有正在进行的回放')
            if cmd=='pause':
                if p:
                    run.paused.set()
                else:
                    run.paused.clear()
                return
            if cmd=='end':
                run.close()
            items,info=run.snapshot()
            info['record']=run.path.name
            known=p if isinstance(p,dict) else dict(points=p,revision=0)
            changed=info['points']!=known.get('points') or info['revision']!=known.get('revision')
            if items and changed and cmd=='poll':
                o=deepcopy(run.settings)
                try:
                    result=prepare(items,o,preview=True)
                    info['frame']=frame(result,o,self._bounds)
                    self._chart=(result[1],info['frame'][-1])
                except (ValueError,ArithmeticError,IndexError,np.linalg.LinAlgError) as e:
                    info['waiting']=str(e)
                    base=raw_view(o)
                    fallback=prepare(items,base)
                    info['raw']=frame(fallback,base)
                    self._chart=(fallback[1],info['raw'][-1])
            return info
        if cmd in ('checkRecipe','baselinePreview'):
            items=[self._items[i] for i in p['ids']]
            o=dict(p['o'],mode='raw',r='',cycle='',scan=p['o'].get('scan',''))
            if not items:
                raise ValueError('请先选择原始信号')
            if items[0][1][0] in ('E','V','ZE'):
                o['shift']=str(reference(o['ref'])) if o.get('basis')=='raw' else '0'
            if cmd=='baselinePreview':
                from voltlab.reporting.baseline_preview import preview
                return preview(items,o,p)
            return len(derive(items,o))
        if cmd=='catalog':
            return [GROUPS,METHODS,FIELDS,CODES,OPTIONS,LABELS]
        if cmd=='rebase':
            return rebase(p['row'],p['target'])
        if cmd=='ports':
            return [port_report(),candidates()]
        if cmd=='probe':
            return probe(p)
        if cmd=='wave':
            return waveform(p)
        if cmd=='reference':
            return reference(p)
        if cmd=='queue':
            return validate(p)
        if cmd=='savequeue':
            validate(p)
            return save_as('VoltLab.json',json.dumps(p,ensure_ascii=False,indent=2).encode('utf8'))
        if cmd=='watch':
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
            if not paths:
                return None
            self._watch=Path(paths[0])
            self._known={f.name:(f.stat().st_mtime_ns,f.stat().st_size)
                         for f in self._watch.glob('*.bin') if f.is_file()}
            self._pending={}
            return self._watch.name
        if cmd=='stop':
            self._watch=None
            return
        if cmd=='tick':
            if self._watch is None:
                return None
            added=[]
            errors=[]
            if not self._watch.is_dir():
                raise ValueError('监测文件夹已断开')
            for f in sorted(self._watch.glob('*.bin'),key=lambda p:p.name):
                if not f.is_file():
                    continue
                stat=f.stat()
                stamp=(stat.st_mtime_ns,stat.st_size)
                if self._known.get(f.name)==stamp:
                    continue
                if self._pending.get(f.name)!=stamp:
                    self._pending[f.name]=stamp
                    continue
                try:
                    parsed=bundle(f)
                except OSError:
                    continue
                except ValueError as e:
                    errors.append(f.name+' · '+str(e))
                else:
                    added.append(len(self._items))
                    self._items.extend(parsed)
                self._known[f.name]=stamp
            if added or errors:
                return [self._list(),added,errors]
            return None
        if cmd=='receiveTest':
            from voltlab.acquisition.rx_capture import read,demo,pulse_demo,impedance_demo
            from voltlab.formats.dataio import TraceName
            if p not in ('truncated','whole','swv','imp'):
                raise ValueError('请指定自检类型')
            if p=='imp':
                raw,title=impedance_demo(),'IMP · 12 Ω + (180 Ω ∥ 80 µF)'
            elif p=='swv':
                raw,title=pulse_demo(),'SWV'
            else:
                raw,title=demo(p=='truncated'),'i-t'
            trace=read(io.BytesIO(raw),title+' 接收测试',TraceName)
            self._items.extend(trace)
            return [self._list(),[]]
        if cmd=='preferences':
            from voltlab.formats.recovery import read_preferences
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,
                                                       file_types=('CHI660E (*.cfg)',))
            if not paths:
                return None
            file=Path(paths[0])
            with file.open('rb') as stream:
                return [file.name,read_preferences(stream.read(520))]
        if cmd in ('open','retrieve'):
            kinds='CHI (*.txt;*.csv;*.bin;*.tmp;*.vlrx)' if cmd=='open' else 'CHI Retrieve (*.tmp)'
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,allow_multiple=True,file_types=(kinds,))
            errors=[]
            for path in paths or []:
                file=Path(path)
                try:
                    self._items.extend(bundle(file,noise=(p or {}).get('noise')) if cmd=='retrieve' else bundle(file))
                except Exception as e:
                    errors.append(file.name+' · '+str(e))
            return [self._list(),errors]
        if cmd=='clear':
            self._eis.stop()
            self._cv.stop()
            self._watch=None
            self._chart=None
            self._examples=None
            self._items.clear()
            return
        if cmd in ('preview','png','svg','pdf','xlsx'):
            items=[self._items[i] for i in p['ids']]
            limit=int(p['o'].get('limit') or 100)
            if not 1<=limit<=100:
                raise ValueError('回放范围超出限制')
            if limit<100:
                if cmd!='preview':
                    raise ValueError('仅允许全程数据导出')
                items=portion(items,limit)
            result=prepare(items,p['o'],preview=cmd=='preview')
            if cmd=='preview':
                out=frame(result,p['o'])
                self._chart=(result[1],out[-1])
                return out
            return save_as('VoltLab.'+cmd,book(result,items,p['o']) if cmd=='xlsx' else chart(result,cmd,p['o'].get('paper')))
        if cmd=='comparePlan':
            return [[str(self._items[i][0]),differences(self._items[i][0],p['row'])] for i in p['ids']]
        if cmd=='readMacro':
            if not p.get('template'):
                paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,
                                                           file_types=('CHI 宏 (*.mcr;*.txt)',))
                if not paths:
                    return
                source=Path(paths[0])
                if source.stat().st_size>3*1024*1024:
                    raise ValueError('请选择 MCR 或宏文本')
                self._imported_macro=(source.read_bytes(),source.name)
            if self._imported_macro is None:
                raise ValueError('请先打开宏')
            reference(p['ref'])
            return parse_macro(*self._imported_macro,p['ref'],p.get('area',''),p.get('template'))
        if cmd=='load':
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,file_types=('VoltLab (*.json)',))
            if paths:
                rows=json.loads(Path(paths[0]).read_text(encoding='utf-8-sig'))
                rows=[upgrade_plan(row) for row in rows]
                validate(rows)
                return rows
            return
        raise ValueError('未知请求')


def check_renderers():
    # Exercise dynamic backends inside the frozen executable without a GUI.
    from voltlab.acquisition.rx_capture import read,demo,pulse_demo,impedance_demo
    from voltlab.formats.dataio import TraceName
    if len(read(io.BytesIO(demo(True)),'check',TraceName)[0][1][1])!=750:
        raise RuntimeError('Partial packet')
    if len(read(io.BytesIO(pulse_demo()),'check',TraceName))!=3:
        raise RuntimeError('Pulse components')
    name,(kind,real,neg,f)=read(io.BytesIO(impedance_demo()),'check',TraceName)[0]
    expected=12+180/(1+2j*np.pi*f*180*8.e-5)
    if kind!='Z' or len(f)!=51 or not np.allclose(real-1j*neg,expected,rtol=3e-7):
        raise RuntimeError('Impedance windows')
    x=np.array([0.,.1,.2])
    items=[('sample',('E',x,x*.01,None))]
    o=dict(mode='raw',basis='raw',ref={'kind':'total','offset':'.4'})
    result=prepare(items,o)
    for fmt,marker in [('svg',b'<svg'),('png',b'PNG'),('pdf',b'%PDF')]:
        if marker not in chart(result,fmt)[:1024]:
            raise RuntimeError(fmt)
    items=[('peak',('E',x,np.array([0.,.001,0.]),None))]
    o=dict(mode='window',fromX=0,toX=.2)
    measured=prepare(items,o)
    if not measured[1].metrics or not frame(measured,{})[0]:
        raise RuntimeError('Peak measurement')
    xx=np.arange(600)*.001
    yy=-1e-5*np.exp(-((xx-.29)/.035)**2)
    auto=prepare([('test',('E',xx,yy,None))],dict(mode='autopeak',peakShape='gaussian'))
    if len(auto[1].metrics)!=1 or not frame(auto,{})[0]:
        raise RuntimeError('Auto peak')
    cy=1e-7*(10**((xx-.3)*8)-10**((.3-xx)*7))
    special=prepare([('test',('E',xx,cy,None))],dict(mode='special',graphKind='rp',graphWidth=80))
    if not frame(special,{})[-1]['special']['resistance']:
        raise RuntimeError('Polarization resistance')
    corr=prepare([('test',('E',xx,cy,None))],dict(mode='corrosion',corrStyle='fit'))
    if not frame(corr,{})[-1]['corrosion'][0]['icorr']:
        raise RuntimeError('Corrosion fit')
    model=cv_studio.preset('E')
    cv=cv_studio.evaluate(dict(settings=model),[])
    if not frame(cv_studio.graph(cv,dict(view='profile'),.1),{})[0]:
        raise RuntimeError('CV model')
    sheet=quant_studio.compute(dict(method='addition',rule='chi21',
                             rows=[dict(x=i,y=i+2) for i in range(4)]))
    if abs(sheet[1].stats['value']-2)>1e-5 or not frame(sheet,{})[0]:
        raise RuntimeError('Standard addition')
    circuit=eis_studio.impedance.preset('rqw')
    simulated=eis_studio.simulate(circuit,{})
    fit=eis_studio.solve(simulated,dict(model=circuit),None,None)
    fitted=eis_studio.evaluate([simulated],fit)
    if not fitted[1].fitted or not frame(fitted,{})[0]:
        raise RuntimeError('Impedance circuit')
    if not book(measured,items,o).startswith(b'PK'):
        raise RuntimeError('Excel')
