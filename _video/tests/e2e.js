// Headless Chromium check of the page, on a test video and the pretend Claude API.
//   python3 tests/testvideo.py 3102 &
//   python3 tests/fakeclaude.py 3101 &
//   VN_ALLOW_LOCAL=1 VN_BASE_URL=http://127.0.0.1:3101 VN_DATA_DIR=$(mktemp -d) python3 server.py &
//   node tests/e2e.js [http://127.0.0.1:3100] [screenshot folder]
const { chromium } = require("playwright");
const base = process.argv[2] || "http://127.0.0.1:3100";
const shots = process.argv[3];
const video = "http://127.0.0.1:3102/test.mp4";
const assert = (ok, msg) => { if (!ok) { console.error("FAIL:", msg); process.exit(1); } console.log("ok -", msg); };

(async () => {
  const b = await chromium.launch();
  const errors = [];
  const p = await b.newPage({ viewport: { width: 390, height: 844 } });
  p.on("pageerror", e => errors.push(String(e)));
  p.on("console", m => { if (m.type() === "error" && !m.text().includes("status of 400")) errors.push(m.text()); });
  await p.goto(base + "/");
  await p.waitForFunction(() => document.querySelector("#aiBadge").textContent !== "…");
  assert((await p.textContent("#aiBadge")) === "No Claude key", "no key yet");

  // a bad link
  await p.fill("#url", "hello");
  await p.click("#addBtn");
  await p.waitForSelector("#addErr:not([hidden])");
  assert((await p.textContent("#addErr")).includes("https://"), "bad link explained");

  // the plain report
  await p.fill("#url", "Look at this " + video);
  await p.click("#addBtn");
  await p.waitForSelector("#jobView:not([hidden])");
  await p.waitForSelector("#jobBody .vn-report", { timeout: 120000 });
  assert(await p.locator("#jobBody figure img").count() === 4, "plain report shows the 4 different pictures");
  assert(await p.locator("#jobBody img").evaluateAll(imgs => imgs.every(i => i.complete && i.naturalWidth > 0)), "pictures load");

  // add a key and choose a language
  await p.click("#setBtn");
  await p.waitForSelector("#setView:not([hidden])");
  await p.fill("#key", "good-key");
  await p.selectOption("#lang", "Hindi");
  await p.click("#setForm button[type=submit]");
  await p.waitForFunction(() => document.querySelector("#aiBadge").textContent === "Claude");
  assert(true, "key saved");
  assert(await p.isVisible("#clearKey"), "remove-key button shown");

  // write again with Claude
  await p.goBack();
  await p.waitForSelector("#jobView:not([hidden])");
  await p.click("#againBtn");
  await p.waitForFunction(() => (document.querySelector("#jobBody").textContent || "").includes("Coloured test card"), null, { timeout: 60000 });
  const txt = await p.textContent("#jobBody");
  assert(txt.includes("Summary") && txt.includes("Key points") && txt.includes("Text shown on screen"), "Claude's report shown");
  assert(await p.locator("#jobBody figure").count() === 4, "each part has its picture");
  assert(txt.includes("Picture F1"), "captions shown");
  assert((await p.getAttribute("#dlBtn", "href")).endsWith("/download"), "download link");
  assert(!(await p.isVisible("#btBtn")), "no Backtest button until the Options Lab address is known");
  if (shots) await p.screenshot({ path: `${shots}/report-390.png`, fullPage: true });

  // list
  await p.click("#backBtn");
  await p.waitForSelector("#listView:not([hidden]) .job img");
  assert((await p.textContent(".job .t")) === "Coloured test card", "listed with its title and picture");

  // desktop look
  await p.setViewportSize({ width: 1280, height: 900 });
  await p.click(".job");
  await p.waitForSelector("#jobBody .vn-report");
  if (shots) await p.screenshot({ path: `${shots}/report-1280.png` });

  // rename and delete from the list
  await p.click("#backBtn");
  await p.waitForSelector("#listView:not([hidden]) .job");
  p.once("dialog", d => d.accept("Trading reel"));
  await p.click(".job [data-act=rename]");
  await p.waitForFunction(() => document.querySelector(".job .t").textContent === "Trading reel");
  assert(true, "renamed from the list");
  assert(await p.isVisible("#listView"), "renaming doesn't open the note");
  await p.click(".job");
  await p.waitForFunction(() => (document.querySelector("#jobBody h1") || {}).textContent === "Trading reel");
  assert(true, "new name shown on the notes");
  await p.click("#backBtn");
  await p.waitForSelector("#listView:not([hidden]) .job");
  p.once("dialog", d => d.dismiss());
  await p.click(".job [data-act=delete]");
  await p.waitForTimeout(300);
  assert(await p.locator(".job").count() === 1, "cancelling the delete keeps it");
  p.once("dialog", d => d.accept());
  await p.click(".job [data-act=delete]");
  await p.waitForSelector("#listView:not([hidden]) .empty");
  assert(true, "deleted from the list");

  // opened by the iPhone share shortcut: starts by itself, and a reload doesn't start it again
  await p.goto(base + "/?url=" + encodeURIComponent("Check this out " + video));
  await p.waitForSelector("#jobBody .vn-report", { timeout: 120000 });
  assert(!p.url().includes("?url="), "share link starts the notes and leaves the address");
  await p.reload();
  await p.waitForSelector("#jobBody .vn-report");
  await p.click("#backBtn");
  await p.waitForSelector("#listView:not([hidden]) .job");
  assert(await p.locator(".job").count() === 1, "reload didn't start it twice");
  p.once("dialog", d => d.accept());
  await p.click(".job");
  await p.waitForSelector("#jobView:not([hidden])");
  await p.click("#delBtn");
  await p.waitForSelector("#listView:not([hidden]) .empty");
  assert(true, "deleted from inside the notes");

  // a playlist: asked first, then notes for each video and one guide
  await p.fill("#url", "http://127.0.0.1:3102/playlist.html");
  await p.click("#addBtn");
  await p.waitForSelector("#plAll");
  assert((await p.textContent("#plChoice")).includes("Colour strategy course: 2 videos"), "playlist read and explained");
  assert(!(await p.isVisible("#plOne")), "no 'only this video' for a plain playlist link");
  await p.click("#plAll");
  await p.waitForSelector("#plView:not([hidden])");
  await p.waitForSelector("#plBody .vn-report", { timeout: 180000 });
  const g = await p.textContent("#plBody");
  assert(g.includes("Colour strategy guide") && g.includes("Step by step") && g.includes("Where the videos differ"), "guide shown");
  assert(await p.locator("#plBody figure img").evaluateAll(i => i.length === 2 && i.every(x => x.complete && x.naturalWidth > 0)), "guide pictures load");
  assert(await p.locator("#plVideos .job").count() === 2, "both videos listed under the guide");
  assert((await p.getAttribute("#plDl", "href")).endsWith("/download"), "guide download link");
  await p.click("#setBtn");
  await p.waitForSelector("#setView:not([hidden])");
  await p.fill("#btUrl", "https://options.example.com");
  await p.click("#setForm button[type=submit]");
  await p.waitForFunction(() => document.querySelector("#toast").textContent === "Saved");
  await p.goBack();
  await p.waitForSelector("#plBt:not([hidden])");
  const bt = await p.getAttribute("#plBt", "href");
  assert(/^https:\/\/options\.example\.com\/\?tab=bt&video=playlist%3A[\w-]+$/.test(bt), "Backtest button opens the Options Lab with this guide: " + bt);
  if (shots) await p.screenshot({ path: `${shots}/guide-1280.png`, fullPage: true });
  await p.click("#plBody .meta a[href^='#/job/']");
  await p.waitForSelector("#jobBody .vn-report");
  assert(true, "a video number in the guide opens that video's notes");
  await p.click("#backBtn");
  await p.waitForSelector("#plView:not([hidden])");
  assert(true, "back from a video goes to its playlist");
  await p.click("#plBack");
  await p.waitForSelector("#listView:not([hidden]) .job.pl");
  assert(await p.locator("#jobs .job").count() === 1, "the playlist's videos aren't listed on their own");
  p.once("dialog", d => d.accept("My colour strategy"));
  await p.click(".job.pl [data-act=rename]");
  await p.waitForFunction(() => document.querySelector(".job.pl .t").textContent === "My colour strategy");
  assert(true, "playlist renamed");
  p.once("dialog", d => d.accept());
  await p.click(".job.pl [data-act=delete]");
  await p.waitForSelector("#listView:not([hidden]) .empty");
  assert(true, "playlist deleted");

  assert(errors.length === 0, "no page errors " + errors.join(" | "));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
