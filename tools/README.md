# 本地开发工具

[开发指南](../docs/development.md) · [算法与数据核查记录](../docs/verification/README.md)

在仓库根目录以模块方式调用。常规检查与打包不需要原厂程序，离线计算对照需要自行提供匹配版本的本地文件。

| 操作 | 命令 |
|---|---|
| [Windows 桌面自检](check_desktop.py)，模拟数据、[独立项目窗口](verify/desktop/projects.py)、临时历史、目录监测、转换回读及追加文件的分块接收 | `python -X utf8 -m tools.check_desktop` |
| [实时视图](verify/desktop/live_view.py)，隐藏 WebView2 中的缩放保持、自动单位、CSV/Excel 数值及归档移动重开 | `python -X utf8 -m tools.verify.desktop.live_view` |
| [历史隔离与阶段快照](verify/desktop/history_isolation.py)，只用模拟 USB 和合成记录 | `python -X utf8 -m tools.verify.desktop.history_isolation` |
| [记录保留策略](verify/desktop/record_retention.py)，原生 WebView2 关闭、取消、否决、跨窗口引用及异常恢复，只用临时合成记录 | `python -X utf8 -m tools.verify.desktop.record_retention` |
| [工作流审计](verify/desktop/workflow_audit.py)，原生 WebView2 坐标轴和图例编辑、导航语言、CSV 来源及参比改变后的拟合坐标 | `python -X utf8 -m tools.verify.desktop.workflow_audit` |
| [离线性能](verify/desktop/live_performance.py)，百万合成点、阶段快照和最多 60 份历史副本，不含 WebView2 绘制或硬件 | `python -X utf8 -m tools.verify.desktop.live_performance --million --history 60` |
| 检查脚本、测试、渲染 | `python -X utf8 -m tools.check` |
| [长时采集离线压力验收](verify/desktop/live_performance.py)，默认 12 万点、10 万点阶段 VLT；可选 `--million` 或 `--history 60` | `python -X utf8 -m tools.verify.desktop.live_performance` |
| BIN 批量转换与文本回读，省略 `--samples` 时只使用构造数据 | `python -X utf8 -m tools.verify.formats.conversion --samples <BIN目录>` |
| 构建 Windows 便携版 | `python -X utf8 -m tools.build_windows --portable` |
| 原厂结构盘点，含方程命令按方法跳转的主题编号 | `python -X utf8 -m tools.inspect_chi <EXE> <输出目录>` |
| 只列举本机 USB 候选，不打开串口 | `python -m tools.verify.acquisition.link_check` |
| 数值对照 | `python -X utf8 -m tools.verify.类别.模块 <输入> <输出>` |

## 长时采集性能验收（按需执行）

仅使用生成的 i-t VLRX 输入和自动清理的临时目录，不访问仪器、网络或用户历史。默认 12 万点，测量真实 Python bridge 的接收、预览、无新增点轮询、历史列表及 10 万点阶段快照保存和回读；验证最终原码与输入完全一致、阶段快照逐列与最终记录前缀相同。加 `--million` 才运行百万点；加 `--history 60` 才生成 60 份约 6.4 MB 的独立合成历史文件，额外占用约 384 MB 临时空间。控制台 JSON 为本次实际耗时，不设跨机器的固定速度阈值，不加入默认测试。这些时间包含 Python 数据处理、保存、SVG 生成和序列化前的 bridge 调用，不包括 Windows WebView2 的最终绘制、真实 USB 通讯或实际用户磁盘性能。

## 串口握手、固件信息和 ADC 系数

[link_check](verify/acquisition/link_check.py) 与桌面端共用 [link660](../voltlab/acquisition/link660.py)。默认只列出候选。需要实际测试时，先核对端口、速率和设备，确认工作站空闲、已断开真实电解池且其他程序未使用该端口。指定 `--port`、`--baud` 和 `--isolated` 才执行一次双字节测试。禁止用轮询猜测端口或速率。

输出为 JSON。每次回显记录从写入到读回的毫秒数，包含系统调度耗时。收到意外排队字节、首字节不匹配或等待超限，均不再写入下一字节。握手没有采样、输出或停机命令。它只能确认这一轮收发结果。常规离线测试不会调用实际串口。

另加 `--firmware` 才在握手通过后查询一次版本和日期。只接受完整的 26 字节回复，不重试。界面由“仅测试握手”和“读取固件版本”两个按钮分开选择。

同样条件下，选 `--adc` 可以单独读取已存的 ADC 标定记录，先读首项，再读固定长度的记录。输出仅包含两路、两档的零点和增益及通信信息。不能与 `--firmware` 合用。没有自动校准、写回或实验输出功能。

## 用本地文件核对算法

以下命令使用示例路径，输入目录应含 `chi660e.exe` 和随附样例。输出目录请与原始样本分开。不要使用 Python 的 `-O` 模式，部分工具会以断言核对边界。

