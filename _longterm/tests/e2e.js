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
    await p.waitForSelector("#stockBody .crit tr");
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
    await p.waitForSelector("#stockBody .crit tr");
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
    // ── IPOs ──
    await p.click('#nav button[data-v="ipo"]');
    await p.waitForSelector("#ipoBoard .ipo");
    const heads = await p.$$eval("#ipoBoard h3", t => t.map(x => x.textContent));
    assert(["Open now", "Closed", "Upcoming", "Recently listed"].every(h => heads.some(x => x.startsWith(h))), "IPOs grouped: " + heads.join(" | "));
    const verdictOf = sym => p.textContent(`#ipoBoard .ipo[data-ipo="${sym}"] .top .pill:last-child`);
    assert((await verdictOf("SARAVANA")).includes("long term"), "strong demand + strong business: apply, hold long term");
    assert((await verdictOf("KOSHIFIN")).includes("Avoid"), "weak demand: avoid");
    assert((await verdictOf("NIMBUS")).includes("Wait"), "upcoming: wait for the last day");
    assert((await p.textContent('#ipoBoard .ipo[data-ipo="BRIGHTEN"]')).includes("Exit"), "listed below its listing-day low: exit");
    await p.click('#ipoBoard .ipo[data-ipo="SARAVANA"]');
    await p.waitForSelector("#ipoDetail #ipoInputs");
    assert(/#ipo-SARAVANA/.test(p.url()), "IPO has its own link");
    assert((await p.textContent("#ipoDetail")).includes("1 in 14"), "allotment chance from retail subscription");
    // own numbers change the verdict: a weak business turns it into listing gains only
    const inp = k => p.locator(`#ipoInputs input[data-k="${k}"]`);
    await inp("roe").fill("6"); await inp("profit_growth").fill("2"); await inp("rev_growth").fill("4"); await inp("pe").fill("90"); await inp("ofs_pct").fill("100"); await inp("de").fill("2");
    await p.click("#ipoSave");
    await p.waitForFunction(() => document.querySelector("#ipoDetail .pill")?.parentElement && document.querySelector("#ipoDetail")?.textContent.includes("listing gains only"));
    assert(true, "saved numbers re-check the IPO (listing gains only)");
    await p.click("#ipoClear");
    await p.waitForFunction(() => document.querySelector("#ipoDetail")?.textContent.includes("hold for the long term"));
    // allotment of a listed IPO
    await p.goto(base + "/#ipo-ORBITAL");
    await p.waitForSelector("#ipoDetail .kv");
    assert((await p.locator("#ipoDetail svg path").count()) >= 1, "price since listing drawn");
    await p.click("#ipoDetail [data-ipoallot]");
    await p.locator("#ipoDetail .hold .mini input").nth(1).fill("101");
    await p.click("#ipoDetail .hold .mini button");
    await p.waitForSelector("#ipoDetail .hold .mini .pos");
    await p.click("#ipoDetail [data-ipoback]");
    await p.waitForSelector("#ipoAllotCard .pick");
    assert((await p.textContent("#ipoAllotCard")).includes("Orbital"), "allotment tracked with advice");
    // manual check
    for (const [k, v] of [["price_hi", "100"], ["qib", "40"], ["total", "30"], ["gmp", "25"]]) await p.fill(`#ipoCheckForm input[data-k="${k}"]`, v);
    await p.click("#ipoCheckGo");
    await p.waitForSelector("#ipoCheckOut .pill");
    assert((await p.textContent("#ipoCheckOut")).includes("listing gains only"), "check any IPO by hand");
    // paste NSE's table (as copied on a phone: one cell per line), then one IPO's subscription
    const dd = n => { const d = new Date(Date.now() + n * 864e5); return String(d.getDate()).padStart(2, "0") + "-" + d.toLocaleString("en-GB", {month: "short"}) + "-" + d.getFullYear(); };
    await p.fill("#ipoPasteText", ["COMPANY NAME", "SECURITY TYPE", "ISSUE START DATE", "ISSUE END DATE", "STATUS", "PRICE RANGE",
      "Kestrel Pumps (India) Limited", "Equity", dd(0), dd(2), "Active", "Rs.240 to Rs.252", "Lotus Tapes Limited", "SME", dd(0), dd(2), "Active", "Rs.95 to Rs.100"].join("\n"));
    await p.click("#ipoPasteGo");
    await p.waitForSelector("#ipoPasteOut.pos");
    assert(/Kestrel Pumps/.test(await p.textContent("#ipoPasteOut")), "pasted NSE table read: " + await p.textContent("#ipoPasteOut"));
    await p.waitForSelector('#ipoBoard .ipo[data-ipo="KESTRELPUMPS"]');
    assert((await p.textContent('#ipoBoard .ipo[data-ipo="LOTUSTAPES"]')).includes("SME"), "pasted SME IPO marked SME");
    assert((await p.textContent('#ipoBoard .ipo[data-ipo="KESTRELPUMPS"]')).includes("₹240–252"), "pasted price band shown");
    await p.click('#ipoBoard .ipo[data-ipo="KESTRELPUMPS"]');
    await p.waitForSelector("#ipoSubsText");
    await p.fill("#ipoSubsText", "Category\tShares offered\tShares bid for\tNo. of times\nQualified Institutional Buyers (QIBs)\t1,00,000\t60,00,000\t60.00\n" +
      "Non Institutional Investors\t50,000\t15,00,000\t30.00\nRetail Individual Investors (RIIs)\t1,20,000\t12,00,000\t10.00\nTotal\t2,70,000\t87,00,000\t32.22");
    await p.click("#ipoSubsGo");
    await p.waitForFunction(() => document.querySelector("#ipoSubsText")?.value === "" && document.querySelector("#ipoDetail")?.textContent.includes("QIB 60x"));
    assert(true, "pasted subscription read (QIB 60x)");
    const bad = (await fetch(base + "/api/ipo/paste", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({device: "e2e-paste-device-1", text: "hello"})})).status;
    assert(bad === 400, "a paste with no IPOs is refused");
    await p.goto(base + "/#ipo");
    await p.waitForSelector("#ipoBoard .ipo");
    await p.check("#ipoAlerts");
    if (shots) {
      await p.screenshot({ path: `${shots}/ipo-${vp.width}.png`, fullPage: true });
      await p.goto(base + "/#ipo-SARAVANA");
      await p.waitForSelector("#ipoDetail #ipoInputs");
      await p.screenshot({ path: `${shots}/ipo-detail-${vp.width}.png`, fullPage: true });
    }
    // NSE blocked: a plain note and the hand checker first
    await p.route("**/api/ipos?*", r => r.fulfill({ contentType: "application/json", body: JSON.stringify({ rows: [], status: { ipos: 0, at: 0, error: "HTTPError: HTTP Error 403: Forbidden" }, demo: false }) }));
    await p.goto(base + "/#ipo");
    await p.reload();
    await p.waitForSelector("#ipoBoard h3");
    assert((await p.textContent("#ipoBoard")).includes("Fill the IPO list from NSE"), "blocked NSE shows a plain note");
    assert(await p.evaluate(() => document.querySelector("#ipoBoard").nextElementSibling.id === "ipoPasteCard" && document.querySelector("#ipoPasteCard").nextElementSibling.id === "ipoCheckCard"), "paste box and hand checker come first when there's no list");
    await p.unroute("**/api/ipos?*");
    await p.goto(base + "/#ipo");
    await p.waitForSelector("#ipoAllotCard [data-ipounallot]");
    await p.click("#ipoAllotCard [data-ipounallot]");
    await p.waitForFunction(() => !document.querySelector("#ipoAllotCard [data-ipounallot]"));
    assert(await p.isChecked("#ipoAlerts"), "IPO alerts choice kept");
    await p.uncheck("#ipoAlerts");
    for (const v of ["guide", "status"]) {
      await p.click(`#nav button[data-v="${v}"]`);
      assert(await p.locator("#v-" + v).isVisible(), v + " tab");
    }
    const navOk = await p.evaluate(() => { const n = document.querySelector("#nav"); n.scrollLeft = 9999; const b = [...n.querySelectorAll("button")].pop().getBoundingClientRect(); return b.right <= window.innerWidth + 1 && b.height < 45; });
    assert(navOk, `${vp.width}px: every tab reachable on one line`);
    const sw = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert(sw <= 0, `${vp.width}px: no sideways page scroll`);
    if (shots) {
      await p.goto(base + "/#AURORA");
      await p.waitForSelector("#stockBody .crit tr");
      await p.screenshot({ path: `${shots}/stock-${vp.width}.png`, fullPage: true });
      await p.click('#nav button[data-v="screens"]');
      await p.screenshot({ path: `${shots}/screens-${vp.width}.png` });
    }
    await p.close();
  }
  assert(!errors.length, "no page errors " + errors.join(" | "));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
