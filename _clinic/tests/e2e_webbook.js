// Headless Chromium check of the website's automatic reply: a patient sends the form, picks a free time, and the
// doctor's phone is told (pretend push service), on the real clinic server.
//   node _clinic/tests/e2e_webbook.js [screenshot folder]   (from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path"), http = require("http"), crypto = require("crypto");
const ROOT = path.resolve(__dirname, "..", ".."), WEB = 3287, API_PORT = 3288, PUSH = 3289, API = `http://127.0.0.1:${API_PORT}`, SITE = `http://localhost:${WEB}`;
const shots = process.argv[2], procs = [], told = [];
function cleanup(code) { procs.forEach(p => { try { p.kill(); } catch (e) {} }); process.exit(code); }
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); cleanup(1); } console.log("ok -", msg); };
const start = (args, env) => procs.push(spawn("python3", args, { cwd: ROOT, env: Object.assign({}, process.env, env), stdio: "ignore" }));
async function until(f, what) { for (let i = 0; i < 80; i++) { try { if (await f()) return; } catch (e) {} await new Promise(r => setTimeout(r, 100)); } throw new Error("waited for " + what); }

// The phone's side of a push message (RFC 8291)
const ecdh = crypto.createECDH("prime256v1"), auth = crypto.randomBytes(16); ecdh.generateKeys();
function open(buf) {
  const salt = buf.subarray(0, 16), n = buf[20], theirs = buf.subarray(21, 21 + n), hk = (salt, ikm, info, l) => Buffer.from(crypto.hkdfSync("sha256", ikm, salt, info, l));
  const ikm = hk(auth, ecdh.computeSecret(theirs), Buffer.concat([Buffer.from("WebPush: info\0"), ecdh.getPublicKey(), theirs]), 32);
  const d = crypto.createDecipheriv("aes-128-gcm", hk(salt, ikm, "Content-Encoding: aes128gcm\0", 16), hk(salt, ikm, "Content-Encoding: nonce\0", 12)), body = buf.subarray(21 + n);
  d.setAuthTag(body.subarray(-16)); const t = Buffer.concat([d.update(body.subarray(0, -16)), d.final()]); return JSON.parse(t.subarray(0, -1));
}

