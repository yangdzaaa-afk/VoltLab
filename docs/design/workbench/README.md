# VoltLab 工作台样稿

打开 [index.html](index.html) 即可本地浏览。试试「回放 i–t 测量」，随后选定分析区段，定位参加计算的数据行，保存版本，再从「保存与导出」下载绘图工程和预览。样稿使用合成数据，只在浏览器保存工作状态。

[设计说明](../工作流与界面方案.md) · [正式软件指南](../../guide.md)

## 可编辑的样例图

| 记录 | Origin 工程 | 同图预览 | 在 Origin 2027 中检查过的内容 |
| --- | --- | --- | --- |
| 线性扫描 | [OPJU](figures/NF-07-LSV.opju) | [PNG](figures/NF-07-LSV.png) | 241 点，RHE 电位、几何电流密度、原始参比电位及电流 |
| 阻抗 | [OPJU](figures/NF-07-EIS.opju) | [PNG](figures/NF-07-EIS.png) | 48 点，实部、负虚部、频率及虚部，横纵单位与画面比例一致 |
| 恒电位计时 | [OPJU](figures/NF-07-IT.opju) | [PNG](figures/NF-07-IT.png) | 121 点，时间、电流密度及原始电流 |

每对文件均重开核对过坐标、主刻度、列数据和预览。修改 Y 列后原生曲线会更新。样稿下载的是完整曲线文件对。界面上的读数辅助线、区段高亮和参数修改不会写入这批样例。

## 复现

命令从 VoltLab 仓库根目录运行。用现有 Python、NumPy、Matplotlib、Pillow 与共享绘图预设生成合成数据、原始参比 PNG，并记录每张图的坐标框位置。

```powershell
python -X utf8 -m docs.design.workbench.generate_examples
```

Origin 核对脚本需使用已安装的 Origin、OriginPro Python 接口和绘图技能中的脚本。添加 `--output` 时另需已经注册的 Orglab 组件，目标目录须尚不存在。脚本仅操作独立 Origin 会话和合成数据。本地已使用 Origin 2027 与 `OrgLab1040.Application` 验证。

```powershell
$skillScripts = "$env:USERPROFILE\.codex\skills\scientific-ppt-illustration\scripts"
python -X utf8 docs/design/workbench/check_origin_examples.py --skill-scripts $skillScripts --allow-origin
```

浏览器检查使用 Playwright 和 Chromium。工作环境已安装 Playwright 时可通过 `NODE_PATH` 复用。可选的 `CHROMIUM_PATH` 指向已有 Chromium，可选的 `SHOTS_DIR` 指向允许写入的截图目录。脚本会在本机环回地址验证交互和文件下载，退出时关闭浏览器和测试服务。

```powershell
node docs/design/workbench/check_workbench.cjs
```

实验电脑不装 Origin 的部署尚未验收。正式接入需验证 Orglab 版本和许可、图页模板的适用范围、任意数据和图形配置的导出，以及 PNG 与 OPJU 的一致性。
