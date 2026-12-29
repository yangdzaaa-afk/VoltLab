"use strict";

const $ = (id) => document.getElementById(id);
const all = (selector) => [...document.querySelectorAll(selector)];
const records = {
  lsv: { title: "线性扫描 · 重复 2", method: "LSV", date: "14:32", range: "0 – 1.2 V vs. RHE",
    tools: [["指定电流取电位", "输入电流密度，定位对应电位"], ["Tafel 分析", "选择区段并核查拟合"], ["平滑与基线", "核查处理前后变化"]],
    input: ["目标电流密度", "mA cm⁻²", 1, 0.15, 7.5, 0.05], columns: ["Potential (V vs. RHE)", "Current density (mA cm⁻²)"] },
  eis: { title: "阻抗 · OCP", method: "EIS", date: "15:08", range: "0 – 40 Ω",
    tools: [["核对测量频段", "查看纳入的频点与覆盖范围"], ["等效电路拟合", "选择模型并检查残差"], ["Bode 图", "查看阻抗和相位随频率变化"]],
    input: ["频率下限", "Hz", 1, 0.1, 10000, 0.1], columns: ["Z′ (Ω)", "−Z″ (Ω)", "Frequency (Hz)"] },
  it: { title: "恒电位 · 30 min", method: "i–t", date: "15:26", range: "0 – 1800 s",
    tools: [["稳定区间统计", "按时间段统计平均电流密度"], ["电量积分", "按区间核对通过的电量"], ["平滑与基线", "核查处理前后变化"]],
    input: ["统计起始时间", "s", 600, 0, 1800, 15], columns: ["Time (s)", "Current density (mA cm⁻²)"] },
};
const key = "voltlab-workbench-v1";
const defaults = () => ({
  recording: "lsv", pane: "analyzePane", view: "clean",
  drafts: Object.fromEntries(Object.entries(records).map(([id, record]) => [id, { raw: false, lower: 0, target: record.input[2] }])),
  versions: { lsv: [], eis: [], it: [] },
});
function restore() {
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (saved && records[saved.recording] && saved.drafts && saved.versions) return saved;
  } catch { /* The file is usable without local storage. */ }
  return defaults();
}
let state = restore();
let timer;
let replay = null;
const preview = () => hasNativePair() ? stem() : "lsv-raw";
const draft = () => state.drafts[state.recording];
const record = () => records[state.recording];
const rows = () => examples[state.recording];
const activeRows = () => replay ? rows().slice(0, replay.count) : rows();
const num = (value, places = 0) => value.toLocaleString("en-US", { maximumFractionDigits: places });
const short = (node, value) => { $(node).textContent = value; };
let dialogAction;
const stem = () => "NF-07-" + state.recording.toUpperCase() + (draft().raw && state.recording === "lsv" ? "-raw" : "");
const hasNativePair = () => !draft().raw || state.recording !== "lsv";

