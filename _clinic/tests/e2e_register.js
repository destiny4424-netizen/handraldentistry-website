// Headless Chromium check of the clinic app's "Read register" (double entries, unpaid balances), on the real
// clinic server with made-up pages.   node _clinic/tests/e2e_register.js [screenshot folder]   (from the repository root)
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path");
const ROOT = path.resolve(__dirname, "..", ".."), WEB = 3247, API_PORT = 3248, API = `http://127.0.0.1:${API_PORT}`;
const shots = process.argv[2], procs = [];
function cleanup(code) { procs.forEach(p => { try { p.kill(); } catch (e) {} }); process.exit(code); }
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); cleanup(1); } console.log("ok -", msg); };
const start = (args, env) => procs.push(spawn("python3", args, { cwd: ROOT, env: Object.assign({}, process.env, env), stdio: "ignore" }));
async function waitUp(url) { for (let i = 0; i < 100; i++) { try { await fetch(url); return; } catch (e) { await new Promise(r => setTimeout(r, 100)); } } throw new Error("not up: " + url); }
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "clinic-reg-"));
  start(["_clinic/server.py"], { CLINIC_DB: path.join(tmp, "clinic.db"), CLINIC_PORT: String(API_PORT), CLINIC_ADMIN_PASSWORD: "doctor-pw", CLINIC_ORIGINS: `http://127.0.0.1:${WEB}` });
  start(["-m", "http.server", String(WEB), "--bind", "127.0.0.1"]);
  await waitUp(API + "/healthz"); await waitUp(`http://127.0.0.1:${WEB}/clinic/`);
  const tok = (await (await fetch(API + "/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: "doctor", password: "doctor-pw" }) })).json()).token;
  await fetch(API + "/api/ai-key", { method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer " + tok }, body: JSON.stringify({ key: "sk-ant-good" }) });
  const b = await chromium.launch(), errors = [], p = await b.newPage({ viewport: { width: 390, height: 844 } });
  p.setDefaultTimeout(8000); p.on("pageerror", e => errors.push(String(e)));
  let answer = {}, asked = [];
  await p.route("**/api/ai/read", r => { asked.push(r.request().postDataJSON()); return r.fulfill({ headers: { "access-control-allow-origin": "*" }, contentType: "application/json", body: JSON.stringify(Array.isArray(answer) ? answer.shift() : answer) }); });
  await p.addInitScript(api => localStorage.setItem("hd_api", api), API);
  await p.goto(`http://127.0.0.1:${WEB}/clinic/`);
  await p.fill("#lgUser", "doctor"); await p.fill("#lgPass", "doctor-pw"); await p.click("#lgBtn"); await p.waitForSelector(".quick");
  const day = n => p.evaluate(n => addDays(today(), n), n), T = await day(0), Y = await day(-1), TM = await day(1);
  const row = (name, x) => Object.assign({ name, phone: null, age: null, gender: null, treatment: null, amount: null, total: null, due: null, payMode: null, date: T, time: null, notes: null, match: null }, x);
  const read = async (entries, cut) => { answer = { entries, cut }; await p.evaluate(() => { scanRows = null; $("#toastRoot").innerHTML = ""; go("scan"); });   /* the last Undo message covers Save for 6 s */ const [f] = await Promise.all([p.waitForEvent("filechooser"), p.click("text=Take or choose photo")]); await f.setFiles({ name: "a.png", mimeType: "image/png", buffer: PNG }); await p.waitForSelector("text=Check what was read"); };
  const save = async () => { await p.click("#scanSaveBtn"); await p.waitForSelector(".quick"); };
  const ticks = () => p.$$eval("#main input[type=checkbox]", l => l.map(x => x.checked));
  const count = () => p.evaluate(() => ["patients", "appointments", "invoices", "payments"].map(c => all(c).length).join());
  const of = name => p.evaluate(n => { const q = all("patients").filter(x => x.name === n); return { n: q.length, bal: q.length ? balanceOf(q[0].id) : null, visits: q.length ? apptsOf(q[0].id).map(a => [a.date, a.status, a.treatment, a.time]) : [], bills: q.length ? invoicesOf(q[0].id).map(i => i.total) : [] }; }, name);
  const card = k => p.textContent("#sr_" + k);
  const shot = async n => { if (shots) await p.screenshot({ path: path.join(shots, n + ".png"), fullPage: true }); };

  // A first page: paid in full, part paid, not paid, only a balance written, running treatment
  const page1 = [row("Asha One", { phone: "9000000001", treatment: "Scaling", amount: 500 }), row("Bala Two", { treatment: "RCT", total: 5000, amount: 2000, due: 3000 }),
    row("Chitra Three", { treatment: "Crown", total: 4000 }), row("Devi Four", { treatment: "Filling", amount: 300, due: 200 }),
    row("Esha Five", { treatment: "Braces", total: 30000, amount: 2000, due: 10000 }), row("Farid Six", { treatment: "RCT", date: TM, time: "10:30" })];
  await read(page1); assert((await ticks()).every(Boolean), "a new page is all ticked");
  assert((await card(1)).includes("Still to pay ₹3,000") && (await card(0)).includes("Fully paid"), "balance shown before saving"); await shot("reg-new"); await save();
  assert((await of("Asha One")).bal === 0 && (await of("Bala Two")).bal === 3000 && (await of("Chitra Three")).bal === 4000 && (await of("Devi Four")).bal === 200 && (await of("Esha Five")).bal === 10000, "unpaid balances saved as written");
  assert((await of("Farid Six")).visits[0][1] === "booked", "tomorrow's line is an appointment");
  await p.evaluate(() => go("reports")); await p.waitForSelector("text=Patients with dues"); assert((await p.textContent("#main")).includes("Chitra Three"), "shown in Patients with dues");

  // The same page again adds nothing, even if the names are read a little differently
  const was = await count(); await read(page1.map(r => Object.assign({}, r, { name: r.name.toUpperCase() })));
  assert((await ticks()).every(x => !x) && (await p.textContent("#main")).includes("Everything on this page is already saved"), "same page again: nothing ticked"); await shot("reg-again");
  await p.click("#scanSaveBtn"); await p.waitForSelector("text=Nothing is ticked"); assert(await count() === was, "nothing doubled");
  await read(page1.map(r => Object.assign({}, r, { date: r.time ? r.date : null }))); assert((await ticks()).every(x => !x), "same page with its date not read");

  // The treatment register for the same patients: joins the visit, corrects the bill, adds what is new
  await read([row("Asha One", { treatment: "Scaling", total: 1500, amount: 500, due: 1000 }), row("Bala Two", { treatment: "X-ray" }), row("Gita Seven", { treatment: "Extraction", amount: 800 })]);
  assert((await card(0)).includes("Changes that bill to ₹1,500"), "says what it will change"); await save();
  const asha = await of("Asha One"), bala = await of("Bala Two");
  assert(asha.n === 1 && asha.visits.length === 1 && asha.bills.join() === "1500" && asha.bal === 1000, "second register: one visit, one bill, balance added");
  assert(bala.visits.length === 1 && bala.visits[0][2] === "RCT, X-ray" && bala.bal === 3000, "new treatment joins the same visit");

  // Undo puts it all back
  const before = await count(); await read([row("Hari Eight", { treatment: "RCT", total: 900, amount: 100 }), row("Bala Two", { treatment: "Crown", amount: 1000 })]); await save();
  assert(await count() !== before && (await of("Bala Two")).bal === 2000, "saved"); await p.click("#undoBtn");
  assert(await count() === before && (await of("Bala Two")).bal === 3000 && (await of("Bala Two")).visits[0][2] === "RCT, X-ray", "undo puts everything back");

  // A later visit pays the old balance instead of making another bill
  await read([row("Chitra Three", { treatment: "Crown", total: 4000, amount: 1500, due: 2500, date: TM }), row("Devi Four", { treatment: "Review", amount: 200, date: Y })]);
  assert((await card(0)).includes("Old bill") && (await card(0)).includes("Still to pay ₹2,500"), "offers the old bill"); await shot("reg-old"); await save();
  assert((await of("Chitra Three")).bills.length === 1 && (await of("Chitra Three")).bal === 2500 && (await of("Devi Four")).bal === 0, "payment goes to the old balance");
  await read([row("Bala Two", { treatment: "Veneer", amount: 1000, date: Y })]); await p.selectOption("#sr_0 select >> nth=1", ""); await save();
  assert((await of("Bala Two")).bal === 3000 && (await of("Bala Two")).bills.length === 2, "or to a new bill, if chosen");
  await read([row("Esha Five", { treatment: "Braces", amount: 99999, total: 5, date: Y })]); await p.click("#scanSaveBtn"); await p.waitForSelector(".toast >> text=Paid is more than"); assert(true, "impossible amounts are stopped");

  // Appointments: same booking not doubled, new time only if ticked, a booked patient who came is marked done
  await read([row("Farid Six", { treatment: "RCT", date: TM, time: "11:00" })]); assert(!(await ticks())[0] && (await card(0)).includes("10:30 AM"), "a different time is not changed by itself");
  await p.click("#sr_0 input[type=checkbox]"); await save(); assert((await of("Farid Six")).visits.join() === [TM, "booked", "RCT", "11:00"].join(), "ticked: time changed, still one booking");
  await p.evaluate(() => { const q = put("patients", { name: "Indu Nine", phone: "9000000009" }); put("appointments", { patientId: q.id, name: q.name, date: today(), time: "09:00", treatment: "Checkup", status: "booked" }); });
  await read([row("Indu Nine", { treatment: "Filling", amount: 700 })]); await save(); const indu = await of("Indu Nine");
  assert(indu.visits.length === 1 && indu.visits[0][1] === "done" && indu.visits[0][2] === "Checkup, Filling", "booked patient who came is marked done");

  await p.evaluate(() => put("appointments", { patientId: "", name: "Lata Ten", phone: "9000000010", date: today(), time: "12:00", treatment: "Whitening", status: "booked" }));
  await read([row("Lata K Ten", { phone: "9000000010", treatment: "Whitening", total: 4000, amount: 1000 })]); await save(); const lata = await of("Lata K Ten");
  assert(lata.visits.length === 1 && lata.visits[0][1] === "done" && lata.bal === 3000, "a WhatsApp booking without a patient file is joined, not doubled");

  // Family phone, two patients with one name, repeats within a page, second visit by choice
  await read([row("Jaya Nine", { phone: "9000000009", treatment: "Scaling" }), row("Kiran", { phone: "9000000011", treatment: "RCT", amount: 100 }), row("Kiran", { phone: "9000000012", treatment: "RCT", amount: 100 }), row("Jaya Nine", { treatment: "Scaling" }), row("Jaya Nine", { treatment: "Filling", amount: 50 })]);
  assert((await ticks()).join() === "true,true,true,false,true", "a line written twice is unticked once"); await save();
  assert((await of("Jaya Nine")).visits.length === 1 && (await of("Jaya Nine")).visits[0][2] === "Scaling, Filling" && (await of("Indu Nine")).visits.length === 1 && (await of("Kiran")).n === 2, "family members and namesakes stay separate");
  await read([row("Kiran", { treatment: "Review", date: Y })]); await p.click("#scanSaveBtn"); await p.waitForSelector(".toast >> text=Choose which patient");
  await p.selectOption("#sr_0 select", { index: 1 }); await save(); assert((await of("Kiran")).n === 2, "asks which of two patients with the same name");
  await read([row("Asha One", { treatment: "Scaling", amount: 500 })], true); assert((await p.textContent("#main")).includes("too long to read fully"), "says when a page was cut off");
  await p.click("#sr_0 input[type=checkbox]"); await save(); assert((await of("Asha One")).visits.length === 2, "a true second visit can be ticked in");
  // The clinic's own layout: name, then phone, age/sex, place; charge with (UPI) under it; no treatment written
  await read([row("Mohan. Ka", { phone: "9000000021", age: 52, gender: "M", address: "Mudhol", amount: 450, payMode: "UPI", date: Y }), row("Nita. B", { phone: "900000002", amount: 200, payMode: "upi", date: Y }), row("Gita Seven", { phone: "9000000022", age: 41, gender: "F", address: "Bilagi", amount: 50, date: Y })]);
  assert((await card(0)).includes("52 yrs · Male · Mudhol") && !(await card(0)).includes("digits") && (await card(1)).includes("Phone has 9 digits"), "details shown, wrong phone length pointed out"); await shot("reg-clinic");
  await p.selectOption("#sr_2 select >> nth=-1", "Card"); await save();
  const own = await p.evaluate(() => { const g = n => { const q = all("patients").find(x => x.name === n); return [q.phone, q.age, q.gender, q.address, ...paymentsOf(q.id).map(y => y.amount + y.mode)].join(); }; return [g("Mohan. Ka"), g("Gita Seven"), g("Nita. B")]; });
  assert(own[0] === "9000000021,52,Male,Mudhol,450UPI" && own[1].startsWith("9000000022,41,Female,Bilagi") && own[1].includes("50Card") && own[2].includes("200UPI"), "place and payment mode saved, gaps in an old file filled " + own.join(" | "));
  // Fixing a misread name finds the patient
  await read([row("Bila Tow", { treatment: "RCT" })]); await p.fill("#sr_0 input >> nth=1", "Bala Two"); await p.press("#sr_0 input >> nth=1", "Tab"); await p.waitForSelector("#sr_0 >> text=Already saved"); assert(!(await ticks())[0], "correcting the name finds the saved visit");
  // Old patients written shorter or longer on the page: asked, not made again; any patient can be searched for
  await p.evaluate(() => { put("patients", { name: "Tarun Eleven", phone: "9000000031" }); put("patients", { name: "Vinod Thirteen", phone: "9000000032", age: 40 }); });
  const pats = (await count()).split(",")[0];
  await read([row("Tarun", { treatment: "Scaling", date: Y }), row("Vinod T", { treatment: "Crown", date: Y }), row("Umesh Twelve", { treatment: "Filling", date: Y })]);
  assert((await card(0)).includes("Choose the patient") && (await card(0)).includes("Tarun Eleven · 9000000031") && (await card(1)).includes("Vinod Thirteen"), "a shorter name offers the old patient");
  assert((await card(2)).includes("New patient"), "a really new name is still new"); await shot("reg-choose");
  await p.click("#scanSaveBtn"); await p.waitForSelector(".toast >> text=Choose which patient");
  await p.selectOption("#sr_0 select.scanwho", { label: "Tarun Eleven · 9000000031" });
  assert((await card(0)).includes("Existing patient"), "chosen from the list");
  await p.selectOption("#sr_2 select.scanwho", "find"); await p.waitForSelector("#sf_q"); await p.fill("#sf_q", "9000000032");
  await p.click("#sf_list >> text=Vinod Thirteen"); await p.waitForSelector("#sf_q", { state: "detached" });
  assert((await p.inputValue("#sr_2 select.scanwho")) !== "" && (await card(2)).includes("Existing patient"), "found by searching the phone number");
  await p.selectOption("#sr_1 select.scanwho", ""); await p.evaluate(() => { $("#toastRoot").innerHTML = ""; }); await save();
  const tar = await of("Tarun Eleven"), vin = await of("Vinod Thirteen");
  assert((await of("Tarun")).n === 0 && tar.visits.length === 1 && tar.visits[0][2] === "Scaling", "the short name's visit saved to Tarun Eleven");
  assert(vin.visits.length === 1 && vin.visits[0][2] === "Filling" && (await of("Vinod T")).n === 1 && (await of("Umesh Twelve")).n === 0, "searched patient used; New patient when chosen");
  assert(Number((await count()).split(",")[0]) === Number(pats) + 1, "only the patient chosen as new was added");
  // Appointment book: two pages at once for Vidyagiri; bookings only, never visits or bills
  const none = await count();
  await p.evaluate(() => { scanRows = null; $("#toastRoot").innerHTML = ""; go("scan"); }); await p.selectOption("#f_sclinic", "vidyagiri"); await p.selectOption("#f_skind", "appt"); await p.fill("#f_sday", TM);
  assert(await p.inputValue("#f_sclinic") === "vidyagiri", "choosing the kind of page keeps the clinic"); await shot("appt-start");
  answer = [{ entries: [row("Omkar Ten", { date: null, time: "16:30", treatment: "Braces", amount: 500 }), row("Pooja Ten", { date: null }), row("Qadir Ten", { date: Y, time: "10:00" }), row("Rekha Ten", { date: T, time: "09:00", notes: "CROSSED OUT" })] }, { entries: [] }, { entries: [row("Farid Six", { date: TM, time: "11:00" }), row("Suma Ten", { date: T })] }];
  const [ch] = await Promise.all([p.waitForEvent("filechooser"), p.click("text=Take or choose photo")]); await ch.setFiles(["a", "b", "c"].map(n => ({ name: n + ".png", mimeType: "image/png", buffer: PNG }))); await p.waitForSelector("text=Check what was read");
  assert(asked.slice(-3).every(a => a.kind === "appt") && (await p.textContent("#toastRoot")).includes("Page 2 could not be read"), "three pages read as an appointment book, the empty one is named");
  assert((await ticks()).join() === "true,true,false,false,false,true", "past, crossed out and already booked lines are not ticked"); await shot("appt-review");
  assert((await card(1)).includes("No time was read") && !(await card(0)).includes("Paid"), "asks for a missing time, no money boxes"); await p.fill("#sr_1 input[type=time]", "17:00"); await p.press("#sr_1 input[type=time]", "Tab");
  await p.evaluate(() => { $("#toastRoot").innerHTML = ""; }); await save();
  const bk = await p.evaluate(() => all("appointments").filter(a => / Ten$/.test(a.name) && a.clinic === "vidyagiri").map(a => [a.name, a.date, a.time, a.status].join()).sort().join(" | "));
  assert(bk === [["Omkar Ten", TM, "16:30", "booked"], ["Pooja Ten", TM, "17:00", "booked"], ["Suma Ten", T, "", "booked"]].map(x => x.join()).join(" | "), "booked at Vidyagiri: " + bk);
  assert((await count()).split(",").slice(2).join() === none.split(",").slice(2).join(), "no bills or payments made"); await p.evaluate(() => { scanKind = "reg"; });
  await p.waitForFunction(() => S.outbox.size === 0); assert(errors.length === 0, "synced, no errors in the page " + errors.join(" | "));
  await b.close(); cleanup(0);
})().catch(e => { console.error(e); cleanup(1); });
