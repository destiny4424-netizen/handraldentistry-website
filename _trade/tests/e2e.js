// End-to-end test of Meridian Trade in headless Chromium, against the pretend Dhan (demo mode).
//   cd _trade && python3 trade.py --demo &   (MT_PORT=3051 for another port)
//   node tests/e2e.js [http://127.0.0.1:3050] [screenshot folder]
const {chromium, devices} = require('playwright');
const BASE = process.argv[2] || 'http://127.0.0.1:3050';
const SHOTS = process.argv[3] || '';
const MOCK = process.argv[4] || 'http://127.0.0.1:3099';   // the pretend Dhan of trade.py --demo

let failures = 0;
function check(ok, what) {
  console.log((ok ? '  ok   ' : '  FAIL ') + what);
  if (!ok) failures++;
}

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({...devices['iPhone 13']});
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => { errors.push(e.message); console.log('PAGEERR', e.stack); });
  page.on('console', m => { if (m.type() === 'error' && !/status of 40[019]|status of 423/.test(m.text())) errors.push(m.text()); });   // refusals the test asks for
  const answers = [];                                       // prompt() answers the test wants to give, in order
  page.on('dialog', d => d.accept(d.type() === 'prompt' ? (answers.length ? answers.shift() : 'EXIT ALL') : undefined));
  const shot = async name => { if (SHOTS) await page.screenshot({path: `${SHOTS}/${name}.png`}); };

  const apiPost = (path, body) => page.evaluate(([p, b]) => fetch(p, {method: 'POST', body: JSON.stringify(b),
    headers: {'Content-Type': 'application/json', 'X-Requested-With': 'meridian-trade'}}).then(r => r.json()), [path, body]);
  const pin = (seg, id, px) => fetch(MOCK + '/mock/pin', {method: 'POST', body: JSON.stringify({seg, id, px})});

  await page.goto(BASE);
  await apiPost('/api/rules/settings', {on: true});       // Rules mode is gone: this must not switch it back on
  await page.reload();
  await page.waitForSelector('#wl .item');
  await page.waitForFunction(() => [...document.querySelectorAll('#wl .ltp')].some(e => /\d/.test(e.textContent)), null, {timeout: 10000});
  check(true, 'watchlist shows live prices');
  await page.waitForTimeout(3000);                         // the plan card has loaded by now
  check(!(await page.textContent('#wl')).includes('NaN'), 'watchlist changes are numbers (no NaN)');
  await shot('1-watchlist');

  // search and add to the watchlist
  await page.fill('#q', 'sbin');
  await page.waitForSelector('.res[data-key]');
  check((await page.textContent('#results')).includes('SBIN'), 'search finds SBIN');
  check((await page.textContent('.res[data-key] [data-add]')).includes('✓'), 'search shows SBIN is already in the watchlist');
  await page.fill('#q', 'nifty 26000 ce');
  await page.waitForFunction(() => document.querySelector('#results').textContent.includes('26,000 CE'));
  check(true, 'search finds an option by strike');
  await shot('2-search');
  await page.fill('#q', '');
  await page.dispatchEvent('#q', 'input');

  // instrument sheet and a market buy
  check(!(await page.$('#wlTabs button[data-i]')) && !(await page.textContent('#wlTabs')).includes('Indices'), 'watchlist: no Indices / My stocks buttons');
  check(!(await page.textContent('#wl')).includes('INDIAVIX'), 'watchlist: indices only in the cards above');
  await page.waitForSelector('#wl .item');
  await page.click('#wl .item');
  await page.waitForSelector('#shBuy');
  await page.waitForFunction(() => /\d/.test(document.querySelector('#shLtp').textContent));
  await page.waitForTimeout(800);
  await page.waitForSelector('#chart canvas');
  check(true, 'instrument chart drawn (TradingView Lightweight Charts)');
  await page.waitForSelector('.klb', {timeout: 15000});
  check(/HTF-KLB · key levels from the previous 1h candle/.test(await page.textContent('.klb')) && /Position/.test(await page.textContent('.klb-tbl')),
    'chart: HTF Key Level Breakout panel (1h levels on the 5m chart)');
  await page.click('#klbBtn');
  await page.waitForFunction(() => !document.querySelector('.klb') && document.querySelector('#chart canvas'));
  check(true, 'chart: HTF-KLB switches off');
  await page.click('#klbBtn');
  await page.waitForSelector('.klb');
  check(!(await page.$('#shTV')) && !(await page.$('#depth')), 'instrument: no TradingView link or market depth');
  // price alert on the chart (owner, 16 Dec 2026)
  await page.click('#paAdd');
  await page.waitForSelector('#paPrice');
  const pa0 = +(await page.inputValue('#paPrice'));
  const cb = await (await page.$('#chart')).boundingBox();
  await page.mouse.click(cb.x + cb.width * 0.5, cb.y + 12);           // a tap near the top of the chart picks a higher price
  const pa1 = +(await page.inputValue('#paPrice'));
  check(pa0 > 0 && pa1 > pa0 && /rises to/.test(await page.textContent('#paDir')), `price alert: the box opens at the price now (${pa0}) and a tap on the chart picks ${pa1} (rises to)`);
  await page.fill('#paNote', 'e2e level');
  await page.click('#paSet');
  await page.waitForSelector('#paList .pa-item');
  check((await page.textContent('#paList')).includes('e2e level') && await page.evaluate(() => S.paLines.length === 1),
    'price alert: set, listed under the chart and drawn as a line on it');
  await page.click('#paList [data-pa-del]');
  await page.waitForFunction(() => !document.querySelector('#paList .pa-item') && S.paLines.length === 0);
  check(true, 'price alert: ✕ removes it and its line');
  await page.evaluate(() => document.querySelectorAll('.toast').forEach(t => t.remove()));   // later checks read the toasts
  await page.waitForSelector('#miniChain .mini-chain tbody tr', {timeout: 15000});
  const miniRows = (await page.$$('#miniChain .mini-chain tbody tr')).length;
  check(miniRows === 5 && !!(await page.$('#miniChain tr.atm')), `instrument: option chain under the chart, ATM ±2 (${miniRows} strikes)`);
  const polled = await page.evaluate(() => { const k = visibleKeys(); return (S.mini.shown || []).length === 10 && S.mini.shown.every(x => k.includes(x)); });
  check(polled, 'instrument: the 10 shown options ride the 1-second price feed');
  await page.waitForFunction(() => [...document.querySelectorAll('#miniChain [data-mq]')].some(el => {
    const q = S.quotes[el.dataset.mq]; return q && q._rt && el.textContent === '₹' + px(q.ltp); }), null, {timeout: 15000})
    .then(() => check(true, 'instrument: option prices shown from the live feed'), () => check(false, 'instrument: option prices shown from the live feed'));
  await shot('3-instrument');
  await page.click('#miniChain tr.atm [data-obuy]');
  await page.waitForSelector('#tkReview');
  check(/CE|PE/.test(await page.textContent('#sheetBody h2')), "instrument: Buy in the option chain opens that option's ticket");
  await page.click('.sh-close');
  await page.click('#wl .item');
  await page.waitForSelector('#shBuy');
  await page.click('#shBuy');
  await page.waitForSelector('#tkReview');
  const types = await page.$$eval('#tkType button', bs => bs.map(b => b.textContent.trim()));
  check(types.join(',') === 'Limit,Market', `ticket: only Limit and Market (${types})`);
  check(!(await page.$('.rules')) && !(await page.$('#tkSuper')) && (await page.textContent('#superBox')).includes('Stop-loss price (optional)'),
    'ticket: no Rules mode box; stop-loss shown and optional');
  await page.click('#tkType button[data-v="MARKET"]');
  await page.fill('#tkLots', '5');
  await page.dispatchEvent('#tkLots', 'input');
  await shot('4-ticket');
  check((await page.textContent('#tkReview')).includes('BUY now'), 'ticket: one-tap BUY now (no review screen)');
  await page.click('#tkReview');
  await page.waitForSelector('.toast.ok');
  check((await page.textContent('.toast.ok')).includes('Bought'), 'market order placed with one tap');
  // a stock you trade joins the watchlist by itself
  const wlBefore = await page.evaluate(() => api('/api/status').then(s => s.watchlists[0].keys));
  const WIPRO = ['NSE_EQ:1660', 'NSE_EQ:3787', 'NSE_EQ:317', 'NSE_EQ:25', 'NSE_EQ:3351', 'NSE_EQ:3499', 'NSE_EQ:5097',
    'NSE_EQ:10604', 'NSE_EQ:1922', 'NSE_EQ:10999'].find(k => !wlBefore.includes(k));
  check(!!WIPRO, 'watchlist: a stock not on the list to trade');
  if (WIPRO) {
    const ord = await apiPost('/api/order', {key: WIPRO, side: 'BUY', qty: 1, product: 'INTRADAY', type: 'MARKET'});
    const onList = await page.waitForFunction(k => api('/api/status').then(s => s.watchlists[0].keys[0] === k), WIPRO,
      {timeout: 30000, polling: 1500}).then(() => true, () => false);
    check(!!ord.ok && onList, 'watchlist: a stock you trade is added to the top by itself');
    await apiPost('/api/order', {key: WIPRO, side: 'SELL', qty: 1, product: 'INTRADAY', type: 'MARKET'});
  }

  await page.evaluate(() => setPref('review', true));      // the flows below check the review screen
  await page.waitForSelector('#tab-orders.on');
  await page.click('#tabs button[data-tab="watch"]');
  await page.click('#wl .item');
  await page.waitForSelector('#shBuy');
  await page.click('#shBuy');
  await page.waitForSelector('#tkReview');
  await page.click('#tkReview');
  await page.waitForSelector('#cfGo');
  check((await page.textContent('#sheetBody')).includes('Margin needed'), 'review switched on: confirm screen shows margin');
  await shot('5-confirm');
  await page.click('#cfBack');
  await page.click('.sh-close');
  await page.click('#tabs button[data-tab="orders"]');
  await page.waitForSelector('#tab-orders.on');
  await page.click('#orderFilter button[data-f="all"]');
  await page.waitForFunction(() => document.querySelector('#orders').textContent.includes('TRADED'));
  check(true, 'order shows as traded');

  // a limit order far away stays open; modify then cancel it
  await page.click('#tabs button[data-tab="watch"]');
  await page.click('#wl .item');
  await page.waitForSelector('#shBuy');
  await page.click('#shBuy');
  await page.waitForSelector('#tkPrice');
  await page.waitForFunction(() => parseFloat(document.querySelector('#tkPrice').value) > 0);
  const far = await page.evaluate(() => (parseFloat(document.querySelector('#tkPrice').value) * 0.9).toFixed(1));
  await page.fill('#tkPrice', far);
  await page.dispatchEvent('#tkPrice', 'input');
  await page.click('#tkReview');
  await page.waitForSelector('#cfGo');
  check((await page.textContent('#sheetBody')).includes('away from the last price'), 'far limit price warns');
  await page.click('#cfGo');
  await page.waitForSelector('#tab-orders.on');
  await page.click('#orderFilter button[data-f="open"]');
  await page.waitForSelector('[data-mod]');
  await shot('6-orders');
  await page.click('[data-mod]');
  const newPrice = (parseFloat(far) - 1).toFixed(2);
  await page.fill('#mdPrice', newPrice);
  await page.click('#mdGo');
  await page.waitForSelector('.toast.ok');
  const want = Number(newPrice).toLocaleString('en-IN', {minimumFractionDigits: 2});
  const modified = await page.waitForFunction(w => document.querySelector('#orders').textContent.includes(w), want, {timeout: 10000})
    .then(() => true, () => false);
  check(modified, 'order modified');
  await page.click('[data-cancel]');
  await page.waitForFunction(() => !document.querySelector('[data-cancel]'), null, {timeout: 8000});
  check(true, 'order cancelled');

  // positions and exit
  await page.click('#tabs button[data-tab="positions"]');
  await page.waitForSelector('[data-exit]');
  await page.waitForTimeout(1500);
  await page.waitForSelector('.live-box [data-lltp]');
  const lb = await page.$eval('.live-box', b => b.textContent);
  check(/LTP\s*₹[\d,]+\.\d\d/.test(lb) && /P&L\s*[−-]?₹[\d,]+\.\d\d/.test(lb), 'positions: big live LTP and P&L box');
  const ltp1 = await page.$eval('.live-box [data-lltp]', e => e.textContent);
  await page.waitForFunction(v => document.querySelector('.live-box [data-lltp]').textContent !== v, ltp1, {timeout: 15000})
    .then(() => check(true, 'positions: the live box follows the price'), () => check(false, 'positions: the live box follows the price'));
  await shot('7-positions');
  // trail the stop-loss with the buttons: add one, move it up, then tidy up (cancel it) for the rest of the test
  await page.waitForSelector('.trail [data-tm]');
  check((await page.textContent('.trail')).includes('No stop-loss'), 'trail: a position without a stop says so');
  await page.click('.trail [data-tm]');
  await page.click('.trail [data-tm]');
  await page.click('.trail [data-tgo]');
  await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Stop placed')), null, {timeout: 10000});
  await page.waitForFunction(() => (document.querySelector('.trail') || {}).textContent?.includes('Stop-loss'), null, {timeout: 10000});
  check(true, 'trail: − then "Add stop" places a stop-loss');
  const stopAtDhan = () => page.evaluate(async () => {
    const r = await api('/api/orders');
    const o = r.orders.find(o => o.orderType === 'STOP_LOSS_MARKET' && ['PENDING', 'TRANSIT', 'TRIGGERED'].includes(o.orderStatus));
    return o ? o.triggerPrice : null;
  });
  const moves = () => page.evaluate(async () => (await api('/api/audit')).log.filter(x => x.event === 'stop_moved').length);
  check(!(await page.$('.trail [data-tgo]')), 'trail: no "Move stop" button once a stop exists');
  const before = await page.$eval('.trail .tin', b => parseFloat(b.value));
  const m0 = await moves();
  await page.click('.trail [data-tp]');
  await page.waitForFunction(() => (document.querySelector('.trail-status') || {}).textContent?.includes('at Dhan ₹'), null, {timeout: 10000});
  const one = await stopAtDhan();
  check(one > before, `trail: one + tap moved it at Dhan by itself (${before} → ${one})`);
  await shot('7b-trail');
  const m1 = await moves();
  await page.click('.trail [data-tp]');
  await page.click('.trail [data-tp]');
  await page.click('.trail [data-tp]');
  await page.waitForFunction(v => (document.querySelector('.trail-status') || {}).textContent?.includes('at Dhan') &&
    parseFloat(document.querySelector('.trail .tin').value) > v, one, {timeout: 10000});
  await page.waitForTimeout(500);
  const three = await stopAtDhan(), m2 = await moves();
  check(m1 - m0 === 1 && m2 - m1 === 1, `trail: three quick taps sent as one change (${m1 - m0}, ${m2 - m1} changes)`);
  check(three > one, `trail: stop now at ₹${three}`);
  // type the stop price by hand
  const typed = Math.round((three - 1) * 20) / 20;
  await page.fill('.trail .tin', String(typed));
  await page.press('.trail .tin', 'Enter');
  await page.waitForFunction(v => (document.querySelector('.trail-status') || {}).textContent?.includes('at Dhan ₹') &&
    Math.abs(parseFloat(document.querySelector('.trail .tin').value) - v) < 0.01, typed, {timeout: 10000});
  await page.waitForTimeout(500);
  check(Math.abs((await stopAtDhan()) - typed) < 0.01, `trail: typed stop ₹${typed} moved at Dhan`);
  const ltpNow = await page.evaluate(() => { const p = S.positions.find(x => +x.netQty); return +(S.quotes[p._key]?.ltp || p._ltp); });
  await page.fill('.trail .tin', String(Math.ceil(ltpNow + 5)));
  await page.press('.trail .tin', 'Enter');
  const refused = await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('must be below the price')), null, {timeout: 5000}).then(() => true, () => false);
  check(refused, 'trail: a typed stop above the price is refused');
  await page.evaluate(async () => {
    const r = await api('/api/orders');
    for (const o of r.orders.filter(o => o.orderType === 'STOP_LOSS_MARKET' && ['PENDING', 'TRANSIT', 'TRIGGERED'].includes(o.orderStatus)))
      await api('/api/order/cancel', {order_id: o.orderId});
  });
  await page.waitForTimeout(800);
  const posText = await page.textContent('#tab-positions');
  check(/₹[\d,]+\.\d\d/.test(await page.textContent('#pnlCard')) && /@ ₹[\d,]+\.\d\d · LTP ₹[\d,]+\.\d\d/.test(posText),
    'positions show rupees and paise (P&L, average, LTP)');
  await page.click('[data-exit]');
  await page.waitForSelector('#tkReview');
  check((await page.textContent('#sheetBody')).includes('Closing your position'), 'exit opens a closing ticket');
  await page.click('#tkType button[data-v="MARKET"]');
  await page.click('#tkReview');
  await page.waitForSelector('#cfGo');
  await page.click('#cfGo');
  await page.waitForSelector('.toast.ok');
  await page.click('#tabs button[data-tab="positions"]');
  await page.waitForFunction(() => document.querySelector('#positions').textContent.includes('Closed'), null, {timeout: 8000});
  check(true, 'position closed');

  // options on a stock / index screen (ATM ±2, "All strikes"), and buying an option with target and stop-loss
  await page.click('#tabs button[data-tab="watch"]');
  if (await page.$('#wlTabs button[data-i="0"]')) await page.click('#wlTabs button[data-i="0"]');
  await page.waitForSelector('#wl .item');
  await page.click('#wl .item');
  await page.waitForSelector('#miniChain tr.atm', {timeout: 15000});
  await page.evaluate(() => { const b = document.querySelector('.sheet-body'); b.scrollTop = b.scrollHeight; });
  await page.waitForTimeout(300);
  const closeBox = await (await page.$('.sh-close')).boundingBox();
  check(closeBox && closeBox.y >= 0 && closeBox.y < 200, `the ✕ stays on screen when the page is scrolled (y=${closeBox && Math.round(closeBox.y)})`);
  await shot('8-chain');
  check(true, 'chain marks the at-the-money strike');
  const compactRows = (await page.$$('#miniChain .mini-chain tbody tr')).length;
  check(compactRows === 5, `chain shows ATM ±2 by default (${compactRows} strikes)`);
  await page.click('#miniChain [data-mall]');
  await page.waitForFunction(() => document.querySelectorAll('#miniChain .mini-chain tbody tr').length > 5);
  check(true, 'chain: "All strikes" shows the full chain');
  await page.click('#miniChain [data-mall]');
  await page.waitForFunction(() => document.querySelectorAll('#miniChain .mini-chain tbody tr').length === 5);
  await page.click('#miniChain tr.atm [data-obuy]');
  await page.waitForSelector('#tkSl');
  await page.waitForFunction(() => parseFloat(document.querySelector('#tkPrice').value) > 0);
  const ltp = await page.evaluate(() => parseFloat(document.querySelector('#tkPrice').value));
  await page.fill('#tkTgt', String((ltp * 1.5).toFixed(1)));
  await page.fill('#tkSl', String((ltp * 0.7).toFixed(1)));
  await page.click('#tkReview');
  await page.waitForSelector('#cfGo');
  const cfTxt = await page.textContent('#sheetBody');
  check(cfTxt.includes('Money at risk') && /plain order/i.test(cfTxt), 'order with stop-loss and target: money at risk, sent as a plain order');
  await shot('9-super-confirm');
  await page.click('#cfGo');
  await page.waitForSelector('.toast.ok');
  check(true, 'order with stop-loss and target placed');
  // no super order: once the buy fills, the stop-loss and the target go in as their own orders
  const own = await page.waitForFunction(() => api('/api/orders').then(r => !(r.super || []).length &&
      r.orders.some(o => o.orderType === 'STOP_LOSS' && o.transactionType === 'SELL') &&
      r.orders.some(o => o.orderType === 'LIMIT' && o.transactionType === 'SELL')), null, {timeout: 30000, polling: 2000}).then(() => true, () => false);
  check(own, 'no super order: after the fill the stop-loss (stop-limit) and the target (limit) are separate orders');

  // insights
  await page.click('#tabs button[data-tab="account"]'); await page.click('.acc-links [data-go="insights"]');
  await page.waitForSelector('.kpi');
  await page.waitForTimeout(400);
  check((await page.textContent('#insights')).includes("What's costing you"), 'insights shows habits');
  await shot('10-insights');
  await page.evaluate(() => window.scrollTo(0, 1200));
  await shot('11-insights-more');

  // account and limits
  await page.click('#tabs button[data-tab="account"]');
  await page.waitForSelector('#lmSave');
  await page.fill('#lmLoss', '100');
  await page.click('#lmSave');
  await page.waitForSelector('.toast.ok');
  await shot('12-account');
  check((await page.$$eval('#tabs button', bs => bs.map(b => b.dataset.tab).join(','))) === 'watch,quick,positions,orders,screener,account',
    'menu: Watchlist, Quick, Positions, Orders, Screener, Account');
  check(!(await page.$('#tabs button[data-tab="insights"]')) && !(await page.$('#tabs button[data-tab="auto"]'))
    && (await page.$$('#tabs button')).length === 6, 'menu: Insights and Auto are not on the bottom menu (6 tabs)');
  await page.click('.acc-links [data-go="insights"]');
  await page.waitForSelector('#tab-insights.on');
  check(await page.$eval('#tabs button[data-tab="account"]', b => b.classList.contains('on')), 'account: Insights opens from Account, Account stays lit');
  await page.click('#tab-insights .back-acc');
  await page.waitForSelector('#tab-account.on');
  check(true, 'account: "← Account" goes back');

  const feedOk = await page.waitForFunction(() => api('/api/status').then(s => s.feed_mode === 'stream'), null, {timeout: 20000, polling: 1000}).then(() => true, () => false);
  check(feedOk, "prices: Dhan's live stream is in use");
  await page.click('#tabs button[data-tab="watch"]');
  await page.click('#tabs button[data-tab="account"]');
  await page.waitForSelector('#feedMode');
  check((await page.textContent('#feedMode')).includes('Live stream from Dhan'), 'account: shows prices come from the live stream');


  // loss limit blocks a new order (the demo account has lost a little on the round trip, or not:
  // set the limit tiny and check either the block or a placed order, then reset)
  await page.click('#lmLoss', {clickCount: 3});
  await page.fill('#lmLoss', '0');
  await page.click('#lmSave');

  // Market tab: gainers, losers, 15-min breakouts, sectors; tap a stock to trade it
  await page.click('#tabs button[data-tab="watch"]');
  check(!(await page.$('#tabs button[data-tab="market"]')) && !(await page.$('#tabs button[data-tab="chain"]')), 'no Market or Options tab');
  await page.click('#wlTabs button[data-mk="gainers"]');
  await page.waitForSelector('#mkList .item[data-key]', {timeout: 30000});
  const idxNames = await page.$$eval('#mkIdx .mk-card', cs => cs.map(c => c.querySelector('.small').textContent.trim()));
  check(idxNames.join(',') === 'NIFTY,BANKNIFTY,SENSEX', `market: index cards NIFTY, BANK NIFTY, SENSEX only (${idxNames})`);
  const g = await page.$$eval('#mkList .chg', xs => xs.map(x => parseFloat(x.textContent)));
  check(g.length > 3 && g.every((v, i) => i === 0 || v <= g[i - 1]), 'market: top gainers in order');
  await shot('24-market-gainers');
  await page.click('#wlTabs button[data-mk="losers"]');
  const l = await page.$$eval('#mkList .chg', xs => xs.map(x => parseFloat(x.textContent)));
  check(l.every((v, i) => i === 0 || v >= l[i - 1]), 'market: top losers in order');
  await page.click('#wlTabs button[data-mk="breakouts"]');
  await page.waitForFunction(async () => {
    if (/BREAK/.test(document.querySelector('#mkList').textContent)) return true;
    await loadMarket(); return false;
  }, null, {timeout: 120000, polling: 3000});
  check(true, 'market: 15-minute breakouts listed');
  await shot('25-market-breakouts');
  await page.click('#wlTabs button[data-mk="sectors"]');
  check((await page.textContent('#mkList')).includes('Banks'), 'market: sectors');
  await page.click('#wlTabs button[data-mk="buildup"]');
  await page.click('#wlTabs button[data-mk="gainers"]');
  await page.click('#mkList .item[data-key]');
  await page.waitForSelector('#shBuy');
  check(true, 'market: tapping a stock opens it to trade');
  await page.click('.sh-close');

  // "F&O · good volume" filter: the Market lists and the watchlist hide thin stocks (WIPRO, TATASTEEL in the demo)
  await page.click('#tabs button[data-tab="watch"]');
  await page.click('#wlTabs button[data-mk="gainers"]');
  await page.waitForFunction(async () => {
    if (/of \d+ pass/.test(document.querySelector('#mkRule').textContent) && (S.market.low_volume || []).length) return true;
    await loadMarket(); return false;
  }, null, {timeout: 120000, polling: 3000});
  const shownMk = await page.$$eval('#mkList .item .name', xs => xs.map(x => x.textContent));
  check(!shownMk.some(t => /WIPRO|TATASTEEL/.test(t)), 'market: thin stocks left out of top gainers');
  await shot('26-market-filter');
  await page.click('#mkGood');
  check(!(await page.textContent('#mkGood')).includes('✓'), 'market: the filter can be switched off');
  await page.click('#mkGood');
  if (await page.$('#wlTabs button[data-i="0"]')) await page.click('#wlTabs button[data-i="0"]');
  await page.fill('#q', 'wipro');
  await page.waitForSelector('.res[data-key] [data-add]');
  check((await page.textContent('#results')).includes('F&O'), 'search marks F&O stocks');
  await page.click('.res[data-key] [data-add]');
  await page.fill('#q', '');
  await page.dispatchEvent('#q', 'input');
  await page.waitForFunction(() => /hidden/.test(document.querySelector('#wlHidden').textContent), null, {timeout: 30000});
  check(!(await page.textContent('#wl')).includes('WIPRO'), 'watchlist: low-volume stock hidden');
  await shot('27-watchlist-filter');
  await page.click('#wlShowAll');
  await page.waitForFunction(() => document.querySelector('#wl').textContent.includes('WIPRO'));
  check((await page.textContent('#wl')).includes('low vol'), 'watchlist: "Show all" brings it back, marked low vol');
  await page.click('#wlFilter');

  // Rules mode is gone: an opening order with no stop-loss and no level goes straight to Dhan
  const SBIN = 'NSE_EQ:3045';
  await page.click('#tabs button[data-tab="watch"]');
  if (await page.$('#wlTabs button[data-i="0"]')) await page.click('#wlTabs button[data-i="0"]');
  await page.waitForSelector(`#wl .item[data-key="${SBIN}"]`);
  await page.click(`#wl .item[data-key="${SBIN}"]`);
  await page.waitForSelector('#shBuy');
  await page.click('#shBuy');
  await page.waitForSelector('#tkReview');
  await page.waitForTimeout(1500);
  check(!(await page.$('.rules')), 'rules: no Rules mode box on the ticket');
  await page.waitForFunction(() => parseFloat(document.querySelector('#tkPrice').value) > 0);
  await page.click('#tkReview');
  if (await page.waitForSelector('#cfGo', {timeout: 3000}).then(() => true, () => false)) await page.click('#cfGo');   // review screen is on
  const sentNoStop = await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => /Bought|Order sent/.test(t.textContent)), null, {timeout: 10000}).then(() => true, () => false);
  check(sentNoStop, 'rules: a limit buy with no stop-loss is sent');
  check(!(await page.textContent('#tab-account').catch(() => '')).includes('Rules mode on'), 'rules: no Rules mode settings');
  // no plan card on the watchlist; the journal is under Account
  await page.click('#tabs button[data-tab="watch"]');
  check(!(await page.$('#planCard')), "no Today's plan card on the watchlist");
  await page.click('#tabs button[data-tab="account"]');
  await page.click('#accJournal');
  await page.waitForSelector('#jSave');
  await page.click('#jFollow button[data-v="partly"]');
  await page.fill('#jFix', 'No trades before 9:30');
  await shot('21-journal');
  await page.click('#jSave');
  const jSaved = await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Journal saved')), null, {timeout: 8000}).then(() => true, () => false);
  check(jSaved, 'journal saved from Account');
  await apiPost('/api/rules/settings', {on: false});

  // Quick tab: 1-OTM option, limit buy, stop-loss once it fills
  await apiPost('/api/rules/settings', {on: false});
  await page.click('#tabs button[data-tab="quick"]');
  await page.fill('#qkUl', 'RELIANCE');
  await page.click('#qkUp');
  await page.waitForSelector('#qkGo', {timeout: 15000});
  const qName = await page.textContent('.qkp h3');
  check(/CE|CALL/.test(qName), 'Quick: Up picks a call (' + qName.trim() + ')');
  check(/\d/.test(await page.textContent('#qkUsed')) && /\d/.test(await page.textContent('#qkRem')), 'Quick: shows amount used and remaining');
  const lot = await page.evaluate(() => S.qk.lot);
  await page.click('#qkPlus');
  check((await page.textContent('#qkQty')).includes((2 * lot).toLocaleString('en-IN')), 'Quick: + adds a lot');
  await page.click('#qkMinus');
  await page.click('#qkPct button[data-pct="20"]');
  const pr = await page.evaluate(() => S.qk.price);
  check(Math.abs(parseFloat(await page.inputValue('#qkStop')) - pr * 0.8) < 0.11, 'Quick: −20% sets the stop');
  await page.fill('#qkPrice', String(Math.round(pr * 1.5 * 10) / 10));     // above the market: the pretend Dhan fills it
  await shot('14-quick');
  await page.click('#qkGo');
  await page.waitForFunction(() => /Stop-loss in/.test(document.querySelector('#qkList').textContent), null, {timeout: 20000});
  check(true, 'Quick: buy filled and the stop-loss went in by itself');
  check((await page.textContent('#qkList')).includes('stop-loss placed'), 'Quick: the list says where the stop is');
  await shot('15-quick-done');
  await page.fill('#qkUl', 'RELIANCE');
  await page.click('#qkDown');
  await page.waitForFunction(() => /PE|PUT/.test(document.querySelector('.qkp h3')?.textContent || ''), null, {timeout: 15000});
  check(true, 'Quick: Down picks a put');

  // auto-trader: the edge check runs, the bot starts on paper, and hands-off blocks a manual buy
  await page.click('#tabs button[data-tab="account"]'); await page.click('.acc-links [data-go="auto"]');
  await page.waitForSelector('#auto .pnl-card');
  check((await page.textContent('#klbCard')).includes('PAPER') && (await page.textContent('#klbCard')).includes('RUNNING'),
        'HTF-KLB bot is on, on paper, by itself');
  check((await page.textContent('#auto')).includes('the only one the auto-trader takes'), 'HTF-KLB setup explained');
  check(await page.$eval('#kbLive', b => b.disabled), 'HTF-KLB: no live on the demo account');
  await page.selectOption('#kbLast', '5');
  await page.click('#kbBtLast');
  await page.waitForFunction(() => /trades? in 5 sessions/.test((document.querySelector('#kbBt') || {}).textContent || ''), null, {timeout: 120000});
  check((await page.$$('#kbDays .kb-day')).length === 5, 'HTF-KLB day-wise backtest: one box per session');
  const kbBad = await apiPost('/api/auto/klb-backtest', {day: '2026-12-19'});
  check(/weekend/.test(kbBad.error || ''), 'day-wise backtest refuses a weekend');
  await shot('14a-klb');
  check(!(await page.isVisible('#auStart')), 'old swing bot folded away');
  await page.click('#auSwing summary');
  check((await page.textContent('#auto')).includes('PAPER'), 'auto-trader starts in paper mode');
  await page.waitForFunction(() => /PASSED|NO EDGE YET/.test(document.querySelector('#auto').textContent), null, {timeout: 60000});
  check(true, 'backtest edge check ran');
  check(await page.$eval('#auLive', b => b.disabled), 'go live is locked until the paper sessions are done');
  await shot('14-auto');
  await page.click('#auStart');
  await page.waitForSelector('#auPause');
  check((await page.textContent('#auto')).includes('RUNNING'), 'bot started');
  await page.evaluate(() => window.scrollTo(0, 900));
  await shot('15-auto-more');
  await page.click('#tabs button[data-tab="watch"]');
  check(!(await page.$('#wlTabs button[data-i]')) && !(await page.textContent('#wlTabs')).includes('Indices'), 'watchlist: no Indices / My stocks buttons');
  check(!(await page.textContent('#wl')).includes('INDIAVIX'), 'watchlist: indices only in the cards above');
  await page.click('#wl .item');
  await page.waitForSelector('#shBuy');
  await page.click('#shBuy');
  await page.waitForSelector('#tkReview');
  await page.click('#tkType button[data-v="MARKET"]');
  await page.click('#tkReview');
  await page.waitForSelector('#cfGo');
  await page.click('#cfGo');
  await page.waitForFunction(() => (document.querySelector('#cfMsg') || {}).textContent?.includes('Hands off'));
  check(true, 'hands-off refuses a manual buy while the bot runs');
  await page.click('.sh-close');
  await page.click('#tabs button[data-tab="account"]'); await page.click('.acc-links [data-go="auto"]');
  await page.waitForSelector('#auPause');
  await page.click('#auPause');
  await page.waitForSelector('#auStart');

  // phone notifications: the panel, the service worker, and a test alert delivered (encrypted) to a fake push service
  const http = require('http');
  const pushed = [];
  const fakePush = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', c => chunks.push(c));
    req.on('end', () => { pushed.push({headers: req.headers, body: Buffer.concat(chunks)}); res.writeHead(201); res.end(); });
  });
  await new Promise(r => fakePush.listen(0, '127.0.0.1', r));
  const pushUrl = `http://127.0.0.1:${fakePush.address().port}/sub/e2e`;
  await page.click('#tabs button[data-tab="account"]');
  await page.waitForSelector('#pushBox .kv');
  check((await page.textContent('#pushBox')).includes('This device'), 'notifications panel shows');
  check(await page.evaluate(() => navigator.serviceWorker.getRegistration('/').then(r => !!r)), 'service worker registered');
  const crypto = require('crypto');
  const ecdh = crypto.createECDH('prime256v1'); ecdh.generateKeys();
  const sub = {endpoint: pushUrl, keys: {p256dh: ecdh.getPublicKey().toString('base64url'), auth: crypto.randomBytes(16).toString('base64url')}};
  check((await apiPost('/api/push/subscribe', {subscription: sub, device: 'e2e'})).ok, 'phone subscription saved');
  await page.click('#tabs button[data-tab="watch"]');
  await page.click('#tabs button[data-tab="account"]');
  await page.waitForSelector('#pushTest');
  await shot('22-notifications');
  await page.click('#pushTest');
  for (let i = 0; i < 50 && pushed.length < 2; i++) await page.waitForTimeout(100);
  check(pushed.length >= 2 && pushed.every(x => x.headers['content-encoding'] === 'aes128gcm' && /^vapid t=/.test(x.headers.authorization)),
    `welcome and test alerts delivered encrypted (${pushed.length})`);
  // trade updates (owner, 17 Dec 2026): buy price, price now and P&L of each open trade, with its own buzz
  check(!!(await page.$('#updEvery')) && (await page.inputValue('#updEvery')) === '5', 'trade updates: every 5 minutes by default, changeable in Notifications');
  const nUpd = pushed.length;
  await page.evaluate(() => document.querySelectorAll('.toast').forEach(t => t.remove()));
  await page.click('#updNow');
  await page.waitForSelector('.toast');
  const upd = await page.textContent('.toast');
  for (let i = 0; i < 50 && pushed.length <= nUpd; i++) await page.waitForTimeout(100);
  check(pushed.length > nUpd && /₹/.test(upd), `trade updates: "Send one now" sends the open trades' update (${upd})`);
  const updBody = await apiPost('/api/alerts/trade-update', {});
  check(/@ ₹[\d,.]+ · now ₹[\d,.]+ · P&L/.test(updBody.body || ''), `trade updates: buy price, price now and P&L in the text (${(updBody.body || updBody.error || '').split('\n')[0]})`);
  // a price alert reached sends a notification: one just above and one just below the price now, one is crossed soon
  const paKey = await page.evaluate(() => S.wl[0].keys.find(k => k.startsWith('NSE_EQ:')) || S.wl[0].keys[0]);
  const paLtp = await page.evaluate(k => fetch('/api/quotes?keys=' + encodeURIComponent(k), {headers: {'X-Requested-With': 'meridian-trade'}})
    .then(r => r.json()).then(j => j.quotes[k] && j.quotes[k].ltp), paKey);
  const nPush = pushed.length;
  await apiPost('/api/price-alerts/add', {key: paKey, price: +(paLtp * 1.0003).toFixed(2), ltp: paLtp});
  await apiPost('/api/price-alerts/add', {key: paKey, price: +(paLtp * 0.9997).toFixed(2), ltp: paLtp});
  const paSent = () => page.evaluate(() => fetch('/api/price-alerts', {headers: {'X-Requested-With': 'meridian-trade'}}).then(r => r.json()).then(j => j.alerts.some(a => a.sent_at)));
  for (let i = 0; i < 90 && !(await paSent()); i++) await page.waitForTimeout(1000);
  for (let i = 0; i < 50 && pushed.length <= nPush; i++) await page.waitForTimeout(100);
  const hist = await page.evaluate(() => fetch('/api/push', {headers: {'X-Requested-With': 'meridian-trade'}}).then(r => r.json()).then(j => j.history));
  check(pushed.length > nPush && hist.some(h => h.title.startsWith('🔔')), `price alert: the phone is notified when the price gets there (${hist.find(h => h.title.startsWith('🔔'))?.title || 'none'})`);
  await page.click('#tabs button[data-tab="watch"]');
  await page.click('#tabs button[data-tab="account"]');
  for (let i = 0; i < 10 && !(await page.$('#paAll .pa-item.sent')); i++) {   // redraw until the sent one shows
    await page.waitForTimeout(1000);
    await page.click('#tabs button[data-tab="watch"]');
    await page.click('#tabs button[data-tab="account"]');
    await page.waitForSelector('#paAll');
  }
  await page.waitForFunction(() => document.querySelectorAll('#paAll .pa-item').length === 2, null, {timeout: 10000}).catch(() => {});
  const paAll = await page.$$eval('#paAll .pa-item', els => els.map(e => e.className + ': ' + e.textContent.replace(/\s+/g, ' ')));
  check(paAll.length === 2 && paAll.some(x => x.includes('sent')), `price alert: all alerts listed in Account → Notifications, the sent one marked (${paAll.join(' | ')})`);
  if (paAll.length !== 2) await shot('fail-price-alert-account');
  fakePush.close();

  // PIN lock
  answers.push('2468', '2468');
  await page.click('#pinOn');
  await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('PIN set')));
  const noPin = await page.evaluate(() => fetch('/api/positions', {headers: {'X-Requested-With': 'meridian-trade'}}).then(r => r.status));
  check(noPin === 423, 'without the PIN the server refuses (423)');
  await page.evaluate(() => sessionStorage.clear());
  await page.reload();
  await page.waitForSelector('#lock #pinIn');
  await shot('23-pin-lock');
  await page.fill('#pinIn', '1111');
  await page.click('#pinGo');
  await page.waitForFunction(() => document.querySelector('#pinErr').textContent.includes('Wrong PIN'));
  check(true, 'wrong PIN refused');
  await page.fill('#pinIn', '2468');
  await page.click('#pinGo');
  await page.waitForFunction(() => !document.querySelector('#lock'));
  await page.waitForSelector('#wl .item');
  check(true, 'right PIN unlocks the app');
  await page.click('#tabs button[data-tab="account"]');
  await page.waitForSelector('#pinOff');
  await page.click('#pinOff');
  await page.waitForSelector('#pinOn');

  // Screener: the Meridian scanner's picks (trade.py --demo runs the real scanner in its demo mode)
  await page.click('#tabs button[data-tab="screener"]');
  // ★ Best opens first: every scan and check behind it; on screen only stock, live price, stock and option levels
  const bestOk = await page.waitForFunction(() => /Intraday/.test((document.querySelector('#scBody .bx-head') || {}).textContent || '')
    && document.querySelectorAll('#scBody .bx-head').length === 2, null, {timeout: 90000, polling: 1000}).then(() => true, () => false);
  await page.waitForSelector('#scBody .bx', {timeout: 60000}).catch(() => {});
  const bx = await page.$$eval('#scBody .bx', cs => cs.map(c => c.textContent.replace(/\s+/g, ' ')));
  check(bestOk && await page.$eval('#scSeg button.on', b => b.dataset.v) === 'best' && bx.length > 0 &&
    bx.every(t => /Stock\s*Entry\s*[\d,.]+\s*SL\s*[\d,.]+\s*T1\s*[\d,.]+\s*T2\s*[\d,.]+/.test(t) && !/news|result|📅/i.test(t)),
    `screener: ★ Best first, plain cards with stock entry / SL / T1 / T2 (${bx.length} setups)`);
  check(bx.some(t => / (CE|PE)\b.*Entry\s*[\d,.]+\s*SL\s*[\d,.]+\s*T1\s*[\d,.]+/.test(t)), 'screener: Best cards show the option with its entry / SL / targets');
  check(await page.$eval('.bx .bx-sym', e => parseFloat(getComputedStyle(e).fontSize)) >= 20, 'screener: Best in large type');
  await shot('28a-screener-best');
  // a given trade stays on Best with where it stands, and its log has every step with its time (demo: SBIN given 9:20)
  const gv = await page.$('#scBody [data-bxl="SBIN|BUY"]');            // its card while open, "Done today" once ended
  check(!!gv && /[Gg]iven 09:20/.test(await gv.textContent()), 'Best: a given trade stays, showing when it was given and where it stands');
  if (gv) {
    await gv.click();
    const lg = await page.waitForSelector('.lg-ev', {timeout: 10000}).then(() => true, () => false);
    check(lg && /09:20\s*Given: BUY SBIN · entry [\d,.]+ · SL [\d,.]+/.test(await page.textContent('.lg-ev')),
      'Best: the log shows the trade with its time, levels and every step');
    await shot('28b-best-log');
    await page.click('.sh-close');
  }
  await page.click('#scSeg button[data-v="intraday"]');
  const scOk = await page.waitForFunction(() => document.querySelector('#scBody .sc-row') && document.querySelector('.sc-stats'),
    null, {timeout: 90000, polling: 1000}).then(() => true, () => false);
  check(scOk, 'screener: intraday picks and the performance / backtest table');
  if (scOk) {
    check(/Entry\s*[\d,.]+\s*SL\s*[\d,.]+\s*Exit\s*[\d,.]+/.test(await page.textContent('.sc-row')), 'screener: each pick shows entry, stop-loss and exit');
    check(!!(await page.$('.sc-row .sc-score')), "screener: intraday picks show the scanner's quality score");
    check((await page.$$eval('.sc-stats th', t => t.map(x => x.textContent).join(' '))).includes('Backtest'), 'screener: live and backtest side by side');
    await shot('28-screener');
    await page.click('#scSeg button[data-v="swing"]');
    check((await page.textContent('#scBody')).includes("Today's setups") && !!(await page.$('.sc-stats')), 'screener: swing setups, running trades and their stats');
    await shot('29-screener-swing');
    await page.click('#scSeg button[data-v="intraday"]');
    const pick = await page.evaluate(() => { const r = scRank(S.sc.intraday.rows)[0]; r.key = 'NSE_EQ:3045'; renderScreener(); return r; });   // the row shown first (finished picks sink in market hours)
    await page.waitForTimeout(1500);
    check(!(await page.$('.sc-row .sc-news')), 'screener: no news or event lines on the lists');
    check(!pick.opt || (await page.textContent('.sc-row')).includes(pick.opt.label), "screener: a pick shows the scanner's option plan");
    await page.click('.sc-row .sc-top b');
    await page.waitForSelector('#miniChain .mini-chain', {timeout: 20000});
    check(await page.$eval('#tf button.on', b => b.dataset.tf) === '15' && !!(await page.$('#shNews')),
      'screener: tapping a pick opens its 15m chart with the option chain and news');
    await page.waitForFunction(() => /\(demo\)/.test((document.querySelector('#shNews') || {}).textContent || ''), null, {timeout: 10000})
      .then(() => check(true, 'instrument: News & events section'), () => check(false, 'instrument: News & events section'));
    await page.click('.sh-close');
    await page.click('.sc-row [data-scs="0"]');
    await page.waitForSelector('#tkSl');
    check(await page.inputValue('#tkSl') === String(pick.sl) && await page.inputValue('#tkTgt') === String(pick.t1)
      && (await page.textContent('.sc-note')).includes('Screener'), 'screener: tapping a pick opens the ticket with its stop-loss and target');
    await page.click('.sh-close');
    // the scanner's option plan: Buy opens that option's ticket with its SL and target
    const ok2 = await page.evaluate(async () => {
      const first = r => (r.results || r.items || r)[0];
      const it = first(await api('/api/search?q=hindunilvr%20ce')) || first(await api('/api/search?q=nifty%2026000%20ce'));
      scRank(S.sc.intraday.rows)[0].opt = {label: 'TEST CE', key: it.key, entry: 20.5, sl: 17.2, t1: 26.4, t2: 30.1, lot: it.lot};
      renderScreener(); return it.key;
    });
    await page.click('.sc-row [data-sco="0"]');
    await page.waitForSelector('#tkSl');
    check(await page.inputValue('#tkSl') === '17.2' && await page.inputValue('#tkTgt') === '26.4' && (await page.textContent('.sc-note')).includes('Screener option'),
      `screener: "Buy option" opens that option's ticket with its stop-loss and target (${ok2})`);
    await page.click('.sh-close');
  }
  // a scanner that stopped scanning: the reason, and Scan now
  await page.evaluate(() => { Object.assign(S.sc, {overdue: true, scan_age_min: 73, status: 'error', message: 'DH-901: access token invalid',
    problems: [{name: 'Dhan connection', level: 'bad', text: 'Token expired. Paste a new one in Settings.'}]}); renderScreener(); });
  check((await page.textContent('.sc-warn')).includes('access token invalid') && (await page.textContent('.sc-warn')).includes('Dhan connection'),
    "screener: a failing scanner shows its reason");
  await shot('31-screener-problem');
  await page.click('#scScanNow');
  const scanAsked = await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Scan started')),
    null, {timeout: 10000}).then(() => true, () => false);
  check(scanAsked, 'screener: Scan now reaches the scanner');
  await page.evaluate(() => loadScreener());

  // HTF-KLB on every F&O stock: today's crossings of the green / red lines on 15 minutes
  await page.click('#scSeg button[data-v="klb"]');
  const klbOk = await page.waitForFunction(() => /15m chart, 4h key levels/.test((document.querySelector('#scBody') || {}).textContent || ''),
    null, {timeout: 60000, polling: 1000}).then(() => true, () => false);
  check(klbOk && !!(await page.$('#klbOnly')), 'screener: HTF-KLB 15m list over the F&O stocks');
  await page.waitForFunction(() => document.querySelector('#scBody .klb-sum') && (S.klbScan.rows || []).length, null, {timeout: 60000, polling: 2000}).catch(() => {});
  const nKlb = await page.evaluate(() => (S.klbScan.rows || []).length);
  if (nKlb) {
    if (!(await page.$('#klbAllBtn.on'))) await page.click('#klbAllBtn');           // every crossing, ranked
    await page.waitForSelector('#scBody .sc-row .sc-score');
    const scores = await page.$$eval('#scBody [data-kli]', rs => rs.map(r => +r.querySelector('.sc-score').textContent));
    const ranked = await page.evaluate(() => S.klbList.map(r => r.score - (r.chased ? 15 : 0)));
    check(scores.length === nKlb && ranked.every((x, i) => i === 0 || ranked[i - 1] >= x), `screener: HTF-KLB ranked best-first by score (${scores.slice(0, 5).join(', ')}…)`);
    check(/Track record, last \d+ sessions/.test(await page.textContent('#scBody')), 'screener: HTF-KLB shows the score bands\' track record');
    check(/Closed [\d,.]+ (above|below) the (green|red) line|Entry [\d,.]+/.test(await page.textContent('#scBody .sc-row')), `screener: HTF-KLB crossings listed (${nKlb})`);
    await shot('32-screener-klb');
    await page.click('#scBody [data-kli="0"]');
    await page.waitForSelector('.klb', {timeout: 15000});
    check(await page.$eval('#tf button.on', b => b.dataset.tf) === '15', 'screener: an HTF-KLB row opens that stock on the 15m chart');
    await page.click('.sh-close');
  }
  // Retest ✓: breakouts and golden crosses counted only after a retest held
  await page.click('#scSeg button[data-v="retest"]');
  const rtOk = await page.waitForFunction(() => /15m candles · levels/.test((document.querySelector('#scBody') || {}).textContent || ''),
    null, {timeout: 30000, polling: 1000}).then(() => true, () => false);
  check(rtOk && /confirmed/.test(await page.textContent('#scBody .klb-sum')) && /fake-out/.test(await page.textContent('#scBody')),
    'screener: Retest ✓ list (confirmed / waiting / fake-outs) with how a breakout is confirmed');
  await shot('33-screener-retest');
  // Retest "Scan now": the candle still forming, between the 15-minute scans
  for (let i = 0; i < 60; i++) {                          // after the day's first candle scan (until then it says to wait)
    const v = await page.evaluate(() => fetch('/api/klb').then(r => r.json()));
    if (v.at && !v.job) break;
    await page.waitForTimeout(2000);
  }
  await page.click('#rtScanNow');
  const rtNow = await page.waitForFunction(() => /This candle \(closes \d\d:\d\d\) · checked|no candle is forming/.test((document.querySelector('#scBody') || {}).textContent || '')
    && !document.querySelector('#rtScanNow[disabled]'), null, {timeout: 120000, polling: 1000}).then(() => true, () => false);
  check(rtNow, 'screener: Retest "Scan now" checks the candle still forming');
  await shot('33b-screener-retest-now');
  // Sector surge: a whole group moving together on heavy volume, its leaders open their chart
  await page.evaluate(() => { S.retest.sectors = Object.assign({table: [{name: 'IT', pct: 0.4, n: 3, up: 2}], picks: []}, S.retest.sectors || {},
    {surges: [{group: 'Defence', side: 'BUY', pct: 3.4, n: 6, with: 5, rvol: 2.1, leaders: [{sym: 'SBIN', key: 'NSE_EQ:3045', pct: 5.2, rvol: 2.4, last: 812.5}]}]});
    renderScreener(); });
  check(/Sector surge\s*🚀\s*Defence \+3\.4%\s*5 of 6 up · 2\.1× volume\s*SBIN \+5\.2%/.test(await page.textContent('#scBody')), 'screener: Sector surge shows the group and its leaders');
  await page.click('#scBody [data-sgi="0"]');
  check(await page.waitForSelector('#tf button.on', {timeout: 15000}).then(() => true, () => false), 'screener: a surge leader opens its chart');
  await shot('33c-sector-surge');
  await page.click('.sh-close');
  // 📰 News: every F&O stock's news, sorted, with its score; a stock opens its chart
  await page.click('#scSeg button[data-v="news"]');
  const nwOk = await page.waitForFunction(() => /Order win ₹2,500 cr/.test((document.querySelector('#scBody') || {}).textContent || ''),
    null, {timeout: 15000, polling: 500}).then(() => true, () => false);
  const nwText = await page.textContent('#scBody');
  check(nwOk && /SBIN\s*\+9/.test(nwText) && /Guidance cut/.test(nwText) && nwText.indexOf('SBIN') < nwText.indexOf('INFY'),
    'screener: News lists the stocks in the news, strongest first, with their score and the story');
  // each stock in the news: how big the news is for the company and, if worth it, the levels
  const npOk = await page.waitForFunction(() => /No trade/.test((document.querySelector('#scBody [data-nwi="0"]') || {}).textContent || ''),
    null, {timeout: 15000, polling: 500}).then(() => true, () => false);
  check(npOk && /0\.3% of the company's value/.test(await page.textContent('#scBody [data-nwi="0"]')),
    'screener: News sizes an order against the company (₹2,500 cr on SBIN: too small, no trade)');
  const rel = await page.textContent('#scBody [data-nwi="1"]');
  check(/RELIANCE/.test(rel) && /medium news/.test(rel) && /Strong results, news score \+5/.test(rel) &&
    (/No trade · BUY/.test(rel) || (/Watching for the retest · BUY/.test(rel) && !/Stock\s*Entry/.test(rel)) ||
     (/Retest held: trade · BUY/.test(rel) && /Stock\s*Entry\s*[\d,.]+\s*SL/.test(rel))),
    'screener: a stock in the news is watched for its retest; levels (entry, stop-loss, targets) only once it holds');
  await shot('33d-news');
  const st = await page.evaluate(async () => { const x = await api('/api/status'); return {build: x.build, same: S.version === x.version + '|' + x.build}; });
  check(/^[0-9a-f]{12}$/.test(st.build || '') && st.same,
    'the app knows the server\'s build, so it reloads itself when the screens change');
  await page.click('#scBody [data-nwi="0"] .nw-top');
  check(await page.waitForSelector('#tf button.on', {timeout: 15000}).then(() => true, () => false), 'screener: a stock in the news opens its chart');
  await page.click('.sh-close');
  // 📈 Index: NIFTY and BANK NIFTY, every setup with its verdict; odds graded against break-even
  await page.click('#scSeg button[data-v="index"]');
  const ixOk = await page.waitForFunction(() => document.querySelectorAll('#scBody .ix').length === 2, null, {timeout: 60000, polling: 1000})
    .then(() => true, () => false);
  const ixText = ixOk ? await page.textContent('#scBody') : '';
  check(ixOk && /NIFTY 50/.test(ixText) && /BANK NIFTY/.test(ixText) && /CPR [\d,.]+–[\d,.]+/.test(ixText) && /Stop only on a 5-min close/.test(ixText),
    'index: NIFTY and BANK NIFTY with their levels and the rules');
  const ixRows = await page.evaluate(() => (S.ixList || []).map(r => [r.verdict, !!r.entry, !!r.odds, r.verdict === 'trade' ? (r.odds?.grade?.word || '') : '']));
  check(ixRows.length > 0 && ixRows.every(([v, e]) => ['trade', 'running', 'watch', 'done', 'skip'].includes(v) && (!['trade', 'running', 'done'].includes(v) || e)) &&
    ixRows.every(([v, , , g]) => v !== 'trade' || g !== 'avoid'), `index: every setup has a verdict, and a trade never has odds that say avoid (${ixRows.length} setups)`);
  const doneNotes = await page.evaluate(() => (S.ixList || []).filter(r => r.verdict === 'done').map(r => (r.alert || {}).text || ''));
  check(doneNotes.every(t => /Alert sent|No alert/.test(t)), `index: every finished setup says whether an alert was sent (${doneNotes.length})`);
  const dayTxt = await page.$$eval('#scBody .ix-day', els => els.map(e => e.textContent));
  const fitRows = await page.evaluate(() => (S.ixList || []).filter(r => ['trade', 'running', 'watch'].includes(r.verdict)).map(r => !!(r.fit && r.fit.why)));
  check(dayTxt.length === 2 && dayTxt.every(t => /(Today|That day): (Trend day likely|Range day likely|Normal day)/.test(t) && /Fits:/.test(t)) && fitRows.every(Boolean),
    `index: each index says what kind of day it is and which setups fit it; each live setup says if it fits (${fitRows.length})`);
  check(/Morning noise:<\/b>|Morning noise: nothing is given before 10:00/.test(await page.innerHTML('#scBody')),
    'index: the morning-noise rule (nothing given before 10:00) is stated');
  const ixHeld = await page.evaluate(() => (S.ixList || []).filter(r => r.noise || /morning noise/.test(r.why || '')).map(r => [r.verdict, r.at, r.entry]));
  check(ixHeld.every(([v, a, e]) => v === 'watch' || v === 'skip' || (a >= '10:00' && e > 0)),
    `index: a setup confirmed in the morning noise is held (watch), dropped, or given from 10:00 (${ixHeld.length})`);
  const segFits = await page.$eval('#scSeg', e => e.scrollWidth <= e.clientWidth + 1 && e.getBoundingClientRect().height < 160);
  check(segFits, 'screener: nine segments fit in three rows on the phone');
  await shot('28c-index');
  // ⏰ 2D High: the 9:15 and 9:20 candles past the 2-day high or low (the demo always has SBIN), and its backtest
  await page.click('#scSeg button[data-v="open"]');
  const obOk = await page.waitForFunction(() => (S.obList || []).some(r => r.sym === 'SBIN'), null, {timeout: 90000, polling: 1000})
    .then(() => true, () => false);
  const obText = obOk ? await page.textContent('#scBody') : '';
  const obRows = await page.evaluate(() => (S.obList || []).map(r => [r.verdict, r.entry, r.sl, r.t1, r.status, (r.alert || {}).text || '', r.verdict === 'trade' ? (r.odds?.grade?.word || '') : '']));
  check(obOk && /From the video/.test(obText) && /2-day high/.test(obText) && /Sector/.test(obText) && /9:15 volume/.test(obText) &&
    obRows.every(([v, e, sl, t1, st]) => ['trade', 'running', 'held', 'done', 'weak', 'noise', 'skip'].includes(v) && e > 0 && sl > 0 && t1 > 0 && st) &&
    obRows.every(([v, , , , , , g]) => v !== 'trade' || g !== 'avoid') &&
    obRows.filter(([v]) => ['done', 'weak', 'noise'].includes(v)).every(x => /Alert sent|No alert/.test(x[5])) && /Morning noise \(12 Dec\)/.test(obText),
    `2D High: each hit has entry, stop, T1, a status and (when done) whether an alert was sent (${obRows.length})`);
  await page.click('#obRunBt');
  const btOk = await page.waitForFunction(() => /Trades/.test((document.querySelector('.ob-tbl') || {}).textContent || ''), null, {timeout: 120000, polling: 1000})
    .then(() => true, () => false);
  check(btOk && /Avg 1R/.test(await page.textContent('.ob-tbl')) && /Sector \+ vol, sells/.test(await page.textContent('.ob-tbl')) && /The desk goes by/.test(await page.textContent('.ob-bt')),
    '2D High: the backtest runs and shows trades, T1 hit %, average R and profit factor, with the variants');
  const obBt = await page.textContent('.ob-bt');
  check(/Morning noise: \d+ of \d+ signals held to 10:00/.test(obBt) && /at 9:25 \(no 10:00 wait\)/.test(obBt),
    '2D High: the backtest holds signals to 10:00 and compares with taking them at 9:25');
  await shot('28d-2dhigh');
  // 🎯 KLB Day (owner, 21 Dec 2026): NIFTY at 9:25 -> top gainers -> strongest sector -> a 5-min candle clear of the line
  await page.click('#scSeg button[data-v="klbday"]');
  const kdOk = await page.waitForFunction(() => S.klbd && S.klbd.sel && (S.kdList || []).length > 0, null, {timeout: 90000, polling: 1000})
    .then(() => true, () => false);
  const kdText = kdOk ? await page.textContent('#scBody') : '';
  const kdRows = await page.evaluate(() => (S.kdList || []).map(r => [r.state, r.line, r.entry, r.sl0, r.tgt]));
  check(kdOk && /NIFTY at 9:25/.test(kdText) && /buying day: top gainers/.test(kdText) && /Sector:/.test(kdText) && /Watching:/.test(kdText) &&
    /Your rules:/.test(kdText) && kdRows.every(([st, line]) => ['watch', 'crossed', 'trade', 'cost', 'done', 'late'].includes(st) && line > 0) &&
    kdRows.filter(([, , e]) => e).every(([, , e, sl, tg]) => sl > 0 && Math.abs((tg - e) / (e - sl) - 2) < 0.01),
    `KLB Day: the steps (NIFTY, top gainers, sector, watching) and each pick's line, with a 1:2 target when it traded (${JSON.stringify(kdRows)})`);
  await shot('28e-klbday');
  // a backtest card on every strategy: Best's record, and a Run button on Index, HTF-KLB, Retest ✓ and News
  const cards = {};
  for (const seg of ['best', 'index', 'klb', 'retest', 'news']) {
    await page.click(`#scSeg button[data-v="${seg}"]`);
    cards[seg] = await page.waitForSelector(`#btCard-${seg}`, {timeout: 20000}).then(() => true, () => false);
  }
  check(Object.values(cards).every(Boolean) && await page.$('#btCard-news [data-btrun="news"]'),
    `backtest: every strategy has its backtest card (${Object.entries(cards).filter(([, v]) => v).map(([k]) => k).join(', ')})`);
  await page.click('#scSeg button[data-v="retest"]');
  await page.click('#btCard-retest [data-btrun="retest"]');
  const rtBt = await page.waitForFunction(() => /Split in two|No finished trades/.test((document.querySelector('#btCard-retest') || {}).textContent || '') &&
    document.querySelector('#btCard-retest table'), null, {timeout: 180000, polling: 1000}).then(() => true, () => false);
  check(rtBt && /All/.test(await page.textContent('#btCard-retest table')) && /Buys|no trades/.test(await page.textContent('#btCard-retest table')),
    'backtest: Retest ✓ replays its sessions and shows trades, win %, average R and PF, with its groups');
  await shot('28e-retest-backtest');
  await page.click('#scSeg button[data-v="best"]');
  const bestRec = await page.waitForFunction(() => /track record/.test((document.querySelector('#btCard-best') || {}).textContent || '') &&
    document.querySelector('#btCard-best table'), null, {timeout: 20000, polling: 500}).then(() => true, () => false);
  check(bestRec && !(await page.$('#btCard-best [data-btrun]')), "backtest: ★ Best shows the record of the trades it gave (nothing to replay)");
  await page.click('#scSeg button[data-v="retest"]');
  await page.click('#scSeg button[data-v="intraday"]');

  // Check a stock: the scanner's rules on any stock, right away
  await page.fill('#scSym', 'sbin');
  await page.click('#scGo');
  const lkOk = await page.waitForSelector('#scOut .lk', {timeout: 20000}).then(() => true, () => false);
  check(lkOk && /Entry\s*[\d,.]+\s*SL\s*[\d,.]+\s*Exit\s*[\d,.]+/.test(await page.textContent('#scOut .lk-plan')),
    'screener: checking a stock gives entry, stop-loss and exit');
  check((await page.textContent('#scOut')).includes('Intraday') && (await page.textContent('#scOut')).includes('Swing'),
    'screener: the check covers intraday and swing');
  await shot('30-screener-check');
  const lkSl = await page.$eval('#scOut .lk-plan', e => JSON.parse(e.dataset.lk).sl);
  await page.click('#scOut .lk-trade');
  await page.waitForSelector('#tkSl');
  check(await page.inputValue('#tkSl') === String(lkSl) && (await page.textContent('#sheetBody h2')).includes('SBIN'),
    "screener: Trade opens the stock's ticket with the stop-loss filled in");
  const oddsWait = () => page.waitForFunction(() => /Target first [\d.]+%/.test(document.querySelector('#tkOdds').textContent),
    null, {timeout: 20000}).then(() => true, () => false);
  let oddsOk = await oddsWait();
  if (!oddsOk && /already past/.test(await page.textContent('#tkOdds'))) {   // the pretend price ran past the plan: widen it
    const ltp = parseFloat((await page.textContent('#tkLtp')).replace(/,/g, ''));
    await page.fill('#tkSl', (ltp * 0.98).toFixed(2)); await page.fill('#tkTgt', (ltp * 1.03).toFixed(2));
    await page.click('#tkOdds [data-odds]');
    oddsOk = await oddsWait();
  }
  check(oddsOk && await page.$$eval('#tkOdds .odds-fan polyline', p => p.length) > 10,
    `ticket: odds check, target or stop first over 10,000 replays (${(await page.textContent('#tkOdds .odds-nums').catch(() => '')).replace(/\s+/g, ' ').trim()})`);
  const odTxt = await page.textContent('#tkOdds');
  check(/after costs/.test(odTxt) && await page.$$eval('#tkOdds .odds-tg tr', r => r.length) >= 4 && /\(yours\)/.test(odTxt),
    'ticket: odds after costs, and the same replays with other targets (1R, 1.5R, 2R, 3R)');
  const useBtn = await page.$('#tkOdds [data-otgt]');
  if (useBtn) {
    const want = await useBtn.getAttribute('data-otgt');
    await useBtn.click();
    const used = await page.waitForFunction(w => document.querySelector('#tkTgt').value === w && /Target first/.test(document.querySelector('#tkOdds').textContent), want, {timeout: 20000}).then(() => true, () => false);
    check(used, 'ticket: Use puts that target in the ticket and checks the odds again');
  }
  await shot('30b-odds');
  await page.click('.sh-close');
  await page.fill('#scSym', 'NOTASTOCK');
  await page.click('#scGo');
  await page.waitForSelector('#scOut .badbox');
  check((await page.textContent('#scOut')).includes("isn't an NSE stock"), 'screener: an unknown name gets a clear message');

  // the stream lies: the app notices within about 20 seconds and goes back to asking every second
  await page.click('#tabs button[data-tab="watch"]');
  await fetch(MOCK + '/mock/feed', {method: 'POST', body: JSON.stringify({bad_prices: true})});
  const fellBack = await page.waitForFunction(() => api('/api/status').then(s => s.feed_mode === 'polling' && /didn't match/.test(s.feed_note)),
    null, {timeout: 60000, polling: 2000}).then(() => true, () => false);
  check(fellBack, "prices: a stream that disagrees with Dhan's quotes is dropped");
  await fetch(MOCK + '/mock/feed', {method: 'POST', body: JSON.stringify({bad_prices: false})});
  const k0 = await page.$eval('#wl .item[data-key]', e => e.dataset.key);
  const p0 = await page.evaluate(k => S.quotes[k] && S.quotes[k].ltp, k0);
  const moving = await page.waitForFunction(([k, v]) => S.quotes[k] && S.quotes[k].ltp !== v, [k0, p0], {timeout: 15000}).then(() => true, () => false);
  check(moving, 'prices: still moving after the fallback (asked every second)');

  // a tapped phone alert opens that trade's card: a fresh start from the link, and the app already open (service worker message)
  await page.goto(BASE + '/#news/RELIANCE');
  const newsCard = await page.waitForSelector('#scBody .nw[data-sym="RELIANCE"].focus', {timeout: 30000}).then(() => true, () => false);
  check(newsCard, 'alert tap: a news alert opens the News list on that stock, highlighted');
  const kdSym = await page.evaluate(() => api('/api/klbday').then(v => ((v.rows || [])[0] || {}).sym));
  await page.goto(BASE + '/#klbday/' + kdSym);
  const kdCard = await page.waitForSelector(`#scBody .kd-row[data-sym="${kdSym}"].focus`, {timeout: 30000}).then(() => true, () => false);
  check(kdSym && kdCard, `alert tap: a KLB Day alert opens KLB Day on that stock, highlighted (${kdSym})`);
  const rt = await page.evaluate(() => api('/api/retest').then(v => (v.rows || [])[0]));
  if (rt) {
    await page.evaluate(sym => route('#retest/' + sym), rt.sym);
    const rtCard = await page.waitForSelector(`#scBody .sc-row[data-sym="${rt.sym}"].focus`, {timeout: 30000}).then(() => true, () => false);
    check(rtCard, `alert tap: a retest alert opens the Retest list on that stock (${rt.sym}), highlighted`);
  }
  const mp = await page.evaluate(() => api('/api/screener').then(v => ((v.intraday || {}).rows || [])[0]));
  if (mp) {
    let sym = mp.sym, mCard = false;
    for (let i = 0; i < 2 && !mCard; i++) {        // the demo scanner can change its picks between the two reads: once more from the screen
      await page.evaluate(x => route('#intraday/' + x), sym);
      mCard = await page.waitForSelector(`#scBody .sc-row[data-sym="${sym}"].focus`, {timeout: 30000}).then(() => true, () => false);
      if (!mCard) sym = await page.evaluate(() => ((S.sc && S.sc.intraday && S.sc.intraday.rows) || [{}])[0].sym || '');
    }
    check(mCard, `alert tap: a Meridian pick alert opens the Intraday list on that stock (${sym}), highlighted`);
  }
  const pk = await page.evaluate(() => api('/api/push'));
  check(pk.kinds && pk.kinds.meridian && pk.settings.kinds.includes('meridian'), 'alerts: Meridian intraday picks have their own switch, on by default');
  const ord = await page.evaluate(() => api('/api/orders').then(v => (v.orders || [])[0]));
  if (ord) {
    await page.evaluate(id => route('#orders/' + id), ord.orderId);
    const oCard = await page.waitForSelector(`#orders [data-ord="${ord.orderId}"].focus`, {timeout: 20000}).then(() => true, () => false);
    check(oCard, 'alert tap: an order alert opens Orders on that order, highlighted');
  }

  // automatic Dhan login (PIN + TOTP): a wrong PIN is refused; the right one logs in; when Dhan then rejects the
  // token the desk logs in again by itself, with nothing to paste
  await page.click('#tabs button[data-tab="account"]');
  await page.waitForSelector('#autoBox', {timeout: 15000});
  check((await page.textContent('#autoState')).includes('Off'), 'auto login: off until set up');
  await page.evaluate(() => document.querySelectorAll('.toast').forEach(t => t.remove()));
  await page.fill('#auPin', '9999'); await page.fill('#auKey', 'JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP'); await page.click('#auSave');
  const auBad = await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => /didn.t log in/.test(t.textContent)), null, {timeout: 45000}).then(() => true, () => false);
  check(auBad, 'auto login: a wrong PIN is refused and nothing is saved');
  if (!auBad) { await shot('fail-auto-login'); console.log('toasts:', await page.$$eval('.toast', ts => ts.map(t => t.textContent).join(' | '))); }
  check(!(await page.evaluate(() => api('/api/status'))).auto_login, 'auto login: still off after the wrong PIN');
  await page.evaluate(() => document.querySelectorAll('.toast').forEach(t => t.remove()));
  await page.fill('#auPin', '1234'); await page.click('#auSave');
  const auOk = await page.waitForFunction(() => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Automatic login on')), null, {timeout: 45000}).then(() => true, () => false);
  check(auOk, 'auto login: the right PIN and setup key log in to Dhan');
  const st1 = await page.evaluate(() => api('/api/status'));
  check(st1.auto_login && !JSON.stringify(st1).includes('1234') && !JSON.stringify(st1).includes('JBSWY3DP'), 'auto login: on, and the PIN and key are never sent back to the app');
  await shot('30-auto-login');
  const errsBefore = errors.length;
  await fetch(MOCK + '/mock/reject', {method: 'POST', body: '{}'});
  let healed = false;
  for (let i = 0; i < 90 && !healed; i++) {
    await page.waitForTimeout(1000);
    const st = await page.evaluate(() => api('/api/status'));
    healed = /automatically .*token rejected/.test(st.token_note || '') && st.connected;
  }
  check(healed, 'auto login: when Dhan rejects the token, the desk logs in again by itself');
  for (let i = errors.length - 1; i >= errsBefore; i--) if (/502/.test(errors[i])) errors.splice(i, 1);   // Dhan said no until the new login
  const fundsOk = await page.evaluate(() => api('/api/funds').then(() => true, () => false));
  check(fundsOk, 'auto login: the new token works (funds read from Dhan)');

  // desktop layout
  const desk = await browser.newPage({viewport: {width: 1280, height: 800}});
  await desk.goto(BASE);
  await desk.waitForSelector('#wl .item');
  await desk.click('#wlTabs button[data-mk="gainers"]');
  await desk.waitForSelector('#mkList .item[data-key]', {timeout: 30000});
  if (SHOTS) await desk.screenshot({path: `${SHOTS}/13-desktop-watch.png`});
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  check(!overflow, 'no sideways scrolling on the phone');

  check(errors.length === 0, 'no JavaScript errors' + (errors.length ? ': ' + errors.join(' | ') : ''));
  await browser.close();
  console.log(failures ? `${failures} check(s) failed` : 'All checks passed');
  process.exit(failures ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
