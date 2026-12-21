// Headless Chromium check of the clinic app's WhatsApp assistant screens, on the real clinic
// server with a pretend Claude and Meta. Starts everything itself:
//   node _clinic/tests/e2e_assistant.js [screenshot folder]      (run from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const WEB = 3237, API_PORT = 3238, FAKE = 3239;
const API = `http://127.0.0.1:${API_PORT}`;
const SECRET = "app-secret";
const shots = process.argv[2];
const procs = [];
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); cleanup(1); } console.log("ok -", msg); };
function cleanup(code) { procs.forEach(p => { try { p.kill(); } catch (e) {} }); process.exit(code); }
const sleep = ms => new Promise(r => setTimeout(r, ms));

function start(args, env) {
  const p = spawn("python3", args, { cwd: ROOT, env: Object.assign({}, process.env, env), stdio: ["ignore", "ignore", "pipe"] });
  p.stderr.on("data", d => { if (process.env.DEBUG) process.stderr.write(d); });
  procs.push(p);
}
async function call(p, body, tok, headers = {}) {
  const h = Object.assign({ "Content-Type": "application/json" }, headers);
  if (tok) h.Authorization = "Bearer " + tok;
  const r = await fetch(API + p, { method: body === undefined ? "GET" : "POST", headers: h, body: typeof body === "string" ? body : body === undefined ? undefined : JSON.stringify(body) });
  return r.json();
}
async function waitUp(url) { for (let i = 0; i < 100; i++) { try { await fetch(url); return; } catch (e) { await sleep(100); } } throw new Error("not up: " + url); }
async function whatsapp(from, text, name) {
  const raw = JSON.stringify({ entry: [{ changes: [{ value: { contacts: [{ wa_id: from, profile: { name } }], messages: [{ from, id: "wamid." + Math.random(), type: "text", text: { body: text } }] } }] }] });
  const sig = "sha256=" + crypto.createHmac("sha256", SECRET).update(raw).digest("hex");
  return call("/api/meta/webhook", raw, null, { "X-Hub-Signature-256": sig });
}
const sent = async () => (await fetch(`http://127.0.0.1:${FAKE}/sent`)).json();
async function waitFor(fn, msg) { for (let i = 0; i < 100; i++) { if (await fn()) return; await sleep(100); } assert(false, msg); }

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "clinic-e2e-"));
  start(["_clinic/tests/fakes.py", String(FAKE)]);
  start(["_clinic/server.py"], { CLINIC_DB: path.join(tmp, "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw",
    CLINIC_ORIGINS: `http://127.0.0.1:${WEB}`, CLINIC_ANTHROPIC_URL: `http://127.0.0.1:${FAKE}`, CLINIC_GRAPH_URL: `http://127.0.0.1:${FAKE}`,
    CLINIC_ASSISTANT_WAIT: "0" });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await waitUp(API + "/healthz"); await waitUp(`http://127.0.0.1:${FAKE}/sent`); await waitUp(`http://127.0.0.1:${WEB}/clinic/`);

  // The doctor has set up the Claude key and Meta keys; the assistant is on with two prices.
  const tok = (await call("/api/login", { username: "doctor", password: "doctor-pw" })).token;
  await call("/api/ai-key", { key: "sk-ant-good" }, tok);
  await call("/api/assistant/keys", { wa_token: "wa-good", wa_phone_id: "555", meta_app_secret: SECRET }, tok);
  await call("/api/save", { changes: [{ col: "settings", id: "assistant", data: { on: true, days: [1, 2, 3, 4, 5, 6, 7],
    prices: [{ name: "Root canal (RCT)", from: 6500 }, { name: "Teeth whitening", from: 4000 }] } }] }, tok);
  // Two patients write on WhatsApp; one needs the staff.
  await whatsapp("919876543210", "What is the price?", "Aman Gupta");
  await whatsapp("919812345678", "urgent, my tooth hurts a lot", "Priya Sharma");
  await waitFor(async () => (await sent()).length >= 2, "assistant answered both patients");

  const b = await chromium.launch();
  const errors = [];
  const p = await b.newPage({ viewport: { width: 390, height: 844 } });
  p.on("pageerror", e => errors.push(String(e)));
  p.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
  await p.goto(`http://127.0.0.1:${WEB}/clinic/`);
  await p.evaluate(api => localStorage.setItem("hd_api", api), API);
  await p.reload();
  await p.fill("#lgUser", "doctor"); await p.fill("#lgPass", "doctor-pw"); await p.click("#lgBtn");
  await p.waitForSelector(".title");

  // Today: the patient who needs a reply is flagged
  await p.waitForSelector("text=need");
  assert((await p.textContent("#main")).includes("Priya Sharma"), "Today page flags the patient who needs the staff");

  // The assistant page lists both conversations, the one needing staff first
  await p.evaluate(() => go("assistant"));
  await p.waitForSelector("text=Conversations");
  const rows = await p.$$eval(".card .row.tap .rmain b", els => els.map(e => e.textContent));
  assert(rows[0].startsWith("Priya Sharma") && rows.some(r => r.startsWith("Aman Gupta")), "conversations listed, needs-you first: " + rows.slice(0, 2).join(" / "));
  await p.waitForFunction(() => document.querySelector("#main").textContent.includes("answering patients on WhatsApp"));
  assert(true, "shows WhatsApp is connected");
  if (shots) await p.screenshot({ path: path.join(shots, "assistant.png"), fullPage: true });

  // Practice box
  await p.fill("#tryIn", "price please");
  await p.click("#tryBtn");
  await p.waitForFunction(() => document.querySelector("#tryBox").textContent.includes("6,500"));
  assert(true, "practice conversation quotes the price list");

  // Open Aman's conversation and reply as the clinic
  await p.click("text=Aman Gupta");
  await p.waitForSelector("#bubbles .bub.assistant");
  assert((await p.$$("#bubbles .bub")).length === 2, "conversation shows the patient's message and the reply");
  await p.fill("#chatIn", "See you soon, Aman!");
  await p.click("#chatBtn");
  await waitFor(async () => (await sent()).some(s => s.body.text && s.body.text.body === "See you soon, Aman!"), "staff reply sent on WhatsApp");
  await p.waitForSelector(".bub.staff");
  assert(true, "staff reply shown in the conversation");
  if (shots) await p.screenshot({ path: path.join(shots, "chat.png"), fullPage: true });

  // Pause the assistant for this patient
  await p.click("text=Pause the assistant for this patient");
  await waitFor(async () => { const r = await call("/api/changes?since=0", undefined, tok); return r.docs.some(d => d.col === "chats" && d.id === "wa-919876543210" && d.data && d.data.paused && d.data.messages.length === 3); }, "pause saved without losing messages");
  assert(true, "pause saved on the server, messages kept");

  // Waiting list: add someone
  await p.evaluate(() => go("assistant"));
  await p.click("#main button:has-text(\"Add\")");
  await p.fill("#w_name", "Neha Kapoor"); await p.fill("#w_phone", "90000 00001");
  await p.click("#sheetSaveBtn");
  await p.waitForSelector("text=Neha Kapoor");
  await waitFor(async () => (await call("/api/changes?since=0", undefined, tok)).docs.some(d => d.col === "waitlist" && d.data && d.data.phone === "9000000001"), "waiting list saved");
  assert(true, "waiting list entry saved");

  // Settings: change prices
  await p.evaluate(() => go("settings", "assistant"));
  await p.waitForSelector("#a_prices");
  await p.waitForFunction(() => document.body.textContent.includes("Verify token:") && !document.body.textContent.includes("Verify token: …"));
  assert((await p.textContent("#assistant")).includes("/api/meta/webhook"), "webhook address and verify token shown");
  await p.fill("#a_prices", "Root canal (RCT) | 7000 | per tooth\nBraces | 35,000");
  await p.click("text=Save assistant settings");
  await waitFor(async () => { const r = await call("/api/changes?since=0", undefined, tok); const s = r.docs.filter(d => d.col === "settings" && d.id === "assistant").pop(); return s && s.data.prices.length === 2 && s.data.prices[1].from === 35000 && s.data.prices[0].note === "per tooth" && s.data.on === true; }, "price list saved");
  assert(true, "price list saved from Settings");
  if (shots) await p.screenshot({ path: path.join(shots, "settings.png"), fullPage: true });

  // Desktop layout loads too
  await p.setViewportSize({ width: 1280, height: 900 });
  await p.evaluate(() => go("assistant"));
  await p.waitForSelector("text=Waiting list");
  assert(errors.length === 0, "no errors in the page" + (errors.length ? ": " + errors.join(" | ") : ""));
  await b.close();
  cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
