# VoltLab Studio

[使用指南](docs/guide.md)　·　[按操作查源码](voltlab/)　·　[开发指南](docs/development.md)　·　[方法清单](docs/verification/方法覆盖.md)　·　[命令对照](docs/verification/命令覆盖.md)　·　[原厂核查](docs/verification/README.md)　·　[复核工具](tools/README.md)

Windows 电化学工作台。把实验设计、数据回放、测量、拟合和图表导出放在同一份实验记录中。可独立读取辰华 BIN，无需安装或启动原厂界面。

> **独立 USB 检查已覆盖开路和内置电阻。** 已在 CHI660E 固件 22.02 验证单次读数、连续 OCPT、内置电阻上的 i-t、CV、LSV、SCV、TAFEL、CA、CC、DPV、NPV、SWV、DNPV、DPA、DDPA、TPA、ACV、SHACV、IMP、IMPE、IMPT、STEP、IPAD、SSF 低幅检查、提前停止和串口退出。另有 [FTACV 独立采集与换向核对](docs/verification/接收核查.md#ftacv-往返时的额外原码)，原始数据与对齐后的分析结果分开保留。可通过[实验电脑](docs/guide.md#实验电脑连接)收点，在主电脑显示、分析和落盘。请保持真实电解池断开。外接负载上的准确度、端子断电和故障联锁还需现场验收。31 种方法均可离线预览。

![同一项目的三条模拟 CV 与一组阻抗，按 RHE 标度显示峰位、基线和电流密度](docs/assets/autopeak.png)

## 快速开始

Windows 上需安装 Python 和 Edge WebView2。项目主要在 Python 3.13 上验证。在仓库根目录运行以下命令。

```powershell
python -m pip install -r requirements/runtime.txt
python -X utf8 -m voltlab
```

依赖已就绪时可直接双击 [start.cmd](start.cmd)。在“实验设计”页选择“查看 CV 示例”，点“自动寻峰”查看不同扫速下的峰位和峰高，再选“特征图”比较峰电流与扫速平方根。使用真实样品前先核对参比电极、pH、温度、电流方向和面积。

用左上角“项目”菜单或 **Ctrl+S** 将当前草稿、实验序列、全部曲线和分析设置另存为 `.vlproj`。按 **Ctrl+Shift+O** 在独立窗口中打开，原窗口保留。也可把项目、VLT 实验记录或一组 BIN、TXT、CSV 拖到 Windows 版程序图标上。要把各通道、标记和分析变更一起带走，在采集结束后点“另存整份记录”。[项目、VLT 和实验方案的区别](docs/guide.md#保存整个项目)

想试用边读边分析，在“实验设置”选方法，点“试读曲线”。31 种方法各有固定的合成样例。CA、CC、STEP、SSF 可以[按本次参数试读](docs/guide.md#用自己的参数试读)，边读边查看每段的平均电流与电量。点明细行放大，再从记录取回原始参数继续设计。CP 和 PSA 支持[分时试读](docs/guide.md#计时电位和溶出的分时试读)，电位、电流可自动切换并分别记录。ISTEP 和 CPCR 还可以[按当前时序模拟越限](docs/guide.md#按本次设定试读-istep-或-cpcr)，重开分段结果和越限原码。选择 SWV 和自动寻峰，三路信号会逐块写入历史，点“标记当前时刻”后可以回到该采样位置。FTACV 支持[逐周期 FFT 和漂移与谐波联合拟合](docs/guide.md#ftacv-谐波和-hmv-调制)，可在采集中切换。操作详见[使用指南](docs/guide.md)。

用“数据与通道 → 条件对照”检查多份样品的扫速、灵敏度和其他采集条件。按 **F1** 可查当前方法、公式与使用说明。试算和正式数据相互独立。[方程核查与限制](docs/verification/analysis/方程与帮助核查.md)

## 先看核查到了哪一步

| 问题 | 已确认的范围 |
|---|---|
| 数据何时能看到 | [原厂运行与保存路径](docs/verification/CHI660E.md)分别处理采样、传输和文件保存。目录监测可读取已保存的 BIN，无法看到原厂窗口中尚未落盘的点。 |
| 自动寻峰依据是什么 | 从 21.02 的计算入口追踪高斯峰、扩散峰、S 形波和计时峰，按相同输入完成 792 组数值对照。[算法证据与误差](docs/verification/analysis/自动寻峰核查.md) · [实现](voltlab/analysis/peaks/autopeak.py) |
| 31 种方法都验证过了吗 | 31 种均可预览。33 份随附 BIN 覆盖 22 种方法，其余 9 种暂用构造记录。[逐项核查](docs/verification/方法覆盖.md) |
| 能直接控制仪器吗 | 点实验设计页右下角的检查按钮。实测支持开路输入和[内置电阻检查](docs/guide.md#检查内置电阻)。不会自动下发实验序列或连接样品。[接收证据与限制](docs/verification/接收核查.md) |

## 项目目录

| 入口 | 内容 |
|---|---|
| [voltlab](voltlab/) | [桌面窗口与控制器](voltlab/desktop/)、[用户界面](voltlab/ui/)、[实验编排](voltlab/experiments/)、[离线接收](voltlab/acquisition/) |
| [voltlab/analysis](voltlab/analysis/) | [测峰与特征图](voltlab/analysis/peaks/)、[阻抗](voltlab/analysis/impedance/)、[定量](voltlab/analysis/quantitation/)、[CV 模拟](voltlab/analysis/simulation/)、腐蚀分析和信号处理 |
| [voltlab/data](voltlab/data/) | [参比与 RHE](voltlab/data/reference.py)、[单位换算](voltlab/data/units.py)、[表格列与数值导出](voltlab/data/tables.py) |
| [voltlab/workflow](voltlab/workflow/) | [项目与草稿](voltlab/workflow/projects.py)、记录与恢复、目录监测、分块接收、批量工作流 |
| [voltlab/formats](voltlab/formats/) · [voltlab/reporting](voltlab/reporting/) | 文件读写、图像与工作簿导出 |
| [tests](tests/) | 按功能分组的回归测试 |
| [tools](tools/) | Windows 构建、完整检查、原厂文件与算法对照 |
| [docs](docs/) | 操作说明、项目结构、算法证据与已知限制 |
| [requirements](requirements/) | 运行和开发依赖 |

## 参与开发

```powershell
python -m pip install -r requirements/dev.txt
python -X utf8 -m tools.check
python -X utf8 -m tools.build_windows --portable
```

完整检查需要 Node.js。构建产物通过独立自检后写入 `outputs/`。原厂程序、实验样本、本机私有配置和打包产物均不纳入源码。详见[开发指南](docs/development.md)。
