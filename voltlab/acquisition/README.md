# 仪器接入、离线接收与解码

[接收核查](../../docs/verification/接收核查.md) · [构造与边界测试](../../tests/acquisition/) · [数值对照](../../tools/verify/acquisition/)

[usb_info](usb_info.py) 和 [link660](link660.py) 负责设备信息与连接检查。[单次开路输入](spot.py)和[开路时间序列](ocpt_run.py)经 [chi660](chi660.py) 使用 USB 独立通信，仅限电极夹脱离电解池。桌面由[采集记录](../workflow/instrument.py)逐点写入本机，需收到完整计划、完成退出请求并关闭串口后才会标为完整。VLRX/1 是 VoltLab 离线测试格式，不能直接发送到工作站。

| 阶段 | 入口 | 责任 |
|---|---|---|
| 来源 | [examples](examples.py) | 31 种方法的固定合成数据及断包样例，按[接收和恢复核查](../../tools/verify/acquisition/replay.py)复测 |
| 通信记录核对 | [requests](requests.py) · [ocpt](ocpt.py) | 解析已分隔的主机记录，核对计时字段，保留每处失败 |
| 只读接入 | [source](source.py) | 选择来源、核对文件身份，与[记录线程](../workflow/streaming.py)配合处理追加 |
| 文件分块 | [framing](framing.py) | 检查描述、长度与 CRC32，按设定产生坐标 |
| 连续读取 | [rx_capture](rx_capture.py) | 一次接受一个完整块，等待跨块数据，保留中断原因 |
| 样本组装 | [samples](samples.py) | 组合通道、原码、标定值和元数据，只给调用方已经完成的行 |
| 原始读数 | [adc](decoders/adc.py) | 按已知点长组装字节，判定截断、范围和多余输入 |
| 专项计算 | [脉冲](decoders/pulse_adc.py) · [电位](decoders/potential_adc.py) · [电量](decoders/charge_adc.py) · [频域](decoders/fft_adc.py) | 分别按具体模式换算 |

`Capture.advance` 每次最多处理一块。跟随写入时，临时读到文件末尾返回 `None`，等后续字节到达再读。校验失败只保留该块之前的完整点。收齐计划点数不能证明仪器已断开输出。
