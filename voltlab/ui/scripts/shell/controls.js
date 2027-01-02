'use strict'
const $ = (id) => document.getElementById(id)
function text(id, s) {
  const node = $(id)
  node.textContent = s
  if (id === 'plotName' || id === 'source') node.title = node.textContent
  return s
}
function el(tag, t) {
  const n = document.createElement(tag)
  n.textContent = t
  return n
}
function btn(t, fn) {
  const b = el('button', t)
  b.type = 'button'
  b.onclick = () => guard(fn)
  return b
}
function status(s, error = false) {
  text('status', s)
  $('status').classList.toggle('error', error)
}
// Translate only known, controller-authored notices. In English mode retain
// the complete original text after the translation, especially when the
// notice is a safety guard. Never parse or alter filenames, data, or API state.
const runtimeNotices = new Map([
  ['工作站正在使用，或上次退出未确认。请现场核对仪器状态后恢复空闲。', 'The workstation is in use or the previous exit was unconfirmed. Check the instrument on site and restore its idle state.'],
  ['未确认端口仍需恢复，未打开串口。请重新检测并核对状态记录。', 'The port has no confirmed pending recovery. The serial port was not opened. Detect again and check the state record.'],
  ['串口名称无效', 'Invalid serial port name'],
  ['无法更新工作站状态，已取消连接', 'Could not update workstation state; connection cancelled'],
  ['请先停止 USB 采集', 'Stop USB acquisition first'],
  ['请先结束离线接收', 'Finish offline reception first'],
  ['请选择本机 USB 或远程验收', 'Choose local USB or remote verification'],
  ['尚未配置远程验收入口', 'Remote verification has not been configured'],
  ['选择远程验收后检查连接', 'Choose remote verification before checking the connection'],
  ['请先停止目录监测', 'Stop folder monitoring first'],
  ['请先结束回放', 'Finish playback first'],
  ['来源已变化，请重新选择离线接收文件', 'Source changed; choose the offline reception file again'],
  ['请选择有效的显示通道', 'Choose a valid display channel'],
  ['此通道不支持所选的分析方式', 'This channel does not support the selected analysis'],
  ['只有分时试读的原始曲线可跟随阶段', 'Phase following is available only for raw phased trial traces'],
  ['请选择分段末尾的取样比例', 'Choose the fraction sampled at the segment end'],
  ['本次采样不能分辨所选谐波', 'The current sampling cannot resolve the selected harmonic'],
  ['请点重新检测，确认要使用的实验电脑', 'Detect again and confirm the lab PC to use'],
  ['请确认仪器空闲、电极夹已脱离电解池并核对端口', 'Confirm instrument idle, electrode clips disconnected from the cell, and the correct port'],
  ['读取标定不接受写入、波形或采集参数', 'Calibration readout accepts no writes, waveforms or acquisition parameters'],
  ['自检不接受实验波形或采集参数', 'Self-test accepts no experimental waveforms or acquisition parameters'],
  ['ECN 电流检查只接受采样间隔和点数', 'The ECN current check accepts only sampling interval and point count'],
  ['单次读数只用于开路输入', 'Single reading is for open-circuit input only'],
  ['请核对所选方法的实时图', 'Check the live plot for the selected method'],
  ['请核对 FTACV 实时图', 'Check the FTACV live plot'],
  ['WE1 台架只运行已核对的固定参数', 'The WE1 bench accepts verified fixed parameters only'],
  ['工作站台架检查包含未支持的参数；当前不接收真实样品方案或样品截止条件', 'The bench check contains unsupported parameters; real sample plans and sample cutoff conditions are not accepted by this route.'],
  ['请重新检测要使用的实验电脑', 'Detect the intended lab PC again'],
  ['请核对端口，确保仪器空闲且只接 WE1 模拟电解池', 'Check the port, confirm the instrument is idle, and connect only the WE1 dummy cell'],
  ['WE1 不使用样品参比、面积或内阻修正', 'WE1 does not use sample reference, area or internal-resistance correction'],
  ['请现场重启工作站，并核对当前只接 WE1 模拟电解池和本机端口', 'Restart the workstation on site and verify that only the WE1 dummy cell and local port are connected'],
  ['请核对离线接收时长', 'Check offline reception duration'],
  ['跟随写入只适用于正在追加的 VLRX 文件', 'Follow writes applies only to a VLRX file being appended'],
  ['跟随超时需为 0（手动结束）或 0.1 至 86400 秒', 'Follow timeout must be 0 (manual stop) or 0.1–86400 seconds'],
  ['跟随阶段只适用于未处理的分时试读曲线', 'Phase following applies only to unprocessed phased trial traces'],
  ['请先切回原始曲线并关闭处理步骤，再跟随阶段', 'Switch to the raw trace and disable processing before following phases'],
  ['该通道尚未收到两个完整点', 'This channel has not received two complete points'],
  ['请选择相同坐标类型的有效显示通道', 'Choose a valid display channel of the same axis type'],
  ['两路的量纲不同，请先切回原始曲线并取消处理步骤，再切换通道', 'The two channels use different quantities. Switch to the raw trace and cancel processing before changing channels'],
  ['请先切回电流或累积电量，再查看预电解', 'Switch to current or accumulated charge before viewing pre-electrolysis'],
  ['请选择 VLT 阶段快照', 'Choose a VLT stage snapshot'],
  ['不能用阶段快照覆盖正在采集的原始记录', 'A stage snapshot cannot overwrite an active raw record'],
  ['阶段快照状态回读不符', 'Stage snapshot state does not match on read-back'],
  ['当前采集记录已变化，请重新导出阶段快照', 'Active acquisition record changed; export the stage snapshot again'],
  ['本次采集已经结束或正在停止，请从历史记录另存', 'Acquisition has ended or is stopping; use Save As from history'],
  ['请等待至少两个完整采样点落盘后再导出阶段快照', 'Wait until at least two complete samples have been saved before exporting a stage snapshot'],
  ['请选择监测到新文件时的操作', 'Choose an action for newly detected files'],
  ['实时读数暂不可用，原始记录继续保存', 'Live readout temporarily unavailable; raw recording continues'],
  ['记录完整性暂无法核对，请在历史记录重试', 'Record integrity cannot currently be verified; retry in history'],
  ['正在连接实验电脑并核对端口', 'Connecting to the lab PC and checking the port'],
  ['正在核对固件和标定', 'Checking firmware and calibration'],
  ['正在准备低频波形，首次载入约 12 秒', 'Preparing low-frequency waveform; initial load about 12 s'],
  ['正在核对内阻响应和采集档零点', 'Checking internal resistor response and acquisition-range zero'],
  ['初始化通道，等待首点', 'Initializing channel; waiting for the first point'],
  ['正在完成退出检查', 'Completing exit check'],
  ['正在核对连接和标定', 'Checking connection and calibration'],
  ['等待第一组读数', 'Waiting for first readings'],
  ['等待下一块数据', 'Waiting for the next data block'],
  ['电解读数未收齐', 'Electrolysis readings are incomplete'],
  ['所选曲线的电位基准不能确认一致，请先确认参比后再做联合分析', 'The selected traces cannot be confirmed to have the same potential reference. Confirm references before joint analysis'],
])
function runtimeNotice(message) {
  if (typeof message !== 'string' || typeof uiLanguage === 'undefined') return message
  const en = runtimeNotices.get(message)
  if (en) return uiLanguage.label(message, en + ' · ' + message)
  // These are literal device-protection suffixes appended to a variable
  // backend exception. Keep that entire exception, including its context.
  const tails = [
    ['退出未确认，请保持断开并现场核实仪器状态', 'Exit unconfirmed: keep clips disconnected and verify instrument status on site.'],
    ['退出未确认，请保持模拟电解池接线并现场核实工作站状态', 'Exit unconfirmed: keep dummy-cell wiring connected and verify workstation status on site.'],
  ]
  for (const [zh, translated] of tails) {
    if (message.endsWith(zh)) return uiLanguage.label(message, translated + ' · ' + message)
  }
  return message
}
function issue(e) {
  const message = runtimeNotice(e.message)
  status(message, true)
  if ($('box').open) text('feedback', message)
}
async function guard(fn) {
  try {
    await fn()
  } catch (e) {
    issue(e)
  }
}
async function api(cmd, p = null) {
  const r = await window.pywebview.api.call(cmd, p)
  if (!r.ok) throw Error(r.error)
  return r.value
}
function bind(id, fn) {
  $(id).onclick = (e) => {
    e.preventDefault()
    guard(fn)
  }
}
function dialog(title, body) {
  text('title', title)
  text('feedback', '')
  $('body').replaceChildren(...body)
  if (typeof helpDesk !== 'undefined') helpDesk.exposeStop('box', 'boxStop')
  if (!$('box').open) $('box').showModal()
}
function line(label, node) {
  const div = el('div', '')
  div.className = 'line'
  div.append(el('label', label), node)
  return div
}
function select(pairs) {
  const s = el('select', '')
  for (const [v, l] of pairs) s.add(new Option(l, v))
  return s
}
function signed(v) {
  return (v >= 0 ? '+' : '') + v.toFixed(4)
}
function time(s) {
  return s == null
    ? '—'
    : s >= 60
      ? Math.floor(s / 60) + ' min ' + (s % 60).toFixed(1) + ' s'
      : +s.toFixed(5) + ' s'
}
