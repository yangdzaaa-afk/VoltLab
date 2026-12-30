# 在实验电脑上安装与运行

实验电脑同时负责操作界面、USB 采集、实时图和保存。另一台电脑可以打开复制出来的 VLT 或项目。SSH、RustDesk 只在需要远程协助时使用。

## 第一次启动

1. 在 USB 连接工作站的 Windows 电脑上准备 `VoltLab Studio.exe`，可放在当前 Windows 用户的应用目录中。便携版含运行依赖。Windows 需要 Edge WebView2 运行时和识别 CP210x USB 串口的驱动。
2. 退出原厂辰华程序。双击 VoltLab，从右上角 USB 菜单进入“工作站检查”。连接默认为“本机 USB”。即使机器配置了远程验收，只有主动切换到远程选项才会使用 SSH。在设备管理器确认 CP210x 的 COM 编号。编号可能在更换电脑或 USB 口后变化。
3. 开始前选择实际接线对应的检查项目。断夹输入和内置电阻检查要求所有电极夹脱离电解池。外接 WE1 检查要求已核对指定的无源模拟电路。使用检查窗口显示的固定参数和范围。
4. 采集中看当前曲线、收点和阶段。可以添加标记或发出停止请求。结束后从“实验历史”打开，确认记录状态和通道。用“另存整份记录”复制 `.vlt`，或保存包含多条曲线及设置的 `.vlproj`。

默认记录目录为 `%LOCALAPPDATA%\VoltLab\Sessions`，属于当时运行软件的 Windows 账户。更新应用不需要迁走记录。保存历史时保留同一份 VLT 中的原始通道、标记和分析设置。

## 无 Origin 的科研图导出

实验电脑不需要安装 Origin 或 OrgLab。对支持的普通科研图、阶段快照及 Tafel/Cdl 关联原图和拟合图，在分析页或实时图选择 OPJU，VoltLab 直接离线生成原生工程文件。保留工作表数据与图窗绑定，不用图片或只有数据的工作簿替代。未覆盖的特殊图、工作表结构或超出明确文件预算时，会在导出前或完整校验时拒绝；可以保留原始 VLT 或由用户明确改选其他格式。

把 .opju 移到有 Origin 的个人电脑即可打开；首次生成原生图窗需要按 Origin 自身的工程事件安全提示处理，不需要改变安全设置。事件禁用时工作表仍可读取。支持的图窗可在 Origin 内修改数据、曲线样式并另存重开。

独立导出自检仅使用合成数据、显式的新空目录，不连接或枚举工作站，不调用 Origin 或 OrgLab：

~~~powershell
$exe = '<安装目录>\VoltLab Studio.exe'
$out = Join-Path $env:TEMP ('VoltLab-opju-' + [guid]::NewGuid().ToString('N'))
$p = Start-Process -FilePath $exe -ArgumentList ('--check-standalone-opju "' + $out + '"') -WindowStyle Hidden -Wait -PassThru
Get-Content -LiteralPath (Join-Path $out 'report.json') -Encoding UTF8
~~~

报告 ok: true 表示该自检中的独立写入及数据回读成功；frozen: true、from_bundle: true 和 imported_com: [] 分别记录便携包运行、模板随包和未加载 Origin 接口。自检不等同于真实样品或实际仪器的验收。

## 检查本机安装

0.56 增加了本机安装检查。它核对 WebView2 是否已安装、在默认记录目录写入并回读临时文件、列出 Windows 看到的 CP210x 串口及本机的退出保护状态。它不会打开串口，不需要配置远程连接。报告中的端口枚举不能确认固件版本、实际接线或设备是否已进入空闲状态。

~~~powershell
$exe = '<安装目录>\VoltLab Studio.exe'
$report = Join-Path $env:TEMP ('VoltLab-local-' + [guid]::NewGuid().ToString('N') + '.json')
$p = Start-Process -FilePath $exe -ArgumentList ('--check-local "' + $report + '"') -WindowStyle Hidden -Wait -PassThru
Get-Content -LiteralPath $report -Encoding UTF8
~~~

`blocked` 为 `true` 时参照下方的设备退出说明。空的 `ports` 表示当前没有枚举到匹配的 USB 串口。WebView2 未安装或记录目录不具备读写条件时，自检会在 `issues` 中说明原因。

## 安装后的台架验收

0.55 增加了断夹和内置电阻验收命令。执行前确认仪器空闲、退出其他采集程序，所有电极夹脱离外部电路，包括 WE1 模拟电解池。确认 COM 编号后，从实验电脑运行已安装的程序。提供一个已有目录内的新日志文件名。

~~~powershell
& '<安装目录>\VoltLab Studio.exe' --local-bench --port COM3 --isolated --method OCPT --log 'C:\已有验收目录\ocpt.jsonl'
~~~

用 `--suite` 替换 `--method OCPT` 一次核查 25 种方法。每项从同一个桌面采集接口启动，核对实时预览和标记，结束后重新打开 VLT 检查原码、通道和退出状态。首个异常会终止后续采集，日志保留失败原因和已有记录名。仍接 WE1 模拟电解池时，使用[外接负载验收](development.md#we1-固定诊断与离线复算)的入口。

## 确认设备退出

0.57 起，采集期间点窗口右上角的关闭按钮，会先请求停止采集并保留窗口。等界面显示退出结果和保存状态后，再关闭窗口。固件查询等短时检查也会等操作结束后再允许关闭。采集刚启动时的关闭请求也按同一规则处理。任务管理器强制结束软件或突然断电时，软件无法保证完成退出序列。

“端口已关闭”只表示 Windows 串口句柄已释放。“退出序列已发送”表示程序完成了协议中的退出步骤。端子上的实际电压或电流仍由现场仪表核验。

如果上次退出未确认，0.56 会在同一 Windows 账户下保留该 COM 口的状态。先保持接线，现场检查并断电重启工作站，再按 WE1 检查窗口的恢复提示操作。不要通过删除状态文件或换旧版程序跳过检查。保留原始失败记录供复核。0.54 和 0.55 使用的状态文件名可能与 Windows 串口设备名冲突，台架应使用 0.56 或以上版本。

目前的可用入口和逐方法证据见[方法覆盖](verification/方法覆盖.md)及[台架限制](verification/WE1外接负载核查.md)。用户自定义实验参数、真实电解池和 RDE 实际转速尚待验收。
