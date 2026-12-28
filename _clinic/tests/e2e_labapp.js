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
  await p.click(".seg >> text=At lab"); await p.click("#clist >> text=Received"); await p.click(".seg >> text=Ready to fit"); assert(!(await p.textContent("#clist")).includes("Book fitting"), "no Book fitting button"); await shot("ready"); await p.click("#clist .btn >> text=Cementation done");
  await waitFor(async () => { const c = (await cases())[0]; return c.status === "fitted" && c.fittedDate && c.log.length === 5; }, "cementation done, with its history");
  await p.click("#undoBtn"); await waitFor(async () => (await cases())[0].status === "received", "undo works");
  assert(await p.evaluate(() => row({ ...all("cases")[0], fitDate: "" }).includes("Cementation done")), "Cementation done needs no fitting date");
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

  // Work emailed to the lab, read through the owner's Gmail script (pretend emails)
  const day = n => Date.now() - n * 864e5, helios = o => "https://helios.sifary.com/orderForm/share?ms=" + Buffer.from(o + "#1799").toString("base64");
  const to = "Demo Dental Lab <demo.lab@example.com>", mail = (id, subject, body, x) => Object.assign({ id, thread: "t" + id, date: day(2), to, subject, text: body, file: false }, x);
  let mails = [
    mail("a1", "SAMPLE ALPHA PT", helios("1_11") + "\r\nPFM CROWN W.R.T 15,35\r\nA2 SHADE\r\nFLEXIBLE RPD W.R.T 36,37,46,47"),
    mail("a2", "SAMPLE BETA PT", helios("1_12") + "\nDMLS JOINT CROWN WRT 27 15 YRS WARRANTY\nSHADE : A3\nIN CASE OF LESS CLEARANCE,EXPOSE METAL"),
    mail("a3", "repeat sample gamma pt", helios("1_13") + "\nMETAL CROWN W.RT 36"),
    mail("a4", "SAMPLE DELTA", helios("1_14") + "\nDMKS WR,T 45,46,47\nA2\n15 YEARS\nMETAL EXPOSURE WRT 47 IN CASE OF LESS CLEARANCE"),
    mail("a5", "SAMPLE EPSILON PT", helios("1_15")),
    mail("a6", "Re: SAMPLE EPSILON PT", "WRT 11,21,22 ( BRIDGE)\n\nOn Fri, Oct 23, 2026 at 8:42 PM SOMEONE <x@example.com>\nwrote:\n> " + helios("1_99"), { thread: "ta5", date: day(1) }),
    mail("a7", "Fwd: Zeta Scan", "\n\nBegin forwarded message:\n\n> From: x <x@example.com>\n> Subject: Zeta Scan", { file: true }),
    mail("a8", "SAMPLE ALPHA", helios("1_11") + "\nPLEASE SEND SOON"),
    mail("a9", "Bill", "Payment done"), mail("b1", "TOO OLD PT", helios("1_16"), { date: day(40) }),
    mail("b2", "<img src=x onerror=alert(1)> PT", "javascript:alert(1) PFM BRIDGE WRT 14,15 AND 43,44\nA2 SHADE")];
  const g = await b.newContext({ viewport: { width: 390, height: 844 } }); await g.addInitScript(api => localStorage.setItem("lab_api", api), API);
  const GURL = "https://script.google.com/macros/s/AKtest_1-x/exec"; let up = true;
  await g.route("https://script.google.com/**", r => up ? r.fulfill({ headers: { "access-control-allow-origin": "*" }, contentType: "application/json", body: JSON.stringify({ app: "handral-lab-mail", mails }) }) : r.abort());
  const m = await g.newPage(); m.setDefaultTimeout(8000); m.on("pageerror", e => errors.push(String(e)));
  await m.goto(`http://127.0.0.1:${WEB}/lab/#settings`); await m.waitForSelector("#mail_url");
  await m.fill("#mail_url", "https://example.com/exec"); await m.click("#mailBtn"); await m.waitForSelector("text=Paste the whole link");
  await m.fill("#mail_url", GURL); await shot("mail-connect", m); await m.click("#mailBtn"); await m.waitForSelector("text=7 cases added from email");
  const by = async n => (await casesOn(m)).filter(c => c.patient.includes(n));
  const A = (await by("Alpha"))[0], B = (await by("Beta"))[0], G = (await by("Gamma"))[0], D = (await by("Delta"))[0], E = (await by("Epsilon"))[0];
  assert(A.work === "PFM crown + Flexible RPD" && A.tooth === "15,35 + 36,37,46,47" && A.shade === "A2" && A.clinic === "navanagar" && A.status === "sent" && A.dueDate > A.sentDate && A.patient === "Sample Alpha", "email read: patient, two works, teeth, shade");
  assert((await by("Alpha")).length === 1 && A.notes.includes("PLEASE SEND SOON"), "the same scan sent again stays one case");
  assert(B.work === "DMLS joint crown" && B.tooth === "27" && B.shade === "A3" && B.notes.includes("15 YRS"), "warranty years are not a tooth");
  assert(G.tooth === "36" && G.work === "Metal crown" && G.notes.startsWith("REPEAT"), "repeat work marked");
  assert(D.work === "DMLS" && D.tooth === "45,46,47", "typing mistakes and instructions handled " + D.work + D.tooth);
  assert(E.work === "Bridge" && E.tooth === "11,21,22" && !E.notes.includes("wrote") && E.order === "1_15", "a reply fills in its case");
  assert((await by("Zeta")).length === 1 && !(await by("Bill")).length && !(await by("Too Old")).length, "forwarded scan added; other messages and old emails are not");
  assert((await casesOn(m)).find(c => c.tooth === "14,15,43,44").link === "" && await m.evaluate(() => all("labs").length === 1 && all("labs")[0].name === "Demo Dental Lab"), "one lab, only Helios links kept");
  await m.click("#bnav >> text=Cases"); await m.waitForSelector("text=Sample Alpha"); await shot("mail-cases", m);
  await m.click("#clist >> text=Sample Alpha"); assert((await m.getAttribute('.sheet a:has-text("Open the scan in Helios")', "href")) === helios("1_11"), "scan link on the case"); await shot("mail-case", m);
  // Nothing twice, a deleted case stays deleted, a case typed by hand is reused, new work comes in on opening
  await m.evaluate(() => { closeSheet(); remove("cases", all("cases").find(c => c.patient.includes("Zeta")).id); setCase(all("cases").find(c => c.patient.includes("Beta")).id, "received");
    const p = put("patients", { name: "Sample Eta" }); put("cases", { patientId: p.id, patient: p.name, work: "My words", status: "sent", scanDate: today(), sentDate: today(), notes: "" }); });
  mails = mails.concat(mail("c1", "SAMPLE ETA PT", helios("1_21") + "\nPFM CROWN WRT 16", { date: Date.now() }), mail("c2", "SAMPLE THETA PT", helios("1_22") + "\nZIRCONIA CROWN WRT 11", { date: Date.now() }));
  await m.waitForFunction(() => !writing); await m.reload(); await m.waitForSelector("text=1 case added from email");
  assert(!(await by("Zeta")).length && (await by("Alpha")).length === 1 && (await by("Beta"))[0].status === "received", "opening again adds nothing twice and keeps changes");
  const H = await by("Eta"); assert(H.filter(c => c.patient === "Sample Eta").length === 1 && H.find(c => c.patient === "Sample Eta").work === "My words" && H.find(c => c.patient === "Sample Eta").tooth === "16", "a case already typed in is not doubled");
  up = false; await m.evaluate(() => { localStorage.lab_mailok = Date.now() - 3 * 864e5; }); await m.goto(`http://127.0.0.1:${WEB}/lab/#home`); await m.reload();
  await m.waitForFunction(() => M.last && !M.busy); await m.evaluate(() => render()); await m.waitForSelector("text=Lab emails are not coming in"); assert(true, "says so when emails stop coming in");
  // The set-up page, and the script run against a pretend Gmail
  const s = await g.newPage(); s.on("pageerror", e => errors.push(String(e))); up = true;
  await s.goto(`http://127.0.0.1:${WEB}/lab/connect.html#lab=Demo.Lab@example.com`); await s.waitForFunction(() => document.querySelector("#code").textContent.includes('"demo.lab@example.com"'));
  await s.fill("#url", GURL); await s.click("#test"); await s.waitForSelector("text=It works:"); await shot("connect", s);
  const gs = await s.textContent("#code"), msg = (id, from, tos, body) => ({ isDraft: () => false, isInTrash: () => false, getDate: () => new Date(), getFrom: () => from, getTo: () => tos, getPlainBody: () => body, getSubject: () => id, getId: () => id });
  const th = [{ getId: () => "T", ms: [msg("ok", "Me <me@example.com>", to, "x"), msg("reply", to, "me@example.com", helios("1_1")), msg("other", "me@example.com", "friend@example.com", "private"), msg("scan", "me@example.com", "new@example.com", helios("1_2"))] }];
  const res = new Function("GmailApp", "Session", "ContentService", gs + ";return doGet({parameter:{days:'500'}})")(
    { search: q => { assert(q.startsWith("in:sent newer_than:91d "), "script asks only for sent mail, 90 days at most"); return th; }, getMessagesForThreads: l => l.map(t => t.ms) },
    { getEffectiveUser: () => ({ getEmail: () => "me@example.com" }) }, { MimeType: {}, createTextOutput: t => ({ setMimeType: () => t }) });
  assert(JSON.parse(res).mails.map(x => x.id).join() === "ok", "script gives out only mail sent to the lab");

  // iPhone: told to use the Home Screen icon first
  const { devices } = require("playwright"); const ios = await open(devices["iPhone 13"]);
  await ios.waitForSelector("text=Add Handral Lab to the Home Screen before you enter cases"); await shot("iphone", ios); assert(true, "iPhone notice");
  assert(errors.length === 0, "no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
