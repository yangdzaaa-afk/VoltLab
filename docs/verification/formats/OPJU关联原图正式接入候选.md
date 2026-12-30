# 关联原图 OPJU 产品接线与启用门

## 已取得的原生证据

950beb6 的私有 Windows/Origin 双图窗专项通过：初次打开 VLSource:1 / VLFit:2，两个 View 渲染标志完成，各自实际工作表绑定和逐点数值正确；改名、编辑、另存重开保留修改；删除源图后重开只剩 EditedFit:2。

随后用同一固定事件生成并留存实际候选模板（63291 bytes，SHA256 `c1996e43790b435b6fdbb95c74f82751e2ccd5a89b078b3ece6d3e35a7d7b3f6`；规范化 ASCII/LF 事件 SHA256 `8b1e3ec9b835d68bab086f22a4788d1ef29814cf06bde282ff140691efd303ec`），完整架构为 Plot, Raw, Results, Record, View, Style, Text, Fit 及各自后缀 2 的 8 表。此留存二进制仍需通过真实产品路径和 Cdl 原生验收；不能以上次临时生成的模板通过推定新二进制已验收。

## 产品候选行为

- 现有单图 OPJU 工程模板、默认导出格式、现有阶段图出口均不变。仅当前 Tafel/Cdl 拟合且关联图独立模板真实可用时，按设置导出才提供明确的「仅当前图（默认）／包含关联原图」选择；其它已选 PNG/PDF/Excel 等仍只当前图。没有模板时保持直接单图流程，在默认导出设置显示关联图不可用原因。
- 用户明确选择关联原图时，由 `exportRelatedOpju` 使用现有冻结选择、同一个渲染锁、完整原始数据、当前实际拟合视图和既有 raw_view 规则，预先核对两套工作表后才打开一个保存位置。原图与拟合图各保留真实曲线、数据列和条件；源数据片段仍标记片段。未支持的图（例如尚未验收的多栏图例）在保存位置之前拒绝、不会自动替换成单图或其它格式。
- 单独的 `pair_worker` 复用已验证的 Orglab 写入/逐列回读逻辑，明确校验固定的 16 表架构；工作进程重新验证自己内置模板的二进制 hash。不接受来自用户、环境变量、项目文件、浏览器或配置文件的可执行模板路径，也不操作真实仪器。
- `pair_runtime.TEMPLATE_SHA256 = None` 是明确的未启用状态；即使模板存在，仍不能导出。完整二进制 hash 是执行门，固定事件 hash 和架构必须在候选验收中核对。正式单图模板 hash 不变。冻结发行版仍不宣称支持。

## 最小真实产品验收（隔离测试 checkout）

1. 在独立 Windows 验收 checkout 应用此补丁，先将已留存、已核对 SHA256 的候选二进制复制到 `voltlab/reporting/origin/pair.opju`。只在此隔离 checkout 的源代码中，把 `voltlab/reporting/origin/pair_runtime.py` 中 `TEMPLATE_SHA256 = None` 替换为上面的精确 SHA256 字符串。不得用其它模板，也无任何运行时绕过开关。正式分支在验收通过前仍为 None。
2. 在明确允许私有 Origin 会话的情况下运行：

```powershell
python -m tools.verify.origin.related_product --allow-host
```

脚本使用真实桌面 API、真实独立 Orglab 子进程、真实安全独占发布（只替换文件选择器以保存至临时目录）。分别生成 Tafel/Cdl 关联 OPJU；私人 Origin 实际打开每个文件，核对独立图窗及两组数据表、实际绑定、逐点数据；随后修改 Cdl 拟合对应工作表值、图线宽度、图窗名，另存并在新私有会话重开核对。源工程哈希未变，不碰用户文件，关闭私有项目并清理临时数据。
3. 还需在真实工作台确认当前 Tafel/Cdl 图的「仅当前图」和「包含关联原图」选项，保持其它格式范围只当前图；文件位置取消不写、缺少模板/曲线不兼容的提示明确。云端已执行真实 JS 控制器选择与 Python 桥接数据契约专项，不将其误称为原生 WebView2 验收。

只有真实验收通过才在正式源代码审查 pin 此确切模板 SHA256，并将对应二进制作为受信内置资源。若不通过，保持 None，既有单图功能不受影响。

