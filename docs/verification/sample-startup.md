# 本机样品 i-t

## 当前采集窗口

从实验设计的「样品测量」进入「接线与保护」。Windows 原生对话框列出可唯一识别且未锁定的 CP210x。按实际接线填写负载、参比电位范围及最大电流，核对后在窗口中选择「核对并测量样品」。设置不会开启输出，测量前仍会检查端口、序列号、固件、硬件配置和校准。最大电流按 ADC 读数逐点检查，无法代替硬件保护或独立断电确认。

这组设置只在当前窗口生效，不能从网页参数或项目文件注入。已登记的限制保留，历史窗口不可配置。没有登记文件也可在本机窗口设置，日常使用无需命令行。

Windows 核对命令 `python -m tools.verify.desktop.sample_window` 禁用真实串口和远程连接。用正式 WebView2、原生设置窗和模拟 USB，0.55 V vs. RHE 减去总偏移 0.30 V 后数字设定为 0.25 V，面积 0.25 cm²、12 点、退出、VLT 重开通过。没有给真实样品施加电位。

## 可选的预登记方式

Windows 实验电脑完成独立样品接线、允许电流/电位、启动偏差、超流停止和故障关断验收后，由技术人员一次性登记实际核准资料。登记不枚举或打开仪器。

```
start.cmd --register-sample-profile "<核准 JSON 文件绝对路径>" --sample-profile-sha256 <独立核准的 SHA-256>
```

现有 `start.cmd` 的 `%*` 会透传登记参数。之后普通双击或 `python -m voltlab` 无需输入任何参数，读取当前 Windows 用户的明确登记；每次运行仍须人工核对端口、接线和保护条件，并确认开始。无登记时保留原有离线与台架功能，不检查设备，不自动加载当前目录、项目或浏览器配置。

清除登记（不打开仪器或解除设备故障联锁）：

```
start.cmd --clear-sample-profile
```

## 核准资料

UTF-8 JSON，严格字段，无默认值：

| 路径 | 要求 |
|---|---|
| schema | `voltlab.sample-local-profile/1` |
| softwareVersion | 核准时实际 VoltLab 版本，与启动版本相符 |
| firmware.version / revision / configuration | 当前实现 22.02 / 2022-10-11 / 0 |
| device.port | 核准本机 COM 端口 |
| device.vid / pid | CP210x：十进制 4292 / 60000 |
| device.serialNumber | 核准 USB 设备的实际唯一枚举序列号 |
| approval.connection / evidence | 样品接线描述、独立现场核准证据标识 |
| approval.maxCurrentA | 样品核准电流限值（A） |
| approval.minPotentialV / maxPotentialV | 样品核准原始参比电位窗口（V） |
| approval.startupToleranceV | 经核准的实际启动电位允许偏差（V） |

登记保存于当前 Windows 用户 HKCU\\Software\\VoltLab 的 `ReviewedSampleProfile`，同一个注册值存储核准字节和摘要。摘要只检查内容一致性，不是数字签名或来源证明；用户可写项不能证明仪器安全或代替物理保护。实际连接按 COM、VID/PID、唯一 USB 序列号匹配，并在设备租约内再次匹配；既有固件、ADC 配置、标定、关断及故障联锁保留。

## 样品 i–t、CV、LSV 的起始电位静置

实验设计中的 `qt` 随单项和序列一起冻结。零秒沿用原请求。非零时下发起始电位、清辅助偏置、切监测滤波，再用通道 1 读取电流。静置期间显示剩余时间和有符号电流，按实际量程及校准检查限值。静置读数单独保存主机毫秒与 ADC 原码，不混入横轴、正式点数或电量。大电位 i–t 的独立偏置只用粗调字，主请求另有低位微调。两种数字设定分别核对接线保护范围。

用 CHI660E 21.02 和 `python -m tools.verify.acquisition.sample_quiet <用户提供的程序>` 在内存中对照监测路径。覆盖定量程、扫描自动档、双极性及跨档电位，共 20 条正常和用户中止路径。对照逐条命令、等待、静置解码、主请求、退出。静置中止走原厂空闲序列，正式采集不启动，零点不生成空白 VLT。保留诊断，序列中止。记录缺失、越限、超时和退出未确认均不续跑。监测由主机计时，间隔取决于往返延迟，不能视为硬件连续限流。

Windows `tools.verify.desktop.sample_window` 以正式中文窗口及模拟串口验收静置中止，人工等待取消或确认，三种方法重开分别为 12、160、100 点。试验未用真实电解池，现场结果另列。静置读数和设备回显不能替代独立仪表核对端子输出。

## 云端回归

以内存注册表替身、已有 USB 字节回放和正式 `voltlab.__main__.main`、Windows/Api、计划审核/开始、VLT 保存重开进行验证；本轮 17 项样品与启动相关测试通过。合成资料只存在于测试，未写入真实 Windows 注册表、未开启物理串口、未核准实际样品。
