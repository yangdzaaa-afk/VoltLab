from pathlib import Path
import base64
import io
import json
import sys
import threading

import webview
import matplotlib
matplotlib.use('Agg')
from matplotlib.figure import Figure
from openpyxl import Workbook
from analysis_core import process
from dataio import bundle
from plans import compile_plan, encode_mcr
from usb_info import port_report
from link660 import candidates, probe
from methods import GROUPS, METHODS, FIELDS, CODES
from station import reference, program, validate

sys.path.insert(0,str(Path.home()/'.codex/chart-presets'))
from matplotlib_style import chart_style,finish_axes,curve_colors,add_legend

ROOT=Path(__file__).resolve().parent
lock=threading.Lock()


def save_as(name,content):
    paths=webview.windows[0].create_file_dialog(webview.FileDialog.SAVE,save_filename=name)
    if not paths:
        return '已取消'
    path=Path(paths if isinstance(paths,str) else paths[0])
    ext=Path(name).suffix
    if path.suffix.lower()!=ext:
        path=Path(str(path)+ext)
    with path.open('xb') as fp:
        fp.write(content)
    return '已保存到 '+str(path)


def chart(result,ext):
    labels,rows,_=result
    buf=io.BytesIO()
    with chart_style(figsize_mm=(144,99)):
        fig=Figure(layout='constrained')
        ax=fig.subplots()
        for i,((name,x,y,f),color) in enumerate(zip(rows,curve_colors(len(rows)))):
            ax.plot(x,y,color=color,label=str(i+1),marker='o' if len(x)<25 else None)
        if labels[0]=='Frequency (Hz)':
            ax.set_xscale('log')
        ax.set(xlabel=labels[0],ylabel=labels[1])
        if len(rows)>1:
            add_legend(ax)
        finish_axes(ax)
        if labels[0]=='Frequency (Hz)':
            from matplotlib.ticker import LogLocator
            ax.xaxis.set_major_locator(LogLocator())
        fig.savefig(buf,format=ext,dpi=600 if ext=='png' else 160)
    return buf.getvalue()


def book(result,items,o):
    labels,rows,notes=result
    wb=Workbook(write_only=True)
    summary=wb.create_sheet('分析记录')
    summary.append(['参数',json.dumps(o,ensure_ascii=False)])
    for msg in notes:
        summary.append([msg])
    for group,data in [('结果',rows),('原始',[(name,x,y,f) for name,(k,x,y,f) in items])]:
        for i,(name,x,y,f) in enumerate(data,1):
            ws=wb.create_sheet(group+str(i))
            ws.append(['文件',"'"+name]+(['文件扫速 / mV/s',name.scan] if getattr(name,'scan',None) else []))
            headers=labels if group=='结果' else {'E':['E/V','I/A'],'t':['t/s','I/A'],'Z':['Re/Ω','-Im/Ω'],'Q':['t/s','Δf/Hz'],'C':['t/s','Q/C'],'V':['t/s','E/V'],'ZE':['E/V','Z/Ω'],'ZT':['t/s','Z/Ω'],'index':['Point','I/A']}[items[0][1][0]]
            ws.append(list(headers)+(['f/Hz'] if f is not None else []))
            for row in zip(x,y,*([f] if f is not None else [])):
                ws.append(list(row))
    buf=io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def waveform(row):
    d=program(row)
    with chart_style(figsize_mm=(176,82)):
        fig=Figure(layout='constrained')
        ax=fig.subplots()
        if row['tech']=='eis':
            ax.set_yscale('log')
        ax.plot(d.pop('x'),d.pop('y'),color=curve_colors(1)[0])
        ax.set(xlabel=d['unit'],ylabel=d['axis'])
        ax.margins(x=0,y=.12)
        finish_axes(ax)
        from matplotlib.ticker import MaxNLocator,LogLocator
        ax.xaxis.set_major_locator(MaxNLocator(6,integer=d['unit']!='Time (s)'))
        ax.yaxis.set_major_locator(LogLocator() if row['tech']=='eis' else MaxNLocator(5))
        buf=io.BytesIO()
        fig.savefig(buf,format='svg')
        d['img']=base64.b64encode(buf.getvalue()).decode()
    return d


class Api:
    def __init__(self):
        self._items=[]
        self._watch=None


    def call(self,cmd,p):
        with lock:
            try:
                return dict(ok=True,value=self._dispatch(cmd,p))
            except FileExistsError:
                return dict(ok=False,error='已有同名文件，请另取名称，原件已保留')
            except Exception as e:
                return dict(ok=False,error=str(e) or type(e).__name__)

    def _dispatch(self,cmd,p):
        if cmd=='catalog':
            return [GROUPS,METHODS,FIELDS,CODES]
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
                return [[(n,d[0],len(d[1])) for n,d in self._items],added,errors]
            return None
        if cmd=='open':
            self._watch=None
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,allow_multiple=True,file_types=('CHI (*.txt;*.csv;*.bin)',))
            errors=[]
            for path in paths or []:
                file=Path(path)
                try:
                    self._items.extend(bundle(file))
                except Exception as e:
                    errors.append(file.name+' · '+str(e))
            return [[(n,d[0],len(d[1])) for n,d in self._items],errors]
        if cmd=='clear':
            self._watch=None
            self._items.clear()
            return
        if cmd in ('preview','png','pdf','xlsx'):
            items=[self._items[i] for i in p['ids']]
            limit=int(p['o'].get('limit') or 100)
            if not 1<=limit<=100:
                raise ValueError('回放范围超出限制')
            if limit<100:
                if cmd!='preview':
                    raise ValueError('仅允许全程数据导出')
                def prefix(d):
                    k,x,y,f=d
                    n=max(2,len(x)*limit//100)
                    return (k,x[:n],y[:n],None if f is None else f[:n])
                items=[(name,prefix(d)) for name,d in items]
            if items and items[0][1][0] in ('E','V','ZE') and p['o'].get('basis')=='raw':
                p['o']['shift']=str(reference(p['o']['ref']))
            elif items and items[0][1][0] in ('E','V','ZE') and p['o'].get('basis')=='rhe':
                p['o']['shift']='0'
            result=process(items,p['o'])
            if cmd=='preview':
                return [base64.b64encode(chart(result,'svg')).decode(),result[2],[row[0] for row in result[1]],
                        [[float(row[1][-1]),float(row[2][-1])] for row in result[1]],result[0]]
            return save_as('VoltLab.'+cmd,book(result,items,p['o']) if cmd=='xlsx' else chart(result,cmd))
        if cmd=='load':
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,file_types=('VoltLab (*.json)',))
            if paths:
                rows=json.loads(Path(paths[0]).read_text(encoding='utf-8-sig'))
                validate(rows)
                return rows
            return
        if cmd in ('params','batch'):
            validate(p)
            raw=[]
            for row in p:
                data=program(row)
                vals={k:f'{v[1]:.8f}' for k,v in data['values'].items()}
                raw.append(dict(row['fields'],**vals,name=row['name'],tech=row['tech']))
            text=compile_plan(raw,cmd=='batch')
            return save_as(cmd+'.mcr',encode_mcr(text))
        raise ValueError('未知请求')


if __name__=='__main__':
    webview.create_window('VoltLab  ·  CHI660E',str(ROOT/'index.html'),js_api=Api(),
                          width=1300,height=850,min_size=(990,700))
    webview.start(gui='edgechromium')
