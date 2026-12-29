# VoltLab Studio

[使用指南](docs/guide.md)　·　[按操作查源码](voltlab/)　·　[开发指南](docs/development.md)　·　[方法清单](docs/verification/方法覆盖.md)　·　[命令对照](docs/verification/命令覆盖.md)　·　[原厂核查](docs/verification/README.md)　·　[复核工具](tools/README.md)

Windows 电化学工作台。把实验设计、数据回放、测量、拟合和图表导出放在同一份实验记录中。可独立读取辰华 BIN，无需安装或启动原厂界面。

> **独立 USB 检查已有 25 种方法的采集记录。** 已在 CHI660E 固件 22.02 验证单次读数、连续 OCPT、[ECN 断夹电流](docs/verification/接收核查.md#ecn-断夹电流输入)、内置电阻上的 i-t、CV、LSV、SCV、TAFEL、CA、CC、DPV、NPV、SWV、DNPV、DPA、DDPA、TPA、ACV、SHACV、IMP、IMPE、IMPT、STEP、IPAD、SSF 低幅检查、提前停止和串口退出。另有 [FTACV 独立采集与换向核对](docs/verification/接收核查.md#ftacv-往返时的额外原码)，原始数据与对齐后的分析结果分开保留。可通过[实验电脑](docs/guide.md#实验电脑连接)收点，在主电脑显示、分析和落盘。请保持真实电解池断开。外接负载上的准确度、端子断电和故障联锁还需现场验收。31 种方法均可离线预览。另完成 [WE1 外接模拟电解池的七种固定诊断](docs/verification/WE1外接负载核查.md)，包含 i-t、CP、CPCR、ISTEP、BE、PSA 和零转速 HMV 的正反向采集、原码复算与 VLT 回放。这些外接诊断尚未接入桌面实时入口。

![同一项目的三条模拟 CV 与一组阻抗，按 RHE 标度显示峰位、基线和电流密度](docs/assets/autopeak.png)

## 快速开始

Windows 上需安装 Python 和 Edge WebView2。项目主要在 Python 3.13 上验证。在仓库根目录运行以下命令。

```powershell
python -m pip install -r requirements/runtime.txt
python -X utf8 -m voltlab
```

依赖已就绪时可直接双击 [start.cmd](start.cmd)。在“实验设计”页选择“查看 CV 示例”，点“自动寻峰”查看不同扫速下的峰位和峰高，再选“特征图”比较峰电流与扫速平方根。使用真实样品前先核对参比电极、pH、温度、电流方向和面积。

用左上角“项目”菜单或 **Ctrl+S** 将当前草稿、实验序列、全部曲线和分析设置另存为 `.vlproj`。按 **Ctrl+Shift+O** 在独立窗口中打开，原窗口保留。也可把项目、VLT 实验记录或一组 BIN、TXT、CSV 拖到 Windows 版程序图标上。要把各通道、标记和分析变更一起带走，在采集结束后点“另存整份记录”。[项目、VLT 和实验方案的区别](docs/guide.md#保存整个项目)

在“实验设置”选方法，点“试读曲线”。31 种方法都可以按本次参数试读，也可选固定合成样例。点“加入实验序列”再选[连续试读](docs/guide.md#连续试读)，多种方法可依次分析、自动归档，并在中断后继续。试读用于检查收数、分析和保存，不预测样品响应。读取时可做标记，记录可重开或取回原方案调参。

| 想核对的内容 | 方法 |
|---|---|
| [扫描、换向、峰位和分量](docs/guide.md#扫描与寻峰试读) | CV、LSV、SCV、TAFEL、DPV、NPV、DNPV、SWV、ACV、SHACV |
| [计时脉冲与积分](docs/guide.md#按本次设定核对脉冲) | DPA、DDPA、TPA、IPAD |
| [阻抗扫频、偏置与时间](docs/guide.md#阻抗试读与原始采样窗) | IMP、IMPE、IMPT |
| [累积电量、开路限值、噪声统计及背景扣除](docs/guide.md#定时试读与电解电量) | i-t、OCPT、ECN、BE |
| [分段电流和电量](docs/guide.md#用自己的参数试读) | CA、CC、STEP、SSF |
| [跟随阶段查看电位和电流](docs/guide.md#计时电位和溶出的分时试读) | CP、PSA |
| [越限响应和原码](docs/guide.md#按本次设定试读-istep-或-cpcr) | ISTEP、CPCR |
| [逐周期 FFT、漂移与谐波联合拟合或转速调制](docs/guide.md#ftacv-谐波和-hmv-调制) | FTACV、HMV |

详细操作见[使用指南](docs/guide.md)。

用“数据与通道 → 条件对照”检查多份样品的扫速、灵敏度和其他采集条件。按 **F1** 可查当前方法、公式与使用说明。试算和正式数据相互独立。[方程核查与限制](docs/verification/analysis/方程与帮助核查.md)

## 先看核查到了哪一步

| 问题 | 已确认的范围 |
|---|---|
| 数据何时能看到 | [原厂运行与保存路径](docs/verification/CHI660E.md)分别处理采样、传输和文件保存。目录监测可读取已保存的 BIN，无法看到原厂窗口中尚未落盘的点。 |
| 自动寻峰依据是什么 | 从 21.02 的计算入口追踪高斯峰、扩散峰、S 形波和计时峰，按相同输入完成 792 组数值对照。[算法证据与误差](docs/verification/analysis/自动寻峰核查.md) · [实现](voltlab/analysis/peaks/autopeak.py) |
| 31 种方法都验证过了吗 | 按参数离线试读 31 种。此前 USB 实测覆盖 23 种内置电阻程序、断夹 OCPT 和 ECN 电流输入。另有 CP、CPCR、ISTEP、PSA、BE、HMV 的固定 WE1 外接诊断已实测，完整参数与桌面实时外接入口仍未覆盖。33 份随附 BIN 覆盖 22 种方法，其余 9 种暂用构造记录。[逐项核查](docs/verification/方法覆盖.md) |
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
