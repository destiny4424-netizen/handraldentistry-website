// Headless Chromium check of the Tally view. Start a demo server first:
//   BOOKS_DB=/tmp/demo.db python3 tests/demo_db.py && BOOKS_DB=/tmp/demo.db BOOKS_PORT=3029 python3 books.py
//   node tests/e2e_tally.js http://127.0.0.1:3029
const { chromium } = require('playwright');
const base = process.argv[2] || 'http://127.0.0.1:3029';
const shots = process.argv[3] || '';
(async () => {
  const browser = await chromium.launch();
  const errors = [];
  const check = (ok, what) => { if (!ok) { errors.push(what); console.log('FAIL', what); } else console.log('ok  ', what); };
  for (const vp of [{ width: 1280, height: 800 }, { width: 390, height: 844 }]) {
    const page = await browser.newPage({ viewport: vp });
    page.on('pageerror', e => errors.push('page error: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
    await page.goto(base + '/tally');
    await page.waitForSelector('.gw .it');
    check((await page.textContent('#i_fy')).includes('FY 2025-26'), vp.width + ': period is FY 2025-26');
    const title = async () => (await page.textContent('.title h1')).trim();
    const body = async () => page.textContent('.screen .body');
    const loaded = async () => page.waitForFunction(() => !document.querySelector('.screen .body').textContent.startsWith('Loading'));
    await page.keyboard.press('r'); await loaded();
    check(await title() === 'Return filing desk', 'R opens the Return filing desk');
    const desk = await body();
    check(desk.includes('Steps') && desk.includes('Fetch every statement for FY 2025-26'), 'the desk lists the steps for 2025-26');
    check(desk.includes('Due date') || desk.includes('due date'), 'the desk shows the due date');
    check((await page.locator('.mgrid td.m-in').count()) === 12, 'the desk shows 12 months of the demo bank in');
    check(await page.locator('#g_user').count() === 1, 'the desk offers to connect Gmail');
    if (shots) await page.screenshot({ path: shots + '/desk-' + vp.width + '.png', fullPage: true });
    await page.locator('tr[data-v="comp"]').click(); await loaded();
    check(await title() === 'Computation of Income', 'a step opens its screen');
    await page.keyboard.press('Escape'); await loaded(); await page.keyboard.press('Escape'); await loaded();
    await page.keyboard.press('b'); await loaded();
    check(await title() === 'Balance Sheet', 'B opens Balance Sheet');
    check((await body()).includes('Demo Bank 1234') || (await body()).includes('Bank Accounts'), 'Balance Sheet shows the bank');
    if (shots && vp.width > 500) await page.screenshot({ path: shots + '/bs.png' });
    await page.keyboard.press('Escape'); await page.keyboard.press('p'); await loaded();
    check(await title() === 'Profit & Loss A/c', 'P opens Profit & Loss');
    check((await body()).includes('Nett Profit'), 'P&L shows the profit');
    await page.keyboard.press('Escape'); await page.keyboard.press('t'); await loaded();
    check(await title() === 'Trial Balance', 'T opens Trial Balance');
    await page.keyboard.press('F12'); await loaded();
    const rent = page.locator('tr[data-v="Rent"]');
    await rent.click(); await loaded();
    check(await title() === 'Ledger: Rent', 'a ledger opens from the Trial Balance');
    check((await body()).includes('1,44,000.00'), 'Rent ledger closes at 1,44,000 Dr');
    await page.keyboard.press('Escape'); await loaded(); await page.keyboard.press('Escape'); await loaded();
    await page.keyboard.press('d'); await loaded();
    check(await title() === 'Day Book', 'D opens Day Book');
    check((await page.locator('.screen tr[data-k]').count()) === 60, 'Day Book has 60 vouchers');
    await page.keyboard.press('Escape'); await page.keyboard.press('c'); await loaded();
    check((await body()).includes('Tax for the year'), 'C shows the Computation of Income');
    await page.keyboard.press('Escape'); await page.keyboard.press('i'); await loaded();
    check((await body()).includes('Due date'), 'I shows the ITR filing guide');
    if (shots && vp.width > 500) await page.screenshot({ path: shots + '/itr.png' });
    await page.keyboard.press('Escape'); await page.keyboard.press('v'); await loaded();
    check(await title() === 'Statements vault', 'V opens the Statements vault');
    check((await body()).includes('Form16.pdf'), 'the vault lists the Form 16');
    if (shots) await page.screenshot({ path: shots + '/vault-' + vp.width + '.png' });
    await page.keyboard.press('Escape'); await loaded();
    await page.keyboard.press('F2'); await page.waitForSelector('#pick[open]');
    check((await page.locator('#pick .it').count()) >= 2, 'F2 lists the years');
    await page.keyboard.press('Escape');
    if (shots) await page.screenshot({ path: shots + '/gateway-' + vp.width + '.png' });
    await page.close();
  }
  await browser.close();
  if (errors.length) { console.log(errors.join('\n')); process.exit(1); }
  console.log('all passed');
})();
