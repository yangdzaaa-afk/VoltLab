"""Encode local trial signals as interleaved VLRX words. No command or port layer."""

from io import BytesIO

import numpy as np

from .framing import header, pack


def records(spec, axis, batches):
    """Pack integer columns, rejecting negative/wrapping conversions and dimension mismatches."""
    widths = getattr(spec, "widths", (spec.size,))
    if not all(1 <= w <= 8 for w in widths) or sum(widths) != spec.size:
        raise ValueError("试读采样字节宽度无效")
    output = BytesIO()
    output.write(header(spec, axis, "synthetic"))
    count = 0
    block_size = max(17, min(32749, (spec.length // 160) * spec.size + 1))
    for columns in batches:
        n = len(columns[0])
        if not n or count + n > spec.length or len(columns) != len(widths):
            raise ValueError("试读分量或点数不符")
        count += n
        data = np.empty((n, spec.size), dtype=np.uint8)
        offset = 0
        for width, values in zip(widths, columns, strict=True):
            column = np.asarray(values)
            if (
                column.shape != (n,)
                or not np.all(np.isfinite(column))
                or np.any(column < 0)
                or np.any(column >= 1 << (8 * width))
                or np.any(column != np.floor(column))
            ):
                raise ValueError("试读原码超出范围")
            encoded = np.ascontiguousarray(column, dtype="<u8").view("u1").reshape(n, 8)
            data[:, offset : offset + width] = encoded[:, :width]
            offset += width
        payload = memoryview(data).cast("B")
        for start in range(0, len(payload), block_size):
            output.write(pack(payload[start : start + block_size].tobytes()))
    if count != spec.length:
        raise ValueError("试读读数不足")
    return output.getvalue()


def count(volts, scale, divider):
    """Simulate a finite ADC rail. Keep the overflow check in the normal decoder."""
    code = np.rint((np.asarray(volts) / scale + 1.0) * (32768 * divider))
    return np.clip(code, 0, 65535 * divider)
