# VoltLab · CHI660E 离线工作台

独立 Windows 桌面项目。源码版双击 start.cmd ，使用 D 盘 Python 3.13 和当前用户 .codex/chart-presets 下的 matplotlib_style.py 与 electrodesk.json。打包版内置这两项，需 Windows 的 Edge WebView2 运行时。程序不连接仪器、远程桌面或云端，不修改原始数据。

## USB 连接检查

在连接仪器的 Windows 实验电脑运行，点击右上角“查看 USB 串口”。程序只查询本机即插即用设备列表，不打开 COM 口。CP210x 是候选设备，需和辰华 Setup 中的端口核对。办公电脑看不到实验机的 USB 属正常情况。操作参考随附英文 chi600e.pdf 第 21–22、95 页。此功能依赖 Windows PowerShell 的 PnpDevice 模块。

本版按三份原厂样本改为带 4 字节小端正文长度的 MCR。旧版纯文本宏请从 JSON 模板重新导出。样本格式已比对，原厂加载和执行仍待验证。

## 制订实验

1. 选择 CV 或 LSV，核对电位、扫描方向、段数、扫速、采样间隔、静置和灵敏度。预填值用于演示，不代表适用于你的体系。电位为相对实际参比的值。扫速和采样间隔输入 mV/s 和 mV，生成宏时分别换成 V/s 和 V。
2. 加入队列，可复制、编辑、调整顺序、保存 JSON 模板。左侧修改须再次点加入或保存才生效。请为每个实验取不同的英文文件名。另存时使用新文件名。
3. 首次核对仅导出一个实验的“单项参数宏”。可经 RustDesk 传到实验机，在原厂 Macro Command 中用 Read 读取，先核对文字，不点 Run Macro。确认版本、方法、默认设置、输出目录和仪器状态。参数宏本身不含 run。
4. 批量宏含 run、save、tsave。原厂执行会启动测试。每次用新建空目录，先核实该版本命令、段数定义、保存目录、自动补偿、量程、预处理和停止方式。尚未做实机验收。远程连接中断不等于停止。需要有现场人员确认，先用原厂模拟电池验证短单项，核对 BIN、TXT、时间和点数后再验证序列。此版没有远程急停、联锁或自动回传。

宏命令依据 [600E 手册 Control Menu](https://www.artisantg.com/info/CH_Instruments_CHI660E_Manual_2023414112124.pdf#page=109) 和 [宏文本示例](https://github.com/iCalculate/CHI660_Macro/blob/main/output.txt)。以实验机实际帮助文件及测试为准。软件检查部分输入格式和关系，不能判断电化学体系是否适合。

## 查看数据

添加原厂文件，勾选同类曲线。TXT/CSV 支持逗号或制表符，单表头。使用 Potential/V 或 Time/sec 搭配 Current/A 或 Current/mA，阻抗用 Freq/Hz、Z'/ohm、Z''/ohm，频移用 Time/sec、dF/Hz。仅读取所列数据通道。BIN 仅支持特定布局的 LSV 和 i-t。i-t 首点暂按一个采样间隔推算，定量前和原厂 TXT 核对。其他 BIN 请导出 TXT。

- 面积用 cm²，填入后显示 mA/cm²。RHE 偏移填实测或已确认的总换算值。iR 修正使用原始安培电流，只填未扣除的电阻。时间积分从第一个点到最后一个点，使用梯形法。
- Tafel 输入面积、同一标度的平衡电位和拟合范围。请使用单方向数据。报告带正负号的斜率。Cdl 用不同扫速的单圈 CV，在相同电位取正反扫电流差绝对值的一半对扫速回归。Cs 需自行给定，未填不推算 ECSA。换向处有噪声、平台或末圈不完整时请先人工分圈。
- EIS 仅有 Rs 串联 Rct 与理想电容并联的模型，实虚部等权拟合。拟合成功不代表模型适用。Excel 分表写出所读原始列和处理结果，可导入 Origin。PNG 使用 600 dpi，可另存矢量 PDF。

## 验收与后续

运行 python -m pytest -q 和 node --check ui.js。待核验项目包括更多原厂 BIN 版本、CA 和 EIS 控制、原厂参数回读、自动回传及中断恢复。独立硬件驱动尚未实现，需要先确定官方接口、设备型号和固件。