function toast(text) {
  short("toast", text);
  $("toast").classList.add("show");
  clearTimeout(timer);
  timer = setTimeout(() => $("toast").classList.remove("show"), 2800);
}
function save(show = true) {
  try {
    localStorage.setItem(key, JSON.stringify(state));
    if (show) toast("已保存工作位置和分析草稿。");
    return true;
  } catch { toast("浏览器禁止本地存储。暂时只能在本页续做。"); }
}
function open(id, action) {
  const dialog = $(id);
  dialog.returnValue = "";
  dialogAction = action;
  dialog.showModal();
}
all("dialog").forEach((dialog) => dialog.addEventListener("close", () => {
  const action = dialogAction;
  dialogAction = null;
  action?.(dialog.returnValue);
}));
function info(title, text) {
  short("infoTitle", title);
  short("infoText", text);
  open("infoDialog");
}
function pane(id) {
  state.pane = id;
  all(".analysis-tabs button").forEach((button) => {
    const chosen = button.dataset.pane === id;
    button.classList.toggle("active", chosen);
    button.setAttribute("aria-pressed", chosen);
  });
  all(".analysis-content").forEach((content) => { content.hidden = content.id !== id; });
}
function view(id) {
  state.view = id;
  all("[data-view]").forEach((button) => button.classList.toggle("selected", button.dataset.view === id));
  $("chartWrap").hidden = id === "table";
  $("tableView").hidden = id !== "table";
  $("plotSettings").disabled = id === "table";
}
function selectedRows() {
  return activeRows().filter((row) => row[0] >= draft().lower);
}
function rangeName() {
  if (!draft().lower) return state.recording === "eis" ? "全频段" : "全范围";
  if (state.recording === "lsv") return num(draft().lower - (draft().raw ? examples.offset : 0), 3) + " V 起";
  return num(draft().lower) + (state.recording === "it" ? " s 起" : " Hz 以上");
}
function interpolate(samples, target) {
  for (let i = 1; i < samples.length; i += 1) {
    const [e0, j0] = samples[i - 1];
    const [e1, j1] = samples[i];
    if (j0 <= target && j1 >= target && j1 > j0) {
      return { x: e0 + (e1 - e0) * (target - j0) / (j1 - j0), pair: samples.slice(i - 1, i + 1) };
    }
  }
  return null;
}
function output(value, unit) {
  const em = document.createElement("em");
  em.textContent = unit;
  $("resultValue").replaceChildren(document.createTextNode(value + " "), em);
}
// Project source values into the measured frame of each exported page.
// The SVG and the underlying image both use centered, aspect-preserving scaling.
function coordinates() {
  const [width, height, left, right, top, bottom] = examples.frames[preview()];
  const [xmin, xmax, ymin, ymax] = {
    lsv: [0, 1.2, 0, draft().raw ? 1.65 / examples.area : 9],
    eis: [0, 40, 0, 20],
    it: [0, 1800, 20, 28],
  }[state.recording];
  $("analysisLayer").setAttribute("viewBox", [0, 0, width, height].join(" "));
  const x = value => left + (value - xmin) / (xmax - xmin) * (right - left);
  const y = value => bottom - (value - ymin) / (ymax - ymin) * (bottom - top);
  return { x, y, left, right, top, bottom };
}
function attrs(id, values) {
  for (const [key, val] of Object.entries(values)) $(id).setAttribute(key, val);
}
function trace(pts, x, y) {
  return pts.map(([a, b], i) => (i ? "L" : "M") + x(a) + " " + y(b)).join(" ");
}
function markAnalysis(included, crossing, mean) {
  const { x, y, left, bottom, top } = coordinates();
  $("marks").toggleAttribute("hidden", state.hideMarks || !included.length);
  attrs("interval", { width: 0 });
  attrs("guide", { d: "" });
  attrs("highlight", { d: "" });
  $("locator").toggleAttribute("hidden", true);
  if (!included.length) return;
  if (crossing) {
    const cx = x(crossing.x), cy = y(draft().target / (draft().raw ? examples.area : 1));
    attrs("guide", { d: "M" + left + " " + cy + "H" + cx + "V" + bottom });
    attrs("locator", { cx, cy });
    $("locator").removeAttribute("hidden");
  } else if (state.recording === "it") {
    const start = x(included[0][0]), end = x(included.at(-1)[0]);
    attrs("interval", { x: start, y: top, width: end - start, height: bottom - top });
    attrs("guide", { d: "M" + start + " " + y(mean) + "H" + end });
  } else if (state.recording === "eis") {
    attrs("highlight", { d: trace(included.map(row => row.slice(1)), x, y) });
  }
}
function result() {
  const kind = state.recording;
  const target = draft().target;
  const pts = selectedRows();
  let value = "—", unit = "", metric = "待核对", details = "", note = "";
  let included = [], crossing, mean;
  const valid = $("targetValue").value !== "" && $("targetValue").checkValidity();
  if (valid && kind === "lsv") {
    const raw = draft().raw;
    crossing = interpolate(pts, raw ? target / examples.area : target);
    included = crossing?.pair ?? [];
    const potential = crossing?.x ?? null;
    unit = raw ? "V vs. Ag/AgCl" : "V vs. RHE";
    if (potential !== null) value = (potential - (raw ? examples.offset : 0)).toFixed(3);
    metric = num(target, 3) + (raw ? " mA 时的电位" : " mA cm⁻² 时的电位");
    details = potential === null ? "这个区段未跨过目标值" : "相邻采样点线性插值";
    note = "按采集顺序选择首次上穿。此例没有背景扣除或 iR 校正。";
  } else if (valid && kind === "eis") {
    included = pts.filter((row) => row[0] >= target);
    const used = included.length;
    value = String(used); unit = "个频点"; metric = "满足条件的频点";
    details = used ? num(included.at(-1)[0], 2) + " – " + num(included[0][0], 2) + " Hz" : "没有频点落在该范围";
    note = "Nyquist 曲线按测量顺序保留。这里仅核对频段，未执行等效电路拟合。";
  } else if (valid && kind === "it") {
    included = pts.filter((row) => row[0] >= target);
    const used = included.length;
    if (used) {
      mean = included.reduce((sum, row) => sum + row[1], 0) / used;
      value = mean.toFixed(2);
    }
    unit = "mA cm⁻²"; metric = "稳定区间平均电流密度";
    details = used ? "实取 " + num(included[0][0]) + " – " + num(included.at(-1)[0]) + " s" : "所选区段没有采样点";
    note = "对等间隔采样点取算术平均，保留正在看的完整时序。";
  } else {
    details = "请在分析面板填入允许范围内的数值。";
  }
  const used = included.length;
  const marked = new Set(included);
  [...$("tableBody").rows].forEach((row, i) => row.classList.toggle("included", marked.has(pts[i])));
  $("backToCurve").disabled = !used;
  $("saveVersion").disabled = $("saveVersionAlt").disabled = Boolean(replay) || !used;
  short("resultTitle", !used ? "暂无可用结果" : replay ? "临时分析" : "分析已更新");
  short("resultIcon", used ? "✓" : "…");
  const caption = kind === "lsv" ? metric : kind === "it" ? "区间平均值" : "已选频段";
  short("reading", used ? caption + "　" + value + " " + unit : details);
  markAnalysis(included, crossing, mean);
  output(value, unit);
  short("resultMetric", metric);
  short("resultDetails", details);
  short("resultNote", note || details);
  short("auditRecord", record().method + " · WE1");
  short("auditReference", kind === "lsv" ? (draft().raw ? "Ag/AgCl (3 M KCl)" : "RHE · pH 13.0 · 25 °C") : "电位参比不用于此坐标");
  const limits = kind === "lsv" ? rangeName() : (used ? details : rangeName());
  short("auditRange", limits + (kind === "lsv" ? " · 插值 " : " · 纳入 ") + used + " 点");
  short("rangeSummary", rangeName() + " · " + pts.length + " 点");
  short("rangeHelp", valid ? details : "输入值需在允许范围内。");
  short("resultState", replay ? "回放中的临时结果" : "演示值 · 合成数据");
}
function renderTable() {
  const raw = state.recording === "lsv" && draft().raw;
  const columns = raw ? ["Potential (V, raw ref)", "Current (mA)"] : record().columns;
  const headings = $("tableView").querySelector("thead tr");
  headings.replaceChildren(...["序号", ...columns].map((label) => {
    const th = document.createElement("th");
    th.textContent = label;
    return th;
  }));
  $("tableBody").replaceChildren(...selectedRows().map((row) => {
    const tr = document.createElement("tr");
    const values = state.recording === "eis" ? [row[1], row[2], row[0]]
      : raw ? [row[0] - examples.offset, row[1] * examples.area] : row;
    [rows().indexOf(row) + 1, ...values.map((value) => num(value, 5))].forEach((value) => {
      const td = document.createElement("td");
      td.textContent = value;
      tr.append(td);
    });
    return tr;
  }));
}
function renderVersions() {
  const versions = state.versions[state.recording];
  short("versionCount", versions.length);
  short("versionCountAlt", versions.length + " 份");
  $("versionRows").replaceChildren(...versions.map((version) => {
    const button = document.createElement("button");
    button.className = "version-row";
    const title = document.createElement("b");
    title.textContent = version.name;
    const note = document.createElement("small");
    note.textContent = version.description;
    const content = document.createElement("span");
    content.append(title, note);
    const bullet = document.createElement("span");
    bullet.className = "version-indicator";
    button.append(bullet, content);
    button.onclick = () => {
      state.drafts[state.recording] = { ...version.draft };
      render();
      pane("resultPane");
      toast("已恢复此版本的标度、区段和参数。");
    };
    return button;
  }));
  if (!versions.length) $("versionRows").textContent = "此记录还没有命名的分析版本。";
}
function render() {
  const current = record();
  const kind = state.recording;
  const raw = draft().raw && kind === "lsv";
  all("[data-record]").forEach((button) => button.classList.toggle("selected", button.dataset.record === kind));
  short("recordTitle", current.title);
  short("recordSub", "示例记录 · " + current.date + " · WE1 · " + rows().length + (kind === "eis" ? " 频点" : " 点"));
  short("plotBadge", current.method + " · WE1");
  short("sourceFile", "合成 " + current.method + " 记录");
  short("rangeText", raw ? "原始 Ag/AgCl 电位" : current.range);
  short("methodLabel", current.method);
  short("referenceStatus", kind === "lsv"
    ? raw ? "Ag/AgCl 原始参比" : "RHE · 示例条件"
    : "Ag/AgCl · 测量参比");
  $("rawButton").hidden = kind !== "lsv";
  short("rawButton", raw ? "显示 RHE 标度" : "查看原始标度");
  $("chart").src = "figures/" + preview() + ".png";
  $("replayProgress").hidden = !replay;
  short("plotSettings", state.hideMarks ? "显示分析标记" : "隐藏分析标记");
  $("plotSettings").setAttribute("aria-pressed", String(!state.hideMarks));
  $("chart").alt = current.title + "，合成曲线，坐标单位见图轴";
  short("plotNote", kind === "lsv"
    ? raw ? "原始参比电位和电流。保存的分析版本仍保留当时所用标度。"
      : "RHE 电位按已确认的示例条件换算。电流密度用 0.196 cm² 几何面积。"
    : kind === "eis" ? "横纵使用相同单位和比例。图中点按频率由高到低连接。"
      : "按原采样时序显示。可以用整段或指定稳定区间做统计。");
  $("toolList").replaceChildren(...current.tools.map(([title, subtitle], index) => {
    const button = document.createElement("button");
    const symbol = document.createElement("span");
    const name = document.createElement("strong");
    const sub = document.createElement("small");
    const copy = document.createElement("span");
    button.className = "tool-card" + (!index ? " active" : "");
    symbol.className = "tool-symbol";
    symbol.textContent = ["↗", "∠", "⌁"][index];
    name.textContent = title;
    sub.textContent = subtitle;
    copy.append(name, sub);
    button.append(symbol, copy);
    button.onclick = () => index
      ? info(title, subtitle + "。该操作在样稿里仅展示入口，正式软件会复用现有分析模块。")
      : $("targetValue").focus();
    return button;
  }));
  const [label, unit, , min, max, step] = current.input;
  short("targetLabel", raw ? "目标电流" : label);
  short("targetUnit", raw ? "mA" : unit);
  Object.assign($("targetValue"), { min: min * (raw ? examples.area : 1),
    max: max * (raw ? examples.area : 1), step: "any", value: draft().target });
  $("targetValue").inputMode = "decimal";
  $("targetValue").dataset.suggestedStep = step;
  renderTable();
  result();
  renderVersions();
  pane(state.pane);
  view(state.view);
}
function changeScale(raw) {
  if (state.recording !== "lsv" || raw === draft().raw) return;
  draft().target = +(draft().target * (raw ? examples.area : 1 / examples.area)).toFixed(6);
  draft().raw = raw;
  render();
}
function startVersion() {
  if (replay) return toast("结束回放后可保存最终分析版本。");
  if ($("targetValue").value === "" || !$("targetValue").checkValidity()) {
    pane("analyzePane");
    $("targetValue").reportValidity();
    return;
  }
  if ($("saveVersion").disabled) return toast("请先选择有可用结果的区段。");
  $("versionName").value = "";
  open("versionDialog", (action) => {
    const name = $("versionName").value.trim();
    if (action !== "apply" || !name) return;
    state.versions[state.recording].push({
      name, draft: { ...draft() }, description: record().tools[0][0] + " · " + rangeName(),
    });
    renderVersions();
    pane("historyPane");
    if (save(false)) toast("已保存分析版本「" + name + "」。");
  });
}
function fileLink(node, filename, extension) {
  node.href = "figures/" + filename + "." + extension;
  node.download = stem() + "." + extension;
}
function figure() {
  if (replay) return toast("结束回放后可导出完整曲线样例。");
  const native = hasNativePair();
  short("opjuName", stem() + ".opju");
  short("previewName", stem() + ".png");
  short("opjuStatus", native ? "已用 Origin 2027 重开核对的合成工程" : "样稿仅提供该标度的 PNG");
  $("opjuDownload").hidden = !native;
  if (native) fileLink($("opjuDownload"), stem(), "opju");
  $("opjuName").hidden = !native;
  fileLink($("pngDownload"), preview(), "png");
  open("figureDialog");
}
function populateRanges() {
  const values = state.recording === "lsv" ? [0, 0.4, 0.7] : state.recording === "eis" ? [0, 1, 10] : [0, 600, 900];
  const scale = state.recording === "lsv" && draft().raw ? examples.offset : 0;
  const unit = state.recording === "lsv" ? " V" : state.recording === "eis" ? " Hz" : " s";
  $("rangeOptions").replaceChildren(...values.map((value) => new Option(value ? num(value - scale, 3) + unit + " 起" : "全范围", value)));
  $("rangeOptions").value = draft().lower;
}
all("[data-record]").forEach((button) => button.onclick = () => {
  endReplay();
  state.recording = button.dataset.record;
  state.view = "clean";
  state.pane = "analyzePane";
  render();
});
all(".analysis-tabs button").forEach((button) => button.onclick = () => pane(button.dataset.pane));
all("[data-view]").forEach((button) => button.onclick = () => view(button.dataset.view));
$("targetValue").oninput = () => {
  if ($("targetValue").value !== "" && $("targetValue").checkValidity()) draft().target = +$("targetValue").value;
  result();
};
$("rawButton").onclick = () => changeScale(!draft().raw);
$("editConditions").onclick = () => open("modal", (action) => {
  if (action === "raw" || action === "apply") {
    changeScale(action === "raw");
    toast("已核对示例条件。此操作只影响电位曲线的显示与取值。");
  }
});
$("rangeSelect").onclick = () => {
  populateRanges();
  open("rangeDialog", (action) => {
    if (action === "apply") {
      draft().lower = +$("rangeOptions").value;
      renderTable();
      result();
    }
  });
};
$("reviewResult").onclick = () => { result(); pane("resultPane"); };
$("versionButton").onclick = () => pane("historyPane");
$("saveVersion").onclick = startVersion;
$("saveVersionAlt").onclick = startVersion;
$("saveWork").onclick = () => save();
$("exportButton").onclick = () => open("exportMenu", (action) => {
  if (action === "figure") figure();
  if (action === "project") save();
  if (action === "version") startVersion();
});
$("compareButton").onclick = () => info("并排比较记录", "极化、阻抗和时序的坐标含义不同。正式工作台允许并排看不同方法，同一标度、单位和归一化方式的记录可进一步叠加。");
$("allTools").onclick = () => info(record().method + " 可用工具", record().tools.map(([name]) => name).join("、") + "。正式工作台通过数据类型加载更多已有工具。");
$("backToCurve").onclick = () => {
  view("table");
  $("tableBody").querySelector(".included")?.scrollIntoView({ block: "center" });
};
$("plotSettings").onclick = () => {
  state.hideMarks = !state.hideMarks;
  short("plotSettings", state.hideMarks ? "显示分析标记" : "隐藏分析标记");
  $("plotSettings").setAttribute("aria-pressed", String(!state.hideMarks));
  result();
};
const search = $("recordSearch");
function filter() {
  const term = search.value.trim().toLowerCase();
  all("[data-record]").forEach((button) => {
    const current = records[button.dataset.record];
    button.hidden = !(button.textContent + current.date + current.method + " NF-07").toLowerCase().includes(term);
  });
}
search.oninput = filter;
$("showAll").onclick = () => { search.value = ""; filter(); search.focus(); };
$("historyNav").onclick = $("showAll").onclick;
$("plansNav").onclick = () => info("实验与分析方案", "正式版会把选好的实验和分析方案关联到样品。打开上次方案时可以核对方法、采样参数和筛选范围。");
$("sampleInfo").onclick = () => $("editConditions").click();
$("latestPlan").onclick = () => pane("historyPane");
$("importButton").onclick = () => info("导入已有数据", "正式版会在当前项目核对 BIN、TXT、CSV 或 VoltLab 记录的方法、通道、点数与缺失条件。这里使用三条内置合成记录。");

