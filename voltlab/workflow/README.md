# 实验记录与分析流程

[应用源码](../README.md) · [桌面控制器](../desktop/controllers/) · [采集与解码](../acquisition/) · [测试](../../tests/workflow/)

## 不同来源的数据何时进入曲线

| 窗口操作 | 输入与保存 | 代码 |
|---|---|---|
| 导入或回放 | 导入时读入全部曲线。回放按时间展示部分采样点，坐标范围可使用全程数据。 | [读取](../formats/dataio.py) · [回放](sessions.py) |
| 离线分块接收 | 先探查 VLRX 的通道说明，再校验输入块。收到完整点后把所有通道写进同一份历史。显示范围仅取已保存的点。 | [来源](../acquisition/source.py) · [分块解码](../acquisition/rx_capture.py) · [记录线程](streaming.py) |
| 监测 BIN 目录 | 限于已经写入文件的实验。经过连续检查，再读入曲线，按用户选择保存到历史。 | [监测](monitor.py) · [跨样品可复用的条件](incoming.py) |
| 批量处理 | 按方案配对数据，检查差异，逐项记录结果或恢复进度。 | [批次](worklist.py) · [汇总导出](../reporting/worklist_report.py) |
| 文件转换 | 每个输入独立核对，防止覆盖和漏掉通道。 | [转换](conversion.py) · [文本导出](../formats/text_export.py) |

## 项目和历史的保存范围

[项目文件](projects.py)包含全部已载入通道、实验序列、未完成的草稿和各组选中曲线的处理步骤。窗口把[状态](../ui/scripts/projects/snapshot.js)交给[控制器](../desktop/controllers/projects.py)，数值数组留在本地 Python 进程里。[项目存储](storage/project.py)写入临时文件，通过校验后发布到没有被占用的新文件名。

[历史记录](sessions.py)适用于一次分析、回放或接收，保留分析参数的变化和标记位置。它与项目文件共用[原始列和数据块](storage/channels.py)，各有独立的清单和打开入口。[范围与核查](../../docs/verification/formats/项目存取核查.md)

## 数据的保存边界

- [sessions.Recorder](sessions.py) 在同一个 SQLite 事务里保存新增的行、通道说明和分析变更。事务完成后，窗口才会看到更新后的点数和条件。
- 突然退出时，未提交的 SQLite 回滚日志可能导致只读打开失败。[VLT 恢复](storage/recovery.py)只在 SQLite 明确报告需回滚且存在稳定日志时，在独立临时副本中由 SQLite 回滚未提交事务；原文件和日志不改动，已提交点可重新分析及另存，未完成状态不变，不自动恢复仪器操作。[中断核查](../../docs/verification/formats/VLT中断恢复核查.md)保留复现步骤及证据。
- [prefix](prefix.py) 让原始列和溢出提示与当前时间段一致。[pipeline.prepare](pipeline.py) 处理分析条件，供预览、回算和导出共用。
- 多通道分块接收使用一份 VLT。标记按每路的采样位置保存。恢复时载入全部通道并自动选中当时显示的那一路。
- VLRX 是独立的离线文件格式。输入停止或接收点数达到计划值，不代表仪器已经停止输出。

## 复核入口

[文件边写边读、截断和校验失败](../../tests/workflow/test_streaming.py) · [界面接口与历史回读](../../tests/desktop/test_capture.py) · [隐藏窗口实测](../../tools/check_desktop.py) · [接收数值核查](../../docs/verification/接收核查.md)
