// Headless Chromium check of the clinic app's Lab work screens on the real clinic server.
//   node _clinic/tests/e2e_lab.js [screenshot folder]      (run from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const WEB = 3247, API_PORT = 3248, API = `http://127.0.0.1:${API_PORT}`;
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
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "clinic-lab-"));
  start(["_clinic/server.py"], { CLINIC_DB: path.join(tmp, "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw", CLINIC_ORIGINS: `http://127.0.0.1:${WEB}` });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await waitUp(API + "/healthz"); await waitUp(`http://127.0.0.1:${WEB}/clinic/`);
  const tok = (await call("/api/login", { username: "doctor", password: "doctor-pw" })).token;
  await call("/api/save", { changes: [{ col: "patients", id: "p1", data: { name: "Test Patient <One>", phone: "9000000001", clinic: "bagalkot", date: "2026-01-01" } }] }, tok);
  const cases = async () => { const m = {}; (await call("/api/changes?since=0", undefined, tok)).docs.filter(d => d.col === "labcases").forEach(d => m[d.id] = d.data); return Object.values(m).filter(Boolean); };

  const b = await chromium.launch(), errors = [];
  const p = await b.newPage({ viewport: { width: 390, height: 844 } });
  p.on("pageerror", e => errors.push(String(e)));
  await p.goto(`http://127.0.0.1:${WEB}/clinic/`);
  await p.evaluate(api => localStorage.setItem("hd_api", api), API);
  await p.reload();
  await p.fill("#lgUser", "doctor"); await p.fill("#lgPass", "doctor-pw"); await p.click("#lgBtn");
  await p.waitForSelector(".stats");
  const text = () => p.textContent("#main");
  const shot = async n => { if (shots) { await p.waitForTimeout(300); await p.screenshot({ path: path.join(shots, n + ".png") }); } };

  // Add a case for an existing patient, from the More menu
  await p.click("#bnav >> text=More"); await p.click("#main >> text=Lab work");
  await p.click("text=New lab case");
  await p.click("#sheetSaveBtn"); await p.waitForSelector(".toast");
  assert((await cases()).length === 0, "an empty form is not saved");
  await p.fill("#pk_name", "Test Pat"); await p.click("#pk_opts button >> nth=0");
  await p.fill("#f_work", "Crown"); await p.fill("#f_tooth", "36"); await p.fill("#f_shade", "A2");
  await p.fill("#f_lab", "Demo Lab"); await p.fill("#f_labph", "9000000009"); await p.fill("#f_caseno", "IS-1001");
  await shot("lab-form");
  await p.click("#sheetSaveBtn");
  await waitFor(async () => { const c = (await cases())[0]; return c && c.status === "sent" && c.patientId === "p1" && c.sentDate && c.dueDate > c.sentDate; }, "case saved on the server as sent");
  assert((await text()).includes("Test Patient <One>") && (await text()).includes("#IS-1001"), "case listed with patient and case number");

  // Late cases show on the Lab page and on Today
  await p.evaluate(() => { const x = all("labcases")[0]; x.dueDate = addDays(today(), -2); put("labcases", x); go("today"); });
  await p.waitForSelector("text=Lab work to follow up");
  assert((await text()).includes("Late: was due"), "Today flags the late case"); await shot("lab-today");
  await p.evaluate(() => go("lab")); await p.click(".seg >> text=Late");
  assert((await text()).includes("Test Patient"), "Late tab lists it");
  await p.click("#lablist .row b");
  assert(decodeURIComponent(await p.getAttribute('.sheet a:has-text("Ask the lab")', "href")).includes("wa.me/919000000009?text=Hello, this is Handral Dentistry. Please tell us the status of case IS-1001"), "WhatsApp message to the lab");
  await p.click('[aria-label="Close"]');

  // Received -> book fitting -> fitted
  await p.click(".seg >> text=At lab"); await p.click("#lablist >> text=Received");
  await waitFor(async () => (await cases())[0].status === "received", "marked received");
  await p.click(".seg >> text=Ready to fit");
  await p.click("#lablist >> text=Book fitting");
  assert(await p.inputValue("#f_tr") === "Fitting: Crown", "fitting visit form is filled in");
  await p.fill("#f_date", await p.evaluate(() => addDays(today(), 1)));
  await p.click("#sheetSaveBtn"); await p.waitForFunction(() => all("appointments").length === 1); await p.click('[aria-label="Close"]');
  await p.evaluate(() => go("lab")); await p.waitForSelector("#lablist");

  // Sent back for a remake: patient is coming tomorrow without the work
  await p.click("#lablist .row b"); await p.click("text=Sent back to lab");
  await p.evaluate(() => go("today")); await p.waitForSelector("text=Coming tomorrow, but the work is not back");
  assert(true, "Today warns when the patient is coming and the work is not back");
  await p.evaluate(() => setLab(all("labcases")[0].id, "received"));
  await p.evaluate(() => { labTab = "fit"; go("lab"); }); await p.click("#lablist >> .btn >> text=Fitted");
  await waitFor(async () => { const c = (await cases())[0]; return c.status === "fitted" && c.fittedDate && c.log.length === 5; }, "marked fitted with its history");
  await p.click("#undoBtn"); await waitFor(async () => (await cases())[0].status === "received", "undo works");

  // Patient file, and search across tabs
  await p.evaluate(() => go("patient", "p1", "lab")); await p.waitForSelector("text=Crown · tooth 36"); assert(true, "case shown in the patient file");
  await p.evaluate(() => { labTab = "send"; go("lab"); }); await p.fill("#labsearch", "is-1001");
  assert((await p.textContent("#lablist")).includes("Test Patient"), "search by case number");
  await p.fill("#labsearch", ""); await shot("lab-list");

  // A server that does not know lab cases yet must not hold up other records
  await p.route("**/api/save", r => r.request().postData().includes('"labcases"') ? r.fulfill({ status: 400, headers: { "Access-Control-Allow-Origin": "*" }, contentType: "application/json", body: '{"error":"Bad record"}' }) : r.continue());
  await p.evaluate(() => { put("labcases", { id: "l2", patientId: "p1", work: "Bridge", lab: "Demo Lab", status: "scanned", scanDate: today() }); put("patients", { id: "p2", name: "Second", clinic: "bagalkot" }); });
  await waitFor(async () => (await call("/api/changes?since=0", undefined, tok)).docs.some(d => d.id === "p2"), "other records save even if lab cases are refused");
  await p.unroute("**/api/save");
  await waitFor(async () => (await cases()).length === 2, "the lab case is sent later");

  // A device that synced past a lab case on the old version fetches it after updating
  await p.waitForFunction(() => !S.outbox.size && !pushing && !pulling);
  await p.evaluate(async () => { await IDB.del("docs", "labcases|l2"); await IDB.put("meta", "cols", "old"); });
  await p.reload(); await p.waitForSelector(".seg");
  await p.waitForFunction(() => all("labcases").length === 2); assert(true, "older devices catch up after the update");

  await p.setViewportSize({ width: 1280, height: 900 }); await p.evaluate(() => { labTab = "open"; render(); });
  await p.click("#side >> text=Lab work"); await shot("lab-desktop");
  assert(errors.length === 0, "no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
