// Headless Chromium check of Face ID sign-in, with Chromium's pretend fingerprint reader, on the real clinic server.
//   node _clinic/tests/e2e_faceid.js [screenshot folder]   (from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path");
const ROOT = path.resolve(__dirname, "..", ".."), WEB = 3277, API_PORT = 3278, API = `http://127.0.0.1:${API_PORT}`, URL_ = `http://localhost:${WEB}/clinic/`;
const shots = process.argv[2], procs = [];
function cleanup(code) { procs.forEach(p => { try { p.kill(); } catch (e) {} }); process.exit(code); }
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); cleanup(1); } console.log("ok -", msg); };
const start = (args, env) => procs.push(spawn("python3", args, { cwd: ROOT, env: Object.assign({}, process.env, env), stdio: "ignore" }));
async function waitUp(url) { for (let i = 0; i < 100; i++) { try { await fetch(url); return; } catch (e) { await new Promise(r => setTimeout(r, 100)); } } throw new Error("not up: " + url); }

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "clinic-face-"));
  start(["_clinic/server.py"], { CLINIC_DB: path.join(tmp, "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw", CLINIC_ORIGINS: `http://localhost:${WEB}` });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await waitUp(API + "/healthz"); await waitUp(`http://127.0.0.1:${WEB}/clinic/`);
  const b = await chromium.launch(), errors = [];
  const phone = async (reader = true) => {   // a separate phone, with its own fingerprint reader
    const c = await b.newContext({ viewport: { width: 390, height: 844 } }), p = await c.newPage(); p.setDefaultTimeout(8000); p.on("pageerror", e => errors.push(String(e)));
    if (reader) { const cdp = await c.newCDPSession(p); await cdp.send("WebAuthn.enable"); await cdp.send("WebAuthn.addVirtualAuthenticator", { options: { protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } }); }
    await p.addInitScript(api => localStorage.setItem("hd_api", api), API); return p;
  };
  const shot = async (p, n) => { if (shots) await p.screenshot({ path: path.join(shots, n + ".png") }); };
  const d = await phone(); await d.goto(URL_);
  assert(await d.isVisible("#faceBtn") && !await d.isVisible("#lgPass"), "sign-in page shows Face ID, not a password"); await shot(d, "face-login");
  await d.click("#pwBox summary"); await d.fill("#lgUser", "doctor"); await d.fill("#lgPass", "doctor-pw"); await d.click("#lgBtn"); await d.waitForSelector(".quick");
  await d.click("#sheetRoot >> text=Turn on"); await d.waitForSelector("text=No password needed"); await d.click("#sheetRoot >> text=OK"); assert(true, "offered after the first sign-in, and turned on");
  const out = async p => { await p.evaluate(() => signOut()); await p.waitForSelector("#login:not(.hidden)"); };
  await out(d); await d.click("#faceBtn"); await d.waitForSelector(".quick"); assert(await d.textContent("#whoami") === "Dr. RAVICHANDRA K HANDRAL", "signed in with one tap");
  await d.reload(); await d.waitForSelector(".quick"); assert(true, "opens directly next time");

  // A staff member who never has a password
  await d.evaluate(() => go("settings")); await d.waitForSelector("#faceList .row"); await shot(d, "face-settings");
  await d.click("text=Add login"); await d.fill("#u_name", "Asha One"); await d.fill("#u_user", "asha"); await d.click("#sheetSaveBtn"); await d.waitForSelector("#faceUrl");
  const link = await d.inputValue("#faceUrl"); assert(/#face=\w{4}-\w{4}-\w{4}$/.test(link), "a set-up link for the new login"); await shot(d, "face-link"); await d.click("[aria-label=Close]");
  const s = await phone(); await s.goto(link); await s.waitForSelector("#faceBtn"); assert(!await s.isVisible("#lgPass") && !s.url().includes("face="), "the link opens a set-up page"); await shot(s, "face-setup");
  await s.click("#faceBtn"); await s.waitForSelector("text=No password needed"); await s.click("#sheetRoot >> text=OK"); assert(await s.textContent("#whoami") === "Asha One", "staff set up and signed in from the link");
  await out(s); await s.click("#faceBtn"); await s.waitForSelector(".quick"); assert(await s.textContent("#whoami") === "Asha One", "staff sign in with one tap");
  const t = await phone(); await t.goto(link); await t.click("#faceBtn"); await t.waitForSelector("#loginErr:not(.hidden)"); assert((await t.textContent("#loginErr")).includes("already been used"), "the link does not work twice");

  // Removing a phone
  d.on("dialog", x => x.accept()); await d.click("#faceList >> text=Remove"); await d.waitForSelector("text=Not set up on any phone yet");
  await out(d); await d.click("#faceBtn"); await d.waitForSelector("#loginErr:not(.hidden)"); assert((await d.textContent("#loginErr")).includes("removed"), "a removed phone can't sign in");
  assert(errors.length === 0, "no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
