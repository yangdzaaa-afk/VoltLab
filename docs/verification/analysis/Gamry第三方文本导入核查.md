# Gamry 第三方文本导入核查

## 公开格式依据

- [Gamry Framework: Data file format](https://help.gamry.com/Framework/general-information_datafileformat.html)：DTA 是带对象标签的制表符分隔文本。曲线对象注明点数，后续为字段名、单位和原始点。
- [Gamry Explain IVT.Printl](https://help.gamry.com/Framework/libraryroutines_ivt_printl().html)：明确给出 IVT 数据表标签、Pt、T、Vf、Im、Vu、Sig、Ach 和 Over 各列含义，Vf/Im 是应读取的测量变量，而非信号发生器或其他辅助输入。
- [Gamry Overloads](https://help.gamry.com/Framework/general-information_overloads.html)：Over/bits 用逐字符位置标志采样异常；示例表的 Vf 也可能注明 V vs. Ref.，不能由此确定具体参比电极类型。
- [Gamry DTA file type](https://www.gamry.com/assets/Uploads/framework-dta-files.pdf)：DTA 的原始量不作表面积归一化；分析软件还可复制显示数据到表格。

## 可用范围及边界

原先直接选择 DTA 文件会报不支持；将符合官方 IVT 表结构的文本交给原通用读取器也找不到支持的表头，带显式单位的 T/s、Vf/V、Im/mA 三列表亦未识别。本次新增独立解析器及文件选择入口，不改 CHI BIN/TXT 解码逻辑。

- 支持标准制表符分隔 DTA 的常规 CURVE、带数字后缀的 CURVE、OCVCURVE 测量表；可读多表，每个表分别建立原始电位－电流、时间－电流、时间－电位的必要视图，不拼接不同采集表。点及反向扫描的顺序不变。
- 支持带明确单位的 Vf/Im/T CSV、TXT 导出，或有独立单位行的表格。缺少单位、归一化电流密度、重名列、不符点数、非有限数值均明确拒绝，不把它们猜成绝对电流或电位。
- 原始 Vf 单位换算到 V、Im 到 A、T 到秒。原文件其余数值列在各视图作为原始辅助列保留；没有面积、参比电极类型或偏移的记录不推断，并且不根据文件名猜测 CV、LSV、CP 等具体实验类型。
- Over/bits 的每点异常位置编码为数值掩码，并保留异常点总数及回查源文件的提示，不将异常点删掉，也不将所有过载标志误当作采集丢点。原始字符仍以原文件为准。
- ZCURVE/阻抗表及其他专用 Gamry 文件格式不属于此兼容范围。匹配到 DTA 阻抗表时明确提示使用通用阻抗数据表，而不是将直流辅助数据假当极化曲线。

## 验证

按上述公开文档构造合成文件，独立检验原始顺序、重复时间、反向扫描、符号、数值和 V/A/s 单位、多表隔离、Over 掩码、原始 CSV 回读及拒绝无单位/密度/损坏/阻抗情形。不涉及真实实验数据，也未接入 Gamry 仪器、Echem Analyst 或 Origin，Windows 文件对话框仍待本机确认。
