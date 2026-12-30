# VLT 异常退出后的已提交记录恢复

[记录与分析](../../../voltlab/workflow/README.md) · [测试](../../../tests/workflow/test_record_recovery.py)

背景：长时电解不能等到正常结束才保存。现有记录器每批提交原始数据，已提交的点应能在意外退出之后重新打开。基线 10c205e7 的 SQLite 只读打开路径在存在热回滚日志时会报 `SQLITE_READONLY_ROLLBACK`，即使此前成功提交的数据仍在文件中，历史入口也可能显示无法读取。

## 复现及修正

仅使用合成 i-t 数据，不连接仪器。子进程先提交 30,000 个点（计划 100,000），再开始写入第二批，缩小 SQLite 缓存使未提交数据落盘后强制退出。原 VLT 及对应日志均存在。修正前，读取失败；修正后，历史目录、打开分析、时间线、整份另存均通过项目原有入口调用恢复逻辑，读回前 30,000 个点及未完成状态，未提交的 70,000 个点不被误计；恢复副本可独立打开。原 VLT 和日志 SHA-256 保持一致。

仅在 SQLite 明确报告需回滚的情况下复制稳定的原始文件与日志，使用 SQLite 自身在副本上回滚并检查完整性，不自行推断缺失页、不删除原始日志、不改变原件、不处理仍在写入或发生变化的原始文件，不把异常关闭解释为硬件已退出。普通历史文件继续只读；损坏、未确认或其它 SQLite 异常仍应如实报告。

另一离线测试在多块事务中人为引入错误，确认旧的已经提交的前缀不丢失、错误批整体回滚。已选目录记录的身份检查纳入日志变化，防止陈旧的选择读入已变化的记录。

## 检查

```powershell
python -X utf8 -m pytest -q tests/workflow/test_record_recovery.py tests/workflow/test_live.py tests/workflow/test_streaming.py tests/desktop/test_record_directory.py tests/desktop/test_we1_history.py
```

2026-12-30 云端 Linux 无硬件测试：重新打开热日志合成记录、精确比较已提交数值、桌面历史 API、另存及身份更新测试通过。并非真实实验电脑断电实测；末批尚未提交的数据可能丢失，不承诺物理仪器仍处于安全状态。后续在 Windows 对相同离线用例复验。

完整离线回归：Ruff 和 70 个界面资源检查通过，pytest 3,285 通过、17 跳过、1 失败；唯一失败为上游 `test_vlt_command_line_uses_the_selected_file_and_never_starts_capture`（Linux 区分文件扩展名大小写，而历史列表用 `*.vlt`，测试使用大写 `.VLT`）。在同一环境独立解压未改动的 10c205e7 重跑该测试，同样失败；未在此提交改动本机负责的 history.py。独立渲染自检退出码 0，云端缺 Arial/微软雅黑等 Windows 字体，不能代替 Windows 图形验收。

## Windows 合入验证

2026-12-30 在 Windows 本机、Python 3.13 上合入 `f46c0cb`，五组指定离线回归共 61 项通过。随后执行 `python -X utf8 -m tools.check`，3,308 项测试、代码格式、70 个界面文件和渲染检查全部通过。上述强退用例也在 Windows 实际子进程中运行，原 VLT 和日志摘要保持一致。没有连接实验电脑、打开串口、打包或部署。
