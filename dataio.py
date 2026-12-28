"""Strict readers for selected CHI exports. SI units internally."""
import re
import numpy as np


def binary(raw):
    code = raw[8:11]
    if raw[:8] != bytes.fromhex('80f21c0003000000') or code not in (b'LSV', b'i-t'):
        raise ValueError('该 BIN 版本或方法未验证，请用辰华导出 TXT')
    a = np.frombuffer(raw, '<f4', offset=len(raw) % 4)
    u = a.view('<u4')
    matches = [i for i in range(100, min(190, len(a)-239))
               if u[i] >= 2 and u[i+1] == 0 and u[i+2] == u[i]
               and 1990 <= u[i+3] <= 2100 and int(u[i]) == len(a)-i-239]
    if len(matches) != 1:
        raise ValueError('BIN 点数或布局不符，请导出 TXT')
    i, = matches
    y = a[i+239:].astype(float)
    step = float(f'{a[i+97]:.7g}')
    if not np.isfinite(y).all() or not np.isfinite(step) or step <= 0:
        raise ValueError('数据或步长异常')
    if code == b'LSV':
        start, end = map(float, a[i+89:i+91])
        if not np.isclose(abs(end-start), len(y)*step, rtol=2e-5):
            raise ValueError('扫描区间与点数不符，请导出 TXT')
        return 'E', start + np.sign(end-start)*step*np.arange(len(y)), y, None
    return 't', step*np.arange(1,len(y)+1), y, None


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
