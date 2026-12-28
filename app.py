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
from dataio import read
from plans import compile_plan, encode_mcr
from usb_info import port_report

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
        ax.set(xlabel=labels[0],ylabel=labels[1])
        if len(rows)>1:
            add_legend(ax)
        finish_axes(ax)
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
            ws.append(['文件',"'"+name])
            headers=labels if group=='结果' else {'E':['E/V','I/A'],'t':['t/s','I/A'],'Z':['Re/Ω','-Im/Ω'],'Q':['t/s','Δf/Hz']}[items[0][1][0]]
            ws.append(list(headers)+(['f/Hz'] if f is not None else []))
            for row in zip(x,y,*([f] if f is not None else [])):
                ws.append(list(row))
    buf=io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class Api:
    def __init__(self):
        self._items=[]

    def call(self,cmd,p):
        with lock:
            try:
                return dict(ok=True,value=self._dispatch(cmd,p))
            except FileExistsError:
                return dict(ok=False,error='已有同名文件，请另取名称，原件已保留')
            except Exception as e:
                return dict(ok=False,error=str(e) or type(e).__name__)

    def _dispatch(self,cmd,p):
        if cmd=='ports':
            return port_report()
        if cmd=='open':
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,allow_multiple=True,file_types=('CHI (*.txt;*.csv;*.bin)',))
            errors=[]
            for path in paths or []:
                file=Path(path)
                try:
                    self._items.append((file.name,read(file)))
                except Exception as e:
                    errors.append(file.name+' · '+str(e))
            return [[(n,d[0],len(d[1])) for n,d in self._items],errors]
        if cmd=='clear':
            self._items.clear()
            return
        if cmd in ('preview','png','pdf','xlsx'):
            items=[self._items[i] for i in p['ids']]
            result=process(items,p['o'])
            if cmd=='preview':
                return [base64.b64encode(chart(result,'svg')).decode(),result[2],[row[0] for row in result[1]]]
            return save_as('VoltLab.'+cmd,book(result,items,p['o']) if cmd=='xlsx' else chart(result,cmd))
        if cmd=='load':
            paths=webview.windows[0].create_file_dialog(webview.FileDialog.OPEN,file_types=('VoltLab (*.json)',))
            if paths:
                rows=json.loads(Path(paths[0]).read_text(encoding='utf-8-sig'))
                compile_plan(rows)
                return rows
            return
        if cmd in ('plan','json','params','batch'):
            text=compile_plan(p,cmd in ('plan','batch'))
            if cmd=='plan':
                return text
            if cmd=='json':
                return save_as('plan.json',json.dumps(p,ensure_ascii=False,indent=2).encode())
            return save_as(cmd+'.mcr',encode_mcr(text))
        raise ValueError('未知请求')


if __name__=='__main__':
    webview.create_window('VoltLab  ·  CHI660E',str(ROOT/'index.html'),js_api=Api(),
                          width=1300,height=850,min_size=(990,700))
    webview.start(gui='edgechromium')
