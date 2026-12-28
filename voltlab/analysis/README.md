# 数值分析

[应用入口](../README.md) · [回归测试](../../tests/analysis/) · [原厂数值对照](../../tools/verify/analysis/) · [核查结论和限制](../../docs/verification/README.md)

这个目录只做计算。可以单独导入，不需要启动窗口、图形引擎或 Excel。桌面和批量处理通过 [prepare](../workflow/pipeline.py) 使用相同的分析流程。某一列算错时，先确认记录里的物理量、单位、参比和电流方向，再看下表。

| 现象或任务 | 首先检查 | 继续追踪 |
|---|---|---|
| 原始曲线和 RHE 的位置不符 | [基础换算](core.py) | [参比与温度](../data/reference.py) · [电流正负](convention.py) |
| 方程试算与单位换算 | [理想关系](equations/models.py) · [输入单位](equations/units.py) | [公式说明](equations/catalog.py) · [独立复算](../../tests/analysis/test_equations.py) |
| 平滑、积分、求导、傅里叶变换 | [处理顺序与参数](processing.py) | [信号计算](signals.py) |
| 基线、选点、裁剪 | [基线计算](baselines.py) | [点号和屏幕位移](points.py) · [预览](../reporting/point_preview.py) |
| 自动寻峰、区间测量 | [分段、方法选择、指标计算](measure.py) | [自动寻峰内核](peaks/autopeak.py) · [对照测试](../../tests/analysis/test_autopeak.py) |
| 手动画线与峰位 | [选区与结果](peaks/manual.py) | [手动测峰内核](peaks/manual_peak.py) |
| 峰参数图、半对数图、极化电阻 | [输入与拟合](peaks/plots.py) | [坐标变换](peaks/transforms.py) |
| 阻抗谱、等效电路 | [元件与拟合模型](impedance/model.py) | [结果与参数匹配](impedance/results.py) · [电路图定位](impedance/layout.py) |
| 定量与标准加入 | [标定计算](quantitation/calibration.py) | [从实验曲线提取响应](quantitation/report.py) |
| CV 机理模拟和拟合 | [反应机理](simulation/chemistry.py) · [数值求解](simulation/model.py) | [拟合与估计](simulation/fit.py) · [结果曲线](simulation/results.py) |
| 腐蚀分析 | [Tafel 拟合](corrosion.py) | [测试](../../tests/analysis/test_corrosion.py) |

## 从一个峰开始复核

在仓库根目录执行以下命令，用构造曲线检查峰位、基线和电流读数。带外部文件的测试在缺少样本时会标明跳过原因。

```powershell
python -X utf8 -m pytest -q -rs tests/analysis/test_autopeak.py
```

需要和原厂程序比较时，使用[本地核查工具](../../tools/README.md)和指定版本的参考文件。输入文件解析在 [formats](../formats/)，作图和写工作簿在 [reporting](../reporting/)，菜单与保存对话框在 [desktop](../desktop/)。
