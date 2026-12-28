# 曲线、参比和单位

[应用源码](../README.md) · [读入文件](../formats/) · [处理和拟合](../analysis/) · [出图和导出](../reporting/)

## 从一个通道读起

一个通道由 `(name, (kind, x, y, f))` 表示。名称 [TraceName](__init__.py) 还携带方法、扫速、采集条件和原始列。两个同名样品可以共存，文件名不能作为通道的唯一标识。

| 坐标类型 | 数组内容 | 核对位置 |
|---|---|---|
| `E` | 电位与电流，电位的原始标度在导入后由用户核对 | [换算](reference.py) · [电流方向](../analysis/convention.py) |
| `t`、`V`、`U`、`C` | 时间与电流、电位、电压或电量 | [通道解码](../formats/dataio.py) · [数值列](tables.py) |
| `Z` | 实部、负虚部、频率，三列共同描述一个阻抗点 | [阻抗模型](../analysis/impedance/) · [表格测试](../../tests/reporting/test_grid.py) |
| `ZE`、`ZT` | 电位或时间与阻抗分量。每个分量单独成列 | [文件入口](../formats/dataio.py) |

## 如何定位显示差异

- RHE 整体平移有误，先看 [reference.py](reference.py) 和 [换算测试](../../tests/experiments/test_station.py)。实测总偏移已经包含 pH 项，不能重复加算。
- 曲线和 Excel 差了倍率，分别核对 [单位换算](units.py)、[通用数表](tables.py) 和 [工作簿](../reporting/workbook.py)。
- 样品之间的条件差异从 [conditions.py](conditions.py) 读取。缺失的原始值保持缺失，当前窗口里的 pH、面积等设置不会补写进采集记录。

本层不打开文件、不画图、不依赖桌面窗口。[依赖检查](../../tests/desktop/test_package.py)会检查这些模块的导入方向。
