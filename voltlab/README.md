# 应用源码

[运行与打包](../docs/development.md) · [数值分析目录](analysis/) · [图形与工作簿](reporting/) · [对应的测试](../tests/) · [项目首页](../README.md)

## 按模块浏览

| 界面与结果 | 实验与记录 | 数据与计算 |
|---|---|---|
| [desktop · 窗口和操作入口](desktop/) | [experiments · 方法与时序](experiments/) | [formats · 文件解析](formats/) |
| [ui · 交互和布局](ui/) | [acquisition · 离线接收和解码](acquisition/) | [data · 参比、列和单位](data/) |
| [reporting · 图形与工作簿](reporting/) | [workflow · 回放、批次和存储](workflow/) | [analysis · 数值计算](analysis/) |

## 从窗口找到算法

以导入 CV 并自动寻峰为例。下表沿一次实际操作列出代码入口。

| 操作 | 先看这里 | 继续追踪 |
|---|---|---|
| 打开程序 | [启动入口](__main__.py) | [界面目录](ui/) · [启动脚本](ui/scripts/main.js) · [样式](ui/styles/) |
| 打开 F1 帮助 | [入口](desktop/controllers/guidance.py) · [说明](desktop/guide/) | [公式与单位](analysis/equations/) · [来源核查](../docs/verification/analysis/方程与帮助核查.md) |
| 选择 BIN 文件 | [导入控制器](desktop/controllers/files.py) | [按通道读取](formats/dataio.py) · [原始记录结构](formats/chi_archive.py) |
| 分块接收与自动记录 | [选择通道](desktop/controllers/capture.py) · [接收和解码](acquisition/) | [接收、回放与归档的区别](workflow/) · [历史回读](desktop/controllers/history.py) |
| 监测目录或批量转换 | [监测](desktop/controllers/monitor.py) · [转换](desktop/controllers/conversion.py) | [稳定文件识别](workflow/monitor.py) · [按通道导出](formats/text_export.py) |
| 设置参比、pH 和温度 | [参比换算](data/reference.py) · [实验条件](experiments/station.py) | [工作流](workflow/pipeline.py) · [电流正负号](analysis/convention.py) |
| 选择自动寻峰 | [桌面命令分发](desktop/app.py) · [绘图控制器](desktop/controllers/plotting.py) | [测量](analysis/measure.py) · [峰位和基线计算](analysis/peaks/autopeak.py) |
| 扣基线、改点和裁剪 | [处理步骤](ui/scripts/workflow/editor.js) · [图上选点](ui/scripts/workflow/points.js) | [处理顺序](analysis/processing.py) · [基线](analysis/baselines.py) · [改点与裁剪](analysis/points.py) |
| 核对峰形、导出图表 | [单位](data/units.py) · [图形预览](reporting/preview.py) | [图形渲染](reporting/paper.py) · [工作簿](reporting/workbook.py) |
| 从上次的项目继续 | [项目菜单](ui/scripts/projects/) · [窗口](desktop/) | [项目内容](workflow/projects.py) · [通道存取](workflow/storage/channels.py) |
| 重新打开记录 | [历史控制器](desktop/controllers/history.py) | [实验存储和校验](workflow/sessions.py) |

## 其他工作区

- [实验方法和参数](experiments/) · [宏导入](experiments/macro_import.py) · [批量处理](workflow/worklist.py)
- [信号处理](analysis/signals.py) · [特征图](analysis/peaks/plots.py) · [腐蚀分析](analysis/corrosion.py)
- [等效电路](analysis/impedance/) · [定量分析](analysis/quantitation/) · [CV 机理模拟](analysis/simulation/)
- [设备识别与接收](acquisition/) · [离线数据解码](acquisition/decoders/) · [实机验证边界](../docs/verification/README.md)

窗口与文件选择框集中在 [desktop](desktop/)。数值算法可单独导入测试。原厂对照和打包用的工具在 [tools](../tools/)，独立运行应用时无需加载。
