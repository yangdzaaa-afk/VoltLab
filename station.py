"""Offline potential programs. No serial I/O. SI except where units are explicit."""
import math
from methods import METHODS
import numpy as np

# Metrohm 8.108.5083EN, appendix tables 1–2. mV versus SHE.
TABLES = {
    'ag3': (range(0,61,5), [224.2,220.9,217.4,214,210.5,207,203.4,199.8,196.1,192.3,188.4,184.4,180.3]),
    'ags': (range(0,61,5), [220.5,216.1,211.5,206.8,201.9,197,191.9,186.7,181.4,176.1,170.7,165.3,159.8]),
    'sce': ([0,10,15,20,25,30,35,40,50,60],[260.2,254.1,250.9,247.7,244.4,241.1,237.7,234.3,227.2,219.9])
}


def value(d,key,lo=-math.inf,hi=math.inf):
    try:
        v=float(d[key])
    except (KeyError,TypeError,ValueError):
        raise ValueError(f'请填写有效数值（{key}）') from None
    if not math.isfinite(v) or not lo<=v<=hi:
        raise ValueError(f'{key} 超出范围 {lo:g} 至 {hi:g}')
    return v


def reference(ref):
    kind=ref['kind']
    if kind=='total':
        return value(ref,'offset',-10,10)
    t=value(ref,'temp',0,60) if kind in TABLES else value(ref,'temp',-273.14,500)
    ph=value(ref,'ph',-5,20)
    if kind in TABLES:
        e=float(np.interp(t,*TABLES[kind]))/1000
    elif kind=='she':
        e=value(ref,'offset',-10,10)
    else:
        raise ValueError('未知参比类型')
    return e+math.log(10)*8.31446261815324*(273.15+t)*ph/96485.33212331


