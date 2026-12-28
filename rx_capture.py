"""Bounded receive-only file transport for testing the numerical acquisition path.

VLRX/1 is an independent offline interchange file, NOT a device protocol.
The first frame is a UTF-8 descriptor. Each following frame carries contiguous
measurement bytes from one channel. Frames are length and CRC32 prefixed.
"""
from dataclasses import asdict
import hashlib
import io
import json
import struct
import zlib

import numpy as np

from adc import Channel,Receiver,single,sweep,timed

MAGIC=b'VLRX/1\n'
HEADER=struct.Struct('<II')
CAP=2*1024*1024
MAX_BLOCKS=300000
MAX_FILE=160*1024*1024


def pack(data):
    data=bytes(data)
    if not 1<=len(data)<=CAP:
        raise ValueError('接收测试块的长度无效')
    return HEADER.pack(len(data),zlib.crc32(data))+data


def header(spec,axis,origin):
    context={'channel':asdict(spec),'axis':axis,'origin':origin}
    return MAGIC+pack(json.dumps(context,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())


def _frame(stream,max_size):
    head=stream.read(HEADER.size)
    if not head:
        return None
    if len(head)!=HEADER.size:
        raise EOFError('记录块的头部不完整')
    size,checksum=HEADER.unpack(head)
    if not 0<size<=max_size:
        raise ValueError('接收测试块的长度异常')
    block=stream.read(size)
    if len(block)!=size:
        raise EOFError('记录块中途截断')
    if zlib.crc32(block)!=checksum:
        raise ValueError('记录块校验失败')
    return block


def coordinates(spec,axis):
    if type(axis) is not dict:
        raise ValueError('接收记录缺少坐标描述')
    if spec.method in ('CV','LSV'):
        if set(axis)!={'start','low','high','up'}:
            raise ValueError('请指定扫描起点、上下限和方向')
        return sweep(spec,**axis)
    if spec.method in ('SCV','TAFEL'):
        # Start each recorded linear run from its own resolved initial value.
        rows=axis.get('segments')
        if set(axis)!={'segments'} or type(rows) is not list or not 0<len(rows)<=10000:
            raise ValueError('需要已核实的扫描段列表')
        total=0
        for r in rows:
            if (type(r) is not list or len(r)!=3 or type(r[2]) is not int or r[2]<1
                    or any(type(v) not in (int,float) or not -100.<=v<=100. for v in r[:2])
                    or not r[1] or abs(r[0]+r[1]*(r[2]-1))>100):
                raise ValueError('扫描段需给出起点、有符号步长和点数')
            total+=r[2]
        if total!=spec.length:
            raise ValueError('扫描段点数之和与预期不符')
        def steps():
            for first,step,length in rows:
                val=single(first)
                inc=single(step)
                for j in range(length):
                    yield val
                    val=single(val+inc)
        return steps()
    if axis:
        raise ValueError('计时记录使用采样间隔')
    return timed(spec)


def _descriptor(stream):
    if stream.read(len(MAGIC))!=MAGIC:
        raise ValueError('未识别的离线接收记录，需 VLRX/1')
    try:
        header_=_frame(stream,65536)
        d=json.loads(header_.decode('utf-8')) if header_ else {}
        if type(d) is not dict or set(d)!={'axis','channel','origin'}:
            raise ValueError('离线接收记录的描述不完整')
        if d['origin'] not in ('synthetic','external'):
            raise ValueError('需标明是合成数据还是外部字节')
        spec=Channel(**d['channel'])
        return spec,d['axis'],d['origin']
    except (AttributeError,TypeError,EOFError,OverflowError,RecursionError,UnicodeError,json.JSONDecodeError):
        raise ValueError('无法读取离线接收记录的描述') from None


def read(stream,title,name_type):
    spec,axis,origin=_descriptor(stream)
    xs=coordinates(spec,axis)
    rec=Receiver(spec)
    h=hashlib.sha256()
    with_q=spec.method in ('CV','LSV','CA','i-t')
    cols=['ADC 计数','校准后 / V']
    if spec.method!='OCPT':
        cols+=['灵敏度 / (A V⁻¹)','溢出标志']
    if spec.mode==14:
        cols.append('量程码')
    if with_q:
        cols.append('接收累积电量 / C')
    # Split the exact original bytes into integers of <= 5 bytes. Each
    # has an exact roundtrip through numeric tables and VLT floating columns.
    groups=[(j,min(j+5,spec.size)) for j in range(0,spec.size,5)] if spec.size<=80 else []
    cols.extend(f'原码字节 {i+1}–{j} / LE' for i,j in groups)
    if spec.length*(len(cols)+2)>24_000_000:
        raise ValueError('接收记录超过当前一次导入的容量')
    blocks=0
    issue=''
    pieces=[]
    while True:
        try:
            block=_frame(stream,CAP)
        except (EOFError,ValueError) as exc:
            issue=str(exc)
            break
        if block is None:
            break
        blocks+=1
        if blocks>MAX_BLOCKS:
            raise ValueError('接收测试块过多')
        if rec.state=='payload':
            issue='预期点数之后还有记录块'
            break
        h.update(block)
        data=memoryview(bytes(rec.pending)+block)
        for start in range(0,len(block),65536):
            # Limit temporary Point objects even in a large transfer.
            if start and rec.state=='payload':
                issue='预期点数之后还有字节'
                break
            before=rec.count
            ps=rec.feed(block[start:start+65536])
            if ps:
                rows=np.empty((len(ps),2+len(cols)),dtype=float)
                for j,p in enumerate(ps):
                    row=[next(xs),p.value,p.adc,p.volts]
                    if spec.method!='OCPT':
                        row.extend((p.sensitivity,p.overflow))
                    if spec.mode==14:
                        row.append(p.code)
                    if with_q:
                        row.append(p.charge)
                    offset=j*spec.size
                    row.extend(int.from_bytes(data[offset+a:offset+b],'little') for a,b in groups)
                    rows[j]=row
                pieces.append(rows)
                data=data[(rec.count-before)*spec.size:]
            if rec.state in ('invalid','excess'):
                issue=rec.detail
                break
        if issue:
            break
    status=rec.close()
    if rec.count<2:
        raise ValueError('没有足够的完整可信点。'+(issue or rec.detail))
    a=np.vstack(pieces).T
    state='异常截断' if issue or status!='payload' else '收齐预期字节'
    origin_text='合成自检' if origin=='synthetic' else '外部字节 · 未验证'
    name=name_type(f'{title} · {origin_text}'+(' · 片段' if state=='异常截断' else ''))
    name.technique=spec.method
    name.scan=spec.rate*1000 if spec.rate else None
    name.source=dict(zip(cols,a[2:],strict=True))
    info={'格式':'VoltLab 接收记录 VLRX/1','来源':origin_text,'方法':spec.method,'接收状态':state,
          '设备结束':'没有设备确认','采样模式':spec.mode,'有效点数':rec.count,'计划点数':spec.length,
          '输入块数':blocks,'换算字节数':rec.offset,'每点字节数':spec.size,
          '每点读取次数':spec.reads,'累积除数':spec.divider,'ADC 满标度 / V':spec.full_scale,
          'ADC 零点 / V':spec.adc_zero,'ADC 增益':spec.adc_gain,'采样间隔 / s':spec.interval,
          '坐标来源':'按给定实验参数推算','完整输入块 SHA-256':h.hexdigest()}
    if not groups:
        info['原始字节']='每点超过 80 字节，原始内容请保留 VLRX 文件'
    if issue or status!='payload':
        info['恢复提示']=issue or rec.detail
    if spec.positive:
        info['电流方向']='氧化为正' if spec.positive=='anodic' else '还原为正'
        info['溢出点数']=rec.overflows
        info['溢出阈值 / V']=spec.overflow_at
    if name.scan:
        info['扫速 / mV s⁻¹']=name.scan
        info['电位间隔 / V']=spec.step
        info['起始电位 / V']=axis['start']
        info['上限电位 / V']=axis['high']
        info['下限电位 / V']=axis['low']
    if spec.mode==14:
        info['特殊量程分支']=int(spec.special_range)
    name.metadata=info
    k='V' if spec.method=='OCPT' else 't' if spec.method in ('CA','i-t') else 'E'
    return [(name,(k,a[0],a[1],None))]


def bundle(path,name_type):
    if path.stat().st_size>MAX_FILE:
        raise ValueError('接收记录文件过大')
    with path.open('rb') as fp:
        return read(fp,path.name,name_type)


def demo(interrupt=False):
    """Deterministic transfer exercising response splitting and an overflow."""
    spec=Channel(method='i-t',mode=2,length=1000,full_scale=10.,adc_zero=.001,adc_gain=1.002,
                 overflow_at=9.8,interval=.01,positive='cathodic',sensitivity=1.e-6)
    t=(np.arange(spec.length)+1)*spec.interval
    signal=1.35+4.2*np.exp(-.5*((t-2.65)/.24)**2)+3.3*np.exp(-.5*((t-6.65)/.47)**2)
    values=np.rint(((-signal*spec.adc_gain+spec.adc_zero)/spec.full_scale+1)*32768).astype('<u2')
    values[350]=65535
    data=values.tobytes()
    if interrupt:
        data=data[:1501]
    out=io.BytesIO()
    out.write(header(spec,{},'synthetic'))
    for i in range(0,len(data),57):
        out.write(pack(data[i:i+57]))
    return out.getvalue()
