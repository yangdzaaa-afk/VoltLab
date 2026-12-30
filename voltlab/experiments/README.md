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

## 输入单位与原始参比

- 实验输入标度 `raw` 指相对于实际参比电极的绝对电位；未指定参比、pH 或温度时仍能离线编排，预览图使用原始参比，RHE 对照显示未知（不是 0 V 偏移）。实测总偏移为 0 V 是有效条件。RHE 输入必须具备可计算的换算条件；条件不足时不能自动解释为 raw，界面只允许明确确认新的原始参比设定。改换有效的输入标度只平移绝对电位，扫速、步进、脉冲振幅和时间不变。
- CP、CPCR、PSA、ISTEP 可使用绝对电流（mA）或电流密度（mA cm⁻²）输入。密度输入要求有效正电极面积；离线计划内部统一按实际 mA 设定值核对仪器范围和时序，CPCR 变流速率也按相同因子换算。阶跃表的时长、仪器灵敏度以及电位限值不随面积换算。密度图及物理 mA 条件摘要相互对应。电流正负沿用现有方法约定，单位切换不改变极性。未带单位标签的旧方案始终解释为 mA，不会因后来填入面积而重解释已有数值。
- 本页描述的是离线设计、队列以及设定值核查，不证明真实硬件支持任何未实测的范围。合成接收界面中缺少参比元数据的联动，需要另行验证。