function replayFrame() {
  const count = replay.count;
  const { x, y, left, right, top, bottom } = coordinates();
  attrs("paper", { x: left, y: top, width: right - left, height: bottom - top });
  attrs("replayTrace", { d: trace(activeRows(), x, y) });
  short("replayProgress", "离线回放 · " + count + " / " + rows().length + " 点");
  renderTable();
  result();
}
function endReplay(completed = false) {
  if (!replay) return;
  clearInterval(replay.interval);
  replay = null;
  $("replayChart").toggleAttribute("hidden", true);
  $("replayProgress").hidden = !completed;
  short("replayProgress", "回放完成 · 可继续分析");
  short("replayButton", "回放 i–t 测量");
  renderTable();
  result();
}
$("replayButton").onclick = () => {
  if (replay) {
    endReplay();
    toast("已退出回放，恢复查看整份样例记录。");
    return;
  }
  state.recording = "it";
  state.pane = "analyzePane";
  state.view = "clean";
  render();
  $("replayChart").removeAttribute("hidden");
  $("replayProgress").hidden = false;
  short("replayButton", "退出回放");
  replay = { count: 1 };
  replayFrame();
  replay.interval = setInterval(() => {
    replay.count = Math.min(replay.count + 3, examples.it.length);
    replayFrame();
    if (replay.count === examples.it.length) endReplay(true);
  }, 170);
};
document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    save();
  }
});
render();