def program(row):
    """Build an ideal setpoint profile, never a synthetic measured response."""
    d=row['fields']
    tech=row['tech']
    shift=reference(row['ref'])
    if row['basis'] not in ('raw','rhe'):
        raise ValueError('未知电位标度')
    def num(key):
        return value(d,key,1e-9,1e10)
    potentials={}
    def voltage(key):
        v=value(d,key)
        raw=v-shift if row['basis']=='rhe' else v
        if abs(raw)>10:
            raise ValueError('换算后参比电位超出 ±10 V')
        potentials[key]=[raw+shift,raw]
        return raw+shift
    keys=METHODS[tech][1]
    qt=value(d,'qt',0,100000) if 'qt' in keys else 0
    for key in keys:
        if key in ('ei','ef','el','eh','e3'):
            voltage(key)
        elif key in ('current','final'):
            value(d,key)
        elif key not in ('pn','qt','steps','currents','charge'):
            num(key)
    if 'width' in keys and num('period')<=num('width'):
        raise ValueError('脉宽必须小于周期')
    x=[0,qt]
    unit='Time (s)'
    axis='Potential (V vs. RHE)'
    if tech in ('step','istep','ssf','ipad'):
        current=tech=='istep'
        key='currents' if current else 'steps'
        x,y=[],[]
        t=qt
        if current:
            axis='Current (mA)'
        if tech=='ssf':
            x=[0,qt]
            y=[voltage('ei')]*2
            t+=abs(voltage('ef')-voltage('ei'))*1000/num('v')
            x.append(t)
            y.append(voltage('ef'))
        for pair in d[key].replace('，',',').split(','):
            if pair.count(':')!=1:
                raise ValueError('请按 数值:秒,数值:秒 填写')
            u,dt=map(float,pair.split(':'))
            if not math.isfinite(dt) or dt<=0 or not math.isfinite(u):
                raise ValueError('检查各步数值和时长')
            if not current:
                u+=shift if row['basis']=='raw' else 0
                if abs(u-shift)>10:
                    raise ValueError('检查各步电位')
            if not x:
                x.append(0)
                y.append(u)
            x.extend([t,t+dt])
            y.extend([u,u])
            t+=dt
        note='阶跃序列' if tech!='ipad' else '单周期草稿'
    elif tech in ('cp','cpcr','psa'):
        if tech=='cp' and voltage('el')>=voltage('eh'):
            raise ValueError('低电位必须小于高电位')
        x=[0,num('duration')]
        y=[value(d,'current'),value(d,'final' if tech=='cpcr' else 'current')]
        axis='Current (mA)'
        note='电流设定草稿'
    elif tech in ('dpa','ddpa','tpa'):
        vals=[voltage(k) for k in ('ei','ef','e3') if k in keys]
        if (len(vals)-1)*num('width')>=num('period'):
            raise ValueError('脉冲总宽度超过周期')
        x,y=[],[]
        t=0
        for j,u in enumerate(vals):
            stop=t+num('width') if j else num('period')-(len(vals)-1)*num('width')
            x.extend([t,stop])
            y.extend([u,u])
            t=stop
        note='单周期草稿'
    elif tech in ('scv','dpv','npv','dnpv','swv','acv','shacv','hmv','impe'):
        a,b=voltage('ei'),voltage('ef')
        n=math.ceil(round(abs(a-b)*1000/num('si'),9))
        if n<1 or n>2000000:
            raise ValueError('电位区间或步长不合适')
        x=[0,n]
        y=[a,b]
        unit='Step'
        note=f'{n} 步 · 基线草稿，不含叠加激励'
    elif tech in ('cv','lsv','tafel','ftacv'):
        a=voltage('ei')
        if tech=='cv':
            lo,hi=voltage('el'),voltage('eh')
            count=value(d,'cl',1,1000)
            if not count.is_integer() or not lo<=a<=hi or lo>=hi or d['pn'] not in ('p','n'):
                raise ValueError('检查电位上下限、起点及整数段数')
            pair=[hi,lo] if d['pn']=='p' else [lo,hi]
            targets=(pair*int(count))[:int(count)]
            span=hi-lo
        else:
            targets=[voltage('ef')]
            span=abs(a-targets[0])
        if a==targets[0] or num('si')/1000>=span:
            raise ValueError('检查起扫方向、起止电位与采样间隔')
        rate=num('v')
        y=[a,a]
        for target in targets:
            x.append(x[-1]+abs(target-y[-1])*1000/rate)
            y.append(target)
        note=f'{rate:g} mV/s · {len(targets)} 段'
        if tech=='ftacv':
            note+=' · 仅基线'
    elif tech in ('it','ca','cc','be','ocp','ecn','impt'):
        duration=num('duration')
        if num('dt')>duration:
            raise ValueError('采样周期超过时长')
        note=f'每 {num("dt"):g} s 采样'
        if tech in ('ocp','ecn'):
            x=[0,duration]
            y=[0,math.floor(duration/num('dt'))]
            axis='Sampling intervals'
        else:
            a=voltage('ei')
            y=[a,a]
            if tech in ('ca','cc'):
                b=voltage('ef')
                x.append(qt)
                y.append(b)
            elif 'charge' in keys and d.get('charge'):
                note+=f' · 电量限值 {num("charge"):g} C'
            x.append(qt+duration)
            y.append(y[-1])
    elif tech=='eis':
        voltage('ei')
        high,low=num('high'),num('low')
        ppd=value(d,'ppd',1,100)
        if low>=high or not ppd.is_integer():
            raise ValueError('检查频率范围及每十倍频点数')
        n=math.ceil(math.log10(high/low)*ppd)+1
        x=list(range(1,n+1))
        y=np.geomspace(high,low,n).tolist()
        unit,axis='Point','Frequency (Hz)'
        note=f'{n} 个频点 · {num("amp"):g} mV'
    else:
        raise ValueError('未知方法')
    return dict(shift=shift,values=potentials,note=note,duration=None if unit!='Time (s)' else (num('duration') if tech in ('ipad','dpa','ddpa','tpa') else x[-1]),
                x=x,y=y,unit=unit,axis=axis)


def validate(rows):
    if not isinstance(rows,list) or not 1<=len(rows)<=500:
        raise ValueError('请选择 1 到 500 项实验')
    summaries=[]
    for row in rows:
        if not isinstance(row,dict) or 'fields' not in row:
            raise ValueError('旧版模板没有参比信息，请重新设置电位')
        if not isinstance(row.get('name'),str) or not row['name'].strip():
            raise ValueError('请填写实验名称')
        if str(row.get('area','')).strip() and value(row,'area')<=0:
            raise ValueError('请填写正的电极面积')
        data=program(row)
        summaries.append({k:data[k] for k in ('values','shift','note','duration')})
    return summaries
