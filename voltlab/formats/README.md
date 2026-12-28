# 文件读写

[应用源码](../README.md) · [数据和单位](../data/) · [采集帧](../acquisition/) · [格式测试](../../tests/formats/)

一般从 [dataio.bundle](dataio.py) 开始跟踪。它根据文件类型返回全部通道，调用方再决定显示哪些曲线。读入时保留能确认的原始列和采集条件。

| 文件或现象 | 源码 | 核对入口 |
|---|---|---|
| CHI BIN 样品、字段、显式坐标 | [chi_archive.py](chi_archive.py) 读取记录结构，[dataio.py](dataio.py) 还原各方法的列 | [BIN 核查](../../docs/verification/formats/BIN核查.md) |
| 正在写入的 BIN | [snapshot.py](snapshot.py) 检查文件版本和稳定性 | [监测流程](../workflow/monitor.py) |
| TXT 或 CSV 的单位和重复时间 | [chi_text.py](chi_text.py) | [文本读写测试](../../tests/formats/test_exports.py) |
| 中断记录和原厂设置 | [recovery.py](recovery.py) 只读恢复可确认的完整行 | [截断测试](../../tests/formats/test_recovery.py) |
| 批量转换及回读 | [text_export.py](text_export.py) · [转换工作流](../workflow/conversion.py) | [转换测试](../../tests/formats/test_conversion.py) |
| 等效电路、CV 机理、定量设置 | [imp_file.py](imp_file.py) · [cv_file.py](cv_file.py) · [cal_file.py](cal_file.py) | [计算模块](../analysis/) |

VoltLab 自有格式按用途分开维护。分块输入 [VLRX](../acquisition/rx_capture.py)、分析和回放记录 [VLT](../workflow/sessions.py)、多方法项目 [VLPROJ](../workflow/storage/project.py) 的保存范围不同，详见[工作流](../workflow/)。
