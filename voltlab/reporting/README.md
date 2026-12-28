# 图表与工作簿

[应用首页](../README.md) · [图形测试](../../tests/reporting/) · [图形操作说明](../../docs/guide.md)

[分析流程](../workflow/pipeline.py)生成列名、曲线、计算结果和说明。这个目录把同一份结果送到屏幕、导出图片或工作簿。更改单位或参比换算时，请先看[数据层](../data/)，避免只改轴标题。

| 任务 | 代码入口 |
|---|---|
| 画单图、选刻度、反转坐标轴 | [paper.py](paper.py) |
| 按样式绘制曲线、图例和文字标注 | [appearance.py](appearance.py) · [annotations.py](annotations.py) |
| 画基线、CV 模型、腐蚀拟合和手动测峰结果 | [layers.py](layers.py) |
| 把图像、光标坐标和分析指标交给窗口 | [preview.py](preview.py) |
| 拖动基线或采样点时重画预览 | [baseline_preview.py](baseline_preview.py) · [point_preview.py](point_preview.py) |
| 对齐异类图形和分面 | [panels.py](panels.py) |
| 对照多份采集条件 | [比较规则](../data/conditions.py) · [工作簿](sheets/conditions.py) |
| 导出单次分析或一批实验 | [workbook.py](workbook.py) · [worklist_report.py](worklist_report.py) |

## 专项工作表

通用列从[数据表](../data/tables.py)取值。各方法的列名、结果说明和工作表排列分别维护在 [阻抗](sheets/impedance.py)、[定量](sheets/quantitation.py)、[CV 模拟](sheets/simulation.py)和[腐蚀](sheets/corrosion.py)中。计算公式和参数拟合见[分析模块](../analysis/)。
