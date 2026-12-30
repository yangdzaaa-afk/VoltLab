# 单曲线原生 OPJU 图例回归验收

基线 `c304eb05280410ce601344e8afffe363a079132f`。首次冻结版独立 OPJU 五个输出的工作表回读通过后，真实 Origin 2027 打开显式开启图例的单曲线 LSV 时，图窗与曲线已生成，但 Legend 对象不存在、View.rendered 仍为 0。用同一合成输入经原有 1040 Orglab 路径可复现，关闭图例则正常；失败不是独立写入或冻结打包造成的损坏。失败文件与通过的模板内固定 ProjectEvents 区段完全相同，1040 可完整读取 Plot、Raw、View、Style、Text。

修复仅在固定事件的单曲线且启用图例分支中先执行 `legend;`，再继续原有链接文字、字体、位置与样式设置。官方 [Legend 命令](https://docs.originlab.com/labtalk/ref/legend-cmd/) 定义无参数命令创建缺失的图例或更新当前图例。多曲线既有图例逻辑不变；关闭图例仍删除 Legend，渲染标志仍只能在完整脚本完成后置 1。

所有实际宿主验证在同一无仪器参与的开发机、隔离 PID 审核的 Origin 2027 私有实例中完成；没有触碰用户 Origin 会话或真实实验数据。全部载体来自既有合成测试工作簿，并用更新后的固定事件重新生成，载体数量和 schema 不变。另为 manifest 钉住 LF、OPJU 钉住 binary，防止 Windows checkout 的 CRLF 变换造成固定哈希失败。

## 重新生成的固定模板与哈希

| 模板 | 字节数 | 原生模板 SHA256 | ASCII/LF 固定事件 SHA256 |
|---|---:|---|---|
| single | 43250 | `e0e1ee6637e69261794018e21e8d6156c448a04c048c906e2b9fe568f665066c` | `5df45e6c435dbb240e063aa035c6136516361aeecf1ba190b4e515caeed4eed2` |
| multicolumn | 43299 | `16491cd63dd2fc71fc88f0155811b4a5a69abf1e081a5b452512fc2bbb5a5356` | `8ce67225346bccdf41d824c3a1547eb61f12a22ba451594e395865c0395aefae` |
| pair | 63336 | `8ece482378265ca6c4f40d2983e13b57c77462091594e9b66c55ce17e68be94d` | `43fc49f48488fb04e63f69838fdbff417cc4d3308348ef5444d8ce941fc65756` |

## 九个重新生成的独立载体（无新增）

| 变体 | 载体 | OPJU SHA256 | manifest SHA256 |
|---|---|---|---|
| single | single-lsv-4 | `8278fa4df5bd9bd293442b4c5253b505460998b8726d9276d7b5332082f4c1b3` | `3f7ff916ebeffef1de50573acc14b90025e0500840998f10becc7fa34899600c` |
| single | single-base | `dd4182922fe8cfaab1beec81e86040613b20edba7df8cf34d3ced83ee2d991c3` | `9b3707d2abc328a8298d23476a52ab47e50af322580241f3ed6f63426414a75e` |
| single | single-eis | `01d7c9402fdb59db021e35d6a82e058a5239d7dda8508be3ace29da89471069f` | `751af36736bc902e7cf47103f223b9ef79c7111a3a81d13db58b2798e2b6cc40` |
| single | single-tafel | `93d90107a7e3f6f6cb36f30c7a59661eea6298d5b06532f6f391025a6e7c2487` | `f53317795fe0bf418bd91aa791bd6614813550731bb791240d5bd7d9b4fe77b4` |
| single | single-cdl | `dc91b224c28f64404f2e8f59b7e4b97b916a31f8ccef0dbe1b43bd9d9a85e99c` | `321324f3d4af0108f68a2557d908c423bda518a5dc27e5e871ffe8d714b24e42` |
| multicolumn | multi-base | `4f1c766a8f4df3a1e2b9f5aeaade18c21e55b7dcdd9f8981385af000d8cc63b0` | `89fcce162cfd6df58366a3ccf94910bf94d8c94956309702cebcd3dd90997bf5` |
| stage | stage-it | `f4381da2c414207e465c0c88422267fc44fb45a4d890a64717896a2731045c9a` | `50d8451ee322f8cf0519a148a706134c615acd1209fd297c127240433fd10d79` |
| pair | pair-tafel | `37a259a206223185b8b60dd6d733ad695f7ec6a488f130f0425ffa76db6fcf29` | `174961c9a79889254c9d37b03872f161d2b9d6336442dd5e652208436b1f05a6` |
| pair | pair-cdl | `53d4e821a9c959d3f6e7fd2af09387df79b09e48d84160092806bd93ec5bbbec` | `ab8ee6109bb85022255505117c3279b4f1cef7a1b38619f148b9e46cb70e3ff4` |

九种固定载体独立直写、1040 全字段回读合计 11,234 个单元格，9/9 均通过真实 Origin 原生打开与相应图窗检查。覆盖单图常用分析、8 条曲线多栏的绑定/顺序/来源、28 点阶段图的 8 列原始数据，以及 Tafel（1+2 曲线）和 Cdl（5+2 曲线）两独立图窗。独立与 COM 两路单曲线图例开关的实际公开桌面 API 四种组合全部通过；开启时存在联动 Legend，关闭时没有 Legend。独立开启图例的项目修改实际数据及线宽、改名、保存，再重开后实际曲线仍跟随修改值、图例链接保留且不重新生成。

复现单曲线宿主接受检查：

```powershell
python -X utf8 -m tools.verify.origin.legend --allow-host --review D:\Path\new-empty-review
```

源码/冻结版独立导出检验仍使用 `--check-standalone-opju <新空目录>`。本报告仅记录修复后原生模板、载体及源码公共 API 的宿主证据，不把之前失败的冻结 EXE 宣称已修复；修复后的完整冻结版应重新构建、从真实 bundle 导出并在接收端原生重开。
