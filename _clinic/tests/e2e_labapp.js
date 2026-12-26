// Headless Chromium check of the stand-alone Handral Lab app (lab/) on the real clinic server.
//   node _clinic/tests/e2e_labapp.js [screenshot folder]      (run from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const WEB = 3257, API_PORT = 3258, API = `http://127.0.0.1:${API_PORT}`;
const shots = process.argv[2], procs = [];
function cleanup(code) { procs.forEach(p => { try { p.kill(); } catch (e) {} }); process.exit(code); }
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); cleanup(1); } console.log("ok -", msg); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const start = (args, env) => procs.push(spawn("python3", args, { cwd: ROOT, env: Object.assign({}, process.env, env), stdio: "ignore" }));
async function waitUp(url) { for (let i = 0; i < 100; i++) { try { await fetch(url); return; } catch (e) { await sleep(100); } } throw new Error("not up: " + url); }
async function call(p, body, tok) {
  const h = { "Content-Type": "application/json" }; if (tok) h.Authorization = "Bearer " + tok;
  return (await fetch(API + p, { method: body ? "POST" : "GET", headers: h, body: body && JSON.stringify(body) })).json();
}
async function waitFor(fn, msg) { for (let i = 0; i < 150; i++) { if (await fn()) return assert(true, msg); await sleep(100); } assert(false, msg); }

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "lab-app-"));
  start(["_clinic/server.py"], { CLINIC_DB: path.join(tmp, "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw", CLINIC_ORIGINS: `http://127.0.0.1:${WEB}` });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await waitUp(API + "/healthz"); await waitUp(`http://127.0.0.1:${WEB}/lab/`);
  const tok = (await call("/api/login", { username: "doctor", password: "doctor-pw" })).token;
  const docs = async col => { const m = {}; (await call("/api/lab/changes?since=0", undefined, tok)).docs.filter(d => d.col === col).forEach(d => m[d.id] = d.data); return Object.values(m).filter(Boolean); };

  // The server: sign-in needed, bad batches refused whole, records apart from the clinic app's
  assert((await fetch(API + "/api/lab/changes")).status === 401, "records need a sign-in");
  const bad = await call("/api/lab/save", { changes: [{ col: "labs", id: "x", data: { name: "X" } }, { col: "invoices", id: "y", data: {} }] }, tok);
  assert(bad.error === "Bad record" && (await docs("labs")).length === 0, "a bad batch is refused whole");
  await call("/api/save", { changes: [{ col: "patients", id: "c1", data: { name: "Clinic Only" } }] }, tok);

  const rec = (col, id, data) => ({ col, id, data: Object.assign({ updatedAt: 1000 }, data) });
  const b = await chromium.launch(), errors = [];
  async function open(opts = {}, hash = "", before) {
    const ctx = await b.newContext(Object.assign({ viewport: { width: 390, height: 844 }, acceptDownloads: true }, opts));
    await ctx.addInitScript(api => localStorage.setItem("lab_api", api), API);
    const p = await ctx.newPage();
    p.setDefaultTimeout(8000);
    p.on("pageerror", e => errors.push(String(e)));
    if (before) { await p.goto(`http://127.0.0.1:${WEB}/README.md`); await p.evaluate(before.fn, before.arg); }
    await p.goto(`http://127.0.0.1:${WEB}/lab/${hash}`);
    await p.waitForSelector(".stats");
    return p;
  }
  const p = await open(), casesOn = pg => pg.evaluate(async () => (await readAll(DB, "docs")).filter(r => r[0].startsWith("cases|")).map(r => r[1]));
  const cases = () => casesOn(p);
  const text = () => p.textContent("#main");
  const shot = async (n, pg = p) => { if (shots) { await pg.waitForTimeout(300); await pg.screenshot({ path: path.join(shots, n + ".png") }); } };
  const saved = () => p.waitForFunction(() => !writing);
  assert(!(await p.innerText("body")).includes("Password") && (await text()).includes("No cases yet"), "opens straight away, no login");

  // A lab with its own number of days, then a case for a new patient
  await p.click("#bnav >> text=Labs"); await p.click("text=Add lab");
  await p.fill("#f_name", "Demo Lab"); await p.fill("#f_phone", "9000000009"); await p.fill("#f_days", "10"); await p.click("#sheetSaveBtn");
  await p.click("#bnav >> text=Home"); await p.click("text=New case");
  await p.click("#sheetSaveBtn"); await p.waitForSelector(".toast"); await saved();
  assert((await cases()).length === 0, "an empty form is not saved");
  await p.fill("#pk_name", "Test <b>One</b>"); await p.fill("#pk_phone", "9000000001");
  await p.fill("#f_work", "Crown"); await p.fill("#f_tooth", "36"); await p.fill("#f_caseno", "IS-1001");
  assert(await p.inputValue("#f_lab") === "Demo Lab" && await p.inputValue("#f_labph") === "9000000009" && await p.evaluate(() => val("f_due") === addDays(today(), 10)), "lab, its phone and due date fill in");
  await shot("form"); await p.click("#sheetSaveBtn");
  await waitFor(async () => { const c = (await cases())[0]; return c && c.status === "sent" && c.labId && c.patientId && c.sentDate; }, "case saved");
  assert(await p.evaluate(() => all("patients").length === 1 && all("labs").length === 1), "patient added once, lab reused");
  assert((await docs("cases")).length === 0, "nothing is sent to the server");

  // Late, coming tomorrow, received, book, sent back, fitted, undo
  await p.evaluate(() => { const x = all("cases")[0]; x.scanDate = x.sentDate = addDays(today(), -12); x.dueDate = addDays(today(), -2); put("cases", x); render(); });
  assert((await text()).includes("Late: was due"), "Home flags the late case"); await shot("home");
  await p.click("#main .row b");
  assert(decodeURIComponent(await p.getAttribute('.sheet a:has-text("Ask the lab")', "href")).startsWith("https://wa.me/919000000009?text=Hello, this is Handral Dentistry. Please tell us the status of case IS-1001"), "WhatsApp message to the lab");
  await p.click("text=Book the fitting visit"); await p.fill("#f_date", await p.evaluate(() => addDays(today(), 1))); await p.fill("#f_time", "10:30"); await p.click("#sheetSaveBtn");
  await p.waitForSelector("text=Coming tomorrow, but the work is not back"); assert(true, "warns when the patient is coming and the work is not back");
  await p.click("#main >> text=Received"); await p.click("#bnav >> text=Cases"); await p.click(".seg >> text=Ready to fit");
  await p.waitForSelector("#clist >> text=10:30 AM"); assert(true, "fitting date shown");
  await p.click("#clist .row b"); await p.click("text=Sent back to lab");
  await waitFor(async () => { const c = (await cases())[0]; return c.status === "remake" && !c.receivedDate && c.dueDate > c.sentDate; }, "sent back with a new due date");
  await p.click(".seg >> text=At lab"); await p.click("#clist >> text=Received"); await p.click(".seg >> text=Ready to fit"); await p.click("#clist .btn >> text=Fitted");
  await waitFor(async () => { const c = (await cases())[0]; return c.status === "fitted" && c.fittedDate && c.log.length === 5; }, "marked fitted, with its history");
  await p.click("#undoBtn"); await waitFor(async () => (await cases())[0].status === "received", "undo works");
  await p.click(".seg >> text=To send"); await p.fill("#csearch", "is-1001");
  assert((await p.textContent("#clist")).includes("Test <b>One</b>"), "search by case number, name shown safely"); await p.fill("#csearch", "");

  // Edit keeps the case; labs and patients in use can't be deleted
  await p.click("#bnav >> text=Patients"); await p.click("#plist .row"); await p.click("#main .row b"); await p.click("text=Edit details");
  await p.fill("#f_shade", "A2"); await p.click("#sheetSaveBtn");
  await waitFor(async () => { const c = (await cases())[0]; return c.shade === "A2" && c.fitTime === "10:30" && c.log.length === 4; }, "editing keeps status, time and history");
  await p.evaluate(() => { deleteLab(all("labs")[0].id); deletePatient(all("patients")[0].id); });
  assert(await p.evaluate(() => all("labs").length + all("patients").length) === 2, "a lab or patient with cases can't be deleted");

  // Export
  await p.click("#bnav >> text=Settings");
  const [dl] = await Promise.all([p.waitForEvent("download"), p.click("text=Download cases")]);
  assert(fs.readFileSync(await dl.path(), "utf8").includes('"IS-1001","Ready to fit"'), "cases download as a spreadsheet");

  // Kept after closing and with no internet; weekly backup reminder; another window catches up
  await p.reload(); await p.waitForSelector("text=Restore a backup"); assert((await cases()).length === 1 && await p.evaluate(() => all("cases").length) === 1, "cases are still there after reopening");
  await p.click("#bnav >> text=Home"); await p.waitForSelector(".stats");
  await p.waitForSelector("text=Cases are only on this device"); await shot("home-backup");
  const [bk] = await Promise.all([p.waitForEvent("download"), p.click("#main >> .btn >> text=Save backup")]);
  const file = path.join(tmp, "backup.json"); await bk.saveAs(file);
  await p.waitForFunction(() => !document.querySelector("#main").textContent.includes("Cases are only on this device")); assert(true, "backup saved, reminder goes away");
  const p2 = await p.context().newPage(); await p2.goto(`http://127.0.0.1:${WEB}/lab/`); await p2.waitForSelector(".stats");
  await p2.evaluate(() => put("labs", { name: "Second Lab" })); await p2.waitForFunction(() => !writing); await p2.close();
  await p.evaluate(() => document.dispatchEvent(new Event("visibilitychange"))); await p.waitForFunction(() => all("labs").length === 2); assert(true, "another window's changes show up");

  // Restore on a new device; a wrong file is refused; a restore never replaces newer work
  const d = await open({ viewport: { width: 1280, height: 900 } });
  await d.click("#side >> text=Settings"); await d.waitForSelector("text=Restore a backup"); await shot("settings", d);
  await d.setInputFiles("#restoreFile", { name: "x.json", mimeType: "application/json", buffer: Buffer.from("hello") }); await d.waitForSelector("text=not a Handral Lab backup");
  await d.setInputFiles("#restoreFile", file); await d.waitForSelector("text=1 case restored");
  assert((await casesOn(d))[0].caseNo === "IS-1001", "backup restored on another device");
  await d.evaluate(() => setCase(all("cases")[0].id, "fitted")); await d.setInputFiles("#restoreFile", file); await d.waitForSelector("text=already here");
  assert((await casesOn(d))[0].status === "fitted", "restoring keeps newer work");

  // Bring in the cases kept on the server before
  await call("/api/lab/save", { changes: [rec("patients", "sp", { name: "Server Patient" }), rec("labs", "sl", { name: "Server Lab" }),
    rec("cases", "s1", { patientId: "sp", labId: "sl", work: "Veneer", status: "sent", scanDate: "2026-12-01" }), rec("cases", "s2", { patientId: "sp", labId: "sl", work: "Gone", status: "sent" }), { col: "cases", id: "s2", deleted: true }] }, tok);
  await d.click("text=Bring in cases"); await d.fill("#im_user", "doctor"); await d.fill("#im_pass", "wrong"); await d.click("#sheetSaveBtn"); await d.waitForSelector("text=Wrong username or password");
  await d.fill("#im_pass", "doctor-pw"); await d.click("#sheetSaveBtn"); await d.waitForSelector("text=1 case copied");
  await d.click("#side >> text=Cases"); await d.waitForSelector("text=Server Patient"); assert((await casesOn(d)).length === 2, "server cases brought in, deleted ones left out");
  assert(await d.evaluate(() => !JSON.stringify(localStorage).includes("doctor-pw") && !localStorage.lab_token), "the password is not kept");

  // A device signed in to the earlier version keeps everything, unsent changes too, without asking
  const oldDevice = { arg: { tok }, fn: async ({ tok }) => {
    localStorage.setItem("lab_token", tok);
    const db = await new Promise(ok => { const r = indexedDB.open("handral-lab", 1); r.onupgradeneeded = () => ["docs", "outbox", "meta"].forEach(x => r.result.createObjectStore(x)); r.onsuccess = () => ok(r.result); });
    const t = db.transaction(["docs", "outbox"], "readwrite"), un = { id: "u1", patientId: "sp", work: "Unsent", status: "scanned", updatedAt: 2000 };
    t.objectStore("docs").put({ id: "s1", patientId: "sp", labId: "sl", work: "Veneer", status: "sent", updatedAt: 1000 }, "cases|s1");
    t.objectStore("docs").put(un, "cases|u1"); t.objectStore("outbox").put({ col: "cases", id: "u1", data: un, deleted: false }, "cases|u1");
    await new Promise(ok => { t.oncomplete = ok; }); db.close(); } };
  const o = await open({}, "", oldDevice); await o.waitForSelector("text=2 cases copied");
  await o.waitForFunction(() => !localStorage.lab_token); assert((await casesOn(o)).some(c => c.work === "Unsent"), "a signed-in device brings its cases over by itself");
  // The same with the server out of reach: works from what the device had, and tries again next time
  const tok2 = (await call("/api/login", { username: "doctor", password: "doctor-pw" })).token;
  const ctx = await b.newContext(); await ctx.addInitScript(api => localStorage.setItem("lab_api", api), API); await ctx.route(API + "/**", r => r.abort());
  const q = await ctx.newPage(); q.setDefaultTimeout(8000); await q.goto(`http://127.0.0.1:${WEB}/README.md`); await q.evaluate(oldDevice.fn, { tok: tok2 });
  await q.goto(`http://127.0.0.1:${WEB}/lab/`); await q.waitForSelector("text=2 cases copied"); assert(await q.evaluate(() => !!localStorage.lab_token && all("patients").length === 0), "offline: uses what the device had");
  await ctx.unroute(API + "/**"); await q.reload(); await q.waitForFunction(() => !localStorage.lab_token && all("patients").length === 1); assert(true, "and completes it later");

  // A private link made earlier brings the cases in once
  await waitFor(async () => !!(await call("/api/lab/me", undefined, tok2)).error, "the old sign-in was closed after moving");
  const tok3 = (await call("/api/login", { username: "doctor", password: "doctor-pw" })).token, key3 = (await call("/api/lab/links", { name: "Phone" }, tok3)).key;
  const l = await open({}, "#key=" + key3); await l.waitForSelector("text=1 case copied"); assert(!l.url().includes("key="), "an earlier private link brings the cases in");

  // iPhone: told to use the Home Screen icon first
  const { devices } = require("playwright"); const ios = await open(devices["iPhone 13"]);
  await ios.waitForSelector("text=Add Handral Lab to the Home Screen before you enter cases"); await shot("iphone", ios); assert(true, "iPhone notice");
  assert(errors.length === 0, "no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
