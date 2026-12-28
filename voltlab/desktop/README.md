# 窗口与操作入口

[应用源码](../README.md) · [界面资源](../ui/) · [开发指南](../../docs/development.md) · [桌面测试](../../tests/desktop/)

可从 [启动入口](../__main__.py) 进入 [windows.py](windows.py)。每个项目窗口持有自己的 [Api](app.py)，包括曲线列表、实验记录、拟合任务、监测状态和接收状态。界面调用 `Api.call`，命令注册在各个[控制器](controllers/)的 `COMMANDS` 中。

| 需要追踪的操作 | 控制器 | 继续查看 |
|---|---|---|
| 新建、打开、保存项目 | [projects.py](controllers/projects.py) | [窗口切换](windows.py) · [项目校验](../workflow/projects.py) · [文件选择](dialogs.py) |
| 实验设计、参比、宏、帮助 | [planning.py](controllers/planning.py) · [guidance.py](controllers/guidance.py) | [实验方案](../experiments/) · [F1 内容](guide/) |
| 导入、条件对照和转换 | [files.py](controllers/files.py) · [conversion.py](controllers/conversion.py) | [格式](../formats/) · [采集条件](../data/conditions.py) |
| 离线接收、目录监测、回放、批次 | [capture.py](controllers/capture.py) · [monitor.py](controllers/monitor.py) · [history.py](controllers/history.py) · [batch.py](controllers/batch.py) | [工作流](../workflow/) |
| 曲线、测量和报告 | [plotting.py](controllers/plotting.py) · [quantitation.py](controllers/quantitation.py) | [分析](../analysis/) · [报告](../reporting/) |
| 等效电路与 CV 模拟 | [impedance.py](controllers/impedance.py) · [simulation.py](controllers/simulation.py) | [后台拟合](fitting.py) |

## 检查改动

- [命令测试](../../tests/desktop/test_controllers.py)核对注册与取消路径。[窗口测试](../../tests/desktop/test_projects.py)覆盖保存、错误文件、选择框归属和关闭单个项目。
- [资源检查](assets.py)从 HTML 读取界面所需的脚本和样式。构建和启动自检共用这一份清单。
- [Windows 桌面自检](../../tools/check_desktop.py)实际打开隐藏的 WebView2 窗口。[多窗口场景](../../tools/verify/desktop/projects.py)检查混合数据重开、草稿、峰值、图中标注与处理步骤。
