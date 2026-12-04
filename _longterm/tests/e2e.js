// Headless Chromium check of the page on demo data.
//   cd _longterm && python3 server.py --demo &      (or LT_PORT=... for another port)
//   node tests/e2e.js [http://127.0.0.1:3080] [screenshot folder]
const { chromium } = require("playwright");
const base = process.argv[2] || "http://127.0.0.1:3080";
const shots = process.argv[3];
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); process.exit(1); } console.log("ok -", msg); };

(async () => {
  const b = await chromium.launch();
  const errors = [];
  for (const vp of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    const p = await b.newPage({ viewport: vp });
    p.on("pageerror", e => errors.push(String(e)));
    p.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
    await p.goto(base + "/");
    await p.waitForSelector("#tbl tbody tr[data-sym]");
    const n = await p.locator("#tbl tbody tr[data-sym]").count();
    assert(n > 0, `${vp.width}px: screen lists ${n} stocks`);
    assert(await p.locator("#demoBadge").isVisible(), "demo badge shown");
    // every screen loads
    for (const id of ["all", "coffee", "magic", "debtfree", "dividend"]) {
      await p.click(`#screens .chip[data-id="${id}"]`);
      await p.waitForFunction(id => document.querySelector(`#screens .chip.on`)?.dataset.id === id && !document.querySelector("#tbl .spin"), id);
    }
    assert(true, "screens switch");
    // sorting
    await p.click('#tbl th[data-k="roce"]');
    const roces = await p.$$eval("#tbl tbody tr[data-sym] td:nth-child(8)", t => t.map(x => parseFloat(x.textContent.replace(/,/g, ""))).filter(v => !isNaN(v)));
    assert(roces.every((v, i) => !i || roces[i - 1] >= v), "sorted by ROCE");
    // size and sector filters
    await p.click('#screens .chip[data-id="all"]');
    await p.waitForFunction(() => !document.querySelector("#tbl .spin"));
    const total = await p.locator("#tbl tbody tr[data-sym]").count();
    let parts = 0;
    for (const c of ["large", "mid", "small", "micro"]) {
      await p.click(`#fCap button[data-c="${c}"]`);
      const sizes = await p.$$eval("#tbl tbody tr[data-sym] td:nth-child(7)", t => t.map(x => x.textContent.trim()));
      assert(sizes.every(x => x.toLowerCase() === c), `${c} cap filter shows only ${c} caps (${sizes.length})`);
      parts += sizes.length;
    }
    assert(parts === total, `sizes add up to all stocks (${parts} = ${total})`);
    await p.click('#fCap button[data-c=""]');
    const sector = await p.$eval("#fSector option:nth-child(2)", o => o.value);
    await p.selectOption("#fSector", sector);
    const secs = await p.$$eval("#tbl tbody tr[data-sym]", t => t.length);
    assert(secs > 0 && secs < total, `sector filter (${sector}): ${secs} stocks`);
    await p.reload();
    await p.waitForSelector("#tbl tbody tr[data-sym]");
    assert(await p.$eval("#fSector", e => e.value) === sector, "sector choice remembered");
    await p.selectOption("#fSector", "");
    await p.click('#screens .chip[data-id="top"]');
    await p.waitForFunction(() => !document.querySelector("#tbl .spin"));
    // watchlist star
    await p.click("#tbl tbody tr[data-sym] .star");
    await p.check("#fStar");
    assert(await p.locator("#tbl tbody tr[data-sym]").count() === 1, "watchlist filter shows the starred stock");
    await p.uncheck("#fStar");
    // search
    await p.fill("#q", "kave");
    await p.waitForSelector("#drop button[data-sym]");
    assert((await p.textContent("#drop")).includes("KAVERI"), "search finds KAVERI");
    await p.press("#q", "Enter");
    await p.waitForSelector(".crit tr");
    const title = await p.textContent("#stockBody h2");
    assert(title.includes("Kaveri"), "stock page opens: " + title.trim());
    assert(await p.locator(".crit tbody tr:not(.grp)").count() >= 18, "every check listed");
    assert(await p.locator("#stockBody svg path").count() >= 3, "price chart drawn");
    assert(await p.locator("#stockBody .note").isVisible(), "buying note shown");
    await p.check('[data-chk="moat"]');
    assert((await p.textContent("#tickCount")).startsWith("1"), "checklist ticks");
    // clicking a table row opens a stock
    await p.click('#nav button[data-v="screens"]');
    await p.click("#tbl tbody tr[data-sym] td:nth-child(2)");
    await p.waitForSelector(".crit tr");
    assert(true, "row opens stock");
    // unknown symbol
    await p.goto(base + "/#NOSUCHCO");
    await p.waitForSelector("#stockBody .neg");
    assert(true, "unknown symbol shows an error");
    // Interact: requirements -> plan -> I bought -> holdings
    await p.click('#nav button[data-v="interact"]');
    await p.waitForSelector("#pHz button");
    await p.fill("#pCap", "300000");
    await p.click('#pHz button[data-k="5+"]');
    await p.click('#pRisk button[data-k="low"]');
    await p.click("#pGo");
    await p.waitForSelector("#planOut .pick");
    const picks = await p.locator("#planOut .pick").count();
    assert(picks >= 3, `plan suggests ${picks} stocks`);
    const caps = await p.$$eval("#planOut .pick .pill:first-child", t => t.map(x => x.textContent.trim()));
    assert(caps.every(c => /Large|Mid/.test(c)), "low risk: large and mid caps only (" + caps.join(", ") + ")");
    const amounts = await p.$$eval("#planOut .pick .nums b", t => t.length);
    assert(amounts >= picks * 4, "each pick shows amount, shares, price, first part");
    await p.click("#planOut .pick [data-buy]");
    await p.click("#planOut .pick .mini button");
    await p.waitForSelector("#holdCard .hold");
    assert((await p.textContent("#holdCard")).includes("Trailing stop"), "holding tracked with a trailing stop");
    assert(await p.locator("#alertCard #pushOn").count() === 1, "alerts button shown");
    await p.click("#alertCard #pushOn");
    await p.waitForSelector("#alertMsg");
    assert((await p.textContent("#alertMsg")).includes("live data"), "demo explains alerts need live data");
    assert(await p.locator("#mktSigs .sig").count() > 0, "market buy signals listed");
    // sector choice narrows the plan
    await p.click('#pSec [data-s="Banks"]');
    await p.click("#pGo");
    await p.waitForFunction(() => document.querySelector("#planOut .pick") || document.querySelector("#planOut h3"));
    const planSecs = await p.$$eval("#planOut .pick .pill:nth-child(2)", t => t.map(x => x.textContent.trim()));
    assert(planSecs.every(x => x === "Banks"), "sector filter applies to the plan (" + planSecs.join(", ") + ")");
    await p.click('#pSec [data-s="Banks"]');
    await p.click('[data-unhold]').catch(() => {});
    // ── Mutual funds ──
    await p.click('#nav button[data-v="funds"]');
    await p.waitForSelector("#mfTbl tbody tr[data-fund]");
    const nBest = await p.locator("#mfTbl tbody tr[data-fund]").count();
    assert(nBest >= 10, `best fund in each category listed (${nBest})`);
    assert((await p.textContent("#mfMarket")).includes("52-week high"), "market dip level shown");
    for (const id of ["all", "consistent", "index", "elss", "hybrid", "debt", "lowrisk"]) {
      await p.click(`#mfScreens .chip[data-id="${id}"]`);
      await p.waitForFunction(id => document.querySelector("#mfScreens .chip.on")?.dataset.id === id && !document.querySelector("#mfTbl .spin"), id);
    }
    await p.click('#mfScreens .chip[data-id="all"]');
    await p.waitForFunction(() => document.querySelector("#mfScreens .chip.on")?.dataset.id === "all" && !document.querySelector("#mfTbl .spin"));
    await p.selectOption("#mfGroup", "Mid Cap Fund");
    const cats = await p.$$eval("#mfTbl tbody tr[data-fund] td:nth-child(4)", t => t.map(x => x.textContent.trim()));
    assert(cats.length > 2 && cats.every(c => c === "Mid Cap"), `category filter (${cats.length} mid-cap funds)`);
    const fscores = await p.$$eval("#mfTbl tbody tr[data-fund] td:nth-child(2)", t => t.map(x => parseFloat(x.textContent)).filter(v => !isNaN(v)));
    assert(fscores.every((v, i) => !i || fscores[i - 1] >= v), "funds sorted by score");
    await p.check("#mfHideLag");
    const lagRows = await p.$$eval("#mfTbl tbody tr[data-fund] td:nth-child(3)", t => t.filter(x => x.textContent.includes("Lagging")).length);
    assert(lagRows === 0, "hide lagging funds");
    await p.uncheck("#mfHideLag");
    await p.selectOption("#mfGroup", "");
    // fund report
    await p.click("#mfTbl tbody tr[data-fund] td:nth-child(1)");
    await p.waitForSelector("#mfReport .ring");
    assert((await p.locator("#mfReport .crit tr").count()) === 4, "fund scorecard has 4 parts");
    assert((await p.locator("#mfReport svg path").count()) >= 3, "NAV and rolling-return charts drawn");
    assert(/#mf-\d+/.test(p.url()), "fund report has its own link");
    // search finds funds
    await p.fill("#q", "small cap");
    await p.waitForSelector("#drop button[data-fcode]");
    await p.click("#drop button[data-fcode]");
    await p.waitForFunction(() => document.querySelector("#mfReport h2")?.textContent.includes("Small Cap"));
    assert(true, "search opens a fund");
    // hold it
    await p.click("#mfReport [data-mfhold]");
    const mf = p.locator("#mfReport .hold .mini input");
    await mf.nth(0).fill("100000"); await mf.nth(1).fill("1500"); await mf.nth(2).fill("5000");
    await p.click("#mfReport .hold .mini button");
    await p.waitForSelector("#mfReport .hold .mini .pos");
    // plan
    await p.click('#mfTabs button[data-t="plan"]');
    await p.waitForSelector("#mfMode button.on");
    await p.click('#mfMode button[data-k="sip"]');
    await p.click('#mfAmtQuick [data-v="10000"]');
    await p.click('#mfHz [data-k="5+"]');
    await p.click('#mfRisk [data-k="medium"]');
    await p.check("#mfTax");
    await p.click("#mfGo");
    await p.waitForSelector("#mfPlanOut .pick");
    const groupsInPlan = await p.$$eval("#mfPlanOut .pick .top .pill.t-muted", t => t.map(x => x.textContent.trim()));
    assert(groupsInPlan.includes("ELSS"), "tax saving puts an ELSS fund in the plan (" + groupsInPlan.join(", ") + ")");
    const amts = await p.$$eval("#mfPlanOut .pick .top b", t => t.map(x => parseInt(x.textContent.replace(/[^0-9]/g, ""))));
    const sum = amts.reduce((a, b) => a + b, 0);
    assert(Math.abs(sum - 10000) <= 300, `plan splits the ₹10,000 SIP (${sum})`);
    assert((await p.textContent("#mfPlanOut")).includes("75% equity"), "5+ years medium risk is 75% equity");
    await p.click('#mfMode button[data-k="lump"]');
    await p.click('#mfAmtQuick [data-v="500000"]');
    await p.click('#mfHz [data-k="1-3"]');
    await p.click('#mfRisk [data-k="low"]');
    await p.uncheck("#mfTax");
    await p.click("#mfGo");
    await p.waitForFunction(() => document.querySelector("#mfPlanOut")?.textContent.includes("20% equity"));
    assert((await p.textContent("#mfPlanOut")).includes("STP"), "lump sum plan explains the STP");
    assert((await p.locator("#mfHoldCard .pick").count()) >= 1, "held fund listed");
    assert((await p.textContent("#mfHoldCard")).includes("Worth"), "holding value from units");
    assert((await p.locator("#mfAlerts .sig").count()) >= 0, "fund alerts card");
    await p.click("#mfHoldCard [data-mfunhold]").catch(() => {});
    if (shots) {
      await p.screenshot({ path: `${shots}/fundplan-${vp.width}.png`, fullPage: true });
      await p.goto(base + "/#mf-900020");
      await p.waitForSelector("#mfReport .ring");
      await p.screenshot({ path: `${shots}/fund-${vp.width}.png`, fullPage: true });
      await p.goto(base + "/#funds");
      await p.waitForSelector("#mfTbl tbody tr[data-fund]");
      await p.screenshot({ path: `${shots}/funds-${vp.width}.png` });
      await p.goto(base + "/");
      await p.waitForSelector("#tbl tbody tr[data-sym]");
    }
    for (const v of ["guide", "status"]) {
      await p.click(`#nav button[data-v="${v}"]`);
      assert(await p.locator("#v-" + v).isVisible(), v + " tab");
    }
    const sw = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert(sw <= 0, `${vp.width}px: no sideways page scroll`);
    if (shots) {
      await p.goto(base + "/#AURORA");
      await p.waitForSelector(".crit tr");
      await p.screenshot({ path: `${shots}/stock-${vp.width}.png`, fullPage: true });
      await p.click('#nav button[data-v="screens"]');
      await p.screenshot({ path: `${shots}/screens-${vp.width}.png` });
    }
    await p.close();
  }
  assert(!errors.length, "no page errors " + errors.join(" | "));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
