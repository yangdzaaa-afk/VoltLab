# OPJU 长条件文本与失败清理核查

## Windows 原始故障证据（e606175）

Windows 原生多栏图例候选验证使用 8 和 15 条合成曲线。8 条工程正常写入；
15 条候选在 `worker._check` 比较 Record 第 3 列 Value 时拒绝导出，
随后清理临时目录出现 WinError 32。不得以残留候选文件代替已验收导出。

离线只读检查本机回传的两个候选文件（未重新打开 Origin）：

| 候选 | 原定来源 JSON | 保存字节证据 |
| --- | --- | --- |
| legend-8.opju | 8 条；641 UTF-8 bytes | 完整，641 bytes |
| legend-15.opju | 15 条；1166 字符 / 1194 UTF-8 bytes | 第一段原定 1024 bytes，实际只存 799；第二段 170 bytes 完整 |

15 条候选的源 JSON 首字节位于零基偏移 35315，前两字节 `9f06` 对应
保存长度 799；下一单元长度头 `aa01` 对应 170，第二段从偏移 36116
开始。首段前 799 bytes 与预期完全相同，其后 225 bytes 被截去，而非
Python 序列化遗漏曲线。残留内容共有 945 字符（779 + 166），与 Windows
独立重开读出的 13 条来源证据一致。

两个证据文件 SHA-256：

- 8 条：`4a4aae8fc3a2ec05663b0c0b392eede0e5d0c310e8c7723763d61a4a154edd33`
- 15 条：`009112b874220383277bbb4bb5e7583f320dd9d3fae7c932cef1b31550740a3e`

## 小范围修复

- Record 的值按不超过 768 UTF-8 bytes 分段，低于宿主实见的 799 bytes。
  保持字符边界、原始文字、空值和延续行标记 `↳`；连续拼接恢复原文。
- Orglab 的重开验证仍逐列逐值全量比较；任何缺字或其他损坏仍拒绝导出。
- 失败时在私有 worker 的已展开栈帧中释放 COM 引用，再退出 COM 初始化；
  保留原异常、行号和调用者无关的异常状态，不干预其他 Origin 进程。
- 多栏候选的独立原生重开校验同时核对 Record 的来源 JSON 全文、字节数与
  条目数；不改变图例布局、事件模板或曲线数据。

云端回归：`tests/reporting/test_origin_record_cells.py` 用原候选合成 fixture、
模拟 799 bytes 传输上限、混合长 Unicode 文本、旧截断和人为损坏、私有 COM
句柄弱引用及异常保留来验证数据契约。云端未实际调用 Orglab/Origin。

Windows 下一轮仍须在独立宿主运行
`python -X utf8 -m tools.verify.origin.multicolumn --allow-host`，确认 8/15 条
来源分别完整为 641/1194 UTF-8 bytes、图例链接/布局正常且临时目录可清理；
旧失败文件及本次云端模拟不得作为通过依据。
