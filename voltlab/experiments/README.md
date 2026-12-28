# 实验方法与方案

[应用源码](../README.md) · [31 种方法清单](../../docs/verification/方法覆盖.md) · [编排核查](../../docs/verification/实验编排核查.md) · [测试](../../tests/experiments/)

## 从选方法到预览

1. [methods.py](methods.py) 定义方法分组、字段、单位、下拉选项和默认值。窗口由[方法编辑器](../ui/scripts/shell/state.js)按方法创建输入框。
2. [station.py](station.py) 转换输入标度，检查参数与队列，处理早期方案的字段兼容。完整方案和未完成的[项目草稿](../workflow/projects.py)分别校验。
3. [profiles.py](profiles.py) 生成设定波形和时序摘要，供[波形预览](../reporting/preview.py)和 [F1 操作说明](../desktop/guide/)调用。这里的预计时长和点数由设定值推导。
4. 有了实验记录，再由 [thresholds.py](thresholds.py) 比较采集条件和方案、回算阈值。回算不会触发仪器动作。

## 宏与批量处理

[macro_import.py](macro_import.py) 读入宏并列出未映射内容。[plans.py](plans.py) 包含宏文本编排和 MCR 编码。[批量工作流](../workflow/worklist.py)负责实验与文件配对、预检、记录和续做。

修改字段后，建议依次核对[默认方案和单位](../../tests/experiments/test_station.py)、[波形和采样时序](../../tests/experiments/test_profiles.py)、[宏导入](../../tests/experiments/test_macro_import.py)和[项目重开](../../tests/workflow/test_projects.py)。
