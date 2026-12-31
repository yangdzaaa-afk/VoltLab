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

## 非零 i-t 静置尚缺的具体证据

方案默认 `qt=2 s`。原厂 i-t 回放共用的 `tools/verify/acquisition/ocpt_run.py` 宿主初始化将字段 `0x1610` 置 0，`tools/verify/acquisition/dummy.py` i-t 外接负控制亦未覆盖非零该字段。PSA 静置有自己的方法证据，不能照搬到 i-t。现有 i-t 主请求只编码定时采样。要实现真实静置，需要原厂非零 i-t 路径的逐条外接命令/等待/中止回放，以及静置期间真实端子电位、电流保护和关断的现场核对。目前明确拒绝非零静置，不默认为零、不以 sleep 冒充电化学静置；本次无需静置时可由用户明确设为 0。

## 云端回归

以内存注册表替身、已有 USB 字节回放和正式 `voltlab.__main__.main`、Windows/Api、计划审核/开始、VLT 保存重开进行验证；本轮 17 项样品与启动相关测试通过。合成资料只存在于测试，未写入真实 Windows 注册表、未开启物理串口、未核准实际样品。
