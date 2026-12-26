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
  const cases = () => docs("cases");

  // The server: sign-in needed, bad batches refused whole, records apart from the clinic app's
  assert((await fetch(API + "/api/lab/changes")).status === 401, "records need a sign-in");
  const bad = await call("/api/lab/save", { changes: [{ col: "labs", id: "x", data: { name: "X" } }, { col: "invoices", id: "y", data: {} }] }, tok);
  assert(bad.error === "Bad record" && (await docs("labs")).length === 0, "a bad batch is refused whole");
  await call("/api/save", { changes: [{ col: "patients", id: "c1", data: { name: "Clinic Only" } }] }, tok);

  const b = await chromium.launch(), errors = [];
  async function open(w, h) {
    const p = await (await b.newContext({ viewport: { width: w, height: h }, acceptDownloads: true })).newPage();
    p.setDefaultTimeout(8000);
    p.on("pageerror", e => errors.push(String(e)));
    await p.goto(`http://127.0.0.1:${WEB}/lab/`);
    await p.evaluate(api => localStorage.setItem("lab_api", api), API);
    await p.reload();
    await p.fill("#lgUser", "doctor"); await p.fill("#lgPass", "doctor-pw"); await p.click("#lgBtn");
    await p.waitForSelector(".stats");
    return p;
  }
  const p = await open(390, 844);
  const text = () => p.textContent("#main");
  const shot = async (n, pg = p) => { if (shots) { await pg.waitForTimeout(300); await pg.screenshot({ path: path.join(shots, n + ".png") }); } };
  const saved = () => p.waitForFunction(() => !S.outbox.size && !pushing);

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
  await waitFor(async () => { const c = (await cases())[0]; return c && c.status === "sent" && c.labId && c.patientId && c.sentDate; }, "case saved on the server");
  assert((await docs("patients")).length === 1 && (await docs("labs")).length === 1, "patient added once, lab reused");
  const clinic = (await call("/api/changes?since=0", undefined, tok)).docs;
  assert(clinic.length === 1 && !(await docs("patients")).some(x => x.name === "Clinic Only"), "clinic app records and lab records stay apart");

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

  // Offline changes are sent later; another device sees everything
  await saved(); await p.context().setOffline(true);
  await p.evaluate(() => put("cases", { id: "c2", patientId: all("patients")[0].id, work: "Bridge", labId: all("labs")[0].id, lab: "Demo Lab", status: "scanned", scanDate: today() }));
  await p.waitForSelector(".sync.offline"); await p.context().setOffline(false);
  await waitFor(async () => (await cases()).length === 2, "work done offline is sent when back online");
  const d = await open(1280, 900);
  await d.click("#side >> text=Cases"); await d.waitForSelector("text=Bridge"); await shot("desktop", d); assert(true, "a second device sees the cases");
  await d.click("#side >> text=Labs"); await d.waitForSelector("#main >> text=2 cases"); assert(true, "lab totals"); await shot("labs", d);

  // Private link: made by the doctor, opens the lab app only, and can be cancelled
  await d.click("#side >> text=Settings"); await d.click("text=New link"); await d.fill("#f_lname", "Front desk"); await d.click("#sheetSaveBtn");
  await d.waitForSelector("#linkUrl"); const url = await d.inputValue("#linkUrl"), key = url.split("#key=")[1]; await shot("link", d);
  assert(url.startsWith(`http://127.0.0.1:${WEB}/lab/#key=lk_`) && key.length > 40, "the doctor makes a private link");
  const code = async (p2, body) => (await fetch(API + p2, { method: body ? "POST" : "GET", headers: { Authorization: "Bearer " + key }, body: body && JSON.stringify(body) })).status;
  assert((await Promise.all([code("/api/changes"), code("/api/me"), code("/api/users"), code("/api/ortho/cases"), code("/api/save", { changes: [] }), code("/api/lab/links"), code("/api/lab/links", { name: "x" }), code("/api/lab/links/cancel", { id: 1 })])).every(c => c === 401), "the link can't reach clinic records or make links");
  assert(await code("/api/lab/changes") === 200, "the link reaches the lab cases");
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 } });
  await ctx.addInitScript(api => localStorage.setItem("lab_api", api), API);
  const l = await ctx.newPage(); l.setDefaultTimeout(8000); l.on("pageerror", e => errors.push(String(e)));
  await l.goto(url); await l.waitForSelector("text=This device is signed in"); await l.waitForTimeout(400);
  assert(l.url() === url && await l.isHidden("#login"), "opens without a password, address kept for Add to Home Screen"); await shot("welcome", l);
  await l.click('button:has-text("Open Handral Lab")'); await l.waitForSelector(".stats"); assert(!l.url().includes("key="), "the key leaves the address afterwards");
  await l.reload(); await l.waitForSelector(".stats"); assert(true, "stays signed in");
  await l.evaluate(() => setCase("c2", "sent"));
  await waitFor(async () => { const c = (await cases()).find(x => x.id === "c2"); return c.status === "sent" && c.log.pop().by === "Front desk"; }, "changes are saved under the link's name");
  await l.click("#bnav >> text=Settings"); assert(!(await l.textContent("#main")).includes("Private links"), "a link device can't manage links");
  await d.click('[aria-label="Close"]'); await d.goto(url); await d.waitForSelector(".stats");
  assert(await d.evaluate(() => S.me.role) === "admin", "a device signed in with a password keeps its login");
  await d.click("#side >> text=Settings"); await d.waitForSelector("text=last used"); d.on("dialog", x => x.accept()); await d.click("text=Cancel link"); await d.waitForSelector("text=No private links yet");
  await l.evaluate(() => pull()); await l.waitForSelector("text=This private link no longer works");
  await l.waitForTimeout(300);
  assert(await l.evaluate(async () => { await IDB.open(); return !localStorage.lab_token && !all("cases").length && !(await IDB.all("docs")).length && !$("#main").textContent; }), "cancelling signs the device out and clears its records");
  await l.goto(url); await l.waitForSelector("text=This private link no longer works"); assert(true, "a cancelled link does not open");
  assert(errors.length === 0, "no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
