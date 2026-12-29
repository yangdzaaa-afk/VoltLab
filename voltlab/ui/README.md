# 桌面界面

[项目首页](../../README.md) · [Python 控制器](../desktop/controllers/) · [布局与打包检查](../../tests/desktop/test_package.py)

从 [index.html](index.html) 找到按钮的 ID，在下表定位对应的文件。页面直接加载本地资源，不需要启动前端服务器。

| 改动目标 | 交互代码 | 样式 |
|---|---|---|
| 启动、菜单、弹窗 | [启动事件](scripts/main.js) · [公共控件](scripts/shell/controls.js) · [工具](scripts/shell/tools.js) | [基础样式](styles/base.css) · [窗口布局](styles/layout.css) |
| 项目与窗口 | [菜单与快捷键](scripts/projects/menu.js) · [保存和恢复状态](scripts/projects/snapshot.js) · [桌面窗口](../desktop/) | [项目菜单](styles/projects.css) |
| F1 上下文帮助与公式试算 | [查找和试算](scripts/shell/guide.js) · [帮助内容](../desktop/guide/) | [帮助窗口](styles/guide.css) |
| 方法选择、工作区和小窗口适配 | [方法与状态](scripts/shell/state.js) · [视图](scripts/shell/workspace.js) | [工作台](styles/workspace.css) |
| 导入、选曲线、刷新波形 | [曲线列表](scripts/shell/library.js) · [刷新与请求参数](scripts/shell/preview.js) | [工作台](styles/workspace.css) |
| 实验方案与批量处理 | [规划](scripts/workflow/planning.js) · [序列](scripts/workflow/sequence.js) · [连续试读](scripts/workflow/trial_batch.js) · [批次](scripts/workflow/worklist.js) | [实验与数据处理](styles/workflow/) |
| 条件对照 | [选择与筛选](scripts/workflow/conditions.js) · [原始条件](../data/conditions.py) | [横向对照表](styles/workflow/conditions.css) |
| 离线分块接收 | [输入与进度](scripts/workflow/stream.js) · [标记和回读](scripts/workflow/live.js) | [来源与通道](styles/workflow/stream.css) |
| 监测、转换、回放和历史 | [目录监测](scripts/workflow/monitor.js) · [转换](scripts/workflow/conversion.js) · [回放](scripts/workflow/live.js) | [监测](styles/workflow/monitor.css) · [转换](styles/workflow/conversion.css) |
| 扣基线、选点与裁剪 | [处理步骤](scripts/workflow/editor.js) · [基线](scripts/workflow/baseline.js) · [改点](scripts/workflow/points.js) | [编辑器](styles/workflow/editor.css) · [预览](styles/workflow/baseline.css) · [选点](styles/workflow/points.css) |
| 缩放、读数、标注和多图对比 | [图形工具](scripts/plots/) · [指标与读数](scripts/plots/inspection.js) | [图形](styles/plots/) |
| 定量、等效电路、腐蚀和 CV 模拟 | [分析窗口](scripts/analysis/) | [分析样式](styles/analysis/) |

## 修改以后怎么检查

HTML 中的前端脚本共用一个页面作用域。公共控件和状态先加载，桌面接口就绪后才调用初始化函数。保持样式表顺序，特别是工作台的窗口尺寸规则。新增资源要在页面里引用，并确保 [Python 包配置](../../pyproject.toml)和[便携版构建](../../tools/build_windows.py)包含该相对路径。

从仓库根目录运行 `python -X utf8 -m tools.check` 验证引用、脚本语法和控制器。Windows 上再运行 `python -X utf8 -m tools.check_desktop` 检查实际窗口交互。
