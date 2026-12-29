const assert = require("node:assert/strict");

const { chromium } = require("playwright");
const path = require("node:path");
const fs = require("node:fs");
const http = require("node:http");
(async () => {
  const root = __dirname;
  const mime = { ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".png": "image/png", ".opju": "application/octet-stream" };
  const server = http.createServer((req,res) => {
    const name = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname).slice(1);
    const full = path.resolve(root, name);
    if (name === "favicon.ico") { res.writeHead(204); res.end(); return; }
    if (!full.startsWith(root + path.sep)) { res.writeHead(403).end(); return; }
    try { const body = fs.readFileSync(full); res.writeHead(200, { "Content-Type": mime[path.extname(full)] || "application/octet-stream" }); res.end(body); }
    catch { if (!res.headersSent) { res.writeHead(404); res.end(); } }
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH,
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 930 } });
    const errors = [];
    page.on("requestfailed", request => errors.push(request.url() + ": " + request.failure()?.errorText));
    page.on("response", (response) => {
      if (response.status() >= 400) errors.push("HTTP " + response.status() + " " + response.url());
    });
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => { if (message.type() === "error") { errors.push(message.text()); console.log("browser:",message.text()); } });

    await page.goto("http://127.0.0.1:" + server.address().port + "/index.html");
    await page.locator("#chart").evaluate(img => img.decode());
    if (process.env.SHOTS_DIR) await page.screenshot({ path: path.join(process.env.SHOTS_DIR, "wide.png"), fullPage: true });
    await page.locator("#targetValue").fill("2.5");
    assert.equal(await page.locator("#tableBody tr.included").count(), 2);
    await page.locator("#plotSettings").click();
    assert.equal(await page.locator("#marks").isVisible(), false);
    await page.locator("#plotSettings").click();
    assert.equal(await page.locator("#marks").isVisible(), true);
    await page.locator("#reviewResult").click();
    const value = await page.locator("#resultValue").innerText();
    assert.equal(value, "0.814 V vs. RHE");
    await page.locator("#backToCurve").click();
    const highlighted = page.locator("#tableBody tr.included");
    assert.equal(await highlighted.first().locator("td").nth(1).textContent(), "0.81");
    assert.equal(await highlighted.last().locator("td").nth(1).textContent(), "0.815");
    await page.locator('[data-view="clean"]').click();
    async function checkFiles(stem, { native = true, shot } = {}) {
      await page.locator("#exportButton").click();
      await page.getByRole("button", { name: /导出绘图工程与预览图片/ }).click();
      await page.locator("#figureDialog").waitFor({state:"visible"});
      if (shot && process.env.SHOTS_DIR) {
        await page.screenshot({ path: path.join(process.env.SHOTS_DIR, shot), fullPage: true });
      }
      assert.equal(await page.locator("#opjuDownload").isVisible(), native);
      for (const ext of native ? ["opju", "png"] : ["png"]) {
        const pending = page.waitForEvent("download");
        await page.locator("#" + ext + "Download").click();
        const download = await pending;
        assert.equal(download.suggestedFilename(), stem + "." + ext);
        assert.equal(await download.failure(), null);
        const original = path.join(root, "figures", (native ? stem : "lsv-raw") + "." + ext);
        assert.deepEqual(fs.readFileSync(await download.path()), fs.readFileSync(original));
      }
      await page.keyboard.press("Escape");
    }
    await page.locator("#rawButton").click();
    await page.locator("#chart").evaluate(img => img.decode());
    assert.match(await page.locator("#resultValue").innerText(), /Ag\/AgCl/);
    await checkFiles("NF-07-LSV-raw", { native: false });
    await page.locator("#rawButton").click();
    await page.locator("#saveVersion").click();
    await page.locator("#versionName").fill("2.5 mA cm⁻²");
    await page.getByRole("button", { name: "保存新版本", exact: true }).click();
    await page.locator("#versionRows button").first().waitFor({state:"visible"});
    await page.locator('[data-record="eis"]').click();
    await page.locator("#reviewResult").click();
    assert.match(await page.locator("#resultValue").innerText(), /个频点/);
    assert.equal(await page.locator("#tableBody tr.included").count(), 40);
    await checkFiles("NF-07-EIS");
    await page.locator('#replayButton').click();
    assert.equal(await page.locator("#replayChart").isVisible(), true);
    assert.equal(await page.locator("#replayTrace").getAttribute("d").then(v => v.split("L").length < 121), true);
    assert.match(await page.locator("#replayProgress").innerText(), /离线回放/);
    await page.locator("#reviewResult").click();
    assert.match(await page.locator("#resultState").innerText(), /临时结果/);
    await page.waitForFunction(() => document.querySelector("#replayProgress").textContent.includes("回放完成"));
    assert.match(await page.locator("#resultValue").innerText(), /mA cm⁻²/);
    assert.equal(await page.locator("#replayChart").isVisible(), false);
    if (process.env.SHOTS_DIR) await page.screenshot({ path: path.join(process.env.SHOTS_DIR, "result.png"), fullPage: true });
    await page.locator('[data-pane="analyzePane"]').click();
    await page.locator("#rangeSelect").click();
    await page.locator("#rangeOptions").selectOption("900");
    await page.getByRole("button", { name: "应用区段" }).click();
    await page.waitForFunction(() => document.querySelector("#rangeSummary").textContent.includes("61 点"));
    assert.match(await page.locator("#rangeSummary").innerText(), /61 点/);
    assert.equal(await page.locator("#tableBody tr.included").count(), 61);
    await page.locator("#saveWork").click();
    await page.reload();
    assert.match(await page.locator("#recordTitle").innerText(), /恒电位/);
    assert.match(await page.locator("#rangeSummary").innerText(), /61 点/);
    assert.equal(await page.locator("#tableBody tr.included").count(), 61);
    await checkFiles("NF-07-IT");
    await page.locator('[data-record="lsv"]').click();
    await page.locator("#versionButton").click();
    await page.locator("#versionRows button").first().click();
    assert.equal(await page.locator("#resultValue").innerText(), value);
    await checkFiles("NF-07-LSV", { shot: "export.png" });
    await page.setViewportSize({ width: 1100, height: 768 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    if (process.env.SHOTS_DIR) await page.screenshot({ path: path.join(process.env.SHOTS_DIR, "compact.png"), fullPage: true });
    for (const width of [1024, 800, 390]) {
      await page.setViewportSize({ width, height: 800 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, width + " px");
    }
    await page.goto(require("node:url").pathToFileURL(path.join(root, "index.html")).href);
    await page.locator("#chart").evaluate(img => img.decode());
    assert.match(await page.locator("#reading").innerText(), /RHE/);
    assert.deepEqual(errors, []);
    console.log("Offline workbench passed: source scales, LSV, EIS, replay, version restore, file pair downloads");
  } finally { await browser.close(); await new Promise(resolve => server.close(resolve)); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
