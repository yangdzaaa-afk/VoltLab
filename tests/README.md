# 回归测试

[开发指南](../docs/development.md) · [应用源码](../voltlab/) · [原厂对照工具](../tools/)

从仓库根目录运行。排查单个问题时先选对应文件，提交前再做完整检查。

```powershell
python -X utf8 -m pytest -q tests/analysis/test_autopeak.py
python -X utf8 -m tools.check
python -X utf8 -m tools.check_desktop
```

## 按现象找测试

| 现象 | 测试入口 |
|---|---|
| 导入后点数、通道或单位不符 | [BIN](formats/test_archive.py) · [文本](formats/test_exports.py) · [临时文件](formats/test_recovery.py) |
| 改点或裁剪结果与预览不符 | [原始坐标与边界](analysis/test_points.py) · [工作簿与记录重开](desktop/test_point_editor.py) |
| 参数切换、参比换算或宏导入有误 | [实验设置](experiments/test_station.py) · [各方法参数](experiments/test_profiles.py) · [宏](experiments/test_macro_import.py) |
| 峰位、基线、电流符号或拟合变化 | [自动寻峰](analysis/test_autopeak.py) · [基线](analysis/test_baselines.py) · [符号](analysis/test_convention.py) · [全部分析](analysis/) |
| 缩放、标注错位或表格不一致 | [图形导航](reporting/test_navigation.py) · [标注](reporting/test_annotations.py) · [数据表](reporting/test_grid.py) |
| 边读边写、通道和标记 | [接收线程](workflow/test_streaming.py) · [桌面命令与导出](desktop/test_capture.py) |
| 另存项目、打开和切换窗口 | [项目存储](workflow/test_projects.py) · [窗口状态](desktop/test_projects.py) · [实际 WebView2 场景](../tools/verify/desktop/projects.py) |
| 回放、续做或重开记录异常 | [监测](workflow/test_monitor.py) · [回放](workflow/test_live.py) · [批次](workflow/test_worklist.py) · [实验记录](workflow/test_workflow.py) |
| 窗口、资源或命令分发报错 | [包结构与导入方向](desktop/test_package.py) · [命令注册](desktop/test_controllers.py) · [全部桌面测试](desktop/) |
| 采样换算结果变化 | [离线解码测试](acquisition/) |

## 如何判断结果

- 完整检查覆盖 Python 格式、脚本语法、页面资源、自动化测试和无窗口渲染。桌面检查另用 Windows 隐藏窗口执行模拟实验的保存与恢复、监测新 BIN、批量转换并回读。
- 外部 BIN 样本缺失时，相关用例显示为跳过。运行 `python -m pytest -q -rs` 可看到具体原因。[构造数据](fixtures/chi.py)不需要外部样本。
- 原厂计算对照按[核查说明](../docs/verification/)单独运行。离线通过不代表接入真实工作站后已验证采样、输出或停机。
