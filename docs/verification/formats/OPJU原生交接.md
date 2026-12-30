# OPJU 原生工程开发交接

本文记录基于 main 的 564d03d 开发的独立写入方案。交接时尚未接入正式桌面导出。后续 `2151b3b` 已接入，详见[正式窗口及 Windows 实测](OPJU正式入口云端核查.md)。Windows 核查使用独立 Orglab、Origin 2027 和临时合成数据，不触及用户项目、SSH 和工作站。

## 原理和依赖

[OriginLab 的 Orglab 文档](https://www.originlab.com/doc/orglab/orglab)只支持工作表操作。本机实际使用 Windows x64、Python 3.13、pywin32 和已注册的进程内 COM 组件 `OrgLab1040.Application` 写入自包含 OPJU。写入进程不启动 Origin，不操作图窗。没有复制、注册或分发专有 DLL。实验电脑无完整 Origin 且只有可合法使用的独立 Orglab 组件时仍需验收，组件缺失时应提示，禁止悄悄改成其他格式。

[空工程](../../../voltlab/reporting/origin/empty.opju)由[生成工具](../../../tools/verify/origin/template.py)在隔离实例中建立，不含用户数据。模板附加固定的 [ProjectEvents.ogs](../../../tools/verify/origin/ProjectEvents.ogs)，初次用 Origin 打开时从本工程数值列生成原生图，标记保存在 View 表第二行。只读工作表创建图，不读外部数据或执行任意用户脚本。不修改全局设置。用户应知悉首次出图依赖 Origin 允许工程事件执行。只对本软件自建的可信模板及合成输出运行该验证，不更改安全选项。若环境禁用项目事件，仍可取回表格，无法保证自动出图。

## 对接入口

以下片段在仓库根目录的源码环境运行，输入为选定的原始曲线和选项副本。

```python
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from voltlab.workflow.pipeline import prepare
from voltlab.reporting.origin import sheets, specification, transfer

result = prepare(items, options)
spec, png = specification.build(result, items, options)
with TemporaryDirectory(prefix="voltlab-origin-") as tmp:
    folder = Path(tmp)
    transfer.write(folder, sheets.sheets(spec))
    subprocess.run([sys.executable, "-X", "utf8", "-m", "voltlab.reporting.origin.worker", tmp],
                   check=True, timeout=180)
    opju = (folder / "figure.opju").read_bytes()
```

- `paper.chart(..., native=...)` 复用同一次 PNG 渲染的曲线、坐标范围、时间显示单位、符号和图例。复杂填色、文本标注及尚未支持的图元明确失败。不要把预览位图贴入工程冒充原生图。
- `specification.build` 另支持 `bounds` 和 `partial=True`，不自行决定采集身份或截取前缀。上层应锁定同一次测量、已提交前缀和同一份分析选项。保留 VLT 原件。
- 工程内 Plot 是实际的原生数据绑定，Raw 是原始及辅助列，Results 是计算结果，Record 含来源、条件、参数和说明，Fit 记录已支持的拟合量，View、Style、Text 供固定出图事件读取。Tafel 每条曲线的测量点和回归线分别显示，`rows.tafel` 中按原曲线顺序保存斜率、截距、R²，Excel 增设拟合表。
- `transfer.write` 只在专属空临时目录写无 pickle 的 NPY 和 JSON，`worker` 校验固定模板摘要后在独立 Python 进程写入并重开、逐列检查工作表。模板重建可能因宿主时间信息产生新摘要，修改时需同步事件源码、模板、摘要，并重新用真实宿主核查。
- 后续由云端对接桌面控制器、组件可用性、另存对话框、成对输出及取消/失败保护、阶段快照、资源声明和离线回归。耗时的 COM 过程不应占用全局桌面锁。不要让用户输入选择 worker 代码、模板或脚本路径。

## 证据和边界

两条合成 LSV，每条 101 点，明确总偏移 0.2 V 和面积 0.5 cm²。独立 Orglab 写入及全表重开核查通过。独立 Origin 2027 重开生成一张图，图内两条独立原生系列分别绑定 Plot 的 B、D 列。X 范围 −0.424 至 0.824 V vs. RHE，步长 0.2 V，Y 步长 0.1 mA cm⁻²。原生导出预览可见中文图例、第二条曲线的指定颜色、虚线和圆点，图例在框内。

### 2026-12-30 单文件迁移、编辑和再次打开

在 `04f2b1f` 的实现上运行[真实宿主核查](../../../tools/verify/origin/reopen.py)。需要 Windows、启用断言的 Python、上述 Orglab 组件、Origin 2027、`originpro` 和[私有会话入口](../../../tools/verify/origin/template.py)依赖的本机 `origin_session.py`。只有明确获准启动独立实例时才运行。加 `--reopen-only` 可仅复查 LSV 的编辑与删除。

```powershell
python -X utf8 -m tools.verify.origin.reopen --allow-host
```

每份合成工程在 Orglab 回读后只移出一个 OPJU。打开前已清除写入目录和中间文件，目标目录只含 `仅工程.opju`。首次打开和另存后重开分属不同的 Python 子进程和私有 Origin 进程。检查实际目录、项目名、View 第二行标记、Raw / Results / Plot / Fit 的数值列、图窗数、各系列绑定、颜色、线型、线宽、符号、轴范围、步长、标题及适用的图例。源文件与另存文件分目录存放。

- **改名和编辑**　LSV 图改名为 `EditedCurve`，把 Plot 的 B 列第 51 行从 0 改为 0.1523，第一条线由 3 pt 加粗至 5 pt。另存退出后，新进程中恰有一张改名图，线宽仍为 5 pt，Raw 不变。从图中曲线 `[EditedCurve]1!1` 直接读取第 51 点为 0.1523，确认仍绑定工作表。
- **主动删图**　从相同源文件的另一份副本删除图窗并另存。换进程打开后图窗仍为零，表中数值保留。两个输入工程另存前后的 SHA-256 均相同。

另六份工程均通过首次打开、另存、退出和新进程重开。末轮还从合成输入独立核对以下数值。

| 工程 | 实际核对结果 |
| --- | --- |
| CV | 201 点按往返顺序保留，图中电位逐点等于原始电位加 0.2 V。 |
| i-t、CP | 原表末点 120 s，图中为 2 min，横轴标题为 `Time (min)`。CP 电位另加 0.2 V。 |
| EIS | 原表频率从 10 kHz 至 1 Hz，Nyquist 图中 −Im(Z) 为正。以毫米读取的图层宽高比与两轴跨度比在相对容差 0.002 内一致。 |
| Cdl | 五组 CV 保留十列原始值。扫速 20 至 100 mV/s，Δj/2 从 0.04 至 0.20 mA cm⁻²，间隔 0.04 mA cm⁻²。按显示单位拟合的斜率为 0.002，对应面积归一化电容 2 mF cm⁻²，截距 0，R² 为 1。 |
| Tafel | 三个提取点与回归线的两个端点分属两个原生系列。斜率 −60 mV/dec，截距 −60 mV，R² 为 1。 |

首版工具曾在冷启动时遇到一次 `op.open` 返回假，原因未确定。加入私有会话显式初始化 `op.new()` 和路径核对后，连续两轮完整核查通过，无自动重试。末轮四个独立进程均已退出，临时样本已清理。

以上证据限于本机 Origin 2027。仅装 Orglab 的独立电脑、其他 Origin 版本、特殊坐标、多栏图例、多图窗、所有方法及桌面入口仍待验收。本次没有重跑 Tafel 与 Excel 的普通离线回归，也没有验证跨电脑像素级一致性。
