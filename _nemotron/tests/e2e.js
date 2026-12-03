// Headless Chromium check of the page on demo candles.
//   cd _nemotron && python3 server.py --demo &       (NEMO_PORT=... for another port)
//   node tests/e2e.js [http://127.0.0.1:3090] [screenshot folder]
// With a pretend NVIDIA API running (python3 tests/fakenvidia.py 3091, server started with
// NEMO_BASE_URL=http://127.0.0.1:3091/v1), pass --key good-key to also check the Nemotron path.
const { chromium } = require("playwright");
const args = process.argv.slice(2);
const keyAt = args.indexOf("--key");
const key = keyAt >= 0 ? args.splice(keyAt, 2)[1] : null;
const base = args[0] || "http://127.0.0.1:3090";
const shots = args[1];
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); process.exit(1); } console.log("ok -", msg); };

(async () => {
  const b = await chromium.launch();
  const errors = [];
  for (const vp of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const p = await b.newPage({ viewport: vp });
    p.on("pageerror", e => errors.push(String(e)));
    p.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
    await p.goto(base + "/");
    await p.evaluate(() => localStorage.clear());
    await p.reload();
    await p.waitForSelector("#lists .card[data-sym] .ai", { timeout: 60000 });
    const n = await p.locator("#lists .card[data-sym]").count();
    assert(n > 0, `${vp.width}px intraday: ${n} picks, each with a verdict`);
    assert(await p.locator("#lists .card .ai").count() === n, "every pick has a review");
    assert((await p.textContent("#modeBadge")).includes("Demo"), "demo badge");
    assert(!(await p.isHidden("#market")), "market line shown");
    // filters
    const takes = await p.locator("#lists .v.TAKE").count();
    await p.click('#filters .chip[data-f="TAKE"]');
    assert(await p.locator("#lists .card[data-sym]").count() === takes, `Take filter shows ${takes}`);
    await p.click('#filters .chip[data-f="all"]');
    // swing tab
    await p.click('nav button[data-tab="swing"]');
    await p.waitForSelector("#lists .card[data-sym] .ai");
    assert((await p.textContent("#lists .card .setup")).match(/breakout|breakdown|Pullback/), "swing setups shown");
    if (shots) await p.screenshot({ path: `${shots}/swing-${vp.width}.png`, fullPage: false });
    // rescan
    await p.click("#scanBtn");
    await p.waitForFunction(() => document.querySelector("#scanBtn").textContent === "Scan now" && document.querySelector("#lists .card .ai"), null, { timeout: 60000 });
    assert(true, "Scan now runs and comes back");
    // settings
    await p.click('nav button[data-tab="settings"]');
    assert(await p.isVisible("#aiForm"), "settings open");
    assert(/^(auto|nvidia\/)/.test(await p.inputValue("#model")), "model filled in");
    if (key && vp.width === 1280) {
      await p.fill("#nvKey", key);
      await p.fill("#model", "nvidia/test-model");
      await p.click("#aiForm button[type=submit]");
      await p.waitForFunction(() => document.querySelector("#aiBadge").textContent === "test-model");
      await p.click('nav button[data-tab="swing"]');
      await p.waitForFunction(() => document.querySelector("#market").textContent.includes("Longs lead."), null, { timeout: 30000 });
      assert((await p.textContent("#market")).includes("Nemotron · nvidia/test-model"), "Nemotron's review shown");
      if (shots) await p.screenshot({ path: `${shots}/nemotron-${vp.width}.png`, fullPage: false });
      await p.click('nav button[data-tab="settings"]');
      await p.click("#clearKey");
      await p.waitForFunction(() => document.querySelector("#aiBadge").textContent.includes("demo"));
      assert(true, "key removed");
    }
    if (shots) await p.screenshot({ path: `${shots}/settings-${vp.width}.png` });
    await p.close();
  }
  assert(errors.length === 0, "no page errors " + errors.join(" | "));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