(async () => {
  http.createServer((q, r) => { const c = []; q.on("data", x => c.push(x)); q.on("end", () => { told.push(open(Buffer.concat(c))); r.writeHead(201).end(); }); }).listen(PUSH, "127.0.0.1");
  start(["_clinic/server.py"], { CLINIC_DB: path.join(fs.mkdtempSync(path.join(os.tmpdir(), "clinic-web-")), "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw", CLINIC_ORIGINS: SITE, CLINIC_PUSH_TEST_HOST: `127.0.0.1:${PUSH}` });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await until(() => fetch(API + "/healthz"), "server"); await until(() => fetch(`http://127.0.0.1:${WEB}/`), "site");
  const b = await chromium.launch(), errors = [];
  const phone = async () => { const c = await b.newContext({ viewport: { width: 390, height: 844 }, timezoneId: "Asia/Kolkata" }), p = await c.newPage(); p.setDefaultTimeout(8000); p.on("pageerror", e => errors.push(String(e))); return p; };
  const shot = async (p, n) => { if (shots) await p.screenshot({ path: path.join(shots, n + ".png") }); };

  // The doctor turns notifications on (the browser's own push registration is pretend)
  const d = await phone();
  await d.addInitScript(([api, ep, p, a]) => {
    localStorage.setItem("hd_api", api); let sub = null;
    PushManager.prototype.getSubscription = async () => sub; Notification.requestPermission = async () => "granted"; Object.defineProperty(Notification, "permission", { get: () => "granted" });
    PushManager.prototype.subscribe = async o => { if (o.applicationServerKey.length !== 65) throw new Error("bad key"); return sub = { endpoint: ep, toJSON: () => ({ endpoint: ep, keys: { p256dh: p, auth: a } }), unsubscribe: async () => { sub = null; } }; };
  }, [API, `http://127.0.0.1:${PUSH}/doctor`, ecdh.getPublicKey("base64url"), auth.toString("base64url")]);
  await d.goto(SITE + "/clinic/"); await d.click("#pwBox summary"); await d.fill("#lgUser", "doctor"); await d.fill("#lgPass", "doctor-pw"); await d.click("#lgBtn"); await d.waitForSelector(".quick");
  await d.evaluate(() => { document.querySelector("#sheetRoot").innerHTML = ""; go("settings"); }); await d.click("text=Turn on notifications"); await d.waitForSelector("text=Turn off");
  assert(told.length === 1 && told[0].title === "Notifications are on", "notifications turned on, test message readable by the phone"); await d.locator("#pushBox").scrollIntoViewIfNeeded(); await shot(d, "web-notify");

  await d.fill("#a_webf", ""); await d.evaluate(() => saveAsst()); await d.waitForFunction(() => S.outbox.size === 0);   // no start day, so open now

  // Patients on the website (its own server address is sent to the test server)
  const visitor = async (name, mobile, note) => {
    const p = await phone();
    await p.route("https://clinicapi.handraldentistry.com/**", async r => { const q = r.request(), x = await fetch(API + new URL(q.url()).pathname, { method: "POST", headers: { "Content-Type": "application/json" }, body: q.postData() }); await r.fulfill({ status: x.status, headers: { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*" }, contentType: "application/json", body: await x.text() }); });
    await p.goto(SITE + "/"); await p.fill("#bName", name); await p.fill("#bPhone", mobile); await p.selectOption("#bTx", "Tooth pain"); await p.selectOption("#bTime", "Evening (4–7)"); await p.fill("#bMsg", note || ""); await p.check("#bConsent"); await p.click("#bSubmit"); await p.waitForSelector("#slots .chips"); return p;
  };
  const a = await visitor("Asha <b>One</b>", "90000 00001", "Upper left tooth"), c = await visitor("Kiran Two", "9000000002");
  assert((await a.textContent("#doneText")).includes("severe pain") && await a.isDisabled("#slotOk"), "the reply shows free times and the pain advice"); assert(!await a.isVisible("#doneWa"), "no WhatsApp button before a time is picked");
  assert(await a.$eval("#slots h4:nth-of-type(2)", e => e.textContent) === "Evening", "the part of the day they asked for comes first");
  for (const p of [a, c]) { await p.locator("#slots .chips").first().locator("button").nth(1).click(); await p.click("#slots button.s:text-is('4:30 PM')"); }
  await shot(a, "web-slots"); await a.click("#slotOk"); await a.waitForSelector("text=Appointment confirmed"); await until(() => a.$eval("#doneTitle", e => { const y = e.getBoundingClientRect().top; return y > 80 && y < 600; }), "the confirmation to scroll into view"); await a.waitForTimeout(700); await shot(a, "web-confirmed"); assert(await a.$eval("#doneTitle", e => { const y = e.getBoundingClientRect().top; return y > 80 && y < 600; }), "the patient sees the confirmation without scrolling");
  assert((await a.textContent("#doneText")).includes("4:30 PM") && !await a.isVisible("#slots"), "confirmed page shows the day and time"); assert(await a.evaluate(() => document.documentElement.scrollWidth <= innerWidth) && await a.isVisible("#doneWa"), "fits the phone screen");
  await until(() => told.length === 2, "the notification"); const n = told[1];
  assert(n.title.startsWith("Confirmed: Asha") && n.title.endsWith("4:30 PM") && ["Bagalkot Main", "Tooth pain", "9000000001", "Upper left tooth"].every(x => n.body.includes(x)), "doctor's phone is told: " + JSON.stringify(n));
  await c.click("#slotOk"); await c.waitForSelector("#slots .err"); await shot(c, "web-taken");
  assert((await c.textContent("#slots .err")).includes("just taken") && await c.locator("#slots button.s:text-is('4:30 PM')").count() === 0, "a time that has just gone cannot be booked twice");
  await c.click("#slots button.s:text-is('5:00 PM')"); await c.click("#slotOk"); await c.waitForSelector("text=Appointment confirmed"); await until(() => told.length === 3, "second notification"); assert(true, "the second patient picks another time");

  // In the clinic app
  await d.evaluate(async () => { await pull(); go("today"); }); await d.waitForSelector("#webConfirmed .row"); await shot(d, "web-today");
  assert(await d.locator("#webConfirmed .row").count() === 2 && await d.evaluate(() => all("appointments").filter(x => x.source === "website" && x.time >= "16:30").length) === 2, "both show on Today and are in the appointments");
  await d.locator("#webConfirmed >> text=OK").first().click(); await until(() => d.locator("#webConfirmed .row").count().then(x => x === 1), "one left"); assert(true, "OK clears it");
  await d.evaluate(() => { go("settings"); }); await d.uncheck("#a_web"); await d.evaluate(() => saveAsst()); await d.waitForFunction(() => S.outbox.size === 0);
  const r = await (await fetch(API + "/api/public/request", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: "Mala Three", phone: "9000000003", clinic: "navanagar", consent: true }) })).json();
  assert(r.ok && !r.days, "switched off: the request only comes in for a call back");
  await d.evaluate(() => pushOff()); await d.waitForSelector("text=Turn on notifications"); assert(true, "notifications turned off");
  assert(errors.length === 0, "no errors in the pages " + errors.join(" | ")); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
