// Headless Chromium check of sign-in: password, Face ID (a virtual authenticator stands in for
// the phone), the security page and forgot password. Start a demo server with a password first:
//   BOOKS_DB=/tmp/login.db BOOKS_PORT=3028 BOOKS_LOGIN_PASSWORD=demo-password-1 python3 books.py
//   node tests/e2e_login.js http://localhost:3028
// Requests carry X-Forwarded-For, as through Caddy, so sign-in is required.
const { chromium } = require('playwright');
const base = process.argv[2] || 'http://localhost:3028';
const shots = process.argv[3] || '';
(async () => {
  const browser = await chromium.launch();
  const errors = [];
  const check = (ok, what) => { if (!ok) { errors.push(what); console.log('FAIL', what); } else console.log('ok  ', what); };
  const ctx = await browser.newContext({ extraHTTPHeaders: { 'X-Forwarded-For': '203.0.113.9' }, viewport: { width: 390, height: 844 } });
  const page = await ctx.newPage();
  page.on('pageerror', e => errors.push('page error: ' + e.message));
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('WebAuthn.enable');
  await cdp.send('WebAuthn.addVirtualAuthenticator', { options: { protocol: 'ctap2', transport: 'internal',
    hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });

  await page.goto(base + '/tally');
  check(page.url().includes('/login?next=%2Ftally'), 'the Tally view sends you to sign in');
  await page.waitForSelector('#face:not([hidden])');
  if (shots) await page.screenshot({ path: shots + '/login.png' });
  await page.click('#face');
  await page.waitForFunction(() => document.getElementById('msg').textContent.length > 0);
  check((await page.textContent('#msg')).includes('not set up yet'), 'Face ID before setup says to use the password once');
  await page.fill('#pw', 'wrong-password');
  await page.click('#go');
  await page.waitForFunction(() => document.getElementById('msg').textContent.includes('not right'));
  check(true, 'a wrong password is refused');
  await page.fill('#pw', 'demo-password-1');
  await page.click('#go');
  await page.waitForSelector('#on');
  check((await page.textContent('h1')).includes('Use Face ID next time'), 'after the password it offers Face ID');
  if (shots) await page.screenshot({ path: shots + '/offer.png' });
  await page.click('#on');
  await page.waitForURL(base + '/tally');
  await page.waitForSelector('.gw .it');
  check(true, 'Face ID turned on and the Tally view opens');

  await ctx.clearCookies();
  await page.evaluate(() => localStorage.removeItem('hb_face'));
  await page.goto(base + '/tally');
  await page.waitForSelector('#face:not([hidden])');
  await page.click('#face');
  await page.waitForURL(base + '/tally');
  await page.waitForSelector('.gw .it');
  check(true, 'signed out, then back in with Face ID alone');

  await page.goto(base + '/security');
  await page.waitForSelector('[data-rm]');
  check((await page.locator('[data-rm]').count()) === 1, 'the security page lists this device');
  if (shots) await page.screenshot({ path: shots + '/security.png' });
  await page.click('#out');
  await page.waitForURL(/\/login/);
  await page.waitForSelector('#forgot');
  await page.click('#forgot');
  await page.waitForFunction(() => /handral-books-web|inbox/.test(document.getElementById('msg').textContent));
  check(true, 'forgot password answers (no Gmail here: the droplet command)');
  if (shots) await page.screenshot({ path: shots + '/forgot.png' });
  await browser.close();
  if (errors.length) { console.log(errors.join('\n')); process.exit(1); }
  console.log('all passed');
})();
