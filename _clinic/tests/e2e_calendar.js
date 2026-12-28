// Headless Chromium check of the clinic app's appointment calendar, on the real clinic
// server.   node _clinic/tests/e2e_calendar.js [screenshot folder]   (from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path");
const ROOT = path.resolve(__dirname, "..", ".."), WEB = 3267, API_PORT = 3269, API = `http://127.0.0.1:${API_PORT}`;
const shots = process.argv[2], procs = [];
function cleanup(code) { procs.forEach(p => { try { p.kill(); } catch (e) {} }); process.exit(code); }
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); cleanup(1); } console.log("ok -", msg); };
const start = (args, env) => procs.push(spawn("python3", args, { cwd: ROOT, env: Object.assign({}, process.env, env), stdio: "ignore" }));
async function waitUp(url) { for (let i = 0; i < 100; i++) { try { await fetch(url); return; } catch (e) { await new Promise(r => setTimeout(r, 100)); } } throw new Error("not up: " + url); }

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "clinic-cal-"));
  start(["_clinic/server.py"], { CLINIC_DB: path.join(tmp, "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw", CLINIC_ORIGINS: `http://127.0.0.1:${WEB}` });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await waitUp(API + "/healthz"); await waitUp(`http://127.0.0.1:${WEB}/clinic/`);
  const b = await chromium.launch(), errors = [], p = await b.newPage({ viewport: { width: 390, height: 844 } });
  p.setDefaultTimeout(8000); p.on("pageerror", e => errors.push(String(e)));
  await p.addInitScript(api => localStorage.setItem("hd_api", api), API);
  await p.clock.install({ time: new Date("2026-12-30T10:10:00") });
  await p.goto(`http://127.0.0.1:${WEB}/clinic/`);
  await p.fill("#lgUser", "doctor"); await p.fill("#lgPass", "doctor-pw"); await p.click("#lgBtn"); await p.waitForSelector(".quick");
  const shot = async n => { if (shots) { await p.waitForTimeout(100); await p.screenshot({ path: path.join(shots, n + ".png"), fullPage: true }); } };
  const main = () => p.textContent("#main"), title = () => p.textContent("#calTitle"), free = () => p.$$eval("#freeTimes button", l => l.map(x => x.textContent));
  await p.click("#bnav >> text=Appts"); await p.waitForSelector(".mgrid");
  assert(await title() === "December 2026" && await p.$$eval(".mday", l => l.length) === 35 && (await p.$eval(".mday", x => x.textContent)) === "30", "month shown from Monday");
  assert((await free())[0] === "10:30 AM" && !(await free()).includes("10:00 AM"), "today: times gone by are not offered");
  await p.click("[aria-label='Next month']"); assert(await title() === "January 2027" && (await main()).includes("1 January"), "next month opens on the 1st");
  assert((await free()).length === 20 && (await free())[0] === "9:00 AM", "all free times of the day"); await shot("cal-empty");

  // Tap a free time, book, and it shows on the calendar and leaves the free times
  await p.click("#freeTimes >> text='10:30 AM'"); assert(await p.inputValue("#f_date") === "2027-01-01" && await p.inputValue("#f_time") === "10:30", "date and time filled in");
  await p.fill("#pk_name", "Asha One"); await p.fill("#pk_phone", "9000000001"); await p.fill("#f_tr", "Scaling"); await p.click("#sheetSaveBtn"); await p.waitForSelector("text=Appointment booked"); await p.click("text=Not now");
  assert((await main()).includes("Asha One") && !(await free()).includes("10:30 AM") && (await free()).length === 19, "booked; that time is no longer free");
  assert(await p.textContent(".mday.on em") === "1" && await p.$$eval(".mday.on i", l => l.length) === 1, "count and clinic dot on the date");
  await p.evaluate(() => { [["2027-01-01", "11:15", "navanagar", "booked"], ["2027-01-01", "12:00", "bagalkot", "cancelled"], ["2027-01-14", "09:00", "vidyagiri", "booked"]].forEach(([date, time, clinic, status], i) => put("appointments", { name: "P" + i, date, time, clinic, status, treatment: "RCT" })); render(); });
  assert(!(await free()).includes("11:00 AM") && (await free()).includes("12:00 PM"), "11:15 fills the 11:00 time; a cancelled time is free again"); await shot("cal-booked");
  await p.click("#clinicbar >> text=Bagalkot"); assert((await free()).includes("11:00 AM") && await p.textContent(".mday.on em") === "1", "one clinic at a time"); await p.click("#clinicbar >> text=All clinics");

  await p.click(".mday[aria-label^='Sunday, 3 January']"); assert((await main()).includes("closed on this day") && !(await free()).length && await p.isVisible("#main >> text=Book appointment"), "closed on Sunday, but can still be booked");
  await p.click(".mday[aria-label^='Friday, 1 January']");
  await p.evaluate(() => go("settings")); await p.waitForSelector("#a_open"); assert(await p.evaluate(() => { const c = $("#a_close"); return document.documentElement.scrollWidth <= innerWidth && c.getBoundingClientRect().right <= c.closest(".card-b").getBoundingClientRect().right; }), "Settings fits the phone"); await p.evaluate(() => go("calendar")); await p.waitForSelector(".mgrid");
  // Opening hours and lunch from Settings, past days, week view, moving about
  await p.evaluate(() => { put("settings", Object.assign({}, ASST_DEF, { id: "assistant", breakFrom: "13:00", breakTo: "14:00", close: "18:00" })); render(); });
  assert(!(await free()).some(x => ["1:00 PM", "1:30 PM", "6:00 PM", "5:45 PM"].includes(x)) && (await free()).includes("5:30 PM"), "lunch and closing time respected");
  await p.click("[aria-label='Previous month']"); assert(await title() === "December 2026" && (await main()).includes("30 December"), "back to this month opens today");
  await p.click(".mday >> nth=2"); assert((await main()).includes("2 December") && !(await free()).length, "no free times on past days");
  await p.click("#main >> text=Week"); assert(await p.$$eval(".day", l => l.length) === 7, "week view"); await p.click("[aria-label='Next week']"); assert((await main()).includes("9 December"), "moves a week");
  await p.reload(); await p.waitForSelector(".daystrip"); assert(true, "remembers the view"); await p.click("#main >> text=Month"); await p.click("#main .btn >> text=Today");
  for (let i = 0; i < 14; i++) await p.click("[aria-label='Next month']"); assert(await title() === "February 2028" && await p.$$eval(".mday:not(.out)", l => l.length) === 29, "long way ahead, leap year");
  // The doctor's full name replaces the short one everywhere, once; changing it in Settings changes it everywhere
  await p.waitForFunction(() => (get("settings", "clinic") || {}).fullName);
  await p.evaluate(async () => {
    await api("/api/users", { json: { id: S.me.id, name: "Dr. R.K. Handral", role: "admin", active: true } });
    put("settings", { id: "clinic", doctor: "Dr. RAVICHANDRA HANDRAL", phone: "123", waTemplate: "Hi {name} – Dr. R.K. Handral" });
    put("settings", Object.assign({}, get("settings", "assistant"), { doctor: "Dr RAVICHANDRA HANDRAL" }));
    put("staff", { id: "t1", name: "Dr RAVICHANDRA HANDRAL", role: "Orthodontist", active: true }); put("staff", { id: "t2", name: "Dr Other Person", role: "Dentist", active: true });
    put("appointments", { id: "n1", name: "X", date: "2027-01-05", time: "10:00", doctor: "Dr. R.K. Handral", clinic: "bagalkot", status: "booked" }); put("appointments", { id: "n2", name: "Y", date: "2027-01-05", time: "11:00", doctor: "Dr Other Person", clinic: "bagalkot", status: "booked" });
    await push();
  });
  await p.waitForFunction(() => S.outbox.size === 0); await p.reload(); await p.waitForFunction(() => S.loaded && (get("settings", "clinic") || {}).fullName);
  const names = () => p.evaluate(() => [S.me.name, $("#whoami").textContent, settings().doctor, asstCfg().doctor, get("staff", "t1").name, get("appointments", "n1").doctor, doctors()[0], get("staff", "t2").name, get("appointments", "n2").doctor]);
  const same = (l, n) => l.slice(0, 7).every(x => x === n) && l.slice(7).every(x => x === "Dr Other Person"), full = "Dr. RAVICHANDRA K HANDRAL";
  assert(same(await names(), full) && await p.evaluate(() => settings().waTemplate === "Hi {name} – Dr. RAVICHANDRA K HANDRAL" && settings().phone === "123" && doctors().filter(x => /handral/i.test(x)).length === 1), "full name everywhere, other doctors untouched");
  await p.evaluate(() => go("today")); await p.waitForSelector(".quick"); await shot("name");
  await p.evaluate(() => go("settings")); await p.waitForSelector("#s_doctor"); await p.fill("#s_doctor", "Dr. New Name"); await p.click("text=Save clinic details"); await p.waitForFunction(() => S.me.name === "Dr. New Name");
  assert(same(await names(), "Dr. New Name"), "one change in Settings changes it everywhere"); await p.waitForFunction(() => S.outbox.size === 0); await p.reload(); await p.waitForFunction(() => S.loaded && S.synced); await p.waitForTimeout(3500); assert(same(await names(), "Dr. New Name"), "and it stays");
  await p.waitForFunction(() => S.outbox.size === 0); assert(errors.length === 0, "synced, no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
