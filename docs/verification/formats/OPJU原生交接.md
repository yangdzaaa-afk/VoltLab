# OPJU 原生工程开发交接

本分支基于 main 的 564d03d，处于开发中。未接入正式桌面导出，不能把导出偏好当作已可使用。Windows 当前只核查独立 Orglab 和 Origin 2027，使用临时合成数据，不触及用户项目、SSH 和工作站。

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

这个开发断点尚未验收另存后的重开、主动删除图窗、不同 Origin 版本、独立无 Origin 的电脑、特殊坐标/多栏图例、多图窗和所有方法。Tafel 与 Excel 的普通离线回归尚未在此断点执行。不要从单个例子推断全部图型和样式等同。