### 950beb6 新模板的实际产品验收补充：待 Cdl 重开闭环

在隔离 Windows checkout 将上述留存模板的精确 SHA256 pin 后，实际产品路径已成功导出 Tafel/Cdl，并由真实 Origin 初次打开；Tafel 为 VLSource:1 / VLFit:2，Cdl 为 VLSource:5 / VLFit:2，各 View 标记正确、实际源列与逐点绑定通过。Cdl 改名、工作表修改、线宽修改另存后的重开检查，旧脚本在复合断言 `op.open(...) and Path(op.path("p")).resolve() == ...` 失败。不能区分 Load false、目录不符或文件生命周期因素；旧脚本临时目录清理，没有留存工程用于诊断。因此不宣称 Cdl 完整原生编辑重开验收已通过，也不重复已证 Tafel。

仅修订验收脚本生命周期和证据，产品路线、模板哈希、工作表契约、逐点绑定与编辑断言均不改。使用和多栏图例验收相同的独立 Python spawn job、私有 Origin guard 与显式关闭机制。Cdl 产品导出（自身独立 Orglab worker）、必要的初开核对/编辑/另存、进程完全退出后的第二次独立打开分三段，不存留上一段的 Graph/Worksheet/COM 句柄。保存后父进程核对目标和源工程哈希；每段 stdout/stderr 保留，额外日志明确区分 Load 返回、实际工程目录和项目名、期望目录、文件大小及 SHA256。

下一次仅进行 Cdl 编辑重开验证（仍在原隔离 checkout 中，保持精确模板 pin）：

```powershell
python -m tools.verify.origin.related_product --allow-host --cdl-reopen-only --review <新空目录>
```

由于前次临时 Cdl 工程已消失，必须重新走一次真实 Cdl 产品导出，并在必要的编辑会话中保留原有初开绑定检查；不另跑 Tafel，也不额外重复其它首次打开验收。该目录由工具独占创建，保留两个合成 OPJU、已冻结 16 张工作表（columns.json/数值列）、三段原始日志、projects.json 和失败时 failure.log。目录外不改变用户文件。若未指定审查目录，失败时仍保留并打印自身临时目录；成功时才清理。修订后的原生结果仍待查。

## 2026-12-30 独立 Windows 正式路径验收及启用

上面 `None` 是验收前的候选阶段。使用同一固定事件与16表结构从独立私有 Origin 2027 生成并保留实际二进制模板（63,291 bytes，SHA-256 `c1996e43790b435b6fdbb95c74f82751e2ccd5a89b078b3ece6d3e35a7d7b3f6`，事件 LF SHA-256 `8b1e3ec9b835d68bab086f22a4788d1ef29814cf06bde282ff140691efd303ec`），隔离测试源以该精确常量 pin 后通过正式桌面 API 的实际 Orglab 导出。原生产单图 `empty.opju` 未改变。

- Tafel 原生首次打开实际 `VLSource` 1 条、`VLFit` 2 条；Cdl 实际 `VLSource` 5 条、`VLFit` 2 条；原生逐点数据及真实工作表绑定断言通过。
- 第一次 Cdl 修改另存后重开因同进程/打开诊断不足失败。随后只对 Cdl 使用三个独立进程分别正式导出、实际原生编辑保存、关闭前一进程后重新打开。`Origin Load=True` 且项目目录匹配；编辑拟合图改名为 `EditedFit`，改数据、线宽为5，真实重开继续为 `VLSource:5, EditedFit:2`；逐点、独立绑定及编辑断言全部通过，原始工程 SHA 未变。原始工程 59,846 B SHA `d49b6e27e7a05f164f509ea6ee6fb8359fe0b6130fdbc4e121f9d8a2169d8039`、修改工程 78,652 B SHA `c5d00f2ffe77877c567058b3e807a5e9437dd5a9cd46150cf9f33fbc5ef1216f`。

据此正式源码仅 pin 上述精确模板并与产品打包配置一起内置。用户在支持的 Tafel/Cdl 模式可明确选择包含关联原图；仅当前图仍为默认，关联图多栏或其它未支持的组合、缺组件或模板校验失败仍拒绝。此证据不表示在无全套 Origin 的独立 Orglab 环境、冻结发行版或实际仪器上已验收。