```powershell
$sample = 'D:\Reference\chi660e'
$exe = Join-Path $sample 'chi660e.exe'
New-Item -ItemType Directory -Force -Path .\work\checks | Out-Null
python -X utf8 -m tools.verify.analysis.autopeak $sample .\work\checks\autopeak.csv
python -X utf8 -m tools.verify.analysis.points $exe --samples $sample
python -X utf8 -m tools.verify.analysis.graphs $sample .\work\checks\graphs.csv
python -X utf8 -m tools.verify.acquisition.adc $exe .\work\checks\adc.csv
python -X utf8 -m tools.verify.acquisition.serial_settings $exe (Join-Path $sample 'chi660e.cfg')
python -X utf8 -m tools.verify.acquisition.transport $exe .\work\checks\transport
python -X utf8 -m tools.verify.acquisition.firmware $exe
python -X utf8 -m tools.verify.acquisition.calibration $exe
python -X utf8 -m tools.verify.acquisition.ocpt $exe .\work\checks\ocpt
python -X utf8 -m tools.verify.acquisition.ocpt_history $exe .\work\checks\ocpt-history.csv
python -X utf8 -m tools.verify.acquisition.routes $exe .\work\checks\routes
python -X utf8 -m tools.verify.acquisition.replay .\work\checks\replay.csv
```

| 类别 | 模块名 | 输入 | 输出 |
|---|---|---|---|
| [analysis](verify/analysis/) | autopeak、manual、baseline、polarity、processing、corrosion、graphs | EXE 和原厂样例所在目录 | CSV 文件 |
| [analysis](verify/analysis/) | [points](verify/analysis/points.py) | EXE 文件，可加 `--samples` 和样例目录 | 控制台计数 |
| [analysis](verify/analysis/) | impedance、[circuit_layout](verify/analysis/circuit_layout.py)、calibration、cv | EXE 文件 | CSV 文件 |
| [acquisition](verify/acquisition/) | adc、pulse_adc、potential_adc、charge_adc、fft_adc | EXE 文件 | CSV 文件 |
| [acquisition](verify/acquisition/) | [serial_settings](verify/acquisition/serial_settings.py) | 21.02 EXE 和 CFG 文件 | 核对保存的 COM 号与速率，全程离线 |
| [acquisition](verify/acquisition/) | [transport](verify/acquisition/transport.py) | 21.02 EXE 和空输出目录 | 指令布局、停止注入报告。仅在内存中模拟 |
| [acquisition](verify/acquisition/) | [firmware](verify/acquisition/firmware.py) | 21.02 EXE | 信息窗口与实验初始化的版本读取对照，不访问设备 |
| [acquisition](verify/acquisition/) | [calibration](verify/acquisition/calibration.py) | 21.02 EXE | 对照两步读取布局和零点增益计算，不访问设备 |
| [acquisition](verify/acquisition/) | [electrolysis](verify/acquisition/electrolysis.py) | 21.02 EXE | BE 固定与自动量程、电量、截断、终止条件与选择器对照，全程离线 |
| [acquisition](verify/acquisition/) | [dummy](verify/acquisition/dummy.py) | 21.02 EXE | 内置电阻的路由、量程、请求、数值、停止和退出，离线执行 |
| [acquisition](verify/acquisition/) | [ocpt](verify/acquisition/ocpt.py) | 21.02 EXE 和空输出目录 | OCPT 计时、接收、合并、退出及逐次缺失回显 |
| [acquisition](verify/acquisition/) | [ocpt_history](verify/acquisition/ocpt_history.py) | 21.02 EXE 和新 CSV 路径 | 同一合成输入经原厂代码片段与 VoltLab 本地存盘后，按同一分组比较数组 |
| [acquisition](verify/acquisition/) | [routes](verify/acquisition/routes.py) | 21.02 EXE 和空输出目录 | 方法分派和孤立的发送调用，各自单独验证 |
| [acquisition](verify/acquisition/) | [replay](verify/acquisition/replay.py) | 新 CSV 路径 | 合成数据的完整记录、末点缺字节、末块截断和校验失败，逐列重开对照 |
| [formats](verify/formats/) | archive、recovery | EXE 和原厂样例所在目录 | CSV 文件 |
| [formats](verify/formats/) | exports | 同名 BIN、TXT 所在目录 | CSV 文件 |
| [formats](verify/formats/) | macro | 包含 chi660e 子目录和原厂宏的上级目录 | 已存在的输出目录 |

数值核查针对已确认的 CHI660E 21.02 文件，使用本地输入做限定范围的计算对照。运行程序无需导入这些工具。设备的时序、校准与停机能力仍需实机验证。


## WE1 证据复算与批量准备

[固定外接诊断范围](../docs/verification/WE1外接负载核查.md) · [开发复盘](../docs/development/开发复盘与调整.md)

~~~powershell
python -X utf8 -m tools.check --focus we1
python -X utf8 -m tools.verify.acquisition.we1_records <JSON文件...> --output <新目录> --vlt --preview --require-pairs
python -X utf8 -m tools.verify.acquisition.we1_records <JSON文件...> --output <新目录> --audit-only
python -X utf8 -m tools.build_we1_check <输出根目录>
~~~

前三条均离线运行。导出会逐值回读 CSV、VLT，并重开桌面程序的每个通道。PSA 的沉积监测单独导出，不与溶出电位共用时钟。历史失败输出 review 及原因，返回非零退出码。--require-pairs 要求七种标准程序的正反向当前证据，缺项写 missing。输出目录必须不存在。

最后一条仅在本机打包，不会运行实验。构建名含驱动修订。固定诊断 EXE 无参数不打开串口。`--firmware --we1-connected --port <已核实端口>` 只查询固件。显式 `--suite --we1-connected` 才执行六种方法的正反向，已完成整组真机检查。另加 `--rde-disconnected` 才包含 HMV，要求背面两个 RDE 孔确实空置。每个方法独立结束、关闭并输出完整 JSON 行，首个失败终止整组。

整组诊断输出的 .jsonl 日志可直接作为 we1_records 的输入，逐行复算和归档，失败行保留原因。无需手工拆分或创建临时 JSON 副本。
