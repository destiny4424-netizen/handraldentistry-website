'use strict';
/* Handral Trading Desk: the app in the browser. Talks only to its own server (/api/...), which talks to Dhan. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

function pref(k, d) { try { const v = localStorage.getItem('mt-' + k); return v === null ? d : v === '1'; } catch (e) { return d; } }
function setPref(k, v) { try { localStorage.setItem('mt-' + k, v ? '1' : '0'); } catch (e) { /* private mode */ } }
function savedView() { try { return localStorage.getItem('mt-view') || 'wl'; } catch (e) { return 'wl'; } }
function setView(v) { try { localStorage.setItem('mt-view', v); } catch (e) { /* private mode */ } }
const S = {miniAll: pref('miniAll', false), view: savedView(), trail: {}, chainAll: pref('chainAll', false), liq: {}, wlGood: pref('wlGood', true), mkGood: pref('mkGood', true), status: null, tab: 'watch', wl: [], wlIdx: 0, info: {}, quotes: {}, editWl: false, sheetKey: null,
  orderFilter: 'open', insDays: 90, chainUl: 'NIFTY', chainExp: '', posKeys: [], lastOrders: [], ticket: null};

async function api(path, body, method) {
  if (lockShown) throw new Error('Locked');             // nothing is asked of the server until the PIN is entered
  const opt = {headers: {'X-Requested-With': 'meridian-trade'}};
  const pt = pinToken();
  if (pt) opt.headers['X-Pin-Token'] = pt;
  if (body !== undefined) { opt.method = method || 'POST'; opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  if (r.status === 401) { location.reload(); throw new Error('Signed out'); }
  if (r.status === 423) { showLock(); throw new Error('Locked'); }
  let j = {};
  try { j = await r.json(); } catch (e) { j = {error: 'The server answered oddly (' + r.status + ')'}; }
  if (!r.ok) { const e = new Error(j.error || ('Error ' + r.status)); e.data = j; e.status = r.status; throw e; }
  return j;
}

// ---- PIN lock --------------------------------------------------------------------------------------------
const LOCK_AFTER_MIN = 5;                                   // background longer than this: ask for the PIN again
function pinToken() {
  try { const t = JSON.parse(sessionStorage.getItem('mt-pin') || 'null'); return t && t.exp * 1000 > Date.now() ? t.token : ''; }
  catch (e) { return ''; }
}
function savePinToken(token, exp) { try { sessionStorage.setItem('mt-pin', JSON.stringify({token, exp})); } catch (e) { /* private mode */ } }
function dropPinToken() { try { sessionStorage.removeItem('mt-pin'); } catch (e) { /* ignore */ } }
let lockShown = false;
function showLock() {
  if (lockShown) return;
  lockShown = true;
  const el = document.createElement('div');
  el.id = 'lock';
  el.innerHTML = `<div class="lock-box"><div class="brand big"><img class="logo" src="/icon.svg" alt=""> Handral <b>Trading Desk</b></div>
    <p class="muted">Enter your PIN</p>
    <input id="pinIn" type="password" inputmode="numeric" pattern="[0-9]*" maxlength="8" autocomplete="off">
    <button class="primary" id="pinGo">Unlock</button><p id="pinErr" class="error"></p>
    <button class="ghost sm" id="pinForgot">Forgot PIN?</button></div>`;
  document.body.appendChild(el);
  const go = async () => {
    try {
      const r = await fetch('/api/pin/unlock', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Requested-With': 'meridian-trade'},
        body: JSON.stringify({pin: $('#pinIn').value})});
      const j2 = await r.json();
      if (!r.ok) { $('#pinErr').textContent = j2.error || 'Wrong PIN'; $('#pinIn').value = ''; return; }
      savePinToken(j2.token, j2.exp);
      el.remove(); lockShown = false;
      refreshAll();
    } catch (e) { $('#pinErr').textContent = e.message; }
  };
  $('#pinGo').onclick = go;
  $('#pinIn').onkeydown = e => { if (e.key === 'Enter') go(); };
  $('#pinForgot').onclick = async () => {
    const pw = prompt('Enter the app password (the one you sign in with). It clears the PIN; set a new one under Account.');
    if (!pw) return;
    const r = await fetch('/api/pin/reset', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Requested-With': 'meridian-trade'},
      body: JSON.stringify({password: pw})});
    if (r.ok) { el.remove(); lockShown = false; refreshAll(); toast('PIN cleared. Set a new one under Account.', 'ok', 6000); }
    else $('#pinErr').textContent = (await r.json()).error || 'Wrong password';
  };
  setTimeout(() => $('#pinIn')?.focus(), 50);
}
let hiddenAt = 0;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { hiddenAt = Date.now(); return; }
  if (hiddenAt && Date.now() - hiddenAt > LOCK_AFTER_MIN * 60000 && S.pinSet) { dropPinToken(); showLock(); }
});
function refreshAll() {
  loadStatus(); loadFunds(); loadOrders(); loadPlan();
  if (S.tab === 'positions') loadPositions();
  if (S.tab === 'account') loadAccount();
  if (S.tab === 'auto') loadAuto();
  if (S.tab === 'insights') loadInsights();
}

// ---- phone notifications ---------------------------------------------------------------------------------
function isStandalone() { return window.navigator.standalone === true || matchMedia('(display-mode: standalone)').matches; }
function isIOS() { return /iPhone|iPad|iPod/.test(navigator.userAgent); }
async function swReg() {
  if (!('serviceWorker' in navigator)) return null;
  try { return await navigator.serviceWorker.register('/sw.js'); } catch (e) { return null; }
}
function keyBytes(b64) {
  const s = atob(b64.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - b64.length % 4) % 4));
  return Uint8Array.from(s, c => c.charCodeAt(0));
}
async function enablePush() {
  const info = S.pushInfo || await api('/api/push');
  if (!info.available) return toast('Notifications aren\'t available on the server yet (it installs what it needs within a few minutes).', 'bad', 7000);
  if (isIOS() && !isStandalone()) return toast('On iPhone: Share → Add to Home Screen, open the app from that icon, then turn notifications on.', 'bad', 9000);
  if (!('Notification' in window) || !('PushManager' in window)) return toast('This browser can\'t receive notifications.', 'bad');
  const perm = await Notification.requestPermission();
  if (perm !== 'granted') return toast('Notifications are blocked. Allow them in Settings → Notifications → Handral Desk.', 'bad', 8000);
  const reg = await swReg();
  if (!reg) return toast('Couldn\'t start the notification service.', 'bad');
  await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: keyBytes(info.key)});
  await api('/api/push/subscribe', {subscription: sub.toJSON(), device: (isIOS() ? 'iPhone' : navigator.platform || 'This device')});
  toast('Notifications on. A welcome alert is on its way.', 'ok', 6000);
  loadAccount();
}
async function disablePush() {
  const reg = await swReg();
  const sub = reg && await reg.pushManager.getSubscription();
  if (sub) { await api('/api/push/unsubscribe', {endpoint: sub.endpoint}); await sub.unsubscribe(); }
  toast('Notifications off on this device', 'ok');
  loadAccount();
}
async function thisDeviceSubscribed() {
  try { const reg = await swReg(); const sub = reg && await reg.pushManager.getSubscription(); return sub ? sub.endpoint : ''; }
  catch (e) { return ''; }
}

// ---- formatting --------------------------------------------------------------------------------
function inr(v, dp) {
  if (v === null || v === undefined || v === '' || isNaN(v)) return '–';
  v = Number(v);
  const d = dp ?? (Math.abs(v) >= 1000 ? 0 : 2);
  return (v < 0 ? '−' : '') + '₹' + Math.abs(v).toLocaleString('en-IN', {minimumFractionDigits: d, maximumFractionDigits: d});
}
function inrShort(v) {
  if (v === null || v === undefined || isNaN(v)) return '–';
  const a = Math.abs(v), s = v < 0 ? '−' : '';
  if (a >= 1e7) return s + '₹' + (a / 1e7).toFixed(2) + ' Cr';
  if (a >= 1e5) return s + '₹' + (a / 1e5).toFixed(2) + ' L';
  return s + '₹' + a.toLocaleString('en-IN', {maximumFractionDigits: 0});
}
function px(v) {
  if (v === null || v === undefined || v === '' || isNaN(v)) return '–';
  return Number(v).toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
}
function big(v) {
  if (v === null || v === undefined || isNaN(v)) return '–';
  v = Number(v);
  if (Math.abs(v) >= 1e7) return (v / 1e7).toFixed(2) + 'Cr';
  if (Math.abs(v) >= 1e5) return (v / 1e5).toFixed(2) + 'L';
  if (Math.abs(v) >= 1e3) return (v / 1e3).toFixed(1) + 'K';
  return String(Math.round(v));
}
const cls = v => (v > 0 ? 'up' : v < 0 ? 'down' : '');
const signed = (v, f = px) => (v > 0 ? '+' : '') + f(v);

function toast(msg, kind, ms = 3500) {
  const t = document.createElement('div');
  t.className = 'toast ' + (kind || '');
  t.textContent = msg;
  const box = $('#toasts');
  while (box.children.length >= 2) box.firstChild.remove();
  box.appendChild(t);
  setTimeout(() => t.remove(), ms);
}

function kindTag(it) {
  if (!it) return '';
  const k = it.kind;
  const t = k === 'EQUITY' ? it.exch : k === 'INDEX' ? 'INDEX' : k.startsWith('FUT') ? 'FUT' : it.opt;
  const exp = it.expiry ? ' ' + new Date(it.expiry + 'T00:00').toLocaleDateString('en-IN', {day: 'numeric', month: 'short'}) : '';
  return `<span class="tag">${esc(t)}${esc(exp)}</span>` + (k !== 'EQUITY' && k !== 'INDEX' && it.exch !== 'NSE' ? `<span class="tag">${esc(it.exch)}</span>` : '');
}
function shortName(it) {
  if (!it) return '';
  if (it.kind === 'EQUITY' || it.kind === 'INDEX') return it.sym;
  if (it.opt) return `${it.ul} ${Number(it.strike).toLocaleString('en-IN')} ${it.opt}`;
  return `${it.ul} FUT`;
}

// ---- status & header -----------------------------------------------------------------------------
async function loadStatus() {
  try {
    const s = await api('/api/status');
    S.status = s;
    const ver = s.version + '|' + (s.build || '');              // the version and a fingerprint of the screen files
    if (!S.version) S.version = ver;
    else if (ver !== S.version) {                              // the server was updated: load the new screens
      if ($('#sheet').classList.contains('hidden') && !lockShown) location.reload();
      else S.reloadPending = true;
    }
    $('#demo').classList.toggle('hidden', !s.demo);
    $('#brokerTag').classList.toggle('hidden', s.broker !== 'zerodha');
    $('#tabs button[data-tab="screener"]').classList.toggle('hidden', s.screener === false);
    $('#conn').className = 'dot ' + (s.connected && !s.feed_error ? 'ok' : s.connected ? 'warn' : 'bad');
    $('#conn').title = s.connected ? `Dhan ${s.client}` + (s.feed_error ? ' · ' + s.feed_error : '') : 'Dhan not connected';
    const b = $('#banner');
    let msg = '';
    if (!s.connected) msg = s.broker === 'zerodha' ? (s.token_note || 'Not logged in to Zerodha. Open Account → Zerodha login and tap Log in with Zerodha (once each morning).')
      : 'Dhan isn\'t connected yet. Open Account → Dhan login and paste your Client ID and access token.';
    else if (s.token_note && /expired|failed|ended/i.test(s.token_note)) msg = s.token_note;
    else if (s.feed_error) msg = s.feed_error;
    else if (s.inst_error) msg = s.inst_error;
    b.textContent = msg;
    b.classList.toggle('hidden', !msg);
    const same = JSON.stringify((S.wl[0] || {}).keys || []) === JSON.stringify(((s.watchlists || [])[0] || {}).keys || []);
    if (!S.wl.length || (!same && !S.editWl && Date.now() - (S.wlSavedAt || 0) > 8000)) {           // stocks you trade are added on the server: show them
      S.wl = s.watchlists || []; renderWlTabs(); if (S.tab === 'watch') renderWl();
    }
  } catch (e) { $('#conn').className = 'dot bad'; }
}
async function loadFunds() {
  try {
    const f = await api('/api/funds');
    $('#funds').textContent = inrShort(f.availabelBalance ?? f.availableBalance);
    S.funds = f;
  } catch (e) { $('#funds').textContent = ''; }
}

// ---- tabs ------------------------------------------------------------------------------------------
function showTab(t) {
  S.tab = t;
  const nav = ['insights', 'auto'].includes(t) ? 'account' : t;      // Insights and Auto open from the Account tab
  $$('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === nav));
  $$('.tab').forEach(s => s.classList.toggle('on', s.id === 'tab-' + t));
  if (t === 'orders') loadOrders();
  if (t === 'watch') loadPlan();
  if (t === 'positions') loadPositions();
  if (t === 'insights') loadInsights();
  if (t === 'account') loadAccount();
  if (t === 'auto') loadAuto();
  if (t === 'quick') loadQuick();
  if (t === 'screener') loadScreener();
  if (t === 'watch') loadMarket();
  window.scrollTo(0, 0);
}
$('#account').addEventListener('click', e => { if (e.target.closest('#accJournal')) openJournal(); });
$('#tabs').onclick = e => { const b = e.target.closest('button'); if (b) showTab(b.dataset.tab); };
document.addEventListener('click', e => { const g = e.target.closest('[data-go]'); if (g) showTab(g.dataset.go); });

// ---- quotes ----------------------------------------------------------------------------------------
function visibleKeys() {
  const keys = new Set();
  if (S.tab === 'watch') (S.wl[S.wlIdx]?.keys || []).forEach(k => keys.add(k));
  if (S.tab === 'positions' || S.tab === 'account') S.posKeys.forEach(k => keys.add(k));
  if (S.sheetKey) keys.add(S.sheetKey);
  if (S.sheetKey && S.mini?.key === S.sheetKey) (S.mini.shown || []).forEach(k => keys.add(k));   // option chain prices, live
  if (S.ticket?.key) keys.add(S.ticket.key);
  if (S.tab === 'quick' && S.qk?.key) keys.add(S.qk.key);
  if (S.tab === 'screener' && S.scSeg === 'best') (S.bestList || []).forEach(x => { if (x.key) keys.add(x.key); if (x.opt?.key) keys.add(x.opt.key); });
  if (S.tab === 'screener' && S.scSeg === 'news') (S.nwList || []).slice(0, 30).forEach(x => { if (x.key) keys.add(x.key); if (x.plan?.opt?.key) keys.add(x.plan.opt.key); });
  if (S.tab === 'screener' && S.scSeg === 'klbday') (S.kdList || []).forEach(x => { if (x.key) keys.add(x.key); if (x.opt?.key) keys.add(x.opt.key); });
  if (S.tab === 'screener' && S.scSeg === 'open') (S.obList || []).forEach(x => { if (x.key) keys.add(x.key); if (x.opt?.key) keys.add(x.opt.key); });
  if (S.tab === 'screener' && S.scSeg === 'index') (S.ixList || []).forEach(x => { if (x.key) keys.add(x.key); if (x.opt?.key) keys.add(x.opt.key); });
  return [...keys];
}
let quoteBusy = false;
async function pollQuotes() {
  const keys = visibleKeys();
  if (!keys.length || quoteBusy || document.hidden) return;
  quoteBusy = true;
  try {
    const need = keys.filter(k => !S.info[k]);
    const r = await api('/api/quotes?keys=' + encodeURIComponent(keys.join(',')) + (need.length ? '&info=1' : '') + (S.tab === 'watch' ? '&liq=1' : ''));
    Object.assign(S.info, r.info || {});
    if (r.liq && Object.keys(r.liq).length) {
      const changed = Object.keys(r.liq).some(k => (S.liq[k] || {}).good !== r.liq[k].good);
      Object.assign(S.liq, r.liq);
      if (changed && S.tab === 'watch') renderWl();
    }
    for (const [k, q] of Object.entries(r.quotes || {})) {
      const old = S.quotes[k];
      if (q) { q._dir = old && old.ltp !== q.ltp ? (q.ltp > old.ltp ? 'up' : 'down') : ''; q._rt = Date.now(); S.quotes[k] = q; }
    }
    if (need.length && S.tab === 'watch') renderWl();
    updateQuotes();
  } catch (e) { /* next tick */ }
  quoteBusy = false;
}
function updateQuotes() {
  $$('[data-q]').forEach(el => {
    const q = S.quotes[el.dataset.q];
    if (!q) return;
    const f = el.dataset.f || 'ltp';
    if (f === 'ltp') {
      el.textContent = px(q.ltp);
      if (q._dir) { el.classList.remove('flash-up', 'flash-down'); void el.offsetWidth; el.classList.add('flash-' + q._dir); }
    } else if (f === 'chg') {
      el.textContent = `${signed(q.chg)} (${signed(q.pct, v => Number(v).toFixed(2))}%)`;
      el.className = 'chg ' + cls(q.chg);
    }
  });
  if (S.sheetKey) updateSheetQuote();
  if (S.ticket) updateTicketQuote();
  if (S.tab === 'positions') updateLiveBoxes();
  if (S.mini) updateMiniChain();
}
// The option chain's prices from the live feed (every second), between the slower chain refreshes.
function liveOpt(k) {
  const q = S.quotes[k];
  return q && q.ltp && q._rt && Date.now() - q._rt < 10000 ? q : null;
}
function updateMiniChain() {
  $$('[data-mq]').forEach(el => {
    const q = liveOpt(el.dataset.mq); if (!q) return;
    const t = '₹' + px(q.ltp);
    if (el.textContent !== t) {
      el.textContent = t;
      if (q._dir) { el.classList.remove('flash-up', 'flash-down'); void el.offsetWidth; el.classList.add('flash-' + q._dir); }
    }
    const c = el.nextElementSibling;
    if (c && q.prev) { c.textContent = signed(q.pct, v => Number(v).toFixed(1)) + '%'; c.className = 'sm ' + cls(q.pct); }
  });
}

// ---- watchlists ----------------------------------------------------------------------------------
const MK_LISTS = [['gainers', 'Top gainers'], ['losers', 'Top losers'], ['breakouts', '15-min breakouts'], ['volume', 'Volume shockers'],
  ['highs', '52-week high'], ['lows', '52-week low'], ['buildup', 'OI build-up'], ['sectors', 'Sectors']];
function showView() {
  const mk = S.view !== 'wl';
  $('#wlView').classList.toggle('hidden', mk);
  $('#mkView').classList.toggle('hidden', !mk);
  $('#wlEdit').classList.toggle('hidden', mk);
}
function renderWlTabs() {
  const el = $('#wlTabs');
  const onWl = S.view === 'wl';
  S.wlIdx = 0;                                         // one list of stocks; the index cards above show the indices
  el.innerHTML = (onWl ? '' : '<button data-i="0">← My stocks</button><span class="chip-sep"></span>') +
    MK_LISTS.map(([k, l]) => `<button data-mk="${k}" class="mkchip ${S.view === k ? 'on' : ''}">${l}</button>`).join('');
  showView();
  $('#wlFilter').classList.toggle('on', S.wlGood);
  $('#wlFilter').textContent = (S.wlGood ? '✓ ' : '') + 'F&O · good volume';
  el.onclick = e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.mk) {
      S.view = S.mk = b.dataset.mk; setView(S.view);
      renderWlTabs(); renderMarket(); loadMarket(); return;
    }
    S.wlIdx = 0;
    S.view = 'wl'; setView('wl');
    renderWlTabs(); renderWl(); pollQuotes();
  };
}
function renderWl() {
  const w = S.wl[S.wlIdx];
  const el = $('#wl');
  const emptyList = !w || !w.keys.length;
  $('#wlEmpty').classList.toggle('hidden', !emptyList);
  if (emptyList) { el.innerHTML = ''; $('#wlHidden').innerHTML = ''; return; }
  const shown = S.wlGood ? w.keys.filter(k => !S.liq[k] || S.liq[k].good) : w.keys;
  const hidden = w.keys.length - shown.length;
  $('#wlHidden').innerHTML = hidden ? `${hidden} hidden: not F&amp;O, or low volume today. <button class="ghost sm" id="wlShowAll">Show all</button>` : '';
  if ($('#wlShowAll')) $('#wlShowAll').onclick = () => { S.wlGood = false; setPref('wlGood', false); renderWlTabs(); renderWl(); };
  el.innerHTML = shown.map(k => {
    const it = S.info[k], q = S.quotes[k], lq = S.liq[k] || {};
    const lqTags = lq.exempt ? '' : (lq.fno ? '<span class="tag fno">F&amp;O</span>' : '') +
      (lq.rvol ? `<span class="tag">${lq.rvol}× vol</span>` : '') + (lq.good === false ? '<span class="tag low">low vol</span>' : '');
    return `<div class="item" data-key="${esc(k)}">
      <div class="grow"><div class="name">${esc(shortName(it) || k)} ${kindTag(it)}${lqTags}</div>
      <div class="sub">${esc(it ? (it.kind === 'EQUITY' ? it.co || it.name : it.kind === 'INDEX' ? (it.exch + ' index') : it.name) : '')}</div></div>
      <div class="right"><div class="ltp" data-q="${esc(k)}">${q ? px(q.ltp) : '…'}</div>
      <div class="chg ${q ? cls(q.chg) : ''}" data-q="${esc(k)}" data-f="chg">${q ? `${signed(q.chg)} (${signed(q.pct, v => Number(v).toFixed(2))}%)` : ''}</div></div>
      ${S.editWl ? `<button class="x" data-rm="${esc(k)}" title="Remove">✕</button>` : ''}</div>`;
  }).join('');
}
$('#wl').onclick = wlClick;
function wlClick(e) {
  const rm = e.target.closest('[data-rm]');
  if (rm) { e.stopPropagation(); const w = S.wl[S.wlIdx]; w.keys = w.keys.filter(k => k !== rm.dataset.rm); saveWl(); renderWl(); return; }
  const it = e.target.closest('.item'); if (it) openInstrument(it.dataset.key);
}
$('#wlFilter').onclick = () => { S.wlGood = !S.wlGood; setPref('wlGood', S.wlGood); renderWlTabs(); renderWl(); };
$('#wlEdit').onclick = () => { S.editWl = !S.editWl; $('#wlEdit').textContent = S.editWl ? 'Done' : 'Edit'; renderWlTabs(); renderWl(); };
async function saveWl() {
  S.wlSavedAt = Date.now();
  try { await api('/api/watchlists', {watchlists: S.wl}); } catch (e) { toast(e.message, 'bad'); }
}
function inWl(k) { return (S.wl[S.wlIdx]?.keys || []).includes(k); }
function toggleWl(k) {
  const w = S.wl[S.wlIdx]; if (!w) return;
  if (w.keys.includes(k)) w.keys = w.keys.filter(x => x !== k); else w.keys.push(k);
  saveWl(); renderWl(); pollQuotes();
}

// ---- search -------------------------------------------------------------------------------------------
let searchT = 0;
$('#q').oninput = () => { clearTimeout(searchT); searchT = setTimeout(doSearch, 180); };
$('#q').onkeydown = e => { if (e.key === 'Escape') { $('#q').value = ''; doSearch(); } };
async function doSearch() {
  const q = $('#q').value.trim();
  const el = $('#results');
  if (q.length < 2) { el.classList.add('hidden'); el.innerHTML = ''; return; }
  const r = await api('/api/search?q=' + encodeURIComponent(q));
  r.results.forEach(it => { S.info[it.key] = it; });
  el.innerHTML = r.results.length ? r.results.map(it => `<div class="res" data-key="${esc(it.key)}">
      <div class="grow"><div class="name">${esc(shortName(it))} ${kindTag(it)}${it.fno ? '<span class="tag fno">F&amp;O</span>' : ''}</div><div class="sub">${esc(it.name)}${it.lot > 1 ? ' · lot ' + it.lot : ''}</div></div>
      <button data-add="${esc(it.key)}" class="${inWl(it.key) ? 'in' : ''}" title="Add to watchlist">${inWl(it.key) ? '✓' : '＋'}</button></div>`).join('')
    : '<div class="res muted">Nothing found. Try the NSE symbol, or e.g. "banknifty 58000 pe".</div>';
  el.classList.remove('hidden');
}
$('#results').onclick = e => {
  const add = e.target.closest('[data-add]');
  if (add) { toggleWl(add.dataset.add); add.textContent = inWl(add.dataset.add) ? '✓' : '＋'; add.classList.toggle('in', inWl(add.dataset.add)); return; }
  const r = e.target.closest('.res[data-key]'); if (r) openInstrument(r.dataset.key);
};

// ---- sheet --------------------------------------------------------------------------------------------
function openSheet(html) {
  $('#sheetBody').innerHTML = html;
  $('#sheet').classList.remove('hidden');
  document.body.style.overflow = 'hidden';
}
function closeSheet() {
  $('#sheet').classList.add('hidden');
  document.body.style.overflow = '';
  S.sheetKey = null; S.ticket = null;
  if (S.reloadPending) setTimeout(() => location.reload(), 300);
  if (lwc) { try { lwc.remove(); } catch (e) { /* gone */ } lwc = null; }
}
$('#sheet').addEventListener('click', e => {
  if (e.target.classList.contains('sheet-bg') || e.target.closest('.sh-close')) return closeSheet();
  const ob = e.target.closest('[data-obuy]');
  if (ob) return openTicket(ob.dataset.obuy, 'BUY');
  if (e.target.closest('[data-mall]') && S.mini) { S.miniAll = !S.miniAll; setPref('miniAll', S.miniAll); return loadMiniChain(S.mini.key); }
  const me = e.target.closest('[data-mexp]');
  if (me && S.mini) { S.mini.expiry = me.dataset.mexp; loadMiniChain(S.mini.key); }
});
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#sheet').classList.contains('hidden')) closeSheet(); });

async function ensureInfo(key) {
  if (S.info[key]) return S.info[key];
  const it = await api('/api/instrument?key=' + encodeURIComponent(key));
  if (it && it.key) S.info[key] = it;
  return S.info[key];
}

async function openInstrument(key, tf0 = '5') {
  const it = await ensureInfo(key);
  if (!it) return toast('Unknown instrument', 'bad');
  S.ticket = null; S.sheetKey = key;
  const tradable = it.kind !== 'INDEX';
  const ul = (it.kind === 'INDEX' || it.kind === 'EQUITY') ? it.sym : it.ul;
  openSheet(`<div class="sh-head"><div><h2>${esc(shortName(it))} ${kindTag(it)}</h2><div class="muted small">${esc(it.name)}${it.lot > 1 ? ' · lot size ' + it.lot : ''}</div></div>
    <button class="sh-close" aria-label="Close">✕</button></div>
    <div><span class="bigprice" id="shLtp">–</span> <span id="shChg" class="chg"></span></div>
    <div class="chips tf" id="tf">${['1', '5', '15', '60', 'D'].map(t => `<button data-tf="${t}" class="${t === tf0 ? 'on' : ''}">${t === 'D' ? 'Day' : t + 'm'}</button>`).join('')}</div>
    <div class="chart" id="chart"></div>
    <div class="pa-bar"><button class="ghost sm" id="paAdd">🔔 Price alert</button><span class="muted small" id="paHint"></span></div>
    <div id="paForm" class="pa-form hidden"></div>
    <div id="paList"></div>
    <div id="klb"></div>
    <div id="miniChain"></div>
    ${it.kind === 'EQUITY' ? '<div class="section-title">News &amp; events</div><div id="shNews"></div>' : ''}
    <div class="ord-actions" style="margin-top:12px"><button id="shWl">${inWl(key) ? '✓ In watchlist' : '＋ Watchlist'}</button></div>
    ${tradable ? `<div class="bs"><button class="b-buy" id="shBuy">BUY</button><button class="b-sell" id="shSell">SELL</button></div>` : ''}`);
  updateSheetQuote();
  $('#shWl').onclick = () => { toggleWl(key); $('#shWl').textContent = inWl(key) ? '✓ In watchlist' : '＋ Watchlist'; };
  if (tradable) { $('#shBuy').onclick = () => openTicket(key, 'BUY'); $('#shSell').onclick = () => openTicket(key, 'SELL'); }
  $('#tf').onclick = e => { const b = e.target.closest('button[data-tf]'); if (!b) return; $$('#tf button[data-tf]').forEach(x => x.classList.toggle('on', x === b)); drawChart(key, b.dataset.tf); };
  $('#tf').insertAdjacentHTML('beforeend', `<button id="klbBtn" class="klb-btn ${S.klbOn ? 'on' : ''}" title="HTF Key Level Breakout">HTF-KLB</button>`);
  $('#klbBtn').onclick = () => { S.klbOn = !S.klbOn; setPref('klb', S.klbOn); $('#klbBtn').classList.toggle('on', S.klbOn); drawChart(key, S.chartTf || '5'); };
  $('#paAdd').onclick = () => openAlertForm(key);
  loadPriceAlerts(key);
  drawChart(key, tf0);
  if (it.kind === 'EQUITY' && $('#shNews')) {               // headlines, deals and upcoming events
    const sym = it.sym, paint = () => { if (S.sheetKey === key && $('#shNews')) $('#shNews').innerHTML = newsBlock(sym); };
    paint(); loadNews([sym], paint);
  }
  pollQuotes();
  S.mini = {key, ul, expiry: it.opt ? it.expiry : ''};
  loadMiniChain(key);
  clearInterval(S.miniTimer);
  S.miniTimer = setInterval(() => { if (S.sheetKey !== key || document.hidden) { if (S.sheetKey !== key) clearInterval(S.miniTimer); return; } loadMiniChain(key); }, 5000);
}
function updateSheetQuote() {
  const q = S.quotes[S.sheetKey]; if (!q || !$('#shLtp')) return;
  $('#shLtp').textContent = px(q.ltp);
  $('#shChg').textContent = `${signed(q.chg)} (${signed(q.pct, v => Number(v).toFixed(2))}%)`;
  $('#shChg').className = 'chg ' + cls(q.chg);
}

// The underlying's options under the chart: ATM, 2 in the money and 2 out of the money, with Buy on each side.
async function loadMiniChain(key) {
  const m = S.mini; if (!m || m.key !== key || !m.ul) return;
  let r;
  if (m.busy) return;                                  // one request at a time: a slow answer mustn't pile up more
  if ($('#miniChain') && !$('#miniChain').innerHTML) $('#miniChain').innerHTML = '<div class="muted small" style="margin-top:12px">Loading options…</div>';
  m.busy = true;
  try { r = await api(`/api/chain?ul=${encodeURIComponent(m.ul)}&expiry=${encodeURIComponent(m.expiry || '')}`); }
  catch (e) { r = {error: e.message}; }
  finally { m.busy = false; }
  if (S.sheetKey !== key || !$('#miniChain')) return;
  if ((!r.rows || !r.rows.length) && $('#miniChain .mini-chain')) return;   // keep the last prices on a hiccup
  if (!r.rows || !r.rows.length) {
    $('#miniChain').innerHTML = r.error && /No options found/.test(r.error) ? '' :
      `<div class="muted small" style="margin-top:12px">Options couldn't load: ${esc(r.error || 'no strikes')}. Trying again…</div>`;
    return;
  }
  m.expiry = r.expiry;
  const spot = r.spot;
  const atm = spot ? r.rows.reduce((a, x) => (a === null || Math.abs(x.strike - spot) < Math.abs(a - spot) ? x.strike : a), null) : null;
  const i = atm === null ? Math.floor(r.rows.length / 2) : r.rows.findIndex(x => x.strike === atm);
  const rows = S.miniAll ? r.rows : r.rows.slice(Math.max(0, i - 2), i + 3);
  m.shown = rows.flatMap(x => [x.CE?.key, x.PE?.key]).filter(Boolean);
  rows.forEach(x => ['CE', 'PE'].forEach(t => { const o = x[t], q = o && o.key && liveOpt(o.key); if (q) { o.ltp = q.ltp; if (q.prev) o.prev = q.prev; } }));
  const chg = o => o && o.ltp && o.prev ? (o.ltp - o.prev) / o.prev * 100 : null;
  const side = (o, kind) => o && o.key ? `<td class="mc-b"><button class="mbuy" data-obuy="${esc(o.key)}">Buy</button></td>
      <td class="mc-p ${kind}"><b data-mq="${esc(o.key)}">₹${px(o.ltp)}</b><div class="sm ${cls(chg(o))}">${chg(o) === null ? '' : signed(chg(o), v => v.toFixed(1)) + '%'}</div></td>` : `<td class="mc-b"></td><td class="mc-p"></td>`;
  const putSide = o => o && o.key ? `<td class="mc-p pe"><b data-mq="${esc(o.key)}">₹${px(o.ltp)}</b><div class="sm ${cls(chg(o))}">${chg(o) === null ? '' : signed(chg(o), v => v.toFixed(1)) + '%'}</div></td>
      <td class="mc-b"><button class="mbuy" data-obuy="${esc(o.key)}">Buy</button></td>` : `<td class="mc-p"></td><td class="mc-b"></td>`;
  const exps = (r.expiries || []).slice(0, 3);
  const sb = $('#sheetBody'), keep = sb ? sb.scrollTop : 0;
  $('#miniChain').innerHTML = `<div class="mc-head"><span class="section-title" style="margin:0">Options</span>
      <button class="ghost sm ${S.miniAll ? '' : 'on-green'}" data-mall="1">${S.miniAll ? 'All strikes' : 'ATM ±2'}</button>
      <div class="chips scroll">${exps.map(x => `<button data-mexp="${x}" class="${x === r.expiry ? 'on' : ''}">${new Date(x + 'T00:00').toLocaleDateString('en-IN', {day: 'numeric', month: 'short'})}</button>`).join('')}</div></div>
    <table class="mini-chain"><thead><tr><th colspan="2">CALL</th><th>Strike</th><th colspan="2">PUT</th></tr></thead><tbody>
    ${rows.map(x => `<tr class="${spot && x.strike < spot ? 'itm-ce' : ''} ${spot && x.strike > spot ? 'itm-pe' : ''} ${x.strike === atm ? 'atm' : ''}">
      ${side(x.CE, 'ce')}<td class="mc-k">${Number(x.strike).toLocaleString('en-IN')}${x.strike === atm ? '<div class="sm">ATM</div>' : ''}</td>${putSide(x.PE)}</tr>`).join('')}
    </tbody></table>
    <div class="muted small" style="margin-top:6px">Lot ${r.lot} · spot ₹${px(spot)} · shaded = in the money${r.source === 'quotes' ? ' · prices from each option\'s own quote' : ''}</div>`;
  if (sb && sb.scrollTop !== keep) sb.scrollTop = keep;
}

// ---- chart --------------------------------------------------------------------------------------------
let lwc = null;
const IST_SHIFT = 19800;                                    // the chart shows times as UTC: shift them to IST
async function drawChart(key, tf) {
  const box = $('#chart'); if (!box) return;
  S.chartTf = tf;
  if ($('#klb')) $('#klb').innerHTML = '';
  if (lwc) { try { lwc.remove(); } catch (e) { /* gone */ } lwc = null; }
  box.innerHTML = '<div class="muted small" style="padding:12px">Loading chart…</div>';
  let r;
  try { r = await api(`/api/chart?key=${encodeURIComponent(key)}&tf=${tf}`); } catch (e) { r = {error: e.message}; }
  if (S.sheetKey !== key || !$('#chart')) return;
  if (r.error || !r.rows || !r.rows.length) { box.innerHTML = `<div class="muted small" style="padding:12px">${esc(r.error || 'No candles for this period.')}</div>`; return; }
  box.innerHTML = '';
  if (!window.LightweightCharts) { box.innerHTML = '<div class="muted small" style="padding:12px">Chart library didn\'t load.</div>'; return; }
  const L = window.LightweightCharts;
  lwc = L.createChart(box, {
    width: box.clientWidth, height: box.clientHeight,
    layout: {background: {type: 'solid', color: css('--card')}, textColor: css('--muted'), fontSize: 11},
    grid: {vertLines: {color: css('--line')}, horzLines: {color: css('--line')}},
    rightPriceScale: {borderColor: css('--line')},
    timeScale: {borderColor: css('--line'), timeVisible: tf !== 'D', secondsVisible: false, rightOffset: 4},
    crosshair: {mode: 0},
    localization: {priceFormatter: v => Number(v).toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2})},
  });
  const up = css('--up'), dn = css('--down');
  const candles = lwc.addCandlestickSeries({upColor: up, downColor: dn, borderVisible: false, wickUpColor: up, wickDownColor: dn});
  const vol = lwc.addHistogramSeries({priceFormat: {type: 'volume'}, priceScaleId: '', lastValueVisible: false, priceLineVisible: false});
  vol.priceScale().applyOptions({scaleMargins: {top: 0.82, bottom: 0}});
  S.chartCandles = candles; S.paLines = [];
  lwc.subscribeClick(p => {                                 // while the alert box is open, a tap on the chart picks the price
    if (!p || !p.point || !$('#paPrice') || $('#paForm').classList.contains('hidden')) return;
    const v = candles.coordinateToPrice(p.point.y);
    if (v === null || !(v > 0)) return;
    $('#paPrice').value = roundTick(v, key);
    paDirNote(key);
  });
  const t = x => tf === 'D' ? new Date((x[0] + IST_SHIFT) * 1000).toISOString().slice(0, 10) : x[0] + IST_SHIFT;
  const seen = new Set(), rows = r.rows.filter(x => { const k2 = t(x); if (seen.has(k2)) return false; seen.add(k2); return true; });
  candles.setData(rows.map(x => ({time: t(x), open: x[1], high: x[2], low: x[3], close: x[4]})));
  vol.setData(rows.map(x => ({time: t(x), value: x[5] || 0, color: x[4] >= x[1] ? css('--upbg') : css('--downbg')})));
  if (S.klbOn && window.HTFKLB) {
    try { drawKLB(key, tf, rows, t, candles); } catch (e) { if ($('#klb')) $('#klb').innerHTML = `<div class="badbox">HTF-KLB: ${esc(e.message)}</div>`; }
  }
  lwc.timeScale().setVisibleLogicalRange({from: Math.max(0, rows.length - (tf === 'D' ? 120 : 90)), to: rows.length + 3});
  new ResizeObserver(() => { if (lwc && $('#chart')) lwc.applyOptions({width: $('#chart').clientWidth}); }).observe(box);
  const last = rows[rows.length - 1];
  S.chartLast = {key, px: last[4]};
  drawAlertLines(key);
  if (!S.quotes[key] && $('#shLtp')) {                      // no live quote (e.g. after the close): show the last price
    $('#shLtp').textContent = px(last[4]);
    $('#shChg').textContent = 'last traded price';
    $('#shChg').className = 'chg muted';
  }
}


// ---- price alerts on the chart: a phone notification when the price gets there (pricealert.py) ----------------
function roundTick(v, key) {
  const tick = (S.info[key] && +S.info[key].tick) || 0.05;
  return (Math.round(v / tick) * tick).toFixed(2);
}
function nowPx(key) {
  const q = S.quotes[key];
  return q && q.ltp ? +q.ltp : (S.chartLast && S.chartLast.key === key ? +S.chartLast.px : 0);
}
function paDirNote(key) {
  const v = parseFloat($('#paPrice') && $('#paPrice').value), p = nowPx(key), el = $('#paDir'); if (!el) return;
  el.textContent = !(v > 0) || !p ? '' : v > p ? `Alerts you when the price rises to ₹${px(v)} (now ₹${px(p)}).`
    : v < p ? `Alerts you when the price falls to ₹${px(v)} (now ₹${px(p)}).` : 'That is the price now: pick a price above or below it.';
}
function openAlertForm(key) {
  const f = $('#paForm'); if (!f) return;
  if (!f.classList.contains('hidden')) { f.classList.add('hidden'); $('#paHint').textContent = ''; return; }
  const p = nowPx(key);
  f.innerHTML = `<div class="field"><label>Alert price (₹)</label><input id="paPrice" inputmode="decimal" value="${p ? roundTick(p, key) : ''}"></div>
    <div class="field"><label>Note (optional)</label><input id="paNote" maxlength="120" placeholder="e.g. breakout above resistance"></div>
    <div class="muted small" id="paDir"></div>
    <div class="ord-actions"><button id="paSet" class="primary">Set alert</button><button class="ghost" id="paCancel">Cancel</button></div>`;
  f.classList.remove('hidden');
  $('#paHint').textContent = 'Tap the chart at a price to pick it';
  paDirNote(key);
  $('#paPrice').oninput = () => paDirNote(key);
  $('#paCancel').onclick = () => { f.classList.add('hidden'); $('#paHint').textContent = ''; };
  $('#paSet').onclick = async () => {
    try {
      const r = await api('/api/price-alerts/add', {key, price: parseFloat($('#paPrice').value), note: $('#paNote').value, ltp: nowPx(key)});
      f.classList.add('hidden'); $('#paHint').textContent = '';
      toast(`Alert set at ₹${px(r.alert.price)}`, 'ok');
      if (!r.push_on) toast('Notifications are off on every phone: turn them on in Account → Notifications to get this alert.', 'bad', 7000);
      else if (!r.kind_on) toast('Price alerts are switched off in Account → Notifications.', 'bad', 7000);
      loadPriceAlerts(key);
    } catch (e) { toast(e.message, 'bad', 6000); }
  };
}
async function loadPriceAlerts(key) {
  let r;
  try { r = await api('/api/price-alerts?key=' + encodeURIComponent(key)); } catch (e) { return; }
  if (S.sheetKey !== key) return;
  S.paItems = {key, items: r.alerts || []};
  drawAlertLines(key);
  const box = $('#paList'); if (!box) return;
  box.innerHTML = S.paItems.items.length ? `<div class="pa-list">${S.paItems.items.map(alertRow).join('')}</div>` : '';
  bindAlertRows(box, () => loadPriceAlerts(key));
}
function alertRow(a) {
  const sent = a.sent_at ? `sent ${new Date(a.sent_at * 1000).toLocaleString('en-IN', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'})} at ₹${px(a.sent_px)}` : 'waiting';
  return `<div class="pa-item ${a.sent_at ? 'sent' : ''}" data-pa="${esc(a.id)}"><span>🔔 ${a.dir === 'above' ? '≥' : '≤'} <b>₹${px(a.price)}</b>
    <span class="muted small">${esc(sent)}${a.note ? ' · ' + esc(a.note) : ''}</span></span><button class="ghost sm" data-pa-del="${esc(a.id)}" aria-label="Remove alert">✕</button></div>`;
}
function bindAlertRows(box, after) {
  box.querySelectorAll('[data-pa-del]').forEach(b => { b.onclick = async () => {
    try { await api('/api/price-alerts/remove', {id: b.dataset.paDel}); toast('Alert removed', 'ok'); after(); } catch (e) { toast(e.message, 'bad'); }
  }; });
}
function drawAlertLines(key) {
  const c = S.chartCandles; if (!c || !lwc || !S.paItems || S.paItems.key !== key) return;
  (S.paLines || []).forEach(l => { try { c.removePriceLine(l); } catch (e) { /* chart redrawn */ } });
  S.paLines = S.paItems.items.filter(a => !a.sent_at).map(a => c.createPriceLine({price: a.price, color: '#f59e0b', lineWidth: 1, lineStyle: 2,
    axisLabelVisible: true, title: '🔔 Alert'}));
}
async function renderAllAlerts() {
  const box = $('#paAll'); if (!box) return;
  let r;
  try { r = await api('/api/price-alerts'); } catch (e) { return; }
  if (!box.isConnected) return;
  const items = r.alerts || [];
  box.innerHTML = items.length ? items.map(a => alertRow(a).replace('<span>🔔', `<span><a href="#chart/${encodeURIComponent(a.key)}">${esc(a.name)}</a> 🔔`)).join('')
    : '<div class="muted small">None yet. Open any chart and tap 🔔 Price alert.</div>';
  bindAlertRows(box, renderAllAlerts);
}

// ---- HTF Key Level Breakout (the owner's Pine Script indicator, static/htfklb.js) ----------------------------
S.klbOn = pref('klb', true);
const KLB_FIELDS = [['htf', 'Higher timeframe', 'sel'], ['useLong', 'Longs (break of HTF high)', 'bool'], ['useShort', 'Shorts (break of HTF low)', 'bool'],
  ['bufATR', 'Break buffer (× ATR)'], ['dispMult', 'Breakout body (× ATR)'], ['useRetest', 'Wait for a retest', 'bool'], ['retestBars', 'Bars to wait for retest'],
  ['stopATR', 'Stop (× ATR)'], ['minStopATR', 'Refuse stops tighter than (× ATR)'], ['tgtATRMult', 'Target = HTF ATR × this'],
  ['rrMin', 'Only R:R ≥'], ['rrMax', '…and R:R ≤ (0 = no cap)'], ['trailR', 'Trail behind peak (R, 0 = off)'], ['maxHold', 'Max bars in trade'],
  ['cooldown', 'Cooldown after exit (bars)'], ['feePct', 'Fee per side (% of value)']];
function klbOpts() {
  let o = {};
  try { o = JSON.parse(localStorage.getItem('mt-klb-opts') || '{}') || {}; } catch (e) { o = {}; }
  return Object.assign({}, HTFKLB.DEFAULTS, o);
}
function drawKLB(key, tf, rows, tfn, candles) {
  const tfMin = tf === 'D' ? 1440 : +tf, nowS = Date.now() / 1000;
  const closed = rows.filter(x => x[0] + tfMin * 60 <= nowS);          // like the script's alerts: closed candles only
  const bars = closed.map(x => ({t: x[0], o: x[1], h: x[2], l: x[3], c: x[4]}));
  const o = klbOpts(), res = HTFKLB.compute(bars, tfMin, o);
  const up = css('--up'), dn = css('--down');
  const line = (vals, color, on) => {
    const s = lwc.addLineSeries({color, lineWidth: 1, lineType: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false});
    s.setData(closed.map((x, i) => (on && vals[i] !== null ? {time: tfn(x), value: vals[i]} : {time: tfn(x)})));
  };
  line(res.htfHigh, '#22c55e', o.useLong);
  line(res.htfLow, '#ef4444', o.useShort);
  const mk = [];
  for (const tr of res.trades) {
    mk.push({time: tfn(closed[tr.i]), position: tr.dir > 0 ? 'belowBar' : 'aboveBar', color: tr.dir > 0 ? up : dn,
      shape: tr.dir > 0 ? 'arrowUp' : 'arrowDown', text: `${tr.dir > 0 ? 'LONG' : 'SHORT'} 1:${tr.rr.toFixed(1)}`});
    if (tr.exitI !== undefined) mk.push({time: tfn(closed[tr.exitI]), position: tr.dir > 0 ? 'aboveBar' : 'belowBar', color: tr.r > 0 ? up : dn,
      shape: 'circle', text: `${{TARGET: 'TP', STOPPED: 'SL', TRAILED: 'Trail', 'TIMED OUT': 'Time'}[tr.status]} ${tr.r > 0 ? '+' : ''}${tr.r.toFixed(1)}R`});
  }
  mk.sort((a, b) => (a.time > b.time ? 1 : a.time < b.time ? -1 : 0));
  candles.setMarkers(mk);
  const op = res.open;
  if (op) {
    candles.createPriceLine({price: op.entry, color: '#b2b5be', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'Entry'});
    candles.createPriceLine({price: op.stop, color: dn, lineWidth: 1, lineStyle: 0, axisLabelVisible: true, title: 'SL'});
    candles.createPriceLine({price: op.tgt, color: up, lineWidth: 1, lineStyle: 0, axisLabelVisible: true, title: 'TP'});
  }
  const st = res.stats, n = st.wins + st.losses, htfName = {'15': '15m', '60': '1h', '240': '4h', D: 'Day', W: 'Week'}[res.htf] || res.htf;
  const it = S.info[key] || {};
  const box = $('#klb'); if (!box) return;
  box.innerHTML = `<div class="klb">
    ${res.htfOK ? '' : `<div class="badbox">⚠ HTF must be higher than the chart's timeframe (${htfName} on a ${tf === 'D' ? 'Day' : tf + 'm'} chart).</div>`}
    <div class="klb-tbl"><span>Position <b class="${op ? (op.dir > 0 ? 'up' : 'down') : 'muted'}">${op ? (op.dir > 0 ? 'LONG' : 'SHORT') : '—'}</b></span>
      <span>Entry <b>${op ? px(op.entry) : '—'}</b></span><span>SL <b class="down">${op ? px(op.stop) : '—'}</b></span><span>TP <b class="up">${op ? px(op.tgt) : '—'}</b></span>
      ${op && it.kind && it.kind !== 'INDEX' ? '<button class="ghost sm" id="klbTrade">Trade</button>' : ''}<button class="ghost sm" id="klbSet" title="Settings">⚙</button></div>
    <div class="muted small">HTF-KLB · key levels from the previous ${htfName} candle · this chart: ${n} trade${n === 1 ? '' : 's'}${n ? ` · ${st.wins} won, ${st.losses} lost · net <b class="${cls(st.sumR)}">${st.sumR > 0 ? '+' : ''}${st.sumR.toFixed(1)}R</b> after fees` : ''}${st.skipped ? ` · ${st.skipped} skipped (R:R outside ${o.rrMin}–${o.rrMax || '∞'} or stop too tight)` : ''}${st.htfBars < 16 ? ` · <span class="warn">only ${st.htfBars} ${htfName} candles on this chart: the target needs 14+ for the ${htfName} ATR</span>` : ''}</div>
    <div id="klbForm" class="klb-form hidden">${KLB_FIELDS.map(([k, label, kind]) => kind === 'bool'
      ? `<label class="toggle"><input type="checkbox" data-ko="${k}" ${o[k] ? 'checked' : ''}> ${label}</label>`
      : kind === 'sel' ? `<div class="field"><label>${label}</label><select data-ko="${k}">${[['auto', `Auto (${HTFKLB.htfFor(tfMin, 'auto') === 'D' ? 'Day' : htfName})`], ['15', '15m'], ['60', '1h'], ['240', '4h'], ['D', 'Day'], ['W', 'Week']]
          .map(([v, l]) => `<option value="${v}" ${String(o[k]) === v ? 'selected' : ''}>${l}</option>`).join('')}</select></div>`
      : `<div class="field"><label>${label}</label><input data-ko="${k}" inputmode="decimal" value="${o[k]}"></div>`).join('')}
      <div class="ord-actions"><button id="klbApply">Apply</button><button class="ghost" id="klbReset">Script defaults</button></div></div></div>`;
  $('#klbSet').onclick = () => $('#klbForm').classList.toggle('hidden');
  const save = v => {
    try { localStorage.setItem('mt-klb-opts', JSON.stringify(v)); } catch (e) { /* private mode */ }
    api('/api/klb/settings', v).then(() => { S.klbScan = null; }).catch(e => toast(e.message, 'bad'));
    drawChart(key, tf);
  };
  $('#klbApply').onclick = () => {
    const v = {};
    $$('#klbForm [data-ko]').forEach(el => { const k = el.dataset.ko; v[k] = el.type === 'checkbox' ? el.checked : el.tagName === 'SELECT' ? el.value : (parseFloat(el.value) || 0); });
    save(v);
  };
  $('#klbReset').onclick = () => save({});
  if ($('#klbTrade')) $('#klbTrade').onclick = () => openTicket(key, op.dir > 0 ? 'BUY' : 'SELL', {sl: String(+op.stop.toFixed(2)), target: String(+op.tgt.toFixed(2)), bt: 'klb',
    note: `HTF-KLB ${op.dir > 0 ? 'long' : 'short'} from ₹${px(op.entry)} · SL ₹${px(op.stop)} · TP ₹${px(op.tgt)} (R:R 1:${op.rr.toFixed(1)})`});
}

// ---- order ticket ---------------------------------------------------------------------------------------
async function openTicket(key, side, preset = {}) {
  const it = await ensureInfo(key);
  if (!it) return;
  S.sheetKey = null;
  const eq = it.seg === 'NSE_EQ' || it.seg === 'BSE_EQ';
  const lot = eq ? 1 : it.lot;
  const q = S.quotes[key];
  S.ticket = {key, it, side, eq, lot, product: preset.product || 'INTRADAY', type: preset.type || 'LIMIT',
    lots: preset.qty ? Math.max(1, Math.round(preset.qty / lot)) : 1, price: preset.price ?? (q ? q.ltp : ''), trigger: '',
    superOn: false, target: preset.target ?? '', sl: preset.sl ?? '', trail: '', validity: 'DAY', amo: false, slice: false, exit: !!preset.exit,
    priceTouched: !!preset.price, note: preset.note || '', bt: preset.bt || '', grp: preset.grp || ''};
  renderTicket();
  pollQuotes();
  if (preset.note && preset.sl && preset.target) checkOdds();   // a screener plan: show its odds straight away
}
async function loadTicketRules(t) {
  let lv;
  try { lv = await api('/api/rules/levels?key=' + encodeURIComponent(t.key)); } catch (e) { return; }
  if (S.ticket !== t || !lv.cfg || !lv.cfg.on) return;
  readTicket();
  t.rules = lv;
  t.superOn = true;
  if (!['LIMIT', 'MARKET'].includes(t.type)) t.type = 'LIMIT';
  t.confirm = lv.cfg.confirm_default;
  const near = (lv.levels || []).filter(x => x.near);
  t.level = near.length ? near[0].id : '';
  renderTicket();
}
function rulesBox(t) {
  const lv = t.rules, c = lv.cfg;
  if (lv.error) return `<div class="box rules"><b>Rules mode</b><div class="badbox">${esc(lv.error)}</div></div>`;
  const near = (lv.levels || []).filter(x => x.near);
  const maxRisk = c.capital * c.risk_pct / 100;
  return `<div class="box rules"><div class="rtitle">Rules mode</div>
    <div class="rstep"><b>① Level</b> <span class="muted small">on ${esc(lv.under)}${lv.on_underlying ? ' (the underlying)' : ''} · ${px(lv.ltp)} · near = within ${px(lv.tol)}</span></div>
    <div class="chips lvl" id="tkLevels">${(lv.levels || []).slice(0, 8).map(x => `<button data-lv="${esc(x.id)}" class="${x.id === t.level ? 'on' : ''}" ${x.near ? '' : 'disabled'} title="${esc(x.detail || x.name)}">
      ${esc(x.name)} <b>${px(x.price)}</b> <span class="small">${x.dist_pct > 0 ? '+' : ''}${x.dist_pct}%</span></button>`).join('')}</div>
    ${near.length ? '' : '<div class="badbox">No level near the price: no trade. Wait for price to come to one of these.</div>'}
    <label class="toggle"><input type="checkbox" id="tkConfirm" ${t.confirm ? 'checked' : ''}> <span><b>② Wait for the reaction:</b> send only after a 15-minute candle touches the level and closes back beyond it</span></label>
    <div class="rstep"><b>③ Risk first:</b> <span id="tkRisk" class="small">set your stop-loss below; the size is worked out from it (max ₹${Math.round(maxRisk).toLocaleString('en-IN')} at risk)</span></div>
  </div>`;
}
function renderTicket() {
  const t = S.ticket, it = t.it;
  const products = t.eq ? [['INTRADAY', 'Intraday'], ['CNC', 'Delivery'], ['MTF', 'MTF']] : [['INTRADAY', 'Intraday'], ['MARGIN', 'Carry (NRML)']];
  const types = [['LIMIT', 'Limit'], ['MARKET', 'Market']];
  openSheet(`<div class="ticket">
    <div class="sh-head"><div><h2>${esc(shortName(it))} ${kindTag(it)}</h2>
      <div class="muted small"><span id="tkLtp">${px(S.quotes[t.key]?.ltp)}</span> · ${esc(it.name)}</div></div>
      <button class="sh-close" aria-label="Close">✕</button></div>
    ${t.exit ? '<div class="okbox">Closing your position. Check the quantity and price, then review.</div>' : ''}
    ${t.note ? `<div class="okbox sc-note">${esc(t.note)}</div>` : ''}
    <div id="tkOdds" class="odds">${oddsHtml(t)}</div>
    <div class="side"><button data-side="BUY" class="buy ${t.side === 'BUY' ? 'on' : ''}">BUY</button><button data-side="SELL" class="sell ${t.side === 'SELL' ? 'on' : ''}">SELL</button></div>
    <div class="seg" id="tkProd">${products.map(([v, l]) => `<button data-v="${v}" class="${t.product === v ? 'on' : ''}">${l}</button>`).join('')}</div>
    <div class="seg" id="tkType">${types.map(([v, l]) => `<button data-v="${v}" class="${t.type === v ? 'on' : ''}">${l}</button>`).join('')}</div>
    <div class="fields">
      <div class="field"><label>${t.lot > 1 || it.seg === 'MCX_COMM' ? 'Lots' : 'Quantity'}</label>
        <div class="stepper"><button data-step="-1">−</button><input id="tkLots" inputmode="numeric" value="${t.lots}"><button data-step="1">＋</button></div>
        <div class="hint" id="tkQtyHint"></div></div>
      <div class="field" id="fPrice"><label>Price</label><input id="tkPrice" inputmode="decimal" value="${t.price === '' ? '' : px(t.price).replace(/,/g, '')}">
        <div class="hint">Tick ₹${it.tick}</div></div>
      <div class="field" id="fTrig"><label>Trigger price</label><input id="tkTrig" inputmode="decimal" value="${t.trigger}"></div>
    </div>
    <div id="superBox" class="fields ${t.exit ? 'hidden' : ''}">
      <div class="field"><label>Stop-loss price (optional)</label><input id="tkSl" inputmode="decimal" value="${t.sl}" placeholder="none"></div>
      <div class="field"><label>Target price (optional)</label><input id="tkTgt" inputmode="decimal" value="${t.target}" placeholder="none"></div>
    </div>
    ${t.exit ? '' : '<div class="muted small tk-plain">Sent as a plain order (no super order). Once it fills, the stop-loss goes in as its own order, and the target as a limit order; when one fills, the desk cancels the other. Move the stop either way from Positions.</div>'}
    <details class="box"><summary class="muted">More options</summary>
      <label class="toggle"><input type="checkbox" id="tkIoc" ${t.validity === 'IOC' ? 'checked' : ''}> IOC (fill now or cancel)</label>
      <label class="toggle"><input type="checkbox" id="tkAmo" ${t.amo ? 'checked' : ''}> After-market order (AMO)</label>
      ${!t.eq ? `<label class="toggle"><input type="checkbox" id="tkSlice" ${t.slice ? 'checked' : ''}> Split into exchange-size pieces (for very large quantities)</label>` : ''}
      <label class="toggle"><input type="checkbox" id="tkRevPref" ${pref('review', false) ? 'checked' : ''}> Show a review screen before sending</label>
    </details>
    <div id="tkMsg"></div>
    <button class="go ${t.side === 'BUY' ? 'b-buy' : 'b-sell'}" id="tkReview" style="width:100%;margin-top:6px">${pref('review', false) ? `Review ${t.side === 'BUY' ? 'buy' : 'sell'} order` : `${t.side} now`}</button>
  </div>`);
  syncTicketFields();
  const body = $('#sheetBody');
  body.querySelector('.side').onclick = e => { const b = e.target.closest('button'); if (!b) return; readTicket(); t.side = b.dataset.side; renderTicket(); };
  $('#tkProd').onclick = e => { const b = e.target.closest('button'); if (!b) return; readTicket(); t.product = b.dataset.v; renderTicket(); };
  $('#tkType').onclick = e => { const b = e.target.closest('button'); if (!b) return; readTicket(); t.type = b.dataset.v; renderTicket(); };
  body.querySelectorAll('[data-step]').forEach(b => b.onclick = () => { readTicket(); t.lotsTouched = true; t.lots = Math.max(1, (parseInt(t.lots) || 1) + +b.dataset.step); $('#tkLots').value = t.lots; syncTicketFields(); });
  if ($('#tkLevels')) $('#tkLevels').onclick = e => { const b = e.target.closest('button[data-lv]'); if (!b || b.disabled) return; readTicket(); t.level = b.dataset.lv; renderTicket(); };
  if ($('#tkConfirm')) $('#tkConfirm').onchange = () => { t.confirm = $('#tkConfirm').checked; };
  ['tkLots', 'tkPrice', 'tkTrig', 'tkTgt', 'tkSl'].forEach(id => { const el = $('#' + id); if (el) el.oninput = () => { if (id === 'tkPrice') t.priceTouched = true; if (id === 'tkLots') t.lotsTouched = true; readTicket(); syncTicketFields(); }; });
  $('#tkRevPref').onchange = () => { setPref('review', $('#tkRevPref').checked); readTicket(); renderTicket(); };
  $('#tkOdds').onclick = e => {
    const u = e.target.closest('[data-otgt]');
    if (u) { const f = $('#tkTgt'); if (f) f.value = u.dataset.otgt; S.ticket.target = u.dataset.otgt; return checkOdds(); }   // use that target
    if (e.target.closest('[data-odds]')) checkOdds();
  };
  $('#tkReview').onclick = () => (pref('review', false) ? reviewOrder() : sendNow());
}
// One tap: straight to Dhan. The server still runs every check (loss limit, rules, size, double tap); only an
// order above the order-size limit comes back to the review screen for an "I'm sure".
async function sendNow() {
  readTicket();
  const t = S.ticket, btn = $('#tkReview');
  btn.disabled = true; btn.textContent = 'Sending…';
  const cid = 'mt' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  try {
    const r = await api('/api/order', ticketBody({cid}));
    if (r.armed) { closeSheet(); toast(r.message, 'ok', 8000); showTab('orders'); return; }
    const o = (r.orders || [])[0] || {};
    closeSheet();
    toast(`${t.side === 'BUY' ? 'Bought' : 'Sold'}: ${r.sym} · ${o.orderStatus || 'sent'}${o.orderId ? ' · #' + o.orderId : ''}`, 'ok', 6000);
    setTimeout(() => { loadOrders(); loadPositions(); loadFunds(); }, 600);
    if (S.tab !== 'orders' && S.tab !== 'positions') showTab('orders');
  } catch (e) {
    btn.disabled = false; btn.textContent = `${t.side} now`;
    if (e.data && e.data.needs_big_ok) return reviewOrder();
    $('#tkMsg').innerHTML = ((e.data && e.data.problems) || [e.message]).map(p => `<div class="badbox">${esc(p)}</div>`).join('');
  }
}
// ---- odds check: the rest of the session replayed 10,000 times from this stock's own 15-minute candles ----------
async function checkOdds() {
  const t = S.ticket; if (!t) return;
  readTicket();
  const entry = (t.type === 'MARKET' ? 0 : parseFloat(t.price)) || S.quotes[t.key]?.ltp || parseFloat(t.price) || 0;
  const sl = parseFloat(t.sl) || 0, tgt = parseFloat(t.target) || 0;
  if (!sl || !tgt) { t.odds = {error: 'Fill in a stop-loss and a target first'}; return showOdds(t); }
  t.odds = {loading: true}; showOdds(t);
  let r;
  try {
    r = await api(`/api/odds?key=${encodeURIComponent(t.key)}&side=${t.side}&entry=${entry}&sl=${sl}&tgt=${tgt}${t.bt ? `&bt=${t.bt}&grp=${encodeURIComponent(t.grp || '')}` : ''}`);
  } catch (e) { r = {error: e.message || 'Could not check'}; }
  if (S.ticket !== t) return;
  t.odds = r; showOdds(t);
}
function showOdds(t) { const el = $('#tkOdds'); if (el && S.ticket === t) el.innerHTML = oddsHtml(t); }
function oddsFan(o) {
  const W = 320, H = 110, all = o.fan.flat().concat([o.sl, o.tgt]), lo = Math.min(...all), hi = Math.max(...all);
  const x = i => 4 + (W - 8) * i / Math.max(1, o.candles), y = v => 4 + (H - 8) * (hi - v) / ((hi - lo) || 1);
  const buy = o.side === 'BUY';
  const paths = o.fan.map(p => {
    const end = p[p.length - 1], won = buy ? end >= o.tgt : end <= o.tgt, lost = buy ? end <= o.sl : end >= o.sl;
    return `<polyline class="${won ? 'up' : lost ? 'down' : 'flat'}" points="${p.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')}"/>`;
  }).join('');
  const line = (v, c, l) => `<line class="${c}" x1="0" x2="${W}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}"/><text x="${W - 2}" y="${(y(v) - 2).toFixed(1)}" text-anchor="end">${l} ${px(v)}</text>`;
  return `<svg class="odds-fan" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${paths}${line(o.tgt, 'tg', 'Target')}${line(o.entry, 'en', 'Entry')}${line(o.sl, 'st', 'Stop')}</svg>`;
}
function oddsHtml(t) {
  const o = t.odds;
  if (!o) return `<button class="ghost sm" data-odds>🎲 Odds: target or stop first?</button>`;
  if (o.loading) return `<div class="muted small">🎲 Replaying the rest of the session 10,000 times…</div>`;
  if (o.error) return `<div class="small"><span class="muted">🎲 ${esc(o.error)}</span> <button class="ghost sm" data-odds>Try again</button></div>`;
  const need = Math.round(100 / (1 + o.rr)), mins = m => m >= 60 ? `${Math.floor(m / 60)}h ${m % 60 ? (m % 60) + 'm' : ''}` : `${m}m`;
  const good = o.target > need;
  return `<div class="odds-head"><b>🎲 Odds</b> <span class="muted small">${o.n.toLocaleString('en-IN')} replays from ${esc(o.from)}${o.today ? '' : ' (next session)'}</span>
      <button class="ghost sm" data-odds title="Check again with the stop-loss and target as they are now">↻</button></div>
    <div class="odds-bar"><span class="up" style="width:${o.target}%"></span><span class="flat" style="width:${o.open}%"></span><span class="down" style="width:${o.stop}%"></span></div>
    <div class="odds-nums"><span>Target first <b class="up">${o.target}%</b></span><span>Stop first <b class="down">${o.stop}%</b></span><span>Neither by 3:15 <b>${o.open}%</b></span></div>
    ${o.grade ? oddsGrade(o) : `<div class="small">At 1:${o.rr} a trade pays off if the target comes first more than <b>${need}%</b> of the time: <b class="${good ? 'up' : 'down'}">${good ? 'yes' : 'no'}</b></div>`}
    <div class="small muted">${o.avg_net !== undefined ? `Average <b class="${o.avg_net > 0 ? 'up' : 'down'}">${sgn(o.avg_net)}R a trade after costs</b> (${sgn(o.avg_r)}R before, costs ${o.cost_r}R)` : `Average ${sgn(o.avg_r)}R a trade`}${o.median_min ? ` · target usually in ${mins(o.median_min)}` : ''}${o.stop_close ? ` · stop only on a ${o.step}-min close (average loss ${o.loss_r}R)` : ''}${o.open_r !== null && o.open_r !== undefined ? ` · the ${o.open}% that reach neither end at ${sgn(o.open_r)}R on average at 3:15` : ''}</div>
    ${oddsRecord(o)}${oddsTargets(o)}
    <details class="odds-more"><summary class="muted small">See ${o.fan.length} of the replays · how it works</summary>
      ${oddsFan(o)}
      <div class="muted small">Simulation, not a prediction: ${o.step || 15}-minute candles drawn at random from this stock's last ${o.days} sessions at the same time of day${o.vol !== 1 ? `, scaled to today's swings (×${o.vol})` : ''}. ${o.stop_close ? 'The stop counts only when a candle closes past it (out at that close).' : 'A candle touching both counts as the stop.'} Good from ${GRADE_EDGE.good} points above break-even with +0.15R a trade; avoid below ${GRADE_EDGE.ok} points above it.</div></details>`;
}
const GRADE_EDGE = {good: 10, ok: 3};
const sgn = v => `${v > 0 ? '+' : ''}${v}`;
function oddsTargets(o) {                                  // the same replays with other targets: which pays best
  const T = o.targets || []; if (T.length < 2) return '';
  const best = T.find(x => x.best), mine = T.find(x => x.mine) || {};
  const W = {good: ['✅', 'up'], ok: ['⚠️', 'warn-t'], avoid: ['⛔', 'down']};
  const say = !best ? '' : best.avg_net <= 0 ? '<span class="down">No target makes this trade pay on these replays: skip it, or wait for a better entry.</span>'
    : best.mine ? '<span class="up">Your target is the best of these.</span>'
    : `<span class="warn-t">A target at ${best.r}R (₹${px(best.price)}) pays better: ${sgn(best.avg_net)}R a trade vs ${sgn(mine.avg_net)}R.</span>`;
  return `<div class="odds-tg small"><div><b>Other targets</b> (same replays, same stop) · ${say}</div>
    <table><tr><th>Target</th><th>Price</th><th>First</th><th>After costs</th><th></th></tr>${T.map(x => `<tr class="${x.mine ? 'og-mine' : ''}${x.best && x.avg_net > 0 ? ' og-best' : ''}">
      <td>${x.r}R${x.mine ? ' (yours)' : ''}</td><td>${px(x.price)}</td><td>${x.target}%</td><td class="${x.avg_net > 0 ? 'up' : 'down'}">${sgn(x.avg_net)}R</td>
      <td>${W[x.grade] ? W[x.grade][0] : ''} ${x.mine ? '' : `<button class="ghost sm" data-otgt="${x.price}">Use</button>`}</td></tr>`).join('')}</table></div>`;
}
function oddsRecord(o) {                                   // what this kind of setup did in its own backtest
  const r = o.record;
  if (o.record === undefined) return '';
  if (!r) return '<div class="small muted odds-rec">📊 No backtest of this setup yet: run it on its tab to see its real record here.</div>';
  const bad = r.n >= 20 && r.avg_r <= 0, good = r.n >= 20 && r.avg_r > 0.1;
  return `<div class="small odds-rec">📊 <b>Real record</b> (${esc(r.of)} backtest${r.name !== 'All' ? `, ${esc(r.name)}` : ''}): ${r.n} trades · ${r.tgt_pct ?? '–'}% hit the target · ${r.win_pct ?? '–'}% won · <b class="${r.avg_r > 0 ? 'up' : 'down'}">${sgn(r.avg_r)}R a trade</b>${r.pf ? ` · PF ${r.pf}` : ''}
    ${bad ? '<div class="down">This setup has lost money in its backtest: the replays above don\'t know that. Skip or trade small.</div>' : good ? '<div class="up">It has made money in its backtest.</div>' : r.n < 20 ? '<div class="muted">Too few trades to go by yet.</div>' : ''}</div>`;
}
function oddsGrade(o) {                                     // how good the target-first % is for this risk:reward
  const g = o.grade, W = {good: ['✅', 'Good to trade', 'up'], ok: ['⚠️', 'OK, trade smaller', 'warn-t'], avoid: ['⛔', 'Avoid', 'down']}[g.word];
  return `<div class="odds-grade og-${g.word}"><b class="${W[2]}">${W[0]} ${W[1]}</b> <span class="small">${esc(g.why)}</span>
    <div class="og-scale small"><span class="down">avoid below ${g.avoid_below}%</span><span class="warn-t">ok ${g.avoid_below}–${g.good_from}%</span><span class="up">good from ${g.good_from}%</span>
      <span class="muted">· break-even ${g.need}% at 1:${o.rr}</span></div></div>`;
}
function readTicket() {
  const t = S.ticket; if (!t || !$('#tkLots')) return;
  t.lots = parseInt($('#tkLots').value) || 0;
  t.price = $('#tkPrice').value; t.trigger = $('#tkTrig').value;
  t.target = $('#tkTgt')?.value || ''; t.sl = $('#tkSl')?.value || ''; 
  t.validity = $('#tkIoc')?.checked ? 'IOC' : 'DAY'; t.amo = !!$('#tkAmo')?.checked; t.slice = !!$('#tkSlice')?.checked;
}
function syncTicketFields() {
  const t = S.ticket;
  $('#fPrice').classList.toggle('hidden', t.type === 'MARKET' || t.type === 'STOP_LOSS_MARKET');
  $('#fTrig').classList.toggle('hidden', !(t.type === 'STOP_LOSS' || t.type === 'STOP_LOSS_MARKET'));
  const p = parseFloat(t.price) || S.quotes[t.key]?.ltp || 0;
  if (t.rules && t.rules.cfg && $('#tkRisk')) {
    const c = t.rules.cfg, sl = parseFloat(t.sl) || 0, entry = t.type === 'MARKET' ? (S.quotes[t.key]?.ltp || p) : p;
    const maxRisk = c.capital * c.risk_pct / 100;
    if (sl && entry && Math.abs(entry - sl) > 0) {
      const mult = t.it.mult || 1;
      const maxLots = Math.floor(Math.floor(maxRisk / (Math.abs(entry - sl) * mult)) / t.lot);
      t.maxLots = maxLots;
      // Fill in the size from the stop until you type your own; never overwrite what you typed (the server checks it).
      if (!t.lotsTouched) { t.lots = Math.max(1, maxLots); $('#tkLots').value = t.lots; }
      const lots = parseInt(t.lots) || 0, risk = lots * t.lot * Math.abs(entry - sl) * mult;
      const closest = roundTo(entry - Math.sign(entry - sl) * maxRisk / (t.lot * mult), t.it.tick || 0.05);
      $('#tkRisk').innerHTML = maxLots < 1 ? `<span class="down">Even ${t.lot > 1 ? '1 lot' : '1 share'} risks ${inr(t.lot * Math.abs(entry - sl) * mult)}, more than ₹${Math.round(maxRisk).toLocaleString('en-IN')} with this stop. A stop at ₹${px(closest)} or closer fits, or skip.</span>` :
        lots > maxLots ? `<span class="down">risk <b>${inr(risk)}</b> is above your ₹${Math.round(maxRisk).toLocaleString('en-IN')}: at most ${maxLots} lot${maxLots > 1 ? 's' : ''} (${(maxLots * t.lot).toLocaleString('en-IN')}) with this stop</span>` :
        `risk <b>${inr(risk)}</b> of ₹${Math.round(maxRisk).toLocaleString('en-IN')} allowed · at most ${(maxLots * t.lot).toLocaleString('en-IN')} ${t.lot > 1 ? 'units' : 'shares'}`;
    } else {
      $('#tkRisk').textContent = `set your stop-loss below; the size is worked out from it (max ₹${Math.round(maxRisk).toLocaleString('en-IN')} at risk)`;
    }
  }
  const qty = (parseInt(t.lots) || 0) * t.lot;
  const m = t.it.seg === 'MCX_COMM' ? (t.it.mult || 0) : 1;
  $('#tkQtyHint').textContent = t.it.seg === 'MCX_COMM'
    ? (m ? `${qty} lot${qty === 1 ? '' : 's'} of ${t.it.contract} · ₹${m.toLocaleString('en-IN')} per ₹1 move · ≈ ${inrShort(qty * p * m)}` : 'Contract size unknown: use Dhan\'s app')
    : (t.lot > 1 ? `${qty.toLocaleString('en-IN')} units · ` : '') + (p ? `≈ ${inrShort(qty * p)}` : '');
}
function updateTicketQuote() {
  const t = S.ticket, q = S.quotes[t.key]; if (!q || !$('#tkLtp')) return;
  $('#tkLtp').textContent = px(q.ltp);
  if (!t.priceTouched && $('#tkPrice') && !$('#tkPrice').value) { $('#tkPrice').value = Number(q.ltp).toFixed(2); t.price = q.ltp; syncTicketFields(); }
}
function ticketBody(extra = {}) {
  const t = S.ticket;
  return Object.assign({key: t.key, side: t.side, qty: (parseInt(t.lots) || 0) * t.lot, product: t.product, type: t.type,
    price: parseFloat(t.price) || 0, trigger: parseFloat(t.trigger) || 0, validity: t.validity, amo: t.amo, slice: t.slice,
    super: !t.exit && (parseFloat(t.sl) || parseFloat(t.target)) ? {target: parseFloat(t.target) || 0, sl: parseFloat(t.sl) || 0, trail: parseFloat(t.trail) || 0} : null,
  }, extra);
}
async function reviewOrder() {
  readTicket();
  const t = S.ticket;
  const btn = $('#tkReview'); btn.disabled = true; btn.textContent = 'Checking…';
  let r;
  try { r = await api('/api/order/preview', ticketBody()); } catch (e) { btn.disabled = false; btn.textContent = 'Review order'; return toast(e.message, 'bad'); }
  btn.disabled = false; btn.textContent = `Review ${t.side === 'BUY' ? 'buy' : 'sell'} order`;
  if (r.problems && r.problems.length) { $('#tkMsg').innerHTML = r.problems.map(p => `<div class="badbox">${esc(p)}</div>`).join(''); return; }
  showConfirm(r);
}
function showConfirm(r) {
  const t = S.ticket, it = t.it;
  const qty = (parseInt(t.lots) || 0) * t.lot;
  const typeName = {LIMIT: 'Limit', MARKET: 'Market', STOP_LOSS: 'Stop-loss limit', STOP_LOSS_MARKET: 'Stop-loss market'}[t.type];
  const prodName = {INTRADAY: 'Intraday', CNC: 'Delivery', MTF: 'MTF', MARGIN: 'Carry forward (NRML)'}[t.product];
  const priceTxt = t.type === 'MARKET' ? 'Market price' : t.type === 'STOP_LOSS_MARKET' ? `Market, when ₹${px(t.trigger)} trades` :
    t.type === 'STOP_LOSS' ? `₹${px(t.price)} once ₹${px(t.trigger)} trades` : `₹${px(t.price)}`;
  const m = r.margin || {};
  const live = !S.status?.demo;
  openSheet(`<div class="sh-head"><div><div class="confirm-title"><span class="pill ${t.side === 'BUY' ? 'buy' : 'sell'}">${t.side}</span> ${esc(shortName(it))}</div>
      <div class="muted small">${esc(it.name)} ${kindTag(it)}</div></div><button class="sh-close" aria-label="Close">✕</button></div>
    <div class="box">
      <div class="kv"><span>Quantity</span><b>${t.it.seg === 'MCX_COMM' ? `${qty} lot${qty === 1 ? '' : 's'} (each ${esc(t.it.contract || '?')})` :
        qty.toLocaleString('en-IN') + (t.lot > 1 ? ` (${t.lots} lot${t.lots > 1 ? 's' : ''} × ${t.lot})` : '')}</b></div>
      <div class="kv"><span>Price</span><b>${priceTxt}</b></div>
      <div class="kv"><span>Order</span><b>${typeName} · ${prodName}${t.validity === 'IOC' ? ' · IOC' : ''}${t.amo ? ' · AMO' : ''}</b></div>
      <div class="kv"><span>Order value</span><b>${inr(r.value)}</b></div>
      ${!t.exit && (parseFloat(t.sl) || parseFloat(t.target)) ? `<div class="kv"><span>Target / Stop-loss</span><b>${t.target ? '₹' + px(t.target) : '–'} / ${t.sl ? '₹' + px(t.sl) : '–'}${t.trail ? ' · trail ₹' + t.trail : ''}</b></div>` : ''}
      ${r.risk !== undefined ? `<div class="kv"><span>Money at risk to stop</span><b class="down">${inr(r.risk)}</b></div>` : ''}
      ${r.reward !== undefined ? `<div class="kv"><span>Profit at target</span><b class="up">${inr(r.reward)}${r.risk ? ` · ${(r.reward / r.risk).toFixed(1)}R` : ''}</b></div>` : ''}
      ${r.super_note ? `<div class="muted small">${esc(r.super_note)}</div>` : ''}
    </div>
    ${r.rules && r.rules.rules && r.rules.level ? `<div class="okbox">✓ Level: ${esc(r.rules.level.name)} ${px(r.rules.level.price)} · ✓ Stop-loss set · ✓ Size within ₹${Math.round(r.rules.risk_allowed).toLocaleString('en-IN')} risk
      ${t.confirm ? '<br>② It waits at the server for a 15-minute candle to react at the level, then sends at market. Expires at 3 PM.' : ''}</div>` : ''}
    <div class="box">
      <div class="kv"><span>Margin needed</span><b>${m.totalMargin !== undefined ? inr(m.totalMargin) : '–'}</b></div>
      <div class="kv"><span>Available</span><b>${m.availableBalance !== undefined ? inr(m.availableBalance) : '–'}</b></div>
      <div class="kv"><span>Charges (estimate)</span><b>${inr(r.charges, 2)}</b></div>
      ${r.day_pnl !== undefined ? `<div class="kv"><span>Today's P&amp;L so far</span><b class="${cls(r.day_pnl)}">${inr(r.day_pnl)}</b></div>` : ''}
      ${r.margin_error ? `<div class="muted small">Margin check: ${esc(r.margin_error)}</div>` : ''}
    </div>
    ${(r.warnings || []).map(w => `<div class="warnbox">⚠ ${esc(w)}</div>`).join('')}
    ${r.needs_big_ok ? `<label class="toggle"><input type="checkbox" id="bigOk"> I'm sure: this order is above my order-size limit</label>` : ''}
    ${live ? '<div class="muted small">This sends a real order to your Dhan account.</div>' : '<div class="muted small">Demo: this goes to a pretend account.</div>'}
    <div class="bs"><button class="ghost" id="cfBack" style="color:var(--text)">Edit</button>
      <button class="go ${t.side === 'BUY' ? 'b-buy' : 'b-sell'}" id="cfGo" ${r.needs_big_ok ? 'disabled' : ''}>${r.rules && r.rules.rules && t.confirm && r.opening ? 'Wait for confirmation' : `Place ${t.side} order`}</button></div>
    <div id="cfMsg"></div>`);
  if ($('#bigOk')) $('#bigOk').onchange = () => { $('#cfGo').disabled = !$('#bigOk').checked; };
  $('#cfBack').onclick = () => renderTicket();
  $('#cfGo').onclick = placeOrder;
}
async function placeOrder() {
  const go = $('#cfGo'); go.disabled = true; go.textContent = 'Sending…';
  const cid = 'mt' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  try {
    const r = await api('/api/order', ticketBody({big_ok: !!$('#bigOk')?.checked, cid}));
    if (r.armed) { closeSheet(); toast(r.message, 'ok', 8000); showTab('orders'); return; }
    const o = (r.orders || [])[0] || {};
    closeSheet();
    toast(`Order sent: ${r.sym} · ${o.orderStatus || 'sent'}${o.orderId ? ' · #' + o.orderId : ''}`, 'ok', 6000);
    setTimeout(() => { loadOrders(); loadPositions(); loadFunds(); }, 600);
    if (S.tab !== 'orders' && S.tab !== 'positions') showTab('orders');
  } catch (e) {
    go.disabled = false; go.textContent = 'Try again';
    $('#cfMsg').innerHTML = `<div class="badbox">${esc(e.message)}</div>`;
  }
}

// ---- orders ---------------------------------------------------------------------------------------------
const OPEN = ['PENDING', 'TRANSIT', 'TRIGGERED', 'PART_TRADED', 'PARTIALLY_FILLED', 'CONFIRM'];
$('#orderFilter').onclick = e => { const b = e.target.closest('button'); if (!b) return; S.orderFilter = b.dataset.f; $$('#orderFilter button').forEach(x => x.classList.toggle('on', x === b)); renderOrders(); };
async function loadArmed() {
  let r;
  try { r = await api('/api/rules'); } catch (e) { return; }
  const wait = r.armed.filter(a => a.status === 'waiting'), done = r.armed.filter(a => a.status !== 'waiting');
  $('#armed').innerHTML = wait.length || done.length ? `<div class="section-title">Waiting for confirmation (rule ②)</div><div class="list">` +
    wait.map(a => `<div class="item" style="cursor:default;align-items:flex-start"><div class="grow">
      <div class="name"><span class="pill ${a.side === 'BUY' ? 'buy' : 'sell'}">${a.side}</span> ${esc(a.name)}</div>
      <div class="sub">${a.qty.toLocaleString('en-IN')} · stop ${px(a.stop)} · at ${esc(a.level.name)} ${px(a.level.price)} on ${esc(a.under)} · since ${esc(a.at)}</div>
      ${a.note ? `<div class="sub">${esc(a.note)}</div>` : ''}
      <div class="ord-actions"><button class="danger" data-unarm="${esc(a.id)}">Cancel</button></div></div><div class="right"><span class="pill warn">WAITING</span></div></div>`).join('') +
    done.slice(-5).map(a => `<div class="item" style="cursor:default"><div class="grow"><div class="name">${esc(a.name)} <span class="tag">${esc(a.status.toUpperCase())}</span></div>
      <div class="sub">${esc(a.note || '')}</div></div></div>`).join('') + '</div>' : '';
}
$('#armed').onclick = async e => {
  const b = e.target.closest('[data-unarm]'); if (!b) return;
  try { await api('/api/rules/cancel', {id: b.dataset.unarm}); toast('Cancelled', 'ok'); } catch (er) { toast(er.message, 'bad'); }
  loadArmed();
};
async function loadOrders() {
  if (S.tab === 'orders') loadArmed();
  try { const r = await api('/api/orders'); S.lastOrders = r.orders; S.superOrders = r.super || []; renderOrders(); if (S.tab === 'orders') applyFocus('orders'); }
  catch (e) { $('#orders').innerHTML = `<div class="item muted">${esc(e.message)}</div>`; }
}
function statusPill(s) {
  const c = s === 'TRADED' ? 'ok' : s === 'REJECTED' || s === 'CANCELLED' || s === 'EXPIRED' ? 'bad' : 'warn';
  return `<span class="pill ${c}">${esc(String(s || '').replace('_', ' '))}</span>`;
}
function renderOrders() {
  const all = S.lastOrders || [];
  const sup = (S.superOrders || []).map(o => Object.assign({}, o, {_super: true}));
  const list = [...sup, ...all].filter(o => S.orderFilter === 'all' || (S.orderFilter === 'open' ? OPEN.includes(o.orderStatus) || (o._super && (o.legDetails || []).some(l => OPEN.includes(l.orderStatus))) : o.orderStatus === 'TRADED'));
  const nOpen = all.filter(o => OPEN.includes(o.orderStatus)).length;
  $('#ordersBadge').textContent = nOpen; $('#ordersBadge').classList.toggle('hidden', !nOpen);
  const el = $('#orders');
  if (!list.length) { el.innerHTML = `<div class="item muted">${S.orderFilter === 'open' ? 'No open orders.' : 'No orders today.'}</div>`; return; }
  el.innerHTML = list.map(o => {
    const open = OPEN.includes(o.orderStatus);
    const t = (o.updateTime || o.createTime || '').slice(11, 19);
    const priceTxt = o.orderType === 'MARKET' ? 'MKT' : o.orderType === 'STOP_LOSS_MARKET' ? `SL-M ${px(o.triggerPrice)}` : o.orderType === 'STOP_LOSS' ? `${px(o.price)} (trg ${px(o.triggerPrice)})` : px(o.price);
    const legs = o._super ? (o.legDetails || []).map(l => `<div class="sub">${esc(l.legName.replace('_LEG', '').replace('_', ' '))}: ${px(l.price)} ${statusPill(l.orderStatus)}
      ${OPEN.includes(l.orderStatus) ? `<button class="ghost sm" data-leg="${esc(l.legName)}" data-oid="${esc(o.orderId)}" data-lp="${l.price}">Change</button>` : ''}</div>`).join('') : '';
    return `<div class="item" data-ord="${esc(o.orderId)}" style="cursor:default;align-items:flex-start"><div class="grow">
      <div class="name"><span class="pill ${o.transactionType === 'BUY' ? 'buy' : 'sell'}">${o.transactionType}</span> ${esc(o._name || o.tradingSymbol)} ${o._super ? '<span class="tag">SUPER</span>' : ''}</div>
      <div class="sub">${(o.filledQty || 0).toLocaleString('en-IN')}/${(o.quantity || 0).toLocaleString('en-IN')} · ${esc(priceTxt)} · ${esc(o.productType)} · ${t}
        ${o.averageTradedPrice ? ' · avg ' + px(o.averageTradedPrice) : ''}</div>
      ${o.omsErrorDescription && o.orderStatus === 'REJECTED' ? `<div class="sub down">${esc(o.omsErrorDescription)}</div>` : ''}
      ${legs}
      ${open || (o._super && OPEN.includes(o.orderStatus)) ? `<div class="ord-actions">${o._super ? '' : `<button data-mod="${esc(o.orderId)}">Modify</button>`}<button class="danger" data-cancel="${esc(o.orderId)}" data-super="${o._super ? 1 : ''}">Cancel</button></div>` : ''}
    </div><div class="right">${statusPill(o.orderStatus)}</div></div>`;
  }).join('');
}
$('#orders').onclick = async e => {
  const c = e.target.closest('[data-cancel]');
  if (c) {
    if (!confirm('Cancel this order?')) return;
    try { await api('/api/order/cancel', {order_id: c.dataset.cancel, super: !!c.dataset.super}); toast('Cancel sent', 'ok'); } catch (er) { toast(er.message, 'bad'); }
    return setTimeout(loadOrders, 500);
  }
  const m = e.target.closest('[data-mod]');
  if (m) return openModify(S.lastOrders.find(o => o.orderId === m.dataset.mod));
  const l = e.target.closest('[data-leg]');
  if (l) {
    const v = prompt(`New ${l.dataset.leg === 'TARGET_LEG' ? 'target' : 'stop-loss'} price`, l.dataset.lp);
    if (!v) return;
    const o = S.superOrders.find(x => x.orderId === l.dataset.oid);
    try { await api('/api/order/modify', {order_id: l.dataset.oid, super_leg: l.dataset.leg, price: parseFloat(v), tick: o?._tick}); toast('Change sent', 'ok'); } catch (er) { toast(er.message, 'bad'); }
    setTimeout(loadOrders, 500);
  }
};
function openModify(o) {
  if (!o) return;
  const lot = o._lot > 1 && !String(o.exchangeSegment).endsWith('_EQ') ? o._lot : 1;
  openSheet(`<div class="sh-head"><div><h2>Modify order</h2><div class="muted small">${esc(o.transactionType)} ${esc(o._name)} · #${esc(o.orderId)}</div></div><button class="sh-close">✕</button></div>
    <div class="seg" id="mdType">${[['LIMIT', 'Limit'], ['MARKET', 'Market'], ['STOP_LOSS', 'SL'], ['STOP_LOSS_MARKET', 'SL-M']].map(([v, l]) => `<button data-v="${v}" class="${o.orderType === v ? 'on' : ''}">${l}</button>`).join('')}</div>
    <div class="fields"><div class="field"><label>Quantity${lot > 1 ? ` (lot ${lot})` : ''}</label><input id="mdQty" inputmode="numeric" value="${o.quantity}"></div>
    <div class="field"><label>Price</label><input id="mdPrice" inputmode="decimal" value="${o.price || ''}"></div>
    <div class="field"><label>Trigger</label><input id="mdTrig" inputmode="decimal" value="${o.triggerPrice || ''}"></div></div>
    <div id="mdMsg"></div><button class="primary" id="mdGo" style="width:100%;margin-top:12px">Send change</button>`);
  let type = o.orderType;
  $('#mdType').onclick = e => { const b = e.target.closest('button'); if (!b) return; type = b.dataset.v; $$('#mdType button').forEach(x => x.classList.toggle('on', x === b)); };
  $('#mdGo').onclick = async () => {
    const qty = parseInt($('#mdQty').value);
    if (!qty || qty % lot) return $('#mdMsg').innerHTML = `<div class="badbox">Quantity must be a multiple of ${lot}.</div>`;
    try {
      const r = await api('/api/order/modify', {order_id: o.orderId, type, qty, price: parseFloat($('#mdPrice').value) || 0, trigger: parseFloat($('#mdTrig').value) || 0,
        validity: o.validity, leg: o.legName || '', tick: o._tick});
      closeSheet(); toast(r.note ? `Change sent. ${r.note}` : 'Change sent', 'ok', r.note ? 7000 : 3000); setTimeout(loadOrders, 500);
    } catch (e) { $('#mdMsg').innerHTML = `<div class="badbox">${esc(e.message)}</div>`; }
  };
}

// ---- trailing the stop-loss with − / + ---------------------------------------------------------------------
const STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100, 250, 500];
function defaultStep(ltp, tick, opt) {
  const want = Math.max(tick || 0.05, (ltp || 0) * (opt ? 0.005 : 0.002));   // about 0.2% of the price (0.5% for options)
  return STEPS.find(s => s >= want && s >= (tick || 0.05)) || STEPS[STEPS.length - 1];
}
function roundTo(v, tick) { return Math.round(Math.round(v / tick) * tick * 100) / 100; }
function trailState(p) {
  const k = p._key, net = +p.netQty, ltp = +(S.quotes[k]?.ltp || p._ltp || 0), tick = +p._tick || 0.05;
  const st = (p._stops || [])[0];
  let t = S.trail[k];
  const gap = p._opt ? 0.05 : 0.01;                            // options swing more: start the stop 5% away, not 1%
  const base = st ? st.trigger : roundTo(ltp * (net > 0 ? 1 - gap : 1 + gap), tick);
  if (!t || (st && t.orderId !== st.order_id)) t = S.trail[k] = {value: base, step: defaultStep(ltp, tick, p._opt), orderId: st ? st.order_id : ''};
  if (t.touched && st && !t.timer && !t.sending && Math.abs(st.trigger - t.value) < 1e-9) t.touched = false;
  if (!t.touched) t.value = base;                               // follow the live stop until the buttons are used
  return {t, st, ltp, tick, net};
}
function trailHtml(p) {
  const {t, st, ltp, net} = trailState(p);
  const avg = net > 0 ? +p.buyAvg : +p.sellAvg, qty = Math.abs(net), mult = +p._mult || 1;
  const loss = (net > 0 ? avg - t.value : t.value - avg) * qty * mult;          // > 0: lost if hit; < 0: profit locked
  const away = ltp ? Math.abs(ltp - t.value) / ltp * 100 : null;
  const bad = ltp && (net > 0 ? t.value >= ltp : t.value <= ltp);
  const status = t.sending || t.timer ? '<span class="muted">sending to Dhan…</span>' :
    t.status ? t.status : st ? '<span class="muted">each − / + tap moves it at Dhan</span>' : '';
  return `<div class="trail ${bad ? 'bad' : ''}">
    <div class="trail-top"><span class="small muted">${st ? `Stop-loss${st.kind === 'super' ? ' (super order)' : ''}${st.type === 'STOP_LOSS' && st.price ? ` · limit, ${net > 0 ? 'sells down to' : 'buys up to'} ₹${px(st.price)}` : st.type === 'STOP_LOSS_MARKET' ? ' · at market' : ''}` :
      `<b class="down">No stop-loss</b>${p._opt || (S.info[p._key] || {}).opt ? ' <span class="muted">· added as a stop-limit</span>' : ''}`}</span>
      <button class="step" data-tstep="${esc(p._key)}" title="Step">step ₹${t.step}</button></div>
    <div class="tv"><label class="tin-w">₹<input class="tin" data-tin="${esc(p._key)}" type="text" inputmode="decimal" enterkeyhint="done" value="${Number(t.value).toFixed(2)}" aria-label="Stop-loss price"></label> <span class="small ${loss > 0 ? 'down' : 'up'}">${bad ? 'would fill at once' :
        (loss > 0 ? `₹${Math.round(loss).toLocaleString('en-IN')} at risk` : `locks ₹${Math.round(-loss).toLocaleString('en-IN')} profit`) + (away !== null ? ` · ${away.toFixed(1)}% away` : '')}</span></div>
    <div class="trail-row"><button class="tb" data-tm="${esc(p._key)}" aria-label="Lower the stop">−</button>
      <button class="tb" data-tp="${esc(p._key)}" aria-label="Raise the stop">+</button>
      ${st ? '' : `<button class="tgo ${bad ? 'off' : ''}" data-tgo="${esc(p._key)}" ${bad ? 'disabled' : ''}>Add stop</button>`}</div>
    ${status ? `<div class="small trail-status">${status}</div>` : ''}
  </div>`;
}
const TRAIL_WAIT_MS = 750;                                  // quick taps are combined into one change at Dhan
async function sendTrail(k) {
  const t = S.trail[k]; if (!t) return;
  t.timer = null;
  if (t.sending) { t.again = true; return; }
  const p = (S.positions || []).find(x => x._key === k);
  const st = p && (p._stops || [])[0];
  if (!p || !st) return;
  const value = t.value;
  t.sending = true; renderPositions();
  try {
    await api('/api/stop/move', {key: k, trigger: value, order_id: st.order_id, kind: st.kind, trail: st.trail || 0});
    t.status = `<span class="up">✓ at Dhan ₹${px(value)}</span>`;
    st.trigger = value;
  } catch (er) {
    toast(er.message, 'bad', 7000);
    t.status = `<span class="down">Not moved: still ₹${px(st.trigger)}</span>` + offerHtml(k, er.data);
    t.value = st.trigger; t.touched = false;
  }
  t.sending = false;
  if (t.again || (t.touched && Math.abs(t.value - st.trigger) > 1e-9 && !t.timer)) { t.again = false; return sendTrail(k); }
  renderPositions();
  setTimeout(loadPositions, 800);
}
// The price ran past the stop before it reached Dhan: say so, and offer one on the right side of the price.
function offerHtml(k, d, filled) {
  if (!d || !d.suggest) return '';
  return `<div class="trail-offer">Price is ₹${px(d.ltp)} now. ${filled ? `Stop moved to ₹${px(d.suggest)}:` : ''}
    <button class="ghost sm" data-toffer="${esc(k)}" data-v="${d.suggest}">Place at ₹${px(d.suggest)}</button></div>`;
}
async function trailClick(e) {
  const off = e.target.closest('[data-toffer]');
  if (off) {                                                 // the offered safe price: send it
    const k = off.dataset.toffer, v = +off.dataset.v, p = (S.positions || []).find(x => x._key === k); if (!p) return true;
    const st = (p._stops || [])[0], t = S.trail[k] || {};
    off.disabled = true; off.textContent = 'Sending…';
    try {
      await api('/api/stop/move', st ? {key: k, trigger: v, order_id: st.order_id, kind: st.kind, trail: st.trail || 0} : {key: k, trigger: v});
      toast(`Stop at Dhan: ${p._name} ₹${px(v)}`, 'ok');
      delete S.trail[k];
      setTimeout(loadPositions, 600);
    } catch (er) {
      toast(er.message, 'bad', 7000);
      t.status = offerHtml(k, er.data, !st);
      if (!st && er.data && er.data.suggest) t.value = er.data.suggest;
    }
    renderPositions();
    return true;
  }
  const b = e.target.closest('[data-tm],[data-tp],[data-tstep],[data-tgo]'); if (!b) return false;
  const k = b.dataset.tm || b.dataset.tp || b.dataset.tstep || b.dataset.tgo;
  const p = (S.positions || []).find(x => x._key === k); if (!p) return true;
  const {t, st, tick, net, ltp} = trailState(p);
  if (b.dataset.tm || b.dataset.tp) {
    const v = roundTo(t.value + (b.dataset.tp ? 1 : -1) * t.step, tick);
    if (ltp && (net > 0 ? v >= ltp : v <= ltp)) {
      toast(`The stop can't go ${net > 0 ? 'above' : 'below'} the price (₹${px(ltp)}): it would ${net > 0 ? 'sell' : 'buy'} at once.`, 'bad');
      return true;
    }
    t.value = v; t.touched = true; t.status = '';
    if (st) { clearTimeout(t.timer); t.timer = setTimeout(() => sendTrail(k), TRAIL_WAIT_MS); }
  } else if (b.dataset.tstep) {
    const near = STEPS.filter(s => s >= tick);
    t.step = near[(near.indexOf(t.step) + 1) % near.length];
  } else if (b.dataset.tgo) {                                // no stop yet: place one
    b.disabled = true; b.textContent = 'Sending…';
    try {
      await api('/api/stop/move', {key: k, trigger: t.value});
      toast(`Stop placed: ${p._name} at ₹${px(t.value)}`, 'ok');
      delete S.trail[k];
      setTimeout(loadPositions, 600);
    } catch (er) {
      toast(er.message, 'bad', 7000);
      if (er.data && er.data.suggest) { t.value = er.data.suggest; t.touched = true; t.status = offerHtml(k, er.data, true); }
    }
  }
  renderPositions();
  return true;
}

// ---- positions --------------------------------------------------------------------------------------------
async function loadPositions() {
  let r;
  try { r = await api('/api/positions'); } catch (e) { $('#positions').innerHTML = `<div class="item muted">${esc(e.message)}</div>`; return; }
  S.posResp = r;
  renderPositions();
}
// The big live box on an open position: LTP and P&L, updated with every price tick.
function livePl(p, ltp) {
  const net = +p.netQty, avg = net > 0 ? +p.buyAvg : +p.sellAvg, mult = +p._mult || 1;
  if (!ltp || !avg) return (+p.realizedProfit || 0) + (+p.unrealizedProfit || 0);
  return (+p.realizedProfit || 0) + net * (ltp - avg) * mult;
}
function liveBox(p, pl, avg, where) {
  const k = p._key, ltp = +(S.quotes[k]?.ltp || p._ltp || 0), net = +p.netQty;
  const plNow = ltp ? livePl(p, ltp) : pl;
  const move = ltp && avg ? (ltp - avg) / avg * 100 * (net > 0 ? 1 : -1) : null;
  return `<div class="live-box ${where} ${cls(plNow)}" data-live="${esc(k)}" data-where="${where}">
    <div class="lb-row"><span class="lb-l">LTP</span><span class="lb-ltp" data-lltp="${esc(k)}">₹${px(ltp)}</span></div>
    <div class="lb-row"><span class="lb-l">P&amp;L</span><span class="lb-pl ${cls(plNow)}" data-lpl="${esc(k)}">${inr(plNow, 2)}</span></div>
    <div class="lb-move ${cls(move)}" data-lmove="${esc(k)}">${move === null ? '' : `${move > 0 ? '▲' : '▼'} ${Math.abs(move).toFixed(2)}% ${move >= 0 ? 'in your favour' : 'against you'}`}</div>
    ${p.realizedProfit ? `<div class="small muted">booked ${inr(p.realizedProfit, 2)}</div>` : ''}
  </div>`;
}
function updateLiveBoxes() {
  $$('[data-live]').forEach(box => {
    const k = box.dataset.live, q = S.quotes[k];
    const p = (S.positions || []).find(x => x._key === k);
    if (!q || !q.ltp || !p) return;
    const net = +p.netQty, avg = net > 0 ? +p.buyAvg : +p.sellAvg;
    const pl = livePl(p, q.ltp), move = avg ? (q.ltp - avg) / avg * 100 * (net > 0 ? 1 : -1) : null;
    const l = box.querySelector('[data-lltp]'), plEl = box.querySelector('[data-lpl]'), mv = box.querySelector('[data-lmove]');
    const before = l.textContent;
    l.textContent = '₹' + px(q.ltp);
    if (before !== l.textContent && q._dir) { l.classList.remove('flash-up', 'flash-down'); void l.offsetWidth; l.classList.add('flash-' + q._dir); }
    plEl.textContent = inr(pl, 2);
    plEl.className = 'lb-pl ' + cls(pl);
    box.className = `live-box ${box.dataset.where} ${cls(pl)}`;
    if (move !== null) { mv.textContent = `${move > 0 ? '▲' : '▼'} ${Math.abs(move).toFixed(2)}% ${move >= 0 ? 'in your favour' : 'against you'}`; mv.className = 'lb-move ' + cls(move); }
  });
}

function renderPositions() {
  const r = S.posResp; if (!r) return;
  if (document.activeElement && document.activeElement.matches('.tin')) return;   // don't wipe a price being typed
  S.positions = r.positions;
  S.posKeys = r.positions.filter(p => +p.netQty).map(p => p._key);
  const open = r.positions.filter(p => +p.netQty), closed = r.positions.filter(p => !+p.netQty);
  const live = +r.pnl || 0;                                 // Dhan's own figure (booked + open)
  const lim = +r.limits.daily_loss_limit || 0;
  $('#pnlCard').innerHTML = `<div class="muted small">Today's P&amp;L</div><div class="big ${cls(live)}">${inr(live, 2)}</div>
    <div class="muted small">${open.length} open · ${closed.length} closed today</div>
    ${lim ? `<div class="meter"><i style="width:${Math.min(100, Math.max(0, -live / lim * 100))}%"></i></div>
      <div class="muted small">Daily loss limit ${inr(lim, 2)}: ${live <= -lim ? '<b class="down">reached. Only closing orders allowed.</b>' : inr(lim + Math.min(0, live), 2) + ' left'}</div>` : ''}`;
  const row = p => {
    const net = +p.netQty, unreal = +p.unrealizedProfit || 0, pl = (+p.realizedProfit || 0) + unreal;
    const avg = net > 0 ? p.buyAvg : net < 0 ? p.sellAvg : null;
    return `<div class="item" style="cursor:default;align-items:flex-start"><div class="grow">
      <div class="name">${esc(p._name || p.tradingSymbol)} <span class="tag">${esc(p.productType)}</span></div>
      <div class="sub">${net ? `${net > 0 ? 'Long' : 'Short'} ${Math.abs(net).toLocaleString('en-IN')} @ ₹${px(avg)} · LTP ₹<span data-q="${esc(p._key)}">${px(p._ltp)}</span>` :
        `Closed · bought ${(+p.buyQty).toLocaleString('en-IN')} @ ₹${px(p.buyAvg)}, sold @ ₹${px(p.sellAvg)}`}</div>
      ${net ? liveBox(p, pl, avg, 'lb-inline') : ''}
      ${net ? trailHtml(p) : ''}
      ${net ? `<div class="ord-actions"><button data-exit="${esc(p._key)}" data-net="${net}" data-prod="${esc(p.productType)}">Exit</button>
        <button data-add="${esc(p._key)}" data-net="${net}" data-prod="${esc(p.productType)}">Add</button>
        <button data-conv="${esc(p._key)}">Convert</button></div>` : ''}
    </div>${net ? liveBox(p, pl, avg, 'lb-side') : `<div class="right"><div class="ltp ${cls(pl)}">${inr(pl, 2)}</div></div>`}</div>`;
  };
  $('#positions').innerHTML = r.positions.length ? [...open, ...closed].map(row).join('') : '<div class="item muted">No positions today.</div>';
}
// Typing the stop price: applied when the keyboard closes (Done / Enter / tapping away).
function trailTyped(inp) {
  const k = inp.dataset.tin;
  const p = (S.positions || []).find(x => x._key === k); if (!p) return;
  const {t, st, tick, net, ltp} = trailState(p);
  const v = roundTo(parseFloat(String(inp.value).replace(/[₹,\s]/g, '')), tick);
  if (!(v > 0)) { toast('Enter a price, e.g. 5.20', 'bad'); renderPositions(); return; }
  if (Math.abs(v - t.value) < 1e-9) { renderPositions(); return; }
  if (ltp && (net > 0 ? v >= ltp : v <= ltp)) {
    toast(`The stop must be ${net > 0 ? 'below' : 'above'} the price (₹${px(ltp)}), or it would ${net > 0 ? 'sell' : 'buy'} at once.`, 'bad', 6000);
    renderPositions(); return;
  }
  t.value = v; t.touched = true; t.status = '';
  if (st) { clearTimeout(t.timer); t.timer = null; sendTrail(k); }
  renderPositions();
}
$('#positions').addEventListener('change', e => { if (e.target.matches('.tin')) { e.target.blur(); trailTyped(e.target); } });
$('#positions').addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('.tin')) e.target.blur(); });
$('#positions').addEventListener('focusin', e => { if (e.target.matches('.tin')) setTimeout(() => e.target.select(), 0); });
$('#positions').onclick = async e => {
  if (await trailClick(e)) return;
  const x = e.target.closest('[data-exit],[data-add]');
  if (x) {
    const net = +x.dataset.net, key = x.dataset.exit || x.dataset.add;
    const exit = !!x.dataset.exit;
    await ensureInfo(key);
    return openTicket(key, (net > 0) === exit ? 'SELL' : 'BUY', {qty: exit ? Math.abs(net) : undefined, product: x.dataset.prod, type: 'LIMIT', exit});
  }
  const c = e.target.closest('[data-conv]');
  if (c) {
    const p = S.positions.find(p => p._key === c.dataset.conv);
    const eq = String(p.exchangeSegment).endsWith('_EQ');
    const to = p.productType === 'INTRADAY' ? (eq ? 'CNC' : 'MARGIN') : 'INTRADAY';
    if (!confirm(`Convert ${Math.abs(p.netQty)} ${p._name} from ${p.productType} to ${to}?`)) return;
    try {
      await api('/api/position/convert', {fromProductType: p.productType, toProductType: to, exchangeSegment: p.exchangeSegment,
        positionType: +p.netQty > 0 ? 'LONG' : 'SHORT', securityId: String(p.securityId), convertQty: Math.abs(+p.netQty)});
      toast('Converted', 'ok'); loadPositions();
    } catch (er) { toast(er.message, 'bad'); }
  }
};

// ---- option chain -------------------------------------------------------------------------------------------

// ---- insights ------------------------------------------------------------------------------------------------
$('#insDays').onclick = e => { const b = e.target.closest('button'); if (!b) return; S.insDays = +b.dataset.d; $$('#insDays button').forEach(x => x.classList.toggle('on', x === b)); loadInsights(); };
$('#syncBtn').onclick = async () => { await api('/api/insights/sync', {}); toast('Importing your trades from Dhan…'); setTimeout(loadInsights, 2500); };
async function loadInsights() {
  let r;
  try { r = await api('/api/insights?days=' + S.insDays); } catch (e) { $('#insights').innerHTML = `<div class="badbox">${esc(e.message)}</div>`; return; }
  $('#syncNote').textContent = r.sync ? r.sync : r.fills ? `${r.fills.toLocaleString('en-IN')} fills from ${r.first} to ${r.last}` + (r.sync_at ? ` · updated ${r.sync_at}` : '') +
    (r.estimated ? ' · today\'s charges are estimates until Dhan\'s statement has them' : '') : '';
  if (r.sync) setTimeout(() => S.tab === 'insights' && loadInsights(), 3000);
  const s = r.summary;
  if (!s.trades) {
    $('#insights').innerHTML = `<div class="empty">No finished trades ${S.insDays ? 'in this period' : 'yet'}. ${r.fills ? '' : 'Tap “Import trades” to read your history from Dhan.'}</div>`;
    return;
  }
  const kpi = (l, v, sub, c) => `<div class="kpi"><div class="l">${l}</div><div class="v ${c || ''}">${v}</div>${sub ? `<div class="s">${sub}</div>` : ''}</div>`;
  const pf = s.profit_factor === null ? '–' : s.profit_factor >= 99 ? '∞' : s.profit_factor;
  const bad = r.habits.filter(h => !h.good), good = r.habits.filter(h => h.good);
  const today = r.today;
  $('#insights').innerHTML = `
    <div class="kpis">
      ${kpi('Net P&amp;L (after charges)', inrShort(s.net), `${s.trades} trades · gross ${inrShort(s.gross)}`, cls(s.net))}
      ${kpi('Win rate', s.win_rate + '%', `${s.wins} won · ${s.losses} lost`)}
      ${kpi('Average win / loss', `${inrShort(s.avg_win)} / ${inrShort(-s.avg_loss)}`, `per trade: ${inrShort(s.expectancy)}`)}
      ${kpi('Profit factor', pf, 'money won ÷ money lost')}
      ${kpi('Charges &amp; taxes', inrShort(s.charges), s.gross > 0 ? Math.round(s.charges / s.gross * 100) + '% of gross profit' : '')}
      ${kpi('Worst drawdown', inrShort(r.max_drawdown), 'from a peak, closing basis', 'down')}
    </div>
    <div class="card"><h3>Your P&amp;L over time</h3><canvas class="curve" id="curve"></canvas></div>
    ${today.summary.trades ? `<div class="card"><h3>Today's report card</h3>
      <div class="kv"><span>Trades</span><b>${today.summary.trades} (${today.summary.wins} won)</b></div>
      <div class="kv"><span>Net P&amp;L</span><b class="${cls(today.summary.net)}">${inr(today.summary.net)}</b></div>
      <div class="kv"><span>Charges</span><b>${inr(today.summary.charges)}</b></div>
      ${today.notes.length ? today.notes.map(n => `<div class="warnbox">${esc(n)}</div>`).join('') : '<div class="okbox">No rule breaks today.</div>'}</div>` : ''}
    ${bad.length ? `<div class="card"><h3>What's costing you money</h3>${bad.map(h => `<div class="habit"><div class="t"><span>${esc(h.title)}</span>${h.impact ? `<span class="down">${inrShort(h.impact)}</span>` : ''}</div><p>${esc(h.text)}</p></div>`).join('')}</div>` : ''}
    ${good.length ? `<div class="card"><h3>What works for you</h3>${good.map(h => `<div class="habit good"><div class="t"><span>${esc(h.title)}</span><span class="up">${inrShort(h.impact)}</span></div><p>${esc(h.text)}</p></div>`).join('')}</div>` : ''}
    <div class="grid2">
      ${barCard('By what you trade', r.by_category)}
      ${barCard('By time you entered', r.by_hour)}
      ${barCard('By day of the week', r.by_weekday)}
      ${barCard('By how long you held', r.by_hold)}
      ${barCard('Long vs short', r.by_side)}
      ${barCard('Best and worst symbols', r.by_symbol)}
    </div>
    <div class="card"><h3>Recent trades</h3><div class="list" style="border:0">${r.recent.slice(0, 30).map(t => `<div class="item" style="cursor:default;padding:8px 0">
      <div class="grow"><div class="name">${esc(t.sym)} <span class="tag">${esc(t.side === 'LONG' ? 'LONG' : 'SHORT')}</span>${t.avg_down ? '<span class="tag">AVG DOWN</span>' : ''}</div>
      <div class="sub">${esc(t.entry.slice(0, 16))} → ${esc(t.exit.slice(11, 16))} · ${t.qty.toLocaleString('en-IN')} qty · ${esc(t.cat)}</div></div>
      <div class="right"><div class="${cls(t.net)}">${inr(t.net)}</div><div class="small muted">charges ${inr(t.charges)}${t.est ? '*' : ''}</div></div></div>`).join('')}</div></div>`;
  drawCurve(r.curve);
}
function barCard(title, rows) {
  if (!rows || !rows.length) return '';
  const m = Math.max(1, ...rows.map(r => Math.abs(r.net)));
  return `<div class="card"><h3>${title}</h3><table class="bars">${rows.map(r => `<tr><td class="l">${esc(r.label)}<div class="small muted">${r.trades} · ${r.win_rate}% won</div></td>
    <td class="bar"><div class="wrap"><div class="half neg">${r.net < 0 ? `<div class="b" style="width:${Math.abs(r.net) / m * 100}%;background:var(--down)"></div>` : ''}</div>
    <div class="half">${r.net > 0 ? `<div class="b" style="width:${r.net / m * 100}%;background:var(--up)"></div>` : ''}</div></div></td>
    <td class="r ${cls(r.net)}">${inrShort(r.net)}</td></tr>`).join('')}</table></div>`;
}
function drawCurve(curve) {
  const cv = $('#curve'); if (!cv || !curve.length) return;
  const ctx = cv.getContext('2d'), dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr; ctx.scale(dpr, dpr);
  const vals = curve.map(c => c.total), hi = Math.max(0, ...vals), lo = Math.min(0, ...vals);
  const L = 60, R = 8, T = 10, B = 20;
  const x = i => L + (curve.length === 1 ? (W - L - R) / 2 : i / (curve.length - 1) * (W - L - R));
  const y = v => T + (hi - v) / ((hi - lo) || 1) * (H - T - B);
  ctx.font = '10px system-ui'; ctx.fillStyle = css('--muted'); ctx.strokeStyle = css('--line');
  [hi, 0, lo].forEach(v => { ctx.beginPath(); ctx.moveTo(L, y(v)); ctx.lineTo(W - R, y(v)); ctx.stroke(); ctx.fillText(inrShort(v), 4, y(v) + 3); });
  const bw = Math.max(1, (W - L - R) / curve.length * 0.6);
  const day = curve.map(c => c.day), dm = Math.max(1, ...day.map(Math.abs));
  curve.forEach((c, i) => { ctx.fillStyle = c.day >= 0 ? css('--upbg') : css('--downbg'); const h = Math.abs(c.day) / dm * (H - T - B) * 0.35; ctx.fillRect(x(i) - bw / 2, c.day >= 0 ? y(0) - h : y(0), bw, h); });
  ctx.lineWidth = 2; ctx.strokeStyle = vals[vals.length - 1] >= 0 ? css('--up') : css('--down');
  ctx.beginPath(); curve.forEach((c, i) => (i ? ctx.lineTo(x(i), y(c.total)) : ctx.moveTo(x(i), y(c.total)))); ctx.stroke();
  ctx.fillStyle = css('--muted'); ctx.fillText(curve[0].date, L, H - 4); ctx.textAlign = 'right'; ctx.fillText(curve[curve.length - 1].date, W - R, H - 4); ctx.textAlign = 'left';
}

// ---- account --------------------------------------------------------------------------------------------------
function rulesSettings() {
  const r = S.rulesCfg || {}, c = r.cfg || {}, dis = r.locked ? 'disabled' : '';
  return `<label class="toggle"><input type="checkbox" id="ruOn" ${c.on ? 'checked' : ''} ${dis}> <span><b>Rules mode on</b>: every order that opens a position needs a level, a stop-loss and a size within your risk</span></label>
    <div class="formrow"><div class="field"><label>Capital (₹)</label><input id="ruCap" inputmode="numeric" value="${c.capital ?? ''}" ${dis}></div>
      <div class="field"><label>Risk per trade (% of capital)</label><input id="ruRisk" inputmode="decimal" value="${c.risk_pct ?? ''}" ${dis}></div>
      <div class="field"><label>"Near a level" = within this × daily ATR</label><input id="ruNear" inputmode="decimal" value="${c.near_atr ?? ''}" ${dis}></div></div>
    <label class="toggle"><input type="checkbox" id="ruConfirm" ${c.confirm_default ? 'checked' : ''} ${dis}> <span>Wait for the 15-minute reaction by default</span></label>
    <div class="muted small">Trades a day: set under Safety (“Your max trades a day”). ${r.locked ? '<b>Locked while the market is open.</b>' : ''}</div>
    <button class="ghost" id="ruSave" style="margin-top:8px" ${dis}>Save rules</button>`;
}
function bindRulesSettings() {
  if (!$('#ruSave')) return;
  $('#ruSave').onclick = async () => {
    try { const r = await api('/api/rules/settings', {on: $('#ruOn').checked, capital: +$('#ruCap').value, risk_pct: +$('#ruRisk').value,
      near_atr: +$('#ruNear').value, confirm_default: $('#ruConfirm').checked}); S.rulesCfg.cfg = r.cfg; toast('Rules saved', 'ok'); }
    catch (e) { toast(e.message, 'bad'); }
  };
}
async function renderPush() {
  const box = $('#pushBox'); if (!box) return;
  let info;
  try { info = await api('/api/push'); } catch (e) { if (box.isConnected) box.innerHTML = `<div class="badbox">${esc(e.message)}</div>`; return; }
  S.pushInfo = info;
  const mine = await thisDeviceSubscribed();
  if (!box.isConnected) return;                        // the page was redrawn while this loaded: that draw has its own
  const here = info.phones.some(p => p.endpoint === mine);
  const kinds = info.settings.kinds;
  const iosHint = isIOS() && !isStandalone() ? '<div class="warnbox">On iPhone, notifications work only in the home-screen app: Share → Add to Home Screen, then open it from that icon and turn them on there.</div>' : '';
  box.innerHTML = `${!info.available ? '<div class="warnbox">Not available on the server yet: it installs what it needs on its next update (within a few minutes).</div>' : ''}
    ${iosHint}
    <div class="kv"><span>This device</span><b class="${here ? 'up' : ''}">${here ? 'On' : 'Off'}</b></div>
    <div class="kv"><span>Phones getting alerts</span><b>${info.phones.length}</b></div>
    <div class="ord-actions">${here ? '<button id="pushOff">Turn off here</button><button id="pushTest">Send a test</button>' :
      `<button id="pushOn" class="primary" style="padding:6px 14px" ${info.available ? '' : 'disabled'}>Turn on notifications</button>${info.phones.length ? '<button id="pushTest">Send a test</button>' : ''}`}</div>
    <div class="section-title" style="margin-top:12px">Tell me about</div>
    ${Object.entries(info.kinds).map(([k, l]) => `<label class="toggle"><input type="checkbox" data-kind="${k}" ${kinds.includes(k) ? 'checked' : ''}> ${esc(l)}</label>`).join('')}
    <div class="field"><label>Loss alert every (₹)</label><input id="lossStep" inputmode="numeric" value="${info.settings.loss_step}"></div>
    <div class="field"><label>Trade updates every (minutes)</label><input id="updEvery" inputmode="numeric" value="${info.settings.update_every}"></div>
    <div class="muted small">While a trade is open (market hours): buy price, price now and P&amp;L, with its own buzz; each update replaces the last.
      ${info.phones.length ? '<button class="ghost sm" id="updNow">Send one now</button>' : ''}</div>
    <button class="ghost" id="alSave" style="margin-top:8px">Save</button>
    <div class="section-title" style="margin-top:12px">Price alerts</div><div id="paAll" class="pa-list"></div>
    ${info.history.length ? `<details style="margin-top:10px"><summary class="muted small">Last alerts</summary>${info.history.slice(0, 15).map(h =>
      `<div class="kv small"><span>${esc(h.at)}</span><span style="text-align:right;max-width:72%"><b>${esc(h.title)}</b><br>${esc(h.body)}</span></div>`).join('')}</details>` : ''}
    ${info.log.length ? `<details><summary class="muted small">Delivery log</summary>${info.log.map(l => `<div class="small ${l[1] ? '' : 'down'}">${esc(l[0])} · ${esc(l[2])}</div>`).join('')}</details>` : ''}`;
  const $b = q => box.querySelector(q);
  renderAllAlerts();
  if ($b('#pushOn')) $b('#pushOn').onclick = () => enablePush().catch(e => toast(e.message, 'bad', 7000));
  if ($b('#pushOff')) $b('#pushOff').onclick = () => disablePush().catch(e => toast(e.message, 'bad'));
  if ($b('#pushTest')) $b('#pushTest').onclick = async () => { try { await api('/api/push/test', {}); toast('Test sent', 'ok'); setTimeout(renderPush, 3000); } catch (e) { toast(e.message, 'bad'); } };
  if ($b('#updNow')) $b('#updNow').onclick = async () => { try { const r = await api('/api/alerts/trade-update', {}); toast(r.title, 'ok'); } catch (e) { toast(e.message, 'bad'); } };
  $b('#alSave').onclick = async () => {
    try { await api('/api/alerts/settings', {kinds: [...box.querySelectorAll('[data-kind]')].filter(x => x.checked).map(x => x.dataset.kind), loss_step: +$b('#lossStep').value, update_every: +$b('#updEvery').value});
      toast('Saved', 'ok'); } catch (e) { toast(e.message, 'bad'); }
  };
}
// Zerodha copy of the desk: Kite Connect keys once, then "Log in with Zerodha" each morning (the login ends at 6 AM).
function kiteBox(s) {
  return `<div class="section-title">Zerodha login</div>
    <div class="box">
      <div class="kv"><span>Status</span><b class="${s.connected ? 'up' : 'down'}">${s.connected ? `Connected · ${esc(s.kite_user_name || '')} ${esc(s.client)}` : 'Not logged in'}</b></div>
      ${s.token_expires ? `<div class="kv"><span>Login valid until</span><b>${esc(s.token_expires)}</b></div>` : ''}
      ${s.token_note ? `<div class="muted small">${esc(s.token_note)}</div>` : ''}
      ${s.connected ? `<div class="kv" id="feedMode"><span>Prices</span><b class="${s.feed_mode === 'stream' ? 'up' : ''}">${s.feed_mode === 'stream' ? '● Live stream from Zerodha' : 'Asked every second'}</b></div>
      ${s.feed_note ? `<div class="muted small">${esc(s.feed_note)}</div>` : ''}` : ''}
      ${s.super_note ? `<div class="muted small">${esc(s.super_note)}</div>` : ''}
      ${s.kite_keys ? `<div class="ord-actions" style="margin-top:10px"><button id="kiteLogin" class="${s.connected ? 'ghost' : ''}">${s.connected ? 'Log in again' : 'Log in with Zerodha'}</button>
        ${s.connected ? '<button id="kiteOut" class="ghost danger">Log out</button>' : ''}</div>
        <div class="muted small" style="margin-top:6px">Opens Zerodha's own login page (your Zerodha password and TOTP go to Zerodha, not to this app). Zerodha ends every login at 6 AM, so log in once each trading morning.</div>` : ''}
      ${s.kite_keys ? `<details style="margin-top:10px" ${s.connected ? '' : 'open'}><summary class="small">Log in another way (paste the address)</summary>
        <ol class="small" style="margin:8px 0 0 18px;padding:0">
          <li><a href="#" id="kiteOpen">Open Zerodha's login</a> (a new tab) and log in.</li>
          <li>After the login, click the browser's <b>address bar</b> and copy the whole address. It has <code>request_token=</code> in it, even if the page itself shows an error.</li>
          <li>Paste it here and tap Connect (within a few minutes: each login works once).</li></ol>
        <div class="field" style="margin-top:8px"><input id="kiPaste" autocomplete="off" placeholder="https://…request_token=…"></div>
        <button id="kiPasteGo" style="margin-top:8px">Connect</button></details>` : ''}
      <details style="margin-top:10px" ${s.kite_keys ? '' : 'open'}><summary class="small">Kite Connect app ${s.kite_keys ? `· key ${esc(s.kite_key)}` : '(needed once)'}</summary>
        <div class="formrow" style="margin-top:8px"><div class="field"><label>API key</label><input id="kiKey" autocomplete="off"></div>
        <div class="field"><label>API secret</label><input id="kiSecret" type="password" autocomplete="off"></div></div>
        <button class="ghost" id="kiSave" style="margin-top:10px">Save</button>
        <div class="muted small" style="margin-top:10px">Make an app on <b>developers.kite.trade</b> (Kite Connect; Zerodha charges for it) with
          Redirect URL <code>${esc(s.kite_redirect || '')}</code>${s.ip ? ` and static IP <code>${esc(s.ip)}</code> (Zerodha needs it for orders)` : ''}, then copy its API key and secret here.</div>
      </details>
    </div>`;
}
function wireKite(s) {
  if ($('#kiteLogin')) $('#kiteLogin').onclick = async () => {
    try { const r = await api('/api/kite/login'); location.href = r.url; } catch (e) { toast(e.message, 'bad', 8000); }
  };
  if ($('#kiteOut')) $('#kiteOut').onclick = async () => {
    if (!confirm('Log this desk out of Zerodha?')) return;
    try { await api('/api/kite/logout', {}); await loadStatus(); loadAccount(); } catch (e) { toast(e.message, 'bad'); }
  };
  if ($('#kiteOpen')) $('#kiteOpen').onclick = async e => {
    e.preventDefault();
    const w = window.open('', '_blank');
    try { const r = await api('/api/kite/login'); if (w) w.location = r.url; else location.href = r.url; }
    catch (er) { if (w) w.close(); toast(er.message, 'bad', 8000); }
  };
  if ($('#kiPasteGo')) $('#kiPasteGo').onclick = async () => {
    try { await api('/api/kite/token', {text: $('#kiPaste').value}); $('#kiPaste').value = ''; toast('Zerodha connected', 'ok'); await loadStatus(); loadAccount(); }
    catch (e) { toast(e.message, 'bad', 10000); }
  };
  $('#kiSave').onclick = async () => {
    try { await api('/api/settings/kite', {api_key: $('#kiKey').value, api_secret: $('#kiSecret').value}); $('#kiKey').value = $('#kiSecret').value = ''; toast('Saved. Now log in with Zerodha.', 'ok'); await loadStatus(); loadAccount(); }
    catch (e) { toast(e.message, 'bad', 8000); }
  };
}
const ACC_TYPED = ['dhId', 'dhTok', 'auPin', 'auKey', 'kiKey', 'kiSecret', 'kiPaste'];   // kept when Account redraws
async function loadAccount() {
  const seq = S.accSeq = (S.accSeq || 0) + 1;            // two loads at once (tab tap + refresh): only the last one draws
  try { S.rulesCfg = await api('/api/rules'); } catch (e) { S.rulesCfg = {}; }
  const s = S.status || await api('/api/status');
  const el = $('#account');
  if (!el.children.length) el.innerHTML = '<div class="muted">Loading…</div>';
  const [f, h, k, a] = await Promise.all([api('/api/funds').catch(e => ({_e: e.message})), api('/api/holdings').catch(e => ({_e: e.message, holdings: []})),
    api('/api/killswitch').catch(() => ({})), api('/api/audit').catch(() => ({log: []}))]);
  const kill = /ACTIVATE$/i.test(String(k.killSwitchStatus || '')) && !/DEACTIVATE/i.test(String(k.killSwitchStatus || ''));
  S.posKeys = (h.holdings || []).map(x => x._key).filter(Boolean);
  const lim = s.limits;
  let hv = 0, hc = 0;
  (h.holdings || []).forEach(x => { hc += x.totalQty * x.avgCostPrice; hv += x.totalQty * (x._ltp || x.avgCostPrice); });
  if (seq !== S.accSeq) return;
  const typed = {};                                       // what was being typed in a login box survives the redraw
  ACC_TYPED.forEach(id => { const x = document.getElementById(id); if (x && x.value) typed[id] = x.value; });
  el.innerHTML = `
    <div class="section-title">Trading journal</div>
    <div class="box"><button class="ghost sm" id="accJournal">✎ Write today's journal</button></div>
    <div class="section-title">Phone notifications</div>
    <div class="box" id="pushBox"><span class="muted small">Loading…</span></div>
    <div class="section-title">App lock (PIN)</div>
    <div class="box" id="pinBox">${S.pinSet ? `<div class="kv"><span>PIN</span><b class="up">On</b></div>
      <div class="muted small">Asked when the app opens, and again after ${LOCK_AFTER_MIN} minutes in the background.</div>
      <div class="ord-actions"><button id="pinChange">Change PIN</button><button id="pinOff" class="danger">Turn off</button></div>` :
      `<div class="muted small">A 4–8 digit PIN, asked when the app opens and after ${LOCK_AFTER_MIN} minutes in the background, so nobody holding your phone can trade.</div>
      <div class="ord-actions"><button id="pinOn">Set a PIN</button></div>`}</div>
    <div class="section-title">Funds</div>
    ${f._e ? `<div class="badbox">${esc(f._e)}</div>` : `<div class="box">
      <div class="kv"><span>Available to trade</span><b>${inr(f.availabelBalance ?? f.availableBalance)}</b></div>
      <div class="kv"><span>Used margin</span><b>${inr(f.utilizedAmount)}</b></div>
      <div class="kv"><span>Opening balance</span><b>${inr(f.sodLimit)}</b></div>
      <div class="kv"><span>Collateral</span><b>${inr(f.collateralAmount)}</b></div>
      <div class="kv"><span>Withdrawable</span><b>${inr(f.withdrawableBalance)}</b></div></div>`}
    <div class="section-title">Holdings ${h.holdings?.length ? `<span class="muted">· ${inr(hv, 2)} (${hv - hc >= 0 ? '+' : ''}${inr(hv - hc, 2)})</span>` : ''}</div>
    <div class="list">${(h.holdings || []).map(x => {
      const pl = x._ltp ? (x._ltp - x.avgCostPrice) * x.totalQty : null;
      return `<div class="item" data-key="${esc(x._key || '')}"><div class="grow"><div class="name">${esc(x.tradingSymbol)}</div>
      <div class="sub">${x.totalQty} @ ₹${px(x.avgCostPrice)} · LTP ₹<span data-q="${esc(x._key || '')}">${px(x._ltp)}</span></div></div>
      <div class="right"><div class="${cls(pl)}">${pl === null ? '–' : inr(pl, 2)}</div></div></div>`;
    }).join('') || '<div class="item muted">' + esc(h._e || 'No holdings.') + '</div>'}</div>
    <div class="section-title">Safety</div>
    <div class="box">
      <div class="formrow">
        <div class="field"><label>Daily loss limit (₹, 0 = off)</label><input id="lmLoss" inputmode="numeric" value="${lim.daily_loss_limit || 0}">
          <div class="hint">Past it, only orders that close a position go through.</div></div>
        <div class="field"><label>Largest single order (₹)</label><input id="lmMax" inputmode="numeric" value="${lim.max_order_value || 0}">
          <div class="hint">Bigger orders need an extra tick to send.</div></div>
        <div class="field"><label>Warn from this many lots</label><input id="lmLots" inputmode="numeric" value="${lim.lots_warn || 0}"></div>
        <div class="field"><label>Your max trades a day (insights)</label><input id="lmTrades" inputmode="numeric" value="${lim.max_trades_day || 5}"></div>
      </div>
      <button class="ghost" id="lmSave" style="margin-top:10px">Save limits</button>
    </div>
    ${s.broker === 'zerodha' ? `<div class="box"><div class="kv"><span>Kill switch</span><b>In Kite</b></div>
      <div class="muted small">Zerodha's kill switch can't be worked from an app: Kite → Account → Kill switch stops trading in a segment. Close positions first.</div></div>` : `<div class="box"><div class="kv"><span>Dhan kill switch</span><b class="${kill ? 'down' : 'up'}">${kill ? 'ON: trading stopped for today' : 'Off'}</b></div>
      <div class="muted small">Stops ALL trading on your Dhan account for the rest of the day (Dhan's own kill switch). Close positions first.</div>
      <button class="ghost ${kill ? '' : 'danger'}" id="killBtn" style="margin-top:8px">${kill ? 'Turn kill switch off' : 'Stop trading for today'}</button></div>`}
    ${s.broker === 'zerodha' ? kiteBox(s) : `<div class="section-title">Dhan login</div>
    <div class="box">
      <div class="kv"><span>Status</span><b>${s.connected ? `Connected · ${esc(s.client)}` : 'Not connected'}</b></div>
      ${s.token_expires ? `<div class="kv"><span>Token valid until</span><b>${esc(s.token_expires)}</b></div>` : ''}
      ${s.connected ? `<div class="muted small">Renewed automatically before it expires${s.auto_login ? ', and if Dhan ever rejects it the desk logs in again by itself' : ''}.</div>` : ''}
      ${s.token_note ? `<div class="muted small">${esc(s.token_note)}</div>` : ''}
      ${s.connected && !s.demo ? `<div class="kv"><span>Screener</span><b class="${s.token_share_note ? 'down' : 'up'}">${s.token_share_note ? 'Not sharing yet' : '✓ Uses this token'}</b></div>
      <div class="muted small">${s.token_share_note ? esc(s.token_share_note) : `The Meridian scanner uses this same Dhan token; this app renews it and hands each new one over${s.token_shared_at ? ` (last ${esc(s.token_shared_at)})` : ''}.`}</div>` : ''}
      ${s.connected ? `<div class="kv" id="feedMode"><span>Prices</span><b class="${s.feed_mode === 'stream' ? 'up' : ''}">${s.feed_mode === 'stream' ? '● Live stream from Dhan' : 'Asked every second'}</b></div>
      ${s.feed_note ? `<div class="muted small">${esc(s.feed_note)}</div>` : ''}` : ''}
      <div class="formrow" style="margin-top:10px"><div class="field"><label>Client ID</label><input id="dhId" autocomplete="off"></div>
      <div class="field"><label>Access token</label><input id="dhTok" type="password" autocomplete="off" placeholder="from web.dhan.co"></div></div>
      <button class="ghost" id="dhSave" style="margin-top:10px">Save &amp; test</button>
      <div class="muted small" style="margin-top:10px">Get them on web.dhan.co → My Profile → <b>Access DhanHQ APIs</b>. For orders, Dhan needs this server's IP set as your <b>static IP</b> there${s.ip ? `: <code>${esc(s.ip)}</code>` : ''}.</div>
    </div>
    <div class="box" id="autoBox">
      <div class="kv"><span>Automatic login</span><b class="${s.auto_login ? 'up' : ''}" id="autoState">${s.auto_login ? '✓ On' : 'Off'}</b></div>
      ${s.auto_at ? `<div class="muted small">Last logged in by itself: ${esc(s.auto_at)}</div>` : ''}
      ${s.auto_note ? `<div class="muted small down" id="autoNote">${esc(s.auto_note)}</div>` : ''}
      <div class="muted small">When Dhan rejects the token or it runs out, the desk makes a new one with your Dhan PIN and your authenticator (TOTP), then gives it to the screener too. You get a phone alert if it can't.</div>
      <div class="formrow" style="margin-top:10px"><div class="field"><label>Dhan PIN</label><input id="auPin" type="password" inputmode="numeric" autocomplete="off" placeholder="${s.auto_login ? 'saved' : '4–6 digits'}"></div>
      <div class="field"><label>TOTP setup key</label><input id="auKey" type="password" autocomplete="off" placeholder="${s.auto_login ? 'saved' : 'e.g. JBSW Y3DP …'}"></div></div>
      <div class="ord-actions" style="margin-top:10px"><button class="ghost" id="auSave">${s.auto_login ? 'Change &amp; log in now' : 'Turn on &amp; log in now'}</button>${s.auto_login ? '<button class="ghost danger" id="auOff">Turn off</button>' : ''}</div>
      <div class="muted small" style="margin-top:10px">The setup key is the text code Dhan shows with the QR code when you set up TOTP (web.dhan.co → Profile → Trading &amp; Data APIs → TOTP). Add it to your authenticator app as usual and paste the same key here. If TOTP is already set up, set it up again to see the key. The PIN and key stay on this server only; they're never shown again or sent to the app.</div>
    </div>`}
    <div class="section-title">Order log (this app)</div>
    <div class="box small" style="max-height:260px;overflow:auto">${(a.log || []).slice(0, 40).map(x => `<div class="kv"><span>${esc(x.at)} ${esc(x.event.replace('_', ' '))}</span><span>${esc(x.sym || x.order_id || '')}${x.error ? ' · ' + esc(x.error).slice(0, 80) : ''}</span></div>`).join('') || '<span class="muted">Nothing yet.</span>'}</div>
    <div class="section-title">App</div>
    <div class="box"><div class="kv"><span>Version</span><span>${esc(s.version)}</span></div>
      <div class="kv"><span>Instruments</span><span>${(s.instruments || 0).toLocaleString('en-IN')}</span></div>
      <div class="ord-actions"><button id="themeBtn">Light / dark</button><button id="logout" class="danger">Sign out</button></div></div>`;
  Object.entries(typed).forEach(([id, v]) => { const x = document.getElementById(id); if (x) x.value = v; });
  renderPush();
  const setPin = async () => {
    const p1 = prompt('New PIN (4–8 digits)'); if (!p1) return;
    const p2 = prompt('Type the PIN again'); if (p1 !== p2) return toast('The two PINs were different', 'bad');
    try { const r = await api('/api/pin/set', {pin: p1}); savePinToken(r.token, r.exp); S.pinSet = true; toast('PIN set', 'ok'); loadAccount(); }
    catch (e) { toast(e.message, 'bad'); }
  };
  if ($('#pinOn')) $('#pinOn').onclick = setPin;
  if ($('#pinChange')) $('#pinChange').onclick = setPin;
  if ($('#pinOff')) $('#pinOff').onclick = async () => {
    if (!confirm('Turn the PIN off?')) return;
    try { await api('/api/pin/clear', {}); S.pinSet = false; dropPinToken(); toast('PIN off', 'ok'); loadAccount(); } catch (e) { toast(e.message, 'bad'); }
  };
  $('#lmSave').onclick = async () => {
    try { const r = await api('/api/settings/limits', {daily_loss_limit: +$('#lmLoss').value || 0, max_order_value: +$('#lmMax').value || 0, lots_warn: +$('#lmLots').value || 0, max_trades_day: +$('#lmTrades').value || 5});
      S.status.limits = r.limits; toast('Limits saved', 'ok'); } catch (e) { toast(e.message, 'bad'); }
  };
  if (s.broker === 'zerodha') wireKite(s);
  if ($('#killBtn')) $('#killBtn').onclick = async () => {
    if (!kill && prompt('Stop all trading on your Dhan account for the rest of today?\nType STOP to confirm.') !== 'STOP') return;
    try { await api('/api/killswitch', {on: !kill, confirm: 'STOP'}); toast(kill ? 'Kill switch off' : 'Trading stopped for today', 'ok'); loadAccount(); } catch (e) { toast(e.message, 'bad'); }
  };
  if ($('#auSave')) $('#auSave').onclick = async () => {
    const btn = $('#auSave'); btn.disabled = true; btn.textContent = 'Logging in…';
    try { await api('/api/settings/dhan-auto', {client_id: $('#dhId').value, pin: $('#auPin').value, totp_secret: $('#auKey').value});
      $('#auPin').value = $('#auKey').value = ''; toast('Automatic login on · logged in to Dhan', 'ok'); await loadStatus(); loadAccount(); }
    catch (e) { toast(e.message, 'bad', 10000); btn.disabled = false; btn.textContent = 'Try again'; }
  };
  if ($('#auOff')) $('#auOff').onclick = async () => {
    if (!confirm('Turn automatic Dhan login off? The PIN and setup key are deleted from the server.')) return;
    try { await api('/api/settings/dhan-auto', {off: true}); toast('Automatic login off', 'ok'); loadAccount(); } catch (e) { toast(e.message, 'bad'); }
  };
  if ($('#dhSave')) $('#dhSave').onclick = async () => {
    try { await api('/api/settings/dhan', {client_id: $('#dhId').value, token: $('#dhTok').value}); $('#dhTok').value = ''; toast('Dhan connected', 'ok'); await loadStatus(); loadAccount(); } catch (e) { toast(e.message, 'bad', 8000); }
  };
  $('#logout').onclick = async () => { await api('/api/logout', {}); location.reload(); };
  $('#themeBtn').onclick = () => {
    const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    const next = cur === 'light' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('mt-theme', next); } catch (e) { /* private mode */ }
  };
  el.querySelectorAll('.item[data-key]').forEach(i => { if (i.dataset.key) i.onclick = () => openInstrument(i.dataset.key); });
}

// ---- routine: today's plan and the journal (rule ④) -------------------------------------------------------
function loadPlan() { /* the Today's plan card was taken off the watchlist */ }
async function openJournal(day) {
  let v;
  try { v = await api('/api/rules/journal' + (day ? '?day=' + day : '')); } catch (e) { return toast(e.message, 'bad'); }
  const e = v.entry || {}, s = v.summary;
  openSheet(`<div class="sh-head"><div><h2>Journal · ${esc(v.day)}</h2><div class="muted small">Two minutes. Same questions every day.</div></div><button class="sh-close">✕</button></div>
    <div class="box"><div class="kv"><span>Trades</span><b>${s.trades} (${s.wins} won)</b></div>
      <div class="kv"><span>Net P&amp;L after charges</span><b class="${cls(s.net)}">${inr(s.net)}</b></div>
      <div class="kv"><span>Charges</span><b>${inr(s.charges)}</b></div></div>
    ${v.trades.map(t => `<div class="box small"><div class="kv"><b>${esc(t.sym)}</b><b class="${cls(t.net)}">${inr(t.net)}</b></div>
      <div class="muted">${esc(t.entry.slice(11, 16))} → ${esc(t.exit.slice(11, 16))} · ${esc(t.side === 'LONG' ? 'long' : 'short')} ${t.qty}</div>
      <div>${t.in_app ? `✓ Level: ${esc(t.level || '–')} · ✓ Stop ${px(t.stop)} ${t.confirmed ? '· ✓ Waited for confirmation' : '· entered without waiting'}` : '<span class="down">Placed outside this app: no rules check</span>'}
      ${t.avg_down ? ' · <span class="down">added to a loser</span>' : ''}</div></div>`).join('') || '<div class="muted small">No finished trades today.</div>'}
    ${[...v.notes, ...v.auto_notes].map(n => `<div class="warnbox">${esc(n)}</div>`).join('')}
    <div class="section-title">Did you follow your rules?</div>
    <div class="seg" id="jFollow">${[['yes', 'Yes'], ['partly', 'Partly'], ['no', 'No']].map(([k, l]) => `<button data-v="${k}" class="${e.followed === k ? 'on' : ''}">${l}</button>`).join('')}</div>
    <div class="field"><label>What went well?</label><input id="jGood" value="${esc(e.good || '')}" placeholder="e.g. waited for the reaction at PDL"></div>
    <div class="field" style="margin-top:8px"><label>One thing to fix tomorrow (shown in tomorrow's plan)</label><input id="jFix" value="${esc(e.fix || '')}" placeholder="e.g. no trades before 9:30"></div>
    <div class="field" style="margin-top:8px"><label>How did you feel while trading? (1 calm – 5 stressed)</label>
      <div class="seg" id="jMood">${[1, 2, 3, 4, 5].map(m => `<button data-v="${m}" class="${e.mood === m ? 'on' : ''}">${m}</button>`).join('')}</div></div>
    <button class="primary" id="jSave" style="width:100%;margin-top:12px">Save journal</button>`);
  let followed = e.followed || '', mood = e.mood || 0;
  $('#jFollow').onclick = ev => { const b = ev.target.closest('button'); if (!b) return; followed = b.dataset.v; $$('#jFollow button').forEach(x => x.classList.toggle('on', x === b)); };
  $('#jMood').onclick = ev => { const b = ev.target.closest('button'); if (!b) return; mood = +b.dataset.v; $$('#jMood button').forEach(x => x.classList.toggle('on', x === b)); };
  $('#jSave').onclick = async () => {
    try { await api('/api/rules/journal', {day: v.day, followed, good: $('#jGood').value, fix: $('#jFix').value, mood}); closeSheet(); toast('Journal saved', 'ok'); }
    catch (er) { toast(er.message, 'bad'); }
  };
}

// ---- market: gainers, losers, breakouts, volume, 52-week, OI, sectors -------------------------------------
S.mk = S.view !== 'wl' ? S.view : 'gainers';
$('#mkGood').onclick = () => { S.mkGood = !S.mkGood; setPref('mkGood', S.mkGood); renderMarket(); };

async function loadMarket() {
  try { S.market = await api('/api/market'); } catch (e) { $('#mkList').innerHTML = `<div class="item muted">${esc(e.message)}</div>`; return; }
  renderMarket();
}
function pctSpan(v) { return v === null || v === undefined ? '–' : `<span class="${cls(v)}">${v > 0 ? '+' : ''}${Number(v).toFixed(2)}%</span>`; }
function renderMarket() {
  const m = S.market; if (!m) return;
  if (m.error) { $('#mkList').innerHTML = `<div class="item muted">${esc(m.error)}</div>`; return; }
  $('#mkIdx').innerHTML = m.indices.map(i => `<div class="mk-card" data-key="${esc(i.key)}"><div class="small muted">${esc(i.name)}</div>
    <b>${px(i.ltp)}</b><div class="small">${pctSpan(i.pct)}</div></div>`).join('');
  const b = m.breadth, tot = b.up + b.down + b.flat || 1;
  $('#mkBreadth').innerHTML = `<div class="mk-breadth"><div class="small"><span class="up">▲ ${b.up} up</span> · <span class="down">▼ ${b.down} down</span> · ${b.flat} flat <span class="muted">(${m.count} F&amp;O stocks · ${esc(m.at)})</span></div>
    <div class="mk-bar"><i class="u" style="width:${100 * b.up / tot}%"></i><i class="d" style="width:${100 * b.down / tot}%"></i></div></div>`;
  const row = (r, right, sub) => `<div class="item" data-key="${esc(r.key)}"><div class="grow"><div class="name">${esc(r.sym)} <span class="tag">${esc(r.sector)}</span></div>
      <div class="sub">${sub || ''}</div></div><div class="right"><div class="ltp">₹${px(r.ltp)}</div><div class="chg">${right}</div></div></div>`;
  let html = '', note = '';
  const k = S.mk;
  const L = name => (S.mkGood ? m[name] : (m[name + '_all'] || m[name])) || [];
  const lq = m.liq || {};
  $('#mkGood').classList.toggle('on', S.mkGood);
  $('#mkGood').textContent = (S.mkGood ? '✓ ' : '') + 'F&O · good volume only';
  $('#mkRule').innerHTML = S.mkGood ? `Good volume: ₹${lq.min_turnover_cr} Cr+ and ${lq.min_avg_lakh} lakh+ shares a day (20-day average), and today ≥ ${lq.min_rvol}× usual so far. ${m.good_count} of ${m.count} pass. <a href="#" id="mkRuleEdit">Change</a>` : '';
  if ($('#mkRuleEdit')) $('#mkRuleEdit').onclick = async e => {
    e.preventDefault();
    const a = prompt('Minimum average traded value a day (₹ crore)', lq.min_turnover_cr); if (a === null) return;
    const b = prompt('Minimum average shares a day (lakh)', lq.min_avg_lakh); if (b === null) return;
    const c = prompt('Today at least this × usual volume so far', lq.min_rvol); if (c === null) return;
    try { await api('/api/market/liquidity', {min_turnover_cr: +a, min_avg_lakh: +b, min_rvol: +c}); toast('Saved', 'ok'); loadMarket(); } catch (er) { toast(er.message, 'bad'); }
  };
  if (k === 'gainers' || k === 'losers') {
    html = L(k).map(r => row(r, pctSpan(r.pct), `${r.chg > 0 ? '+' : ''}₹${px(r.chg)}${r.rvol ? ` · volume ${r.rvol}× usual` : ''}${r.turnover_cr ? ` · ₹${r.turnover_cr.toLocaleString('en-IN')} Cr/day` : ''}`)).join('');
  } else if (k === 'volume') {
    html = L('volume').map(r => row(r, `<b>${r.rvol}×</b> volume`, `${pctSpan(r.pct)} · ${big(r.vol)} traded`)).join('');
    note = 'Today\'s volume against the 20-day average, adjusted for how much of the day has gone. 2× or more.';
    if (!m.daily_ready) note = 'Waiting for the daily candles (the auto-trader downloads them; a few minutes after the first start).';
  } else if (k === 'highs' || k === 'lows') {
    const hi = k === 'highs';
    html = L(k).map(r => row(r, pctSpan(r.pct), (hi ? r.new_high : r.new_low) ? `<b class="${hi ? 'up' : 'down'}">New 52-week ${hi ? 'high' : 'low'} today</b>` :
      `${Math.abs(hi ? r.from_high_pct : r.from_low_pct).toFixed(2)}% from the 52-week ${hi ? 'high' : 'low'} ₹${px(hi ? r.hi52 : r.lo52)}`)).join('');
    note = `New 52-week ${hi ? 'highs' : 'lows'} today, and stocks within 2% of one.`;
    if (!m.daily_ready) note = 'Waiting for the daily candles (a few minutes after the first start).';
  } else if (k === 'breakouts') {
    html = L('breakouts').map(x => `<div class="item" data-key="${esc(x.key)}"><div class="grow">
      <div class="name">${esc(x.sym)} <span class="pill ${x.side === 'up' ? 'ok' : 'bad'}">${x.side === 'up' ? '▲ BREAKOUT' : '▼ BREAKDOWN'}</span></div>
      <div class="sub">${esc(x.at)} candle closed ${x.side === 'up' ? 'above' : 'below'} ${esc(x.level_name)} ₹${px(x.level)} · ${x.vol_x}× the day's average volume</div></div>
      <div class="right"><div class="ltp">₹${px(x.close)}</div><div class="chg ${x.side === 'up' ? 'up' : 'down'}">${x.beyond_pct > 0 ? '+' : ''}${x.beyond_pct}% beyond</div></div></div>`).join('');
    note = `The first 15-minute candle (9:15–9:30) is the range; a later 15-minute close above its high (or below its low) is a breakout. Also closes through yesterday's high or low. Newest first.${m.breakouts_at ? ' Checked at ' + m.breakouts_at + '.' : ''}${m.job ? ' ' + m.job + '…' : ''}`;
  } else if (k === 'buildup') {
    const order = ['Long build-up', 'Short build-up', 'Short covering', 'Long unwinding'];
    const what = {'Long build-up': 'price ↑ OI ↑ (fresh buying)', 'Short build-up': 'price ↓ OI ↑ (fresh selling)',
      'Short covering': 'price ↑ OI ↓ (shorts exiting)', 'Long unwinding': 'price ↓ OI ↓ (longs exiting)'};
    html = order.filter(o => (m.buildup[o] || []).length).map(o => `<div class="item" style="cursor:default;background:var(--bg2)"><b>${o}</b> <span class="muted small">${what[o]}</span></div>` +
      m.buildup[o].map(r => row(r, pctSpan(r.pct), `futures OI ${r.oi_pct > 0 ? '+' : ''}${r.oi_pct}% · ${big(r.oi)}`)).join('')).join('');
    note = 'Current-month futures: price and open interest against yesterday.';
    if (!m.oi_ready) note = 'Reading yesterday\'s futures open interest (about a minute after the start).' + (m.job ? ' ' + m.job + '…' : '');
  } else if (k === 'sectors') {
    const mx = Math.max(0.5, ...m.sectors.map(s => Math.abs(s.pct)));
    html = `<div class="item" style="cursor:default;display:block"><table class="bars">${m.sectors.map(s => `<tr><td class="l">${esc(s.name)}<div class="small muted">${s.up}/${s.n} up</div></td>
      <td class="bar"><div class="wrap"><div class="half neg">${s.pct < 0 ? `<div class="b" style="width:${Math.abs(s.pct) / mx * 100}%;background:var(--down)"></div>` : ''}</div>
      <div class="half">${s.pct > 0 ? `<div class="b" style="width:${s.pct / mx * 100}%;background:var(--up)"></div>` : ''}</div></div></td>
      <td class="r">${pctSpan(s.pct)}</td></tr>`).join('')}</table></div>`;
    note = 'Average % change of each sector\'s F&O stocks today.';
  }
  $('#mkNote').innerHTML = note;
  $('#mkList').innerHTML = html || '<div class="item muted">Nothing here right now.</div>';
}
$('#mkList').onclick = e => { const r = e.target.closest('[data-key]'); if (r && r.dataset.key) openInstrument(r.dataset.key); };
$('#mkIdx').onclick = e => { const r = e.target.closest('[data-key]'); if (r) openInstrument(r.dataset.key); };

// ---- auto-trader ----------------------------------------------------------------------------------------------
async function autoAct(act, body) {
  try { const r = await api('/api/auto/' + act, body || {}); renderAuto(r.auto); return true; }
  catch (e) { toast(e.message, 'bad', 7000); return false; }
}
async function loadAuto() {
  try { renderAuto(await api('/api/auto')); } catch (e) { $('#auto').innerHTML = `<div class="badbox">${esc(e.message)}</div>`; }
}
function renderAuto(a) {
  S.auto = a;
  const c = a.settings, bt = a.backtest, live = a.mode === 'live';
  const status = a.halted ? `<span class="pill bad">STOPPED</span> ${esc(a.halted)}` : a.armed ? '<span class="pill ok">RUNNING</span>' : '<span class="pill">PAUSED</span>';
  const pos = a.positions.map(p => {
    const pl = p.booked + p.left * ((p.ltp || p.entry) - p.entry);
    return `<div class="item" style="cursor:default;align-items:flex-start"><div class="grow">
      <div class="name">${esc(p.sym)} <span class="tag">MTF</span><span class="tag">${p.mode.toUpperCase()}</span></div>
      <div class="sub">${p.left}/${p.qty} @ ₹${px(p.entry)} · LTP ₹${px(p.ltp)} · day ${p.sessions + 1} of 10</div>
      <div class="sub">Stop ₹${px(p.sl)}${p.half ? ' (at cost)' : ''} · T1 ₹${px(p.t1)}${p.half ? ' ✓' : ''} · T2 ₹${px(p.t2)}
        ${p.mode === 'live' ? (p.stop_kind === 'gtt' ? ' · stop held at Dhan (GTT)' : p.stop_kind === 'day' ? ' · day stop order at Dhan' : ' · <b class="down">no stop order at Dhan</b>') : ''}</div>
    </div><div class="right"><div class="ltp ${cls(pl)}">${inr(pl, 2)}</div></div></div>`;
  }).join('');
  const setups = a.setups.map(s => `<div class="item" style="cursor:default"><div class="grow"><div class="name">${esc(s.sym)} <span class="tag">score ${s.score}</span></div>
      <div class="sub">Buy above ${px(s.entry)} · stop ${px(s.sl)} · T1 ${px(s.t1)} · T2 ${px(s.t2)} · from ${esc(s.made)}${s.order ? ' · order #' + esc(s.order) : s.qty ? ' · paper order ' + s.qty : ''}</div>
      <div class="sub">${esc((s.why || []).slice(0, 3).join(' · '))}</div></div></div>`).join('');
  const closed = a.closed.slice(0, 25).map(t => `<div class="item" style="cursor:default;padding:8px 14px"><div class="grow">
      <div class="name">${esc(t.sym)} <span class="tag">${t.mode.toUpperCase()}</span></div>
      <div class="sub">${esc(t.opened.slice(0, 10))} → ${esc(t.closed.slice(0, 10))} · ${t.qty} @ ${px(t.entry)} → ${px(t.exit)} · ${esc(t.why)}</div></div>
      <div class="right"><div class="${cls(t.net)}">${inr(t.net)}</div><div class="small muted">${t.r}R</div></div></div>`).join('');
  const btRows = bt && bt.rows ? `<table class="bars"><tr class="small muted"><td>Min score</td><td class="r">Trades</td><td class="r">Won</td><td class="r">After costs</td><td class="r">Later days</td><td class="r">t</td></tr>
      ${bt.rows.map(r => `<tr${r.score === bt.score ? ' style="font-weight:700"' : ''}><td>${r.score || 'any'}${r.score === bt.score ? ' ★' : ''}</td><td class="r">${r.all.trades}</td><td class="r">${r.all.win_rate}%</td>
        <td class="r ${cls(r.all.net)}">${inrShort(r.all.net)}</td><td class="r ${cls(r.late.net)}">${inrShort(r.late.net)}</td><td class="r">${r.late.t_stat}</td></tr>`).join('')}</table>` : '';
  const dis = a.locked ? 'disabled' : '';
  const swing = `
    <div class="pnl-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <div><span class="pill ${live ? 'bad' : 'warn'}" style="font-size:13px">${live ? 'LIVE · real orders' : 'PAPER · no real orders'}</span> ${status}</div>
        <div class="ord-actions" style="margin:0">
          ${a.armed ? '<button id="auPause">Pause</button>' : `<button id="auStart" class="primary" style="padding:6px 14px">${a.halted ? 'Restart' : 'Start'}</button>`}
        </div></div>
      <div class="kpis" style="margin:12px 0 0"><div class="kpi"><div class="l">${live ? 'Live' : 'Paper'} result</div><div class="v ${cls(a.summary.net)}">${inrShort(a.summary.net)}</div><div class="s">${a.summary.trades} trades · ${a.summary.win_rate}% won</div></div>
        <div class="kpi"><div class="l">Capital · risk a trade</div><div class="v">${inrShort(c.capital)}</div><div class="s">${c.risk_pct}% = ${inr(c.capital * c.risk_pct / 100)} at the stop</div></div></div>
      ${c.hands_off ? '<div class="muted small" style="margin-top:8px">Hands off: while the bot is on, manual orders can only close positions.</div>' : ''}
      ${a.locked ? '<div class="muted small">Market open: settings and mode are locked until 3:30 PM. Pause works any time.</div>' : ''}
    </div>
    <div class="card"><h3>The setup</h3><p class="muted small" style="margin:0">Swing buys from the scanner's daily-chart rules (trend + imbalance zone + price-action trigger), held up to 10 sessions on <b>MTF</b>.
      At 3:10 PM it keeps only the <b>top ${c.max_new_per_day}</b> setup${c.max_new_per_day > 1 ? 's' : ''} scoring <b>${c.min_score}+</b>; at most ${c.max_positions} open.
      Buy above the trigger high (not chased on a gap), stop-loss sent to Dhan as a GTT order, half sold at T1 and the stop moved to cost, the rest at T2.
      Size: ${c.risk_pct}% risk per trade; each position ≤ ${c.per_trade_cap_x}× capital, all ≤ ${c.total_cap_x}× (MTF margin). Stops itself after a ${c.max_drawdown_pct}% drawdown.</p></div>
    <div class="card"><h3>Edge check (backtest) ${bt ? (bt.passed ? '<span class="pill ok">PASSED</span>' : '<span class="pill bad">NO EDGE YET</span>') : ''}</h3>
      ${bt ? `<p class="small" style="margin:0 0 8px">${esc(bt.why)}</p><div class="muted small">${bt.stocks || ''} stocks · ${esc(bt.from || '')} to ${esc(bt.to || '')} · chosen on days before ${esc(bt.split || '')}, checked on the days after · costs 0.25% + MTF interest · ran ${esc(bt.ran_at || '')}</div>${btRows}` :
        '<p class="muted small">Not run yet. It needs about 2 years of daily candles for every F&amp;O stock (a few minutes).</p>'}
      <div class="ord-actions"><button id="auBt" ${a.job.running ? 'disabled' : ''}>${a.job.running ? 'Running… ' + esc(a.job.msg) : 'Run backtest now'}</button></div></div>
    <div class="card"><h3>Going live</h3>
      ${live ? '<p class="small">Live: real MTF orders on your Dhan account.</p><div class="ord-actions"><button id="auPaper" ' + dis + '>Back to paper</button></div>' :
        `<p class="small" style="margin:0">Paper sessions: <b>${a.paper_days} of ${c.paper_sessions_required}</b>.
          ${a.live_blockers.length ? 'Not yet: ' + esc(a.live_blockers.join('; ')) + '.' : '<b class="up">Ready.</b> Start with the same small capital and watch the first trades in Dhan.'}</p>
          <div class="ord-actions"><button id="auLive" class="danger" ${a.live_blockers.length || a.locked ? 'disabled' : ''}>Go live (real orders)</button></div>`}
    </div>
    <div class="section-title">Setups waiting to trigger</div><div class="list">${setups || '<div class="item muted">None. New ones are picked at 3:10 PM.</div>'}</div>
    <div class="section-title">Open positions</div><div class="list">${pos || '<div class="item muted">None.</div>'}</div>
    ${a.positions.length ? '<div class="row-end"><button id="auClose" class="danger ghost">Close all bot positions</button></div>' : ''}
    <div class="section-title">Finished trades</div><div class="list">${closed || '<div class="item muted">None yet.</div>'}</div>
    <div class="section-title">Settings</div>
    <div class="box"><div class="formrow">
      ${[['capital', 'Capital (₹)'], ['risk_pct', 'Risk per trade (% of capital)'], ['max_positions', 'Open positions at most (1–2)'], ['max_new_per_day', 'New setups a day (1–2)'],
         ['min_score', 'Minimum score (empty = backtest’s choice)'], ['per_trade_cap_x', 'One position at most (× capital)'], ['total_cap_x', 'All positions at most (× capital)'],
         ['max_drawdown_pct', 'Stop the bot after a drawdown of (%)'], ['paper_sessions_required', 'Paper sessions before live']]
        .map(([k, l]) => `<div class="field"><label>${l}</label><input data-set="${k}" inputmode="decimal" value="${k === 'min_score' && !(S.auto.settings_raw || {}).min_score ? '' : c[k] ?? ''}" ${dis}></div>`).join('')}
      </div>
      <label class="toggle"><input type="checkbox" id="auHands" ${c.hands_off ? 'checked' : ''} ${dis}> Hands off: while the bot is on, I can only close positions by hand</label>
      <button class="ghost" id="auSave" ${dis}>Save settings</button></div>
    <div class="section-title">Bot log</div>
    <div class="box small" style="max-height:300px;overflow:auto">${a.log.map(l => `<div class="kv"><span>${esc(l.at)}</span><span class="${l.kind === 'error' ? 'down' : l.kind === 'warn' ? '' : ''}" style="text-align:right;max-width:75%">${esc(l.msg)}</span></div>`).join('') || '<span class="muted">Nothing yet.</span>'}</div>`;
  $('#auto').innerHTML = (a.klb ? klbHtml(a.klb) : '') + (c.only_klb
    ? `<details class="card" id="auSwing"${S.auSwingOpen ? ' open' : ''}><summary><b>Old swing bot</b> <span class="muted small">· switched off: takes no new trades (any open positions are still looked after)</span></summary>${swing}</details>`
    : swing);
  if (a.klb) klbBind(a.klb);
  const sw = $('#auSwing'); if (sw) sw.ontoggle = () => { S.auSwingOpen = sw.open; };
  const on = (id, f) => { const el = $('#' + id); if (el) el.onclick = f; };
  on('auStart', () => autoAct('arm', {on: true}));
  on('auPause', () => autoAct('arm', {on: false}));
  on('auBt', () => autoAct('backtest').then(() => setTimeout(loadAuto, 1500)));
  on('auPaper', () => autoAct('mode', {mode: 'paper'}));
  on('auLive', () => { const v = prompt('The bot will place REAL MTF orders on your Dhan account.\nType LIVE to confirm.'); if (v === 'LIVE') autoAct('mode', {mode: 'live', confirm: 'LIVE'}); });
  on('auClose', () => { const v = prompt('Sell every bot position at market now?\nType CLOSE to confirm.'); if (v === 'CLOSE') autoAct('close-all', {confirm: 'CLOSE'}); });
  on('auSave', () => {
    const b = {hands_off: $('#auHands').checked};
    $$('[data-set]').forEach(i => { b[i.dataset.set] = i.value.trim() === '' ? (i.dataset.set === 'min_score' ? null : undefined) : +i.value; });
    autoAct('settings', b).then(ok => ok && toast('Settings saved', 'ok'));
  });
  if (a.job.running || (a.klb && a.klb.job.running)) setTimeout(() => S.tab === 'auto' && loadAuto(), 2500);
}

// ---- HTF-KLB intraday bot (klbauto.py): the auto-trader's only setup --------------------------------------
const KLB_SIDE = s => s === 'long' ? '<span class="pill ok">LONG · calls</span>' : s === 'short' ? '<span class="pill bad">SHORT · puts</span>' : '<span class="pill">waiting</span>';
function klbHtml(k) {
  const live = k.mode === 'live', td = k.today || {}, r = k.rules;
  const pos = k.positions.map(p => {
    const pl = (p.prem - p.prem_in) * p.qty;
    return `<div class="item" style="cursor:default;align-items:flex-start"><div class="grow">
      <div class="name">${esc(p.opt_name)} <span class="tag">${p.mode.toUpperCase()}</span>${p.status === 'buying' ? '<span class="tag">order sent</span>' : ''}</div>
      <div class="sub">${esc(p.sym)} ${p.side} from ${px(p.entry)} · now ${px(p.ltp)} · ×${p.qty} bought @ ₹${px(p.prem_in)}, now ₹${px(p.prem)}</div>
      <div class="sub">Stop ${px(p.sl)}${p.cost ? ' (at cost)' : ''} · 1:1 ${px(p.t1)}${p.cost ? ' ✓' : ''} · target ${px(p.target)} · ${esc(p.sector)}</div>
    </div><div class="right"><div class="ltp ${cls(pl)}">${inr(pl, 2)}</div></div></div>`;
  }).join('');
  const closed = k.closed.slice(0, 20).map(t => `<div class="item" style="cursor:default;padding:8px 14px"><div class="grow">
      <div class="name">${esc(t.opt_name)} <span class="tag">${t.mode.toUpperCase()}</span></div>
      <div class="sub">${esc(t.opened)} → ${esc(t.closed.slice(11))} · ${esc(t.sym)} ${px(t.entry)} → ${px(t.exit)} · ₹${px(t.prem_in)} → ₹${px(t.prem_out)} · ${esc(t.why)}</div></div>
      <div class="right"><div class="${cls(t.net)}">${inr(t.net)}</div><div class="small muted">${t.r}R</div></div></div>`).join('');
  const watch = (td.watch || []).map(w => `<div class="kv"><span>${esc(w.sym)} ${pctSpan(w.pct)}</span><span class="muted" style="text-align:right;max-width:65%">${esc(w.why)}</span></div>`).join('');
  return `
    <div class="pnl-card" id="klbCard">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <div><b>HTF-KLB intraday</b> <span class="pill ${live ? 'bad' : 'warn'}">${live ? 'LIVE · real orders' : 'PAPER · no real orders'}</span>
          ${k.armed ? '<span class="pill ok">RUNNING</span>' : '<span class="pill">PAUSED</span>'}</div>
        <div class="ord-actions" style="margin:0">${k.armed ? '<button id="kbPause">Pause</button>' : '<button id="kbStart" class="primary" style="padding:6px 14px">Start</button>'}</div></div>
      <div class="kpis" style="margin:12px 0 0">
        <div class="kpi"><div class="l">Today</div><div class="v">${KLB_SIDE(td.side)}</div><div class="s">NIFTY ${td.nifty === null || td.nifty === undefined ? '—' : (td.nifty > 0 ? '+' : '') + td.nifty + '%'} · ${td.trades || 0} of ${r.max_trades} trades${td.sector ? ' · ' + esc(td.sector.name) + ' ' + td.sector.pct + '%' : ''}</div></div>
        <div class="kpi"><div class="l">${live ? 'Live' : 'Paper'} result</div><div class="v ${cls(k.summary.net)}">${inrShort(k.summary.net)}</div><div class="s">${k.summary.trades} trades · ${k.summary.win_rate}% won</div></div></div>
    </div>
    <div class="card"><h3>The setup (the only one the auto-trader takes)</h3><p class="muted small" style="margin:0">
      From ${r.start} (10 min after the open): NIFTY up ${r.nifty}% or more → longs on the <b>top gainers</b>; down ${r.nifty}% or more → shorts on the <b>top losers</b>; in between it keeps checking.
      Good-volume F&amp;O stocks only, in the <b>sector moving most</b> that way. A stock just below or just above the <b>green line</b> (previous hourly high; <b>red line</b> = hourly low for shorts) on 5-minute candles;
      the <b>next 5-minute candle must close green</b> above the line (red below it for shorts). Buys <b>1 lot of the ATM call</b> (put for shorts). Stop = that candle's low (high);
      target <b>1:2</b>; at <b>1:1</b> the stop moves to cost. At most ${r.max_trades} trades a day, none after ${r.last_entry}, all out at ${r.square_off}. Stop and target are read on the stock's futures price.</p></div>
    ${watch ? `<div class="section-title">Last check ${esc(td.checked || '')}</div><div class="box small">${watch}</div>` : ''}
    <div class="section-title">HTF-KLB open trades</div><div class="list">${pos || '<div class="item muted">None.</div>'}</div>
    ${k.positions.length ? '<div class="row-end"><button id="kbClose" class="danger ghost">Close all HTF-KLB trades</button></div>' : ''}
    <div class="section-title">HTF-KLB finished trades</div><div class="list">${closed || '<div class="item muted">None yet.</div>'}</div>
    ${klbBtHtml(k)}
    <div class="card"><h3>Paper or live</h3>
      ${live ? '<p class="small">Live: real option orders on your Dhan account.</p><div class="ord-actions"><button id="kbPaper" ' + (k.locked ? 'disabled' : '') + '>Back to paper</button></div>'
        : `<p class="small" style="margin:0">Paper: trades are recorded at live option prices; nothing is sent to Dhan. ${k.demo ? 'Live isn’t possible on the demo account.' : 'Switch to live after 3:30 PM once you’re happy with the paper trades.'}</p>
          <div class="ord-actions"><button id="kbLive" class="danger" ${k.locked || k.demo ? 'disabled' : ''}>Go live (real orders)</button></div>`}</div>
    <div class="section-title">HTF-KLB log</div>
    <div class="box small" style="max-height:240px;overflow:auto">${k.log.map(l => `<div class="kv"><span>${esc(l.at)}</span><span class="${l.kind === 'error' ? 'down' : ''}" style="text-align:right;max-width:75%">${esc(l.msg)}</span></div>`).join('') || '<span class="muted">Nothing yet.</span>'}</div>`;
}
function klbBtHtml(k) {
  const bt = k.backtest, job = k.job || {};
  const today = new Date(Date.now() + 330 * 60000).toISOString().slice(0, 10);
  const days = bt ? bt.days.map(d => `<div class="box kb-day" style="margin-bottom:8px">
      <div class="kv"><b>${esc(d.day)}</b><span>${KLB_SIDE(d.side)} <span class="muted small">NIFTY ${d.nifty === null ? '—' : (d.nifty > 0 ? '+' : '') + d.nifty + '%'}${d.side_at ? ' at ' + esc(d.side_at) : ''}</span></span></div>
      ${d.trades.map(t => `<div class="kb-trade" style="border-top:1px solid var(--line);padding-top:6px;margin-top:6px">
        <div class="kv"><span><b>${esc(t.sym)}</b> ${t.side === 'long' ? 'buy ATM CE' : 'buy ATM PE'} <span class="muted">· ${esc(t.sector)}${t.sector_pct !== null ? ' ' + t.sector_pct + '%' : ''} · stock ${pctSpan(t.stock_pct)}</span></span><b class="${cls(t.r)}">${t.r > 0 ? '+' : ''}${t.r}R</b></div>
        <div class="small muted">Line ${px(t.line)} · setup ${esc(t.setup)}, entry candle ${esc(t.candle)} → in at ${esc(t.at)} @ ${px(t.entry)} · stop ${px(t.stop)} · target ${px(t.side === 'long' ? t.entry + 2 * t.risk : t.entry - 2 * t.risk)}</div>
        <div class="small">Out ${esc(t.exit_at)} @ ${px(t.exit)} · ${esc(t.why)}${t.cost ? ' (stop had moved to cost)' : ''} · ${t.points > 0 ? '+' : ''}${t.points} pts${t.lot ? ` · 1 lot (${t.lot}) about <b class="${cls(t.option_est)}">${inr(t.option_est)}</b>` : ''}</div></div>`).join('')}
      ${(d.notes || []).map(n => `<div class="small muted">${esc(n)}</div>`).join('')}</div>`).join('') : '';
  const s = bt && bt.summary;
  return `<div class="card" id="kbBt"><h3>Day-wise backtest</h3>
    <p class="muted small" style="margin:0 0 8px">Replays this exact setup on past 5-minute candles of every F&amp;O stock: NIFTY's side, the leading sector and top movers as they stood at each candle, then the trades it would have given that day.
      Option rupees are an estimate (an ATM option moves about half the stock's points, less ₹40 charges).</p>
    <div class="formrow"><div class="field"><label>Day</label><input type="date" id="kbDay" max="${today}" value="${esc(S.kbDay || '')}"></div>
      <div class="field"><label>or the last</label><select id="kbLast">${[1, 5, 10, 20].map(n => `<option value="${n}"${n === 5 ? ' selected' : ''}>${n} session${n > 1 ? 's' : ''}</option>`).join('')}</select></div></div>
    <div class="ord-actions"><button id="kbBtDay" ${job.running ? 'disabled' : ''}>Show that day</button><button id="kbBtLast" ${job.running ? 'disabled' : ''}>Run last sessions</button></div>
    ${job.running ? `<div class="small muted" id="kbJob">Running… ${esc(job.msg)}</div>` : job.msg ? `<div class="small down">${esc(job.msg)}</div>` : ''}
    ${s ? `<div class="small" style="margin:8px 0"><b>${s.trades}</b> trades in ${s.days} session${s.days > 1 ? 's' : ''} · ${s.won} won · <b class="${cls(s.r)}">${s.r > 0 ? '+' : ''}${s.r}R</b> · options about <b class="${cls(s.option_est)}">${inr(s.option_est)}</b> <span class="muted">· ${bt.stocks} stocks · ran ${esc(bt.ran_at)}</span></div>` : ''}
    <div id="kbDays">${days}</div></div>`;
}
function klbBind(k) {
  const on = (id, f) => { const el = $('#' + id); if (el) el.onclick = f; };
  on('kbStart', () => autoAct('klb-arm', {on: true}));
  on('kbPause', () => autoAct('klb-arm', {on: false}));
  on('kbPaper', () => autoAct('klb-mode', {mode: 'paper'}));
  on('kbLive', () => { const v = prompt('The HTF-KLB bot will buy REAL options (1 lot) on your Dhan account.\nType LIVE to confirm.'); if (v === 'LIVE') autoAct('klb-mode', {mode: 'live', confirm: 'LIVE'}); });
  on('kbClose', () => { const v = prompt('Sell every HTF-KLB option now?\nType CLOSE to confirm.'); if (v === 'CLOSE') autoAct('klb-close', {confirm: 'CLOSE'}); });
  on('kbBtDay', () => { const d = $('#kbDay').value; if (!d) return toast('Pick a day first', 'bad'); S.kbDay = d; autoAct('klb-backtest', {day: d}).then(ok => ok && setTimeout(loadAuto, 1500)); });
  on('kbBtLast', () => autoAct('klb-backtest', {last: +$('#kbLast').value}).then(ok => ok && setTimeout(loadAuto, 1500)));
}


// ---- Quick: a stock's 1-OTM option, a limit buy, and the stop-loss placed once it fills ---------------------
S.qk = null;
let qkUlsLoaded = false;
// ---- screener: the Meridian scanner's intraday and swing picks --------------------------------------------
S.scSeg = (() => { try { return localStorage.getItem('mt-scSeg2') || 'best'; } catch (e) { return 'best'; } })();
let scUlsLoaded = false;
async function loadScreener() {
  if (!scUlsLoaded) {
    api('/api/underlyings').then(r => { $('#scUls').innerHTML = (r.list || []).filter(u => !/NIFTY|SENSEX|BANKEX|VIX/.test(u))
      .map(u => `<option value="${esc(u)}">`).join(''); scUlsLoaded = true; }).catch(() => {});
  }
  let v;
  try { v = await api('/api/screener'); } catch (e) { v = {ok: false, error: e.message}; }
  S.sc = v;
  if (S.tab === 'screener') { renderScreener(); if (S.scSeg === 'intraday' && v.ok) applyFocus('intraday'); }
}
function scLevels(x) {
  const t = x.t2 && x.t2 !== x.t1 ? `${px(x.t1)} / ${px(x.t2)}` : px(x.t1);
  return `<div class="sc-lv"><span>Entry <b>${px(x.entry)}</b></span><span>SL <b class="down">${px(x.sl)}</b></span><span>Exit <b class="up">${t}</b></span></div>`;
}
function scStatus(x) {
  if (x.r !== null && x.r !== undefined) return `<span class="sc-st ${cls(x.r)}">${x.r > 0 ? '+' : ''}${x.r}R</span>`;
  const s = x.status || '', c = /^Not /i.test(s) ? '' : /SL|stop/i.test(s) ? 'down' : /T1|T2|Triggered|Target/i.test(s) ? 'up' : '';
  return `<span class="sc-st ${c}">${esc(s.replace('Waiting for trigger', 'Waiting'))}</span>`;
}
// Intraday / Swing ranking: live picks (waiting, triggered, T1 hit) first, finished ones after; best score first.
function scFinished(x) { return x.r !== null && x.r !== undefined || /SL|T2|Not triggered|Cancel|closed|exit/i.test(x.status || ''); }
function scRank(rows) {
  return rows.map((x, i) => [x, i]).sort((a, b) => (scFinished(a[0]) - scFinished(b[0])) || ((b[0].score || 0) - (a[0].score || 0)) || (a[1] - b[1])).map(p => p[0]);
}
function scoreBadge(sc) {
  if (sc === null || sc === undefined) return '';
  const n = Math.round(sc);
  return `<span class="sc-score ${n >= 70 ? 'hi' : n >= 50 ? 'mid' : 'lo'}" title="Quality score">${n}</span>`;
}
function scRows(rows, empty) {
  if (!rows.length) return `<div class="muted small sc-empty">${empty}</div>`;
  return `<div class="list sc-list">${rows.map((x, i) => `<div class="item sc-row ${scFinished(x) ? 'sc-done' : ''}" data-sci="${i}" data-sym="${esc(x.sym)}">
      <div class="sc-top">${scoreBadge(x.score)}<b>${esc(x.sym)}</b> <span class="pill ${x.side === 'BUY' ? 'buy' : 'sell'}">${x.side}</span>${x.nifty === 'against' ? '<span class="pill warn">against NIFTY</span>' : ''}${scStatus(x)}</div>
      ${scLevels(x)}
      ${x.opt ? `<div class="sc-opt">Option <b>${esc(x.opt.label)}</b> · entry ${px(x.opt.entry)} · SL <span class="down">${px(x.opt.sl)}</span> · T1 <span class="up">${px(x.opt.t1)}</span>${x.opt.lot ? ` · lot ${x.opt.lot}` : ''}</div>` : ''}
      <div class="sc-btns"><button class="ghost sm" data-scs="${i}">Trade stock</button>${x.opt && x.opt.key ? `<button class="ghost sm" data-sco="${i}">Buy ${esc(x.opt.label)}</button>` : ''}<span class="muted small">tap for chart &amp; options</span></div>
    </div>`).join('')}</div>`;
}
// ---- news, deals and upcoming events on a stock (the scanner's own helpers, via /api/news) ----------------
S.news = {};
function ago(ts) {
  if (!ts) return '';
  const m = Math.max(1, Math.round((Date.now() / 1000 - ts) / 60));
  return m < 60 ? m + 'm' : m < 1440 ? Math.round(m / 60) + 'h' : Math.round(m / 1440) + 'd';
}
function evDate(d) { return new Date(d + 'T00:00').toLocaleDateString('en-IN', {day: 'numeric', month: 'short'}); }
function newsLine(sym, fallback, flags) {                   // one compact line on a list row
  const n = S.news[sym] || {}, items = (n.news && n.news.length ? n.news : fallback) || [], up = n.upcoming || [];
  const bits = [];
  for (const e of up.slice(0, 1)) bits.push(`<span class="nw-up">📅 ${esc(evDate(e.date))} ${esc(e.purpose)}</span>`);
  for (const f of (flags || []).filter(f => !f.ok).slice(0, 1)) bits.push(`<span class="down">⚠ ${esc(f.text)}</span>`);
  const deal = items.find(x => x.deal), top = deal || items[0];
  if (top) bits.push(`<span class="nw-h ${top.tone === 'bad' ? 'down' : top.tone === 'good' ? 'up' : ''}">${top.deal ? '🤝' : '📰'} ${esc(top.title)}${top.ts ? ` <span class="muted">· ${ago(top.ts)}</span>` : ''}</span>`);
  return bits.length ? `<div class="sc-news">${bits.join('')}</div>` : '';
}
function newsBlock(sym) {                                   // the full list, on a stock's sheet and the stock check
  const n = S.news[sym];
  if (!n) return '<div class="muted small">Loading news…</div>';
  const up = n.upcoming || [], items = n.news || [];
  if (!up.length && !items.length) return '<div class="muted small">No news in the last 7 days and nothing scheduled in the next 30.</div>';
  return `${up.map(e => `<div class="nw-row"><span class="nw-up">📅 ${esc(evDate(e.date))}</span> ${esc(e.purpose)}</div>`).join('')}
    ${items.map(x => `<a class="nw-row" href="${esc(x.link || '#')}" target="_blank" rel="noopener noreferrer">
      <span class="${x.tone === 'bad' ? 'down' : x.tone === 'good' ? 'up' : ''}">${x.deal ? '🤝 ' : x.results ? '📊 ' : ''}${esc(x.title)}</span>
      <span class="muted small"> · ${esc(x.source || '')} ${ago(x.ts)}</span></a>`).join('')}`;
}
async function loadNews(syms, done) {
  const need = [...new Set(syms)].filter(s => s && !S.news[s]).slice(0, 20);
  if (!need.length) return;
  need.forEach(s => { S.news[s] = S.news[s] || null; });
  let r;
  try { r = await api('/api/news?syms=' + encodeURIComponent(need.join(','))); } catch (e) { return; }
  for (const x of r.stocks || []) S.news[x.sym] = x;
  need.forEach(s => { if (!S.news[s]) S.news[s] = {news: [], upcoming: []}; });
  if (done) done();
}
function scStats(live, bt) {
  const f = (a, k, sfx = '') => (!a || a[k] === null || a[k] === undefined ? '–' : a[k] + sfx);
  const c = (a, k) => (a && a[k] !== null && a[k] !== undefined ? cls(a[k]) : '');
  const row = (label, k, sfx, colour) => `<tr><td>${label}</td><td class="${colour ? c(live, k) : ''}">${f(live, k, sfx)}</td><td class="${colour ? c(bt, k) : ''}">${f(bt, k, sfx)}</td></tr>`;
  return row('Trades', 'closed', '') + row('Win rate', 'win_rate', '%') + row('Avg per trade', 'avg_r', 'R', 1) +
    row('Total', 'total_r', 'R', 1) + row('Profit factor', 'profit_factor', '') +
    `<tr><td>Max drawdown</td><td>–</td><td class="down">${f(bt, 'max_drawdown', 'R')}</td></tr>`;
}
function scMonth(m) {
  return m ? new Date(m + '-01T00:00').toLocaleDateString('en-IN', {month: 'short', year: 'numeric'}) : 'this month';
}
// HTF-KLB on every F&O stock: today's crossings of the green / red line on the 15-minute chart
async function loadKlbScan() {
  try { S.klbScan = await api('/api/klb'); } catch (e) { S.klbScan = {rows: [], error: e.message}; }
  try { localStorage.setItem('mt-klb-opts', JSON.stringify(S.klbScan.opts || {})); } catch (e) { /* private mode */ }
  if (S.tab === 'screener' && S.scSeg === 'klb') { renderScreener(); applyFocus('klb'); }
}
function renderKlbScan(el) {
  const v = S.klbScan;
  if (!v) { el.innerHTML = '<div class="muted small">Loading…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  const all = v.rows || [], sig = all.filter(r => r.signal), only = pref('klbSigOnly', false), showAll = pref('klbAll', false);
  const best = all.filter(r => (r.score || 0) >= 50);
  const rows = (only ? sig : all).filter(r => showAll || (r.score || 0) >= 50), o = v.opts || {};
  S.klbList = rows;
  const day = v.day ? new Date(v.day + 'T00:00').toLocaleDateString('en-IN', {weekday: 'short', day: 'numeric', month: 'short'}) : '';
  const res = r => r.status === 'OPEN' ? '<span class="sc-st up">open</span>'
    : `<span class="sc-st ${cls(r.r)}">${{TARGET: 'TP', STOPPED: 'SL', TRAILED: 'Trail', 'TIMED OUT': 'Time'}[r.status] || r.status} ${r.r > 0 ? '+' : ''}${r.r}R</span>`;
  const chk = r => (r.checks || []).length ? `<div class="klb-chk">${r.checks.map(x => `<span class="${x.ok === null ? 'muted' : x.ok ? 'up' : 'down'}">${x.ok === null ? '·' : x.ok ? '✓' : '✗'} ${esc(x.name)}</span>`).join('')}</div>` : '';
  el.innerHTML = `<div class="muted small sc-head">${v.stocks ? `${v.stocks} F&amp;O stocks${v.thin ? `, ${v.thin} left out for low volume` : ''} · ` : ''}15m chart, 4h key levels · ${day}${v.at ? ` · checked ${esc(v.at)}, every 15 min` : ''}${v.job ? ` · ${esc(v.job)}` : ''}</div>
    ${sectorsHtml(v.sectors)}
    <div class="klb-sum"><span><b>${best.length}</b> scoring 50+ of ${all.length}</span><span><b class="${sig.length ? 'up' : ''}">${sig.length}</b> signal${sig.length === 1 ? '' : 's'}</span>
      <button class="chip-toggle ${only ? 'on' : ''}" id="klbOnly">Signals only</button><button class="chip-toggle ${showAll ? 'on' : ''}" id="klbAllBtn">Show all</button></div>
    ${(v.track || []).some(b => b.n) ? `<div class="klb-track">Track record, last ${v.sessions || ''} sessions (1R profit before 1R loss, same day):
      ${v.track.map(b => `<span><b>${esc(b.band)}</b> ${b.n ? `<b class="${b.pct >= 55 ? 'up' : b.pct < 45 ? 'down' : ''}">${b.pct}%</b> of ${b.n}` : '–'}</span>`).join('')}</div>` : ''}
    ${rows.length ? `<div class="list sc-list">${rows.map((r, i) => `<div class="item sc-row" data-kli="${i}" data-sym="${esc(r.sym)}"${r.signal ? ' data-ok' : ''}>
      <div class="sc-top">${scoreBadge(r.score)}<b>${esc(r.sym)}</b> <span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span>${r.strong ? '<span class="pill klb-strong">★ Strong</span>' : ''}${r.chased ? '<span class="pill warn">chased</span>' : ''}<span class="muted small">${esc(r.at)}${r.rvol ? ` · ${r.rvol}× vol today` : ''}</span>
        ${r.signal ? res(r) : '<span class="sc-st">crossed</span>'}</div>
      ${r.signal ? `<div class="sc-lv"><span>Entry <b>${px(r.entry)}</b></span><span>SL <b class="down">${px(r.sl)}</b></span><span>TP <b class="up">${px(r.tgt)}</b></span><span>1:${r.rr}</span></div>`
        : `<div class="sc-lv"><span>Closed <b>${px(r.close)}</b> ${r.side === 'BUY' ? 'above the green' : 'below the red'} line <b class="${r.side === 'BUY' ? 'up' : 'down'}">${px(r.level)}</b></span></div>
           <div class="muted small">Not a signal: ${esc(r.why || '')}</div>`}${chk(r)}</div>`).join('')}</div>`
      : `<div class="muted small sc-empty">${only ? 'No HTF-KLB signals today yet.' : all.length ? `No crossing scores 50+ yet (${all.length} lower ones: tap Show all).` : 'No stock has crossed its green or red line today yet.'}</div>`}
    <div class="muted small sc-day">Good-volume stocks only (₹${(v.liq || {}).min_turnover_cr || 200} cr and ${(v.liq || {}).min_avg_lakh || 5} lakh shares a day on average, today at ${(v.liq || {}).min_rvol || 0.8}× the usual pace or more), each stock once a day.
      A crossing = a 15-minute candle closing beyond the previous 4-hour candle's high (green) or low (red).
      A signal = your HTF-KLB rules all pass (body ≥ ${o.dispMult} × ATR, past the ${o.bufATR} × ATR buffer, stop ≥ ${o.minStopATR} × ATR, R:R ${o.rrMin}–${o.rrMax || '∞'}); new signals ring your phone.
      Score (0–100) ranks them: signal 20, breakout volume 20 (1× → 3×), with NIFTY 15, daily trend 15, strong close 10, sector moving the same way 10, VWAP 7, before 2 PM 3; the track record shows how each band did. ★ Strong = a signal that also passes the intraday checks: breakout candle volume 1.5× the usual for that time, on the right side of VWAP, with NIFTY's direction, before 2 PM, and not already 1R past the entry. Change the inputs with ⚙ on any chart.</div>`;
  $('#klbOnly').onclick = () => { setPref('klbSigOnly', !only); renderScreener(); };
  $('#klbAllBtn').onclick = () => { setPref('klbAll', !showAll); renderScreener(); };
}
// Sector rotation: today's sectors strongest first, and the best setup in the 3 strongest (buy) / 3 weakest (sell)
function sectorsHtml(sx) {
  if (!sx || !(sx.table || []).length) return '';
  const t = sx.table, strong = t.filter(x => x.pct > 0).slice(0, 3), weak = t.filter(x => x.pct < 0).slice(-3).reverse();
  const chip = x => `<span class="sx-chip ${x.pct >= 0 ? 'up' : 'down'}">${esc(x.name)} ${x.pct > 0 ? '+' : ''}${x.pct}% <span class="muted">${x.up}/${x.n}↑</span></span>`;
  S.sxPicks = sx.picks || [];
  S.sgLeads = (sx.surges || []).flatMap(g => g.leaders);
  let li = 0;
  const surges = (sx.surges || []).map(g => `<div class="sg ${g.side === 'BUY' ? 'up' : 'down'}" data-sg="${esc(g.group)}">
      <div class="sg-head">${g.side === 'BUY' ? '🚀' : '🔻'} <b>${esc(g.group)} ${g.pct > 0 ? '+' : ''}${g.pct}%</b>
        <span class="muted small">${g.with} of ${g.n} ${g.side === 'BUY' ? 'up' : 'down'} · ${g.rvol}× volume</span></div>
      <div class="sg-leads">${g.leaders.map(x => `<span class="sg-lead" data-sgi="${li++}"><b>${esc(x.sym)}</b> <span class="${x.pct >= 0 ? 'up' : 'down'}">${x.pct > 0 ? '+' : ''}${x.pct}%</span> <span class="muted">${px(x.last)}</span></span>`).join('')}</div>
    </div>`).join('');
  return `<div class="sx">
    ${surges ? `<div class="section-title">Sector surge</div>${surges}` : ''}
    <div class="sx-row"><b>Strong</b>${strong.map(chip).join('') || '<span class="muted small">none up today</span>'}</div>
    <div class="sx-row"><b>Weak</b>${weak.map(chip).join('') || '<span class="muted small">none down today</span>'}</div>
    ${S.sxPicks.length ? `<div class="sx-picks">${S.sxPicks.map((p, i) => `<div class="sx-pick ${p.src ? '' : 'none'}" ${p.src ? `data-sxi="${i}"` : ''}>
      <span class="pill ${p.side === 'BUY' ? 'buy' : 'sell'}">${p.side}</span> <span class="muted small">${esc(p.sector)} ${p.pct > 0 ? '+' : ''}${p.pct}%</span>
      ${p.src ? `<b>${esc(p.sym)}</b> <span class="small">${esc(p.what)}</span>${p.entry ? ` <span class="small muted">· entry ${px(p.entry)} · SL ${px(p.sl)} · T ${px(p.tgt)}</span>` : ''}`
        : '<span class="muted small">no setup in this sector yet</span>'}</div>`).join('')}</div>` : ''}
    <div class="muted small">Sector = average move of its F&amp;O stocks from yesterday's close (up count/total). Best setup: a confirmed retest first, then HTF-KLB score 50+, then a retest in progress.</div>
  </div>`;
}
// Retest ✓: breakouts of key levels and golden / death crosses, counted only after a retest held (15m)
async function loadRetest() {
  try { S.retest = await api('/api/retest'); } catch (e) { S.retest = {rows: [], error: e.message}; }
  if (S.tab === 'screener' && S.scSeg === 'retest') { renderScreener(); applyFocus('retest'); }
}
function renderRetest(el) {
  const v = S.retest;
  if (!v) { el.innerHTML = '<div class="muted small">Loading…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  const rows = v.rows || [], c = v.counts || {}, lv = (v.live || {}).rows || [];
  S.rtList = [...rows, ...lv];
  const busy = /^Scan now/.test(v.job || '') || S.rtScanning;
  const liveTag = r => ({confirmed: '<span class="pill klb-strong">✅ confirming now</span>', retesting: '<span class="pill warn">⏳ retesting now</span>',
    waiting: '<span class="pill">⚡ breaking out now</span>', 'fake-out': '<span class="pill sell">❌ failing now</span>'}[r.status] || '');
  const liveHtml = !(v.live && v.live.at) ? '' : !v.live.closes ? `<div class="muted small sc-empty">Checked ${esc(v.live.at)}: no candle is forming (the market is closed). The list below is up to date.</div>` : `<div class="section-title">This candle (closes ${esc(v.live.closes || '')}) · checked ${esc(v.live.at)}</div>
    ${lv.length ? `<div class="list sc-list">${lv.map((r, j) => `<div class="item sc-row rt-live" data-rti="${rows.length + j}" data-sym="${esc(r.sym)}">
      <div class="sc-top"><b>${esc(r.sym)}</b> <span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span>${liveTag(r)}<span class="muted small">now ${px(r.ltp)}</span></div>
      <div class="sc-lv"><span>${esc(r.name)} <b class="${r.side === 'BUY' ? 'up' : 'down'}">${px(r.level)}</b></span><span>broke ${esc(r.broke)}</span></div>
      ${r.status === 'confirmed' ? `<div class="sc-lv"><span>Entry <b>${px(r.entry)}</b></span><span>SL <b class="down">${px(r.sl)}</b></span><span>Target <b class="up">${px(r.tgt)}</b></span><span>1:${r.rr}</span></div>` : ''}
      </div>`).join('')}</div>` : '<div class="muted small sc-empty">Nothing happening in the candle that\'s forming.</div>'}
    <div class="muted small">Not final: it counts only if the candle closes like this at ${esc(v.live.closes || 'its close')}.</div>`;
  const tag = r => ({confirmed: '<span class="pill klb-strong">✅ confirmed</span>', retesting: '<span class="pill warn">⏳ retesting</span>',
    waiting: '<span class="pill">⏳ wait for retest</span>', 'fake-out': '<span class="pill sell">❌ fake-out</span>', 'ran away': '<span class="pill">ran away</span>'}[r.status] || '');
  const groups = [['confirmed', 'Confirmed: broke, retested, held'], ['retesting', 'Retesting the level now'], ['waiting', 'Broke out: wait for the retest'],
    ['fake-out', 'Fake-outs today (closed back through: avoid)']];
  let html = `<div class="muted small sc-head">Good-volume F&amp;O stocks · 15m candles · levels: yesterday's / last week's high &amp; low, daily swings; 50/200 EMA crosses${v.at ? ` · checked ${esc(v.at)}, every 15 min` : ''}</div>
    <div class="rt-scan"><button class="ghost" id="rtScanNow" ${busy ? 'disabled' : ''}>${busy ? `↻ ${esc((v.job || 'Scanning…').replace(/^Scan now: /, ''))}` : '↻ Scan now'}</button>
      <span class="muted small">checks the candle that's still forming</span></div>
    ${liveHtml}
    ${sectorsHtml(v.sectors)}
    <div class="klb-sum"><span><b class="up">${c.confirmed || 0}</b> confirmed</span><span><b>${(c.retesting || 0) + (c.waiting || 0)}</b> waiting</span><span><b class="down">${c['fake-out'] || 0}</b> fake-outs</span></div>`;
  let n = 0;
  for (const [st, title] of groups) {
    const g = rows.filter(r => r.status === st);
    if (!g.length) continue;
    html += `<div class="section-title">${title}</div><div class="list sc-list">${g.map(r => `<div class="item sc-row" data-rti="${rows.indexOf(r)}" data-sym="${esc(r.sym)}"${r.status === 'confirmed' ? ' data-ok' : ''}>
      <div class="sc-top"><b>${esc(r.sym)}</b> <span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span>${tag(r)}${r.with_sector ? `<span class="pill klb-strong">${esc(r.sector)} ✓</span>` : r.with_sector === false ? `<span class="pill warn">${esc(r.sector)} against</span>` : ''}<span class="muted small">${esc(r.at)}</span></div>
      <div class="sc-lv"><span>${esc(r.name)} <b class="${r.side === 'BUY' ? 'up' : 'down'}">${px(r.level)}</b></span><span>broke ${esc(r.broke)}</span>${r.rvol ? `<span>${r.rvol}× vol</span>` : ''}</div>
      ${r.status === 'confirmed' ? `<div class="sc-lv"><span>Entry <b>${px(r.entry)}</b></span><span>SL <b class="down">${px(r.sl)}</b></span><span>Target <b class="up">${px(r.tgt)}</b></span><span>1:${r.rr}</span></div>
        <div class="sc-btns"><button class="ghost sm" data-rtt="${rows.indexOf(r)}">Trade</button><span class="muted small">tap for chart &amp; options</span></div>` : ''}
      </div>`).join('')}</div>`;
    n += g.length;
  }
  if (!n) html += `<div class="muted small sc-empty">No breakouts of key levels or golden crosses today yet.</div>`;
  html += `<div class="muted small sc-day">A breakout counts only when a 15-minute candle CLOSES beyond the level, price then comes back to the level within 2 hours and no candle closes back through it, and then a candle closes beyond that retest candle's high (low for sells). That's the ✅ — and the alert. Closing back through the level is a fake-out; no retest within 2 hours is not chased. Stop just past the retest; target the next level (1.5–3R) or 2R.</div>`;
  el.innerHTML = html;
}
// ---- Best: every scan and every check behind it; on screen only the stock, its live price and the levels ----
async function loadBest() {
  try { S.best = await api('/api/best'); } catch (e) { S.best = {error: e.message}; }
  if (S.tab === 'screener' && S.scSeg === 'best') { renderScreener(); pollQuotes(); applyFocus('best'); }
}
function bxLevels(name, x, key) {
  return `<div class="bx-lv"><div class="bx-k">${name}${key ? ` <b class="bx-ltp" data-q="${esc(key)}">${px(S.quotes[key]?.ltp)}</b>` : ''}</div>
    <div class="bx-n"><span>Entry<b>${px(x.entry)}</b></span><span>SL<b class="down">${px(x.sl)}</b></span><span>T1<b class="up">${px(x.t1)}</b></span><span>T2<b class="up">${px(x.t2 || x.t1)}</b></span></div></div>`;
}
function bxCards(rows, off, empty) {
  if (!rows.length) return `<div class="muted bx-empty">${empty}</div>`;
  return rows.map((x, j) => { const i = off + j; return `<div class="bx" data-bxi="${i}" data-sym="${esc(x.sym)}">
    <div class="bx-top"><b class="bx-sym">${esc(x.sym)}</b><span class="pill ${x.side === 'BUY' ? 'buy' : 'sell'}">${x.side}</span>
      <b class="bx-px" ${x.key ? `data-q="${esc(x.key)}"` : ''}>${px(S.quotes[x.key]?.ltp)}</b></div>
    ${x.given ? `<div class="bx-gv ${/^(SL|Stopped)/.test(x.given.status) ? 'down' : /T1|T2/.test(x.given.status) ? 'up' : ''}" data-bxl="${esc(x.sym)}|${x.side}">📌 Given ${esc(x.given.at)} · <b>${esc(x.given.status)}</b>${x.given.note ? ` · ${esc(x.given.note)}` : ''}${x.given.listed === false ? ' · <span class="muted">off the fresh list, still followed</span>' : ''} <span class="muted">log ›</span></div>` : ''}
    ${bxLevels('Stock', x)}
    ${x.opt ? bxLevels(esc(x.opt.label) + (x.opt.lot ? ` <span class="muted">· lot ${x.opt.lot}</span>` : ''), x.opt, x.opt.key) : '<div class="muted bx-noopt">Option: no liquid strike right now</div>'}
    ${x.key || (x.opt && x.opt.key) ? `<div class="bx-btns">${x.key ? `<button class="${x.side === 'BUY' ? 'b-buy' : 'b-sell'}" data-bxs="${i}">${x.side === 'BUY' ? 'Buy' : 'Sell'} stock</button>` : ''}
      ${x.opt && x.opt.key ? `<button class="b-buy" data-bxo="${i}">Buy ${esc(x.opt.label.split(' ').slice(-2).join(' '))}</button>` : ''}</div>` : ''}
  </div>`; }).join('');
}
function renderBest(el) {
  const v = S.best;
  if (!v) { el.innerHTML = '<div class="muted">Finding the best setups…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  const a = v.intraday || [], b = v.swing || [];
  S.bestList = [...a, ...b];
  const done = v.done || [];
  el.innerHTML = `${v.noise ? '<div class="small warn-t bx-noise">⏳ Morning noise: before 10:00 these are only shown, not given. At 10:00 the ones still on the list are given (and logged), from the price then.</div>' : ''}<div class="bx-head">Intraday <button class="ghost sm" id="bestLog">📜 Log</button></div>${bxCards(a, 0, v.market === false ? 'Intraday setups show from 9:30 to 3:15 on market days.' : 'No intraday setup passes every check right now.')}
    ${done.length ? `<div class="bx-done"><div class="muted small">Done today</div>${done.map(d => `<div class="bx-dn" data-bxl="${esc(d.sym)}|${d.side}"><b>${esc(d.sym)}</b> <span class="pill ${d.side === 'BUY' ? 'buy' : 'sell'}">${d.side}</span> <span class="muted small">given ${esc(d.given)}</span> <span class="${d.r > 0 ? 'up' : d.r < 0 ? 'down' : ''}">${esc(d.status)}${d.r !== null && d.r !== undefined ? ` ${d.r > 0 ? '+' : ''}${d.r}R` : ''}</span> <span class="muted small">log ›</span></div>`).join('')}</div>` : ''}
    <div class="bx-head">Swing</div>${bxCards(b, a.length, 'No swing setup passes every check today.')}
    ${v.at ? `<div class="muted small bx-at">Checked ${esc(v.at)} · tap a stock for its chart · a given trade stays until a 5-min candle closes past its stop, T2 or 3:15</div>` : ''}`;
}
// 📜 the given trades' log: when each was given, entry, touches of the stop, T1, the stop's 5-min close, off the list...
async function openBestLog(day, only) {
  let v;
  try { v = await api('/api/best/log' + (day ? '?day=' + encodeURIComponent(day) : '')); } catch (e) { return toast(e.message, 'bad'); }
  const rows = (v.rows || []).filter(r => !only || `${r.sym}|${r.side}` === only);
  openSheet(`<div class="sh-head"><div><h2>📜 Best: given trades</h2><div class="muted small">${only ? esc(only.replace('|', ' ')) + ' · ' : ''}every step with its time · the stop counts only on a 5-minute close</div></div><button class="sh-close">✕</button></div>
    ${(v.days || []).length > 1 && !only ? `<div class="lg-days">${v.days.map(d => `<button class="ghost sm ${d === v.day ? 'on' : ''}" data-lgd="${esc(d)}">${esc(d.slice(5))}</button>`).join('')}</div>` : ''}
    ${rows.length ? rows.map(r => `<div class="lg">
      <div class="lg-top"><b>${esc(r.sym)}</b> <span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span> <span class="muted small">given ${esc(r.given)}</span>
        <b class="${r.r > 0 ? 'up' : r.r < 0 ? 'down' : ''}">${esc(r.status || '')}${r.r !== null && r.r !== undefined ? ` ${r.r > 0 ? '+' : ''}${r.r}R` : ''}</b></div>
      <div class="muted small">Entry ${px(r.entry)} · SL ${px(r.sl)}${r.stop_now && r.stop_now !== r.sl ? ` (now ${px(r.stop_now)})` : ''} · T1 ${px(r.t1)} · T2 ${px(r.t2)}</div>
      ${r.note ? `<div class="small warn-t">${esc(r.note)}</div>` : ''}
      <div class="lg-ev">${r.log.map(x => `<div><span class="lg-at">${esc(x.at)}</span> ${esc(x.text)}</div>`).join('')}</div></div>`).join('')
      : `<div class="muted">No trade given${v.day ? ' on ' + esc(v.day) : ''}.</div>`}`);
  $$('[data-lgd]').forEach(b => b.onclick = () => openBestLog(b.dataset.lgd));
}
// 📈 Index: NIFTY and BANK NIFTY, every setup on the owner's rules (break, retest, confirm; stop on a 5-min close), with odds
async function loadIndex() {
  try { S.index = await api('/api/index'); } catch (e) { S.index = {rows: [], error: e.message}; }
  if (S.tab === 'screener' && S.scSeg === 'index') { renderScreener(); pollQuotes(); applyFocus('index'); }
}
function ixOdds(o) {
  if (!o) return '';
  const g = o.grade || {}, W = {good: ['✅', 'good', 'up'], ok: ['⚠️', 'ok, smaller', 'warn-t'], avoid: ['⛔', 'avoid', 'down']}[g.word] || ['', '', ''];
  return `<div class="ix-odds"><div class="odds-bar"><span class="up" style="width:${o.target}%"></span><span class="flat" style="width:${o.open}%"></span><span class="down" style="width:${o.stop}%"></span></div>
    <div class="small">🎲 Target first <b class="up">${o.target}%</b> · stop first <b class="down">${o.stop}%</b> · neither by 3:15 ${o.open}% · <b class="${W[2]}">${W[0]} ${W[1]}</b></div>
    <div class="muted small">good from ${g.good_from}% · avoid below ${g.avoid_below}% · break-even ${g.need}% at 1:${o.rr} · ${o.days} sessions of 5-min candles</div></div>`;
}
function renderIndex(el) {
  const v = S.index;
  if (!v) { el.innerHTML = '<div class="muted">Checking NIFTY and BANK NIFTY…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  S.ixList = [];
  const TAG = {trade: ['✅', 'Trade'], running: ['🏃', 'Running'], watch: ['👀', 'Watch'], done: ['🏁', 'Done'], skip: ['⛔', 'Skip']};
  const row = (ix, r) => {
    const i = S.ixList.push(Object.assign({}, r, {key: ix.key, idx: ix.name})) - 1;
    const [ic, word] = TAG[r.verdict] || ['', ''];
    const lv = r.entry ? `<div class="sc-lv"><span>Entry <b>${px(r.entry)}</b></span><span>SL <b class="down">${px(r.stop_now || r.sl)}</b></span><span>T1 <b class="up">${px(r.t1)}</b></span><span>T2 <b class="up">${px(r.t2)}</b></span></div>` : '';
    const o = r.opt;
    return `<div class="item ix-row ix-${r.verdict}" data-ixi="${i}">
      <div class="sc-top"><span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span> <b>${ic} ${word}</b> <span class="small">${esc(r.name)}</span>
        <span class="muted small">${r.at ? (r.noise ? 'given ' : 'confirmed ') + esc(r.at) : r.broke ? 'broke ' + esc(r.broke) : ''}</span></div>
      ${r.level ? `<div class="muted small">Level ${px(r.level)}${r.retested ? ` · retested ${esc(r.retested)}` : ''}${r.state && r.verdict !== 'done' ? ` · ${esc(r.state)}` : ''}${r.r !== null && r.r !== undefined ? ` · <b class="${r.r > 0 ? 'up' : 'down'}">${r.r > 0 ? '+' : ''}${r.r}R</b>` : ''}</div>` : ''}
      ${['trade', 'running', 'watch'].includes(r.verdict) ? lv : ''}
      ${r.noise ? `<div class="small ob-noise">⏳ ${esc(r.noise)}</div>` : ''}
      ${r.verdict === 'trade' ? ixOdds(r.odds) : ''}
      ${o && ['trade', 'running', 'held'].includes(r.verdict) ? `<div class="sc-opt">Option <b>${esc(o.label)}</b> <b class="bx-ltp" data-q="${esc(o.key)}">${px(S.quotes[o.key]?.ltp)}</b> · entry ${px(o.entry)} · SL <span class="down">${px(o.sl)}</span> · T1 <span class="up">${px(o.t1)}</span> · T2 <span class="up">${px(o.t2)}</span>${o.lot ? ` · lot ${o.lot}` : ''} <span class="muted">(Δ ${o.delta})</span></div>` : ''}
      ${r.fit && ['trade', 'running', 'watch'].includes(r.verdict) ? `<div class="small ${r.fit.ok ? 'up' : 'down'}">${r.fit.ok ? '✅ Fits today' : '⛔ Not today'}: ${esc(r.fit.why)}</div>` : ''}
      ${r.alert ? `<div class="small ${r.alert.sent ? 'up' : 'muted'}">${esc(r.alert.text)}</div>` : ''}
      <div class="small ${r.verdict === 'skip' ? 'muted' : ''}">${esc(r.why || '')}${r.note ? ` · <span class="warn-t">${esc(r.note)}</span>` : ''}</div>
      ${r.verdict === 'trade' && o && o.key ? `<div class="bx-btns"><button class="b-buy" data-ixo="${i}">Buy ${esc(o.label.split(' ').slice(-2).join(' '))}</button></div>` : ''}
      ${(r.log || []).length ? `<details class="small"><summary class="muted">Log (${r.log.length})</summary>${r.log.map(x => `<div><span class="lg-at">${esc(x.at)}</span> ${esc(x.text)}</div>`).join('')}</details>` : ''}
    </div>`;
  };
  el.innerHTML = (v.rows || []).map(ix => {
    const L = ix.levels || {}, rows = ix.rows || [];
    const dayName = ix.day ? new Date(ix.day + 'T00:00').toLocaleDateString('en-IN', {weekday: 'short', day: 'numeric', month: 'short'}) : '';
    const groups = [['trade', 'Trade now'], ['running', 'Running'], ['watch', 'Watching: broke or retesting'],
      ['done', ix.live === false ? `Done on ${dayName} (the last session)` : 'Done today: setups that confirmed and have ended']];
    const skips = rows.filter(r => r.verdict === 'skip');
    return `<div class="ix" data-sym="${esc(ix.sym)}">
      <div class="ix-head" data-ixk="${esc(ix.key || '')}"><b class="bx-sym">${esc(ix.name)}</b> <b class="bx-px" ${ix.key ? `data-q="${esc(ix.key)}"` : ''}>${px(S.quotes[ix.key]?.ltp || ix.price)}</b></div>
      ${ix.error ? `<div class="badbox">${esc(ix.error)}</div>` : ''}
      ${ix.daytype ? `<div class="ix-day small"><b>${ix.live === false ? 'That day' : 'Today'}: ${esc(ix.daytype.name)}</b> · ${esc((ix.daytype.why || []).join(' · '))}
        <div>✅ Fits: ${esc((ix.daytype.fits || []).filter(f => f.ok).map(f => f.name).join(', ') || 'none')}${(ix.daytype.fits || []).some(f => !f.ok) ? ` · ⛔ Not today: ${esc(ix.daytype.fits.filter(f => !f.ok).map(f => f.name).join(', '))}` : ''}</div></div>` : ''}
      ${ix.live === false ? `<div class="small warn-t ix-past">Market closed: this is ${esc(dayName)}'s session, replayed. Nothing here is live.</div>` : ''}
      ${L.pdh ? `<div class="ix-lv muted small">OR ${px(L.orh)}–${px(L.orl)} · PDH ${px(L.pdh)} · PDL ${px(L.pdl)} · CPR ${px(L.bc)}–${px(L.tc)} · R1 ${px(L.r1)} · S1 ${px(L.s1)}${ix.area ? ` · noise area ${px(ix.area.dn)}–${px(ix.area.up)}` : ''}</div>` : ''}
      ${groups.map(([k, t]) => { const g = rows.filter(r => r.verdict === k); return g.length ? `<div class="section-title">${t}</div><div class="list">${g.map(r => row(ix, r)).join('')}</div>` : ''; }).join('')}
      ${!rows.some(r => r.verdict !== 'skip') && !ix.error ? '<div class="muted small sc-empty">No setup has broken a level today yet.</div>' : ''}
      ${skips.length ? `<details class="ix-skip"><summary class="muted small">Skipped (${skips.length}): fake-outs, ran away, odds say avoid…</summary><div class="list">${skips.map(r => row(ix, r)).join('')}</div></details>` : ''}
    </div>`;
  }).join('') + `<div class="muted small sc-day">${v.at ? `Checked ${esc(v.at)}, every minute in market hours. ` : ''}Setups: opening range, yesterday's high / low / close, last week's high / low, swings, CPR, pivots R1 / S1 and 50/200 EMA crosses (each must break on a 15-min close, be retested and hold, then confirm), HTF-KLB, the noise-area momentum, BOS + FVG golden pocket (5-min break of structure, pullback to the 0.618–0.65 Fib inside a fair value gap; stop past the FVG, target the leg's high), and the liquidity sweep (a 15-min candle pokes past yesterday's high, low or 50% and closes back; confirmed by a close past the sweep candle within an hour; stop past the sweep, targets the next of those levels). Which setups fit today: a trend day (narrow CPR or opened outside yesterday's range) lets breakouts and momentum through, a range day (wide CPR, small gap) lets reversals through; once the Index backtest has 10+ trades of a setup on that kind of day, its results decide. <b>Morning noise:</b> nothing is given before 10:00; a setup that confirms earlier is held and given at 10:00 from the 10:00 price only if no 5-min candle closed past its stop, it didn't reach T1 and it isn't more than 0.6R past the entry (the backtest does the same). Stop only on a 5-min close; T1 moves it to cost; no new trade after 3:00, out at 3:15; not chased past 0.6R; both sides at once = no trade. Odds: the rest of the day replayed 3,000 times on the index's 5-min candles. Option: at the money, nearest expiry with 2+ days left; its levels = index distance × delta.</div>`;
}
// ---- a backtest card on every strategy (stratbt.py; owner, 11 Dec 2026: "keep [it] on all strategies so we can improvise")
const BT_INFO = {
  best: ['★ Best: its track record', 'Every trade ★ Best actually gave, followed to its end (stop on a 5-min close, half at T1, T2, out at 3:15). It is a pick of the other lists, so there is nothing to replay: the record grows every day (kept 120 days).'],
  index: ['Backtest: NIFTY & BANK NIFTY setups', 'About 60 sessions of 5-minute candles: each past session run through this screen at 3:30, every setup that confirmed and ended counted with the result it showed (same rules: 15-min break, retest, confirm; stop on a 5-min close; odds; no trade after 3:00).'],
  klb: ['Backtest: HTF-KLB', 'The indicator’s own trades (its stop, target, trail and time-out) with your saved settings, on every good-volume F&amp;O stock’s 15-minute candles (about 20 days), and the same with the retest switch flipped. Your settings only take R:R in their band, so signals are rare; the line-cross row trades every close past the green / red line instead.'],
  retest: ['Backtest: Retest ✓', 'Every good-volume F&amp;O stock’s 15-minute candles (about 20 days), each session replayed: break on a 15-min close, retest within 2 hours that holds, confirm; entry at the confirming close, out on a 15-min close past the stop, at the target, or at 3:15.'],
  news: ['Backtest: News', 'Every story the desk kept (big or medium news), traded the News tab’s way on the first session after it: the plan’s level, only after its retest holds; out on a 15-min close past the stop, at the target, or at 3:15. Stories are archived from 11 Dec 2026 (before, only 3 days were kept), so this grows with time.'],
};
async function loadBt(name) {
  S.bt = S.bt || {};
  try { S.bt[name] = await api('/api/bt/' + name); } catch (e) { S.bt[name] = {error: e.message}; }
  const segOf = {best: 'best', index: 'index', klb: 'klb', retest: 'retest', news: 'news'};
  if (S.tab === 'screener' && S.scSeg === segOf[name]) {
    const c = $('#btCard-' + name); if (c) c.outerHTML = btCard(name);
    if (S.bt[name] && S.bt[name].running) setTimeout(() => { if (S.scSeg === segOf[name]) loadBt(name); }, 4000);
  }
}
function addBt(el, name) {
  S.bt = S.bt || {};
  el.insertAdjacentHTML('beforeend', btCard(name));
  if (!S.bt[name] || (name === 'best' && !S.bt[name].fetched)) { S.bt[name] = Object.assign(S.bt[name] || {}, {fetched: true}); loadBt(name); }
}
function btCard(name) {
  const b = (S.bt || {})[name] || {}, R = b.result, [title, how] = BT_INFO[name] || [name, ''];
  const Rv = v => v === undefined || v === null ? '–' : `<b class="${v > 0 ? 'up' : 'down'}">${v > 0 ? '+' : ''}${v}R</b>`;
  const row = x => !x.n ? `<tr><td>${esc(x.name)}</td><td colspan="4" class="muted">no trades</td></tr>`
    : `<tr><td>${esc(x.name)}</td><td>${x.n}</td><td>${x.win_pct}%</td><td>${Rv(x.avg_r)}</td><td>${x.pf ?? '–'}</td></tr>`;
  const H = (R && R.halves) || [];
  const half = H.length === 2 && H[0].n && H[1].n ? `<div class="small">Split in two (same rules, different weeks): first half ${H[0].n} trades ${Rv(H[0].avg_r)} a trade, second half ${H[1].n} trades ${Rv(H[1].avg_r)}. ${(H[0].avg_r > 0) === (H[1].avg_r > 0) ? 'Both halves agree.' : '<span class="warn-t">The halves disagree: the edge may be luck.</span>'}</div>` : '';
  const btn = name === 'best' ? '' : b.running ? `<div class="muted small">Running… ${esc(b.job || '')}</div>` : `<button class="ghost sm" data-btrun="${name}">${R ? 'Run again' : 'Run the backtest'}</button>`;
  return `<div class="card ob-bt st-bt" id="btCard-${name}"><div class="section-title">${title}</div>${btn}
    ${b.error ? `<div class="badbox">${esc(b.error)}</div>` : ''}
    ${R ? `<div class="muted small">${R.stocks ? R.stocks + ' stocks · ' : ''}${R.stories !== undefined ? R.stories + ' stories kept · ' : ''}${R.days} sessions${R.from ? ` (${esc(R.from)} to ${esc(R.to)})` : ''} · ${name === 'best' ? 'as of' : 'run'} ${esc(R.at || '')} · after costs</div>
      ${(R.rows || []).length && R.rows[0].n ? '' : '<div class="muted small sc-empty">No finished trades in this period yet.</div>'}
      <div class="ob-tbl"><table><tr><th></th><th>Trades</th><th>Won</th><th>Avg</th><th>PF</th></tr>${(R.rows || []).map(row).join('')}</table></div>${half}
      ${R.fit ? (() => { const K = {level: 'Level breakout + retest', cross: '50/200 EMA cross', noise: 'Noise momentum', klb: 'HTF-KLB', sweep: 'Liquidity sweep', fvg: 'BOS + FVG'};
        const cell = x => x && x.n ? `${Rv(x.avg_r)} <span class="muted">(${x.n})</span>` : '<span class="muted">–</span>';
        return `<div class="small"><b>Which setup fits which day</b> (avg R a trade, trades in brackets; 10+ trades and above 0 = it fits that day)</div>
        <div class="ob-tbl"><table><tr><th></th><th>Trend</th><th>Range</th><th>Normal</th></tr>${Object.entries(K).map(([k, n]) =>
          `<tr><td>${n}</td><td>${cell((R.fit.trend || {})[k])}</td><td>${cell((R.fit.range || {})[k])}</td><td>${cell((R.fit.normal || {})[k])}</td></tr>`).join('')}</table></div>`; })() : ''}
      <details class="small"><summary class="muted">Every trade (${(R.trades || []).length})</summary>${(R.trades || []).slice().reverse().map(t => `<div><span class="lg-at">${esc(String(t.day).slice(5))} ${esc(t.at || '')}</span> ${esc(t.sym)} ${t.side}${t.name || t.type ? ' · ' + esc(t.name || t.type) : ''} · ${esc(t.status || '')} · ${Rv(t.r)}</div>`).join('')}</details>` : ''}
    <div class="muted small">${how} Avg = average result per trade in R (1R = the stop’s distance) after 0.05% costs; above 0 = it made money in this period. PF = rupees won ÷ rupees lost. Rows with under ~30 trades are a hint, not proof.</div></div>`;
}
// ⏰ 2D High: the opening-minutes breakout (owner's PDF of SwingRadar's reel, 11 Dec 2026; openbreak.py)
async function loadOpenb(now) {
  try { S.openb = await api('/api/openbreak' + (now ? '?now=1' : '')); } catch (e) { S.openb = {rows: [], error: e.message}; }
  if (S.tab === 'screener' && S.scSeg === 'open') { renderScreener(); pollQuotes(); applyFocus('open'); }
  if (S.openb && ((S.openb.bt && S.openb.bt.running) || (S.openb.job && !S.openb.at))) setTimeout(() => { if (S.scSeg === 'open') loadOpenb(); }, 5000);
}
function obStats(name, x, rule) {
  const R = v => v === undefined || v === null ? '–' : `<b class="${v > 0 ? 'up' : 'down'}">${v > 0 ? '+' : ''}${v}R</b>`;
  if (!x || !x.n) return `<tr><td>${esc(name)}</td><td colspan="5" class="muted">no trades</td></tr>`;
  const one = x.r1 || {}, use1 = rule && rule.t1_r === 1;
  return `<tr class="${name === 'Sector + vol' ? 'ob-mine' : ''}"><td>${esc(name)}</td><td>${x.n}</td><td>${use1 ? one.t1_pct ?? '–' : x.t1_pct}%</td>
    <td class="${use1 ? '' : 'ob-use'}">${R(x.avg_r)}</td><td class="${use1 ? 'ob-use' : ''}">${R(one.avg_r)}</td><td>${(use1 ? one.pf : x.pf) ?? '–'}</td></tr>`;
}
function renderOpenb(el) {
  const v = S.openb;
  if (!v) { el.innerHTML = '<div class="muted">Checking the 9:15 and 9:20 candles…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  S.obList = [];
  const TAG = {trade: ['✅', 'Trade'], running: ['🏃', 'Running (T1 done, trailing)'], done: ['🏁', 'Done'], weak: ['▫️', 'Filters not met'], skip: ['⛔', 'Skip'], held: ['⏳', 'Held to 10:00 (morning noise)'], noise: ['🌫️', 'No trade: the morning noise']};
  const rule = v.rule || {t1_r: 2, sides: {}};
  const dayName = v.day ? new Date(v.day + 'T00:00').toLocaleDateString('en-IN', {weekday: 'short', day: 'numeric', month: 'short'}) : '';
  const row = r => {
    const i = S.obList.push(r) - 1, [ic, word] = TAG[r.verdict] || ['', ''], o = r.opt;
    const res = r.r !== null && r.r !== undefined ? r.r : r.now_r;
    return `<div class="item ob-row ix-${r.verdict}" data-sym="${esc(r.sym)}">
      <div class="sc-top"><span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span> <b class="bx-sym" data-obc="${i}">${esc(r.sym)}</b> <b>${ic} ${word}</b>
        <b class="bx-ltp" ${r.key ? `data-q="${esc(r.key)}"` : ''}>${px((v.live && S.quotes[r.key]?.ltp) || r.ltp)}</b></div>
      <div class="muted small">9:15 and 9:20 closed ${r.side === 'BUY' ? 'above the 2-day high' : 'below the 2-day low'} ${px(r.level)} · ${r.pct > 0 ? '+' : ''}${r.pct}% from yesterday · stop ${r.risk_pct}% away</div>
      <div class="sc-lv"><span>Entry <b>${px(r.entry)}</b></span><span>SL <b class="down">${px(r.sl)}</b></span><span>T1 <b class="up">${px(r.t1)}</b></span></div>
      <div class="muted small">Book half at T1, trail the rest on the 9 EMA (5-min close)</div>
      <div class="small">${r.sector_ok ? '✅' : '▫️'} Sector ${esc(r.sector || '')} ${r.sector_pct !== null && r.sector_pct !== undefined ? `<b class="${r.sector_pct > 0 ? 'up' : 'down'}">${r.sector_pct > 0 ? '+' : ''}${r.sector_pct}%</b>` : '<span class="muted">(too few stocks to judge)</span>'}${r.sector_ok ? ' · strong the same way' : ''}
        · ${r.vol_ok ? '✅' : '▫️'} 9:15 volume ${r.vol_x ? r.vol_x + '× the usual' : ': no history yet'}</div>
      <div class="small">${esc(r.status || '')}${res !== null && res !== undefined ? ` · <b class="${res > 0 ? 'up' : 'down'}">${res > 0 ? '+' : ''}${res}R</b>${r.r === null ? ' now' : ''}` : ''}</div>
      ${r.verdict === 'trade' ? ixOdds(r.odds) : ''}
      ${o && ['trade', 'running'].includes(r.verdict) ? `<div class="sc-opt">Option <b>${esc(o.label)}</b> <b class="bx-ltp" data-q="${esc(o.key)}">${px(S.quotes[o.key]?.ltp)}</b> · entry ${px(o.entry)} · SL <span class="down">${px(o.sl)}</span> · T1 <span class="up">${px(o.t1)}</span>${o.lot ? ` · lot ${o.lot}` : ''}</div>` : ''}
      ${r.noise ? `<div class="small ob-noise">⏳ ${esc(r.noise)}</div>` : ''}
      ${r.skip || r.avoid ? `<div class="small muted">Skipped: ${esc(r.skip || r.avoid)}</div>` : ''}
      ${r.alert ? `<div class="small ${r.alert.sent ? 'up' : 'muted'}">${esc(r.alert.text)}</div>` : ''}
      ${r.verdict === 'trade' ? `<div class="bx-btns"><button class="${r.side === 'BUY' ? 'b-buy' : 'b-sell'}" data-obs="${i}">${r.side === 'BUY' ? 'Buy' : 'Sell'} stock</button>${o && o.key ? `<button class="b-buy" data-obo="${i}">Buy ${esc(o.label.split(' ').slice(-2).join(' '))}</button>` : ''}</div>` : ''}
      ${(r.events || []).length ? `<details class="small"><summary class="muted">Log (${r.events.length})</summary>${r.events.map(x => `<div><span class="lg-at">${esc(x[0])}</span> ${esc(x[1])}</div>`).join('')}</details>` : ''}
    </div>`;
  };
  const rows = v.rows || [], skips = rows.filter(r => r.verdict === 'skip'), weaks = rows.filter(r => r.verdict === 'weak');
  const groups = [['trade', 'Trade now'], ['running', 'Running'], ['held', 'Held to 10:00: the morning noise'], ['done', v.live ? 'Done today' : `Done on ${dayName} (the last session)`], ['noise', 'Did not hold through the morning noise']];
  const bt = v.bt || {}, R = bt.result;
  const btCard = `<div class="card ob-bt"><div class="section-title">Backtest: is this setup worth it?</div>
    ${bt.running ? `<div class="muted small">Running… ${esc(bt.job || '')}</div>` : `<button class="ghost sm" id="obRunBt">${R ? 'Run again' : 'Run the backtest'}</button>`}
    ${bt.error ? `<div class="badbox">${esc(bt.error)}</div>` : ''}
    ${R ? `<div class="muted small">${R.stocks} good-volume F&amp;O stocks · ${R.days} sessions (${esc(R.from)} to ${esc(R.to)}) · run ${esc(R.at)} · after costs (0.05% a trade)</div>
      <div class="ob-tbl"><table><tr><th></th><th>Trades</th><th>T1 hit</th><th>Avg 2R</th><th>Avg 1R</th><th>PF</th></tr>
      ${Object.entries(R.stats || {}).map(([k, x]) => obStats(k, x, rule)).join('')}</table></div>
      ${R.noise ? `<div class="small">Morning noise: ${R.noise.kept} of ${R.noise.signals} signals held to 10:00 and were given then; the rows above are those. The last row is the same sector + volume signals taken at 9:25 without waiting, to compare.</div>` : ''}
      ${(R.halves || []).length === 2 && R.halves[0].n && R.halves[1].n ? `<div class="small">Sector + vol, split in two (same rule, different weeks): first half ${R.halves[0].n} trades ${(rule.t1_r === 1 ? R.halves[0].r1 : R.halves[0]).avg_r}R a trade, second half ${R.halves[1].n} trades ${(rule.t1_r === 1 ? R.halves[1].r1 : R.halves[1]).avg_r}R. ${((rule.t1_r === 1 ? R.halves[0].r1 : R.halves[0]).avg_r > 0) === ((rule.t1_r === 1 ? R.halves[1].r1 : R.halves[1]).avg_r > 0) ? 'Both halves agree.' : '<span class="warn-t">The halves disagree: the edge may be luck.</span>'}</div>` : ''}
      <div class="small ob-rule"><b>The desk goes by:</b> Trade only with the sector and the 9:15 volume strong · T1 at <b>${rule.t1_r === 1 ? '1R' : '2R'}</b>${rule.from_bt ? ' (the better one on those trades)' : ' (too few sector + volume trades yet to choose)'}
        ${['BUY', 'SELL'].map(sd => { const x = (rule.sides || {})[sd]; return x ? ` · ${sd === 'BUY' ? 'buys' : 'sells'}: ${x.ok ? 'alert' : '<span class="down">no alert</span>'} (${x.avg_r > 0 ? '+' : ''}${x.avg_r}R over ${x.n})` : ` · ${sd === 'BUY' ? 'buys' : 'sells'}: alert (too few trades to judge)`; }).join('')}</div>
      <div class="muted small">Avg = average result per trade in R (1R = the stop's distance), after costs; above 0 = it made money over these days. PF = rupees won ÷ rupees lost. The highlighted row is the desk's rule.</div>
      <details class="small"><summary class="muted">Every trade (${(R.trades || []).length})</summary>${(R.trades || []).slice().reverse().map(t => `<div><span class="lg-at">${esc(t.day.slice(5))}</span> ${esc(t.sym)} ${t.side} · ${esc(t.status)} · <b class="${t.r > 0 ? 'up' : 'down'}">${t.r > 0 ? '+' : ''}${t.r}R</b>${t.sector_ok ? ' · sector ✓' : ''}${t.vol_ok ? ' · vol ✓' : ''}</div>`).join('')}</details>` : '<div class="muted small">Replays about 30 sessions of 5-minute candles of every good-volume F&amp;O stock (a few minutes on Dhan).</div>'}</div>`;
  el.innerHTML = `${!v.live && v.day ? `<div class="small warn-t ix-past">Market closed: this is ${esc(dayName)}'s session, replayed. Nothing here is live.</div>` : ''}
    ${groups.map(([k, t]) => { const g = rows.filter(r => r.verdict === k); return g.length ? `<div class="section-title">${t}</div><div class="list">${g.map(row).join('')}</div>` : ''; }).join('')}
    ${!rows.some(r => !['skip', 'weak'].includes(r.verdict)) ? `<div class="muted small sc-empty">${v.job ? `Checking ${esc(v.job)}…` : v.day ? 'No stock passed every check (both candles past the 2-day high or low, sector strong, volume strong).' : 'The scan runs at 9:26, once the 9:20 candle has closed.'}</div>` : ''}
    ${weaks.length ? `<details class="ix-skip"><summary class="muted small">Filters not met (${weaks.length}): sector or 9:15 volume not strong, no alert</summary><div class="list">${weaks.map(row).join('')}</div></details>` : ''}
    ${skips.length ? `<details class="ix-skip"><summary class="muted small">Skipped (${skips.length}): stop too wide or odds say avoid</summary><div class="list">${skips.map(row).join('')}</div></details>` : ''}
    ${btCard}
    <div class="muted small sc-day">${v.at ? `Checked ${esc(v.at)} (${v.checked} good-volume F&amp;O stocks), every minute in market hours. ` : ''}<b>From the video:</b> the 9:15 and 9:20 five-minute candles both close above the previous 2 days' high; sector strong too is a bonus; book half at 1:1–1:2, trail the rest on the 9 EMA.
      <b>Added (the video's other rules weren't shown):</b> good-volume F&amp;O stocks only; sells are the mirror (below the 2-day low); entry at the 9:20 close; stop just past the opening low (high), at least 0.3% away, counted only on a 5-min close; stop wider than 2.5% = skip; half at T1 (1R or 2R, whichever the backtest found better), the rest out on a 5-min close back across the 9 EMA, or at 3:15. Sector strong = its F&amp;O stocks average ${'≥'}0.5% the same way by 9:25; volume strong = the 9:15 candle 1.5× its usual. <b>After the first backtest:</b> only those two together make a Trade and an alert. <b>Morning noise (12 Dec):</b> nothing is given before 10:00; a 9:25 signal is held and given at 10:00 from the 10:00 price only if no 5-min candle closed past the stop, T1 wasn't reached, and it isn't more than 0.6R past the entry (the backtest does the same, and shows what waiting changed). Odds: the rest of the day replayed 3,000 times on the stock's 5-min candles.</div>`;
}
// 🎯 KLB Day: the owner's way of picking HTF-KLB trades (21 Dec 2026; klbday.py)
async function loadKlbDay(now) {
  try { S.klbd = await api('/api/klbday' + (now ? '?now=1' : '')); } catch (e) { S.klbd = {rows: [], error: e.message}; }
  if (S.tab === 'screener' && S.scSeg === 'klbday') { renderScreener(); pollQuotes(); if (S.klbd.at || S.klbd.error) applyFocus('klbday'); }
  if (S.klbd && !S.klbd.at && !S.klbd.error) setTimeout(() => { if (S.scSeg === 'klbday') loadKlbDay(); }, 5000);
}
function renderKlbDay(el) {
  const v = S.klbd;
  if (!v) { el.innerHTML = '<div class="muted">Reading NIFTY and the 9:25 prices…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  S.kdList = [];
  const sel = v.sel, buy = sel && sel.side === 'BUY', pc = x => x === null || x === undefined ? '–' : `<b class="${x > 0 ? 'up' : x < 0 ? 'down' : ''}">${x > 0 ? '+' : ''}${x}%</b>`;
  const dayName = v.day ? new Date(v.day + 'T00:00').toLocaleDateString('en-IN', {weekday: 'short', day: 'numeric', month: 'short'}) : '';
  const IC = {trade: '✅', cost: '🛡️', crossed: '👀', watch: '⏳', done: '🏁', late: '⌛'};
  const row = r => {
    const i = S.kdList.push(r) - 1, o = r.opt, res = r.r !== null && r.r !== undefined ? r.r : r.now_r, live = ['trade', 'cost'].includes(r.state);
    const lineName = r.side === 'BUY' ? 'green line' : 'red line';
    const where = r.away_pct === undefined || r.away_pct === null ? '' : ` · price ${Math.abs(r.away_pct)}% ${r.away_pct >= 0 ? 'above' : 'below'} it`;
    const al = r.alert || {};
    return `<div class="item kd-row kd-${r.state}" data-sym="${esc(r.sym)}">
      <div class="sc-top"><span class="pill ${r.side === 'BUY' ? 'buy' : 'sell'}">${r.side}</span> <b class="bx-sym" data-kdc="${i}">${esc(r.sym)}</b>
        <b class="bx-ltp" ${r.key ? `data-q="${esc(r.key)}"` : ''}>${px((v.live && S.quotes[r.key]?.ltp) || r.ltp)}</b></div>
      <div class="kd-word"><b>${IC[r.state] || ''} ${esc(r.word || '')}</b></div>
      <div class="muted small">#${r.rank} ${r.side === 'BUY' ? 'gainer' : 'loser'} ${r.pct > 0 ? '+' : ''}${r.pct}% at 9:25 · ${lineName} ${r.line ? px(r.line) : '–'}${where}${r.crossed_at && r.state !== 'watch' ? ` · crossed ${esc(r.crossed_at)}` : ''}</div>
      ${r.entry ? `<div class="sc-lv"><span>Entry <b>${px(r.entry)}</b></span><span>SL <b class="down">${px(r.sl)}</b>${r.be_at ? ' <span class="muted">(cost)</span>' : ''}</span><span>Target <b class="up">${px(r.tgt)}</b></span></div>
        <div class="muted small">SL = the clear candle's ${r.side === 'BUY' ? 'low' : 'high'} ${px(r.sl0)} · 1:2 · at 1:1 ${px(r.entry + (r.side === 'BUY' ? 1 : -1) * Math.abs(r.entry - r.sl0))} the SL moves to cost${r.be_at ? ` (done ${esc(r.be_at)})` : ''}</div>` : ''}
      ${res !== null && res !== undefined ? `<div class="small"><b class="${res > 0 ? 'up' : 'down'}">${res > 0 ? '+' : ''}${res}R</b>${r.r === null || r.r === undefined ? ' now' : ''} <span class="muted">after costs</span></div>` : ''}
      ${o && live ? `<div class="sc-opt">Option <b>${esc(o.label)}</b> <b class="bx-ltp" data-q="${esc(o.key)}">${px(S.quotes[o.key]?.ltp)}</b> · entry ${px(o.entry)} · SL <span class="down">${px(o.sl)}</span> · target <span class="up">${px(o.t1)}</span>${o.lot ? ` · lot ${o.lot}` : ''}</div>` : ''}
      ${r.error ? `<div class="badbox small">${esc(r.error)}</div>` : ''}
      ${al.entry ? `<div class="small ${al.entry === 'missed' ? 'muted' : 'up'}">${al.entry === 'missed' ? 'No alert: the desk wasn\'t running when it triggered' : `📲 Alert sent ${esc(al.entry)}${al.be ? ` · stop-to-cost alert ${esc(al.be)}` : ''}`}</div>` : ''}
      ${live ? `<div class="bx-btns"><button class="${r.side === 'BUY' ? 'b-buy' : 'b-sell'}" data-kds="${i}">${r.side === 'BUY' ? 'Buy' : 'Sell'} stock</button>${o && o.key ? `<button class="b-buy" data-kdo="${i}">Buy ${esc(o.label.split(' ').slice(-2).join(' '))}</button>` : ''}</div>` : ''}
      ${(r.events || []).length ? `<details class="small"><summary class="muted">Log (${r.events.length})</summary>${r.events.map(x => `<div><span class="lg-at">${esc(x[0])}</span> ${esc(x[1])}</div>`).join('')}</details>` : ''}
    </div>`;
  };
  const steps = !sel ? '' : `<div class="card kd-steps">
    <div class="small"><b>1. NIFTY at 9:25:</b> ${pc(sel.nifty_pct)} → ${sel.side ? `<b>${buy ? 'a buying day: top gainers' : 'a selling day: top losers'}</b>` : '<b>between −0.5% and +0.5%: no HTF-KLB Day trades today</b>'}</div>
    ${sel.side ? `<div class="small"><b>2. Top ${buy ? 'gainers' : 'losers'}</b> (good-liquidity F&amp;O): ${(sel.list || []).map(x => `${esc(x.sym)} ${pc(x.pct)}`).join(' · ') || 'none'}</div>
    <div class="small"><b>3. Sector:</b> ${sel.sector ? `<b>${esc(sel.sector.name)}</b> ${pc(sel.sector.pct)} (${sel.sector.n} stocks)` : 'no sector moving the day\'s way has a stock in the list'}
      <span class="muted">· next: ${(sel.sectors || []).filter(x => !sel.sector || x.name !== sel.sector.name).slice(0, 3).map(x => `${esc(x.name)} ${x.pct > 0 ? '+' : ''}${x.pct}%`).join(', ')}</span></div>
    <div class="small"><b>4. Watching:</b> ${(sel.picks || []).map(x => esc(x.sym)).join(', ') || 'none'} for a 5-min candle wholly ${buy ? 'above the green' : 'below the red'} line after crossing it</div>` : ''}
  </div>`;
  const rows = v.rows || [];
  el.innerHTML = `${!v.live && v.day ? `<div class="small warn-t ix-past">Market closed: this is ${esc(dayName)}'s session, replayed. Nothing here is live.</div>` : ''}
    ${steps}
    ${rows.length ? `<div class="list">${rows.map(row).join('')}</div>` : `<div class="muted small sc-empty">${v.job ? `Checking ${esc(v.job)}…` : !sel ? 'The picks are made from the 9:25 prices (the desk looks at 9:27).' : sel.side ? 'No stock to watch today.' : ''}</div>`}
    <div class="muted small sc-day">${v.at ? `Checked ${esc(v.at)}, every minute in market hours. ` : ''}<b>Your rules:</b> 10–12 minutes after the open, NIFTY 0.5% or more up → top gainers (down → top losers), good-liquidity F&amp;O only; then the sector with the biggest gain (loss); then the stock about to cross, or just past, the green line (red for sells); the next 5-min candle must be wholly clear of the line; SL that candle's low (high); target 1:2; at 1:1 the SL moves to cost.
      <b>How the desk reads them:</b> prices at 9:25 (the 9:20 candle's close), on each stock's futures; top 15; the strongest sector that has a stock in the top 15, and its stocks in the top 15 are watched; the lines are HTF-KLB's (last completed 4-hour candle's high / low: before 1:15 PM, yesterday's 1:15–3:30 candle); "crossed" = a 5-min candle that touched the line and closed past it; a candle touching it again is a new crossing; good liquidity = ₹200 crore and 5 lakh shares a day.
      <b>Added:</b> entries 9:25 to 2:30 PM only; one trade a stock a day; a stop under 0.1% away is skipped; SL and target count on a touch (both in one candle = SL); still open at 3:15 = out; results in R after 0.05% costs. An alert comes when a trade starts, and when 1:1 is reached.</div>`;
}
// 📰 News: every F&O stock's news sorted into what moves it (order wins, results, upgrades, SEBI action...)
async function loadRadar() {
  try { S.radar = await api('/api/newsradar'); } catch (e) { S.radar = {rows: [], error: e.message}; }
  if (S.tab === 'screener' && S.scSeg === 'news') { renderScreener(); pollQuotes(); applyFocus('news'); }
}
function renderRadar(el) {
  const v = S.radar;
  if (!v) { el.innerHTML = '<div class="muted">Reading the news…</div>'; return; }
  if (v.error) { el.innerHTML = `<div class="badbox">${esc(v.error)}</div>`; return; }
  const rows = v.rows || [];
  S.nwList = rows;
  const VERD = {trade: ['✅', 'Retest held: trade'], watch: ['👀', 'Watching for the retest'], wait: ['⏳', 'Wait'], no: ['⛔', 'No trade']};
  const planHtml = (x, i) => {
    const p = x.plan; if (!p) return '';
    const [ic, word] = VERD[p.verdict] || ['', ''];
    const lv = p.levels, show = lv && p.verdict === 'trade';
    const x2 = show ? Object.assign({}, lv, {sym: x.sym, key: x.key, opt: p.opt}) : null;
    return `<div class="np np-${p.verdict}">
      <div class="np-v"><b>${ic} ${word} · ${p.side === 'BUY' ? 'BUY' : 'SELL'}</b> <span class="muted small">${esc(p.size)} news</span></div>
      <div class="small">${esc(p.why)}.</div><div class="small">${esc(p.say)}</div>
      ${show ? bxLevels('Stock', x2) + (p.opt ? bxLevels(esc(p.opt.label) + (p.opt.lot ? ` <span class="muted">· lot ${p.opt.lot}</span>` : ''), p.opt, p.opt.key) : '') +
        `<div class="bx-btns">${x.key ? `<button class="${lv.side === 'BUY' ? 'b-buy' : 'b-sell'}" data-nps="${i}">${lv.side === 'BUY' ? 'Buy' : 'Sell'} stock</button>` : ''}
        ${p.opt && p.opt.key ? `<button class="b-buy" data-npo="${i}">Buy ${esc(p.opt.label.split(' ').slice(-2).join(' '))}</button>` : ''}</div>` : ''}
    </div>`;
  };
  const story = r => `<div class="nw-st"><span class="pill ${r.w > 0 ? 'klb-strong' : 'sell'}">${esc(r.label)}${r.cr ? ` ₹${Math.round(r.cr).toLocaleString('en-IN')} cr` : ''}</span>
      <span class="muted small">${ago(r.ts)} · ${esc(r.source)}</span>
      <div class="nw-t">${r.link && r.link !== '#' ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">${esc(r.title)}</a>` : esc(r.title)}</div></div>`;
  el.innerHTML = `<div class="muted small sc-head">All F&amp;O stocks · NSE filings ${v.nse_at ? esc(v.nse_at) : '…'} · Google News ${v.sweeping ? `reading ${v.swept}/${v.of}` : v.sweep_at ? esc(v.sweep_at) : '…'} · last 3 days</div>
    ${rows.length ? `<div class="list">${rows.map((x, i) => `<div class="item nw" data-nwi="${i}" data-sym="${esc(x.sym)}">
      <div class="nw-top"><b class="bx-sym">${esc(x.sym)}</b><span class="nw-sc ${x.score > 0 ? 'up' : 'down'}">${x.score > 0 ? '+' : ''}${x.score}</span>
        <b class="bx-px" ${x.key ? `data-q="${esc(x.key)}"` : ''}>${px(S.quotes[x.key]?.ltp)}</b></div>
      ${planHtml(x, i)}
      ${x.items.slice(0, 2).map(story).join('')}</div>`).join('')}</div>` : '<div class="muted bx-empty">No F&amp;O stock has news that moves a stock right now.</div>'}
    <div class="muted small sc-day">News score: order wins, strong results, upgrades, buybacks add; weak results, SEBI or USFDA action, downgrades, promoter selling take off. Full for a day, half for two more. ★ Best adds it to a setup the same way, or takes it off one against it. Size: an order or deal against the company's value (3%+ big, 1–3% medium, under 1% too small to trade). Trade: from 9:30 the first 15-minute candle's high (low for bad news) must break, be retested and hold, like the Retest tab; only then the levels and the alert.</div>`;
}
function renderScreener() {
  queueMicrotask(keepFocus);
  const v = S.sc, seg = S.scSeg, el = $('#scBody');
  $$('#scSeg button').forEach(b => b.classList.toggle('on', b.dataset.v === seg));
  if (seg === 'best') { if (!S.best) loadBest(); renderBest(el); return addBt(el, 'best'); }
  if (seg === 'klb') { if (!S.klbScan) loadKlbScan(); renderKlbScan(el); return addBt(el, 'klb'); }
  if (seg === 'retest') { if (!S.retest) loadRetest(); renderRetest(el); return addBt(el, 'retest'); }
  if (seg === 'news') { if (!S.radar) loadRadar(); renderRadar(el); return addBt(el, 'news'); }
  if (seg === 'index') { if (!S.index) loadIndex(); renderIndex(el); return addBt(el, 'index'); }
  if (seg === 'open') { if (!S.openb) loadOpenb(); return renderOpenb(el); }
  if (seg === 'klbday') { if (!S.klbd) loadKlbDay(); return renderKlbDay(el); }
  if (!v) return;
  if (!v.ok) { el.innerHTML = `<div class="badbox">${esc(v.error || 'The scanner is not available.')}</div>`; return; }
  const st = v.status || '', bad = st === 'error' || v.overdue || st === 'scanning' || st === 'starting';
  const warn = !bad ? '' : `<div class="${st === 'error' || v.overdue ? 'badbox' : 'okbox sc-note'} sc-warn">
      <b>${st === 'error' ? 'The scanner\'s last scan failed' : v.overdue ? `The scanner hasn't scanned for ${v.scan_age_min} min` : 'The scanner is scanning now…'}</b>
      ${v.message ? `<div>${esc(v.message)}</div>` : ''}
      ${(v.problems || []).filter(p => p.level === 'bad' || /scan|Dhan|Stocks/i.test(p.name)).map(p => `<div class="small">• <b>${esc(p.name)}:</b> ${esc(p.text)}</div>`).join('')}
      <button class="ghost sm" id="scScanNow" style="margin-top:6px">↻ Scan now</button></div>`;
  const head = warn + `<div class="muted small sc-head">${v.last_scan ? `Scanned ${esc(v.last_scan)}` : esc(v.message || 'Waiting for the first scan')}${v.next_scan ? ` · next ${esc(v.next_scan)}` : ''}${v.demo ? ' · <b>demo data</b>' : ''}${v.error ? ` · <span class="down">${esc(v.error)}</span>` : ''}</div>`;
  let list;
  if (seg === 'intraday') {
    S.scList = scRank(v.intraday.rows);
    const d = v.intraday.today || {};
    list = (v.rows_old && S.scList.length ? `<div class="section-title">Picks from ${esc(new Date(v.rows_day + 'T00:00').toLocaleDateString('en-IN', {weekday: 'short', day: 'numeric', month: 'short'}))} (not today)</div>` : '') + scRows(S.scList, 'No intraday picks yet today. Scans run every 15 minutes from 9:30.') +
      (d.count ? `<div class="muted small sc-day">${v.rows_old ? 'That day' : 'Today'}: ${d.count} picks · ${d.triggered || 0} triggered · ${d.wins || 0} won · ${d.losses || 0} lost · <b class="${cls(d.total_r)}">${d.total_r > 0 ? '+' : ''}${d.total_r || 0}R</b></div>` : '');
  } else {
    S.scList = [...scRank(v.swing.rows), ...v.swing.running];
    list = `<div class="section-title">Today's setups</div>${scRows(scRank(v.swing.rows), `Swing setups come from ${esc(v.swing.from || '11:00')}; the final list is at 3 PM.`)}
      <div class="section-title">Running</div>${scRows(v.swing.running, 'No swing trade running.')}`;
    if (v.swing.caution) list += `<div class="muted small sc-day">${esc(v.swing.caution)}</div>`;
  }
  const key = seg === 'intraday' ? 'intraday' : 'swing', bt = v.backtest || {};
  el.innerHTML = head + list + `<div class="section-title">Performance &amp; backtest</div>
    <table class="sc-stats"><thead><tr><th></th><th>Live · ${esc(scMonth(v.perf.month))}</th><th>Backtest${bt.sessions ? ` · ${bt.sessions} days` : ''}</th></tr></thead>
      <tbody>${scStats(v.perf[key], bt[key])}</tbody></table>
    <div class="sc-bt muted small">${bt.ran_at ? `Backtest ran ${esc(bt.ran_at)}${bt.from ? ` (${esc(bt.from)} – ${esc(bt.to)})` : ''}. ` : ''}R = multiples of the risk (entry to stop).
      <button class="ghost sm" id="scRunBt" ${bt.job === 'running' ? 'disabled' : ''}>${bt.job === 'running' ? 'Backtest running…' : 'Run backtest'}</button></div>`;
  if (seg === 'swing') {                               // number the rows in list order
    let n = 0; el.querySelectorAll('.sc-row').forEach(r => { r.dataset.sci = n++; });
  }
}
// Check a stock: the scanner's rules on any stock, right now
function lkPlan(x, title) {
  const t = x.t2 && x.t2 !== x.t1 ? `${px(x.t1)} / ${px(x.t2)}` : px(x.t1);
  return `<div class="lk-plan" data-lk='${esc(JSON.stringify({side: x.side, sl: x.sl, t1: x.t1, t2: x.t2, entry: x.entry}))}'>
    <div class="sc-top"><span class="pill ${x.side === 'BUY' ? 'buy' : 'sell'}">${x.side}</span><b class="lk-title">${title}</b><button class="ghost sm lk-trade">Trade</button></div>
    <div class="sc-lv"><span>Entry <b>${px(x.entry)}</b></span><span>SL <b class="down">${px(x.sl)}</b></span><span>Exit <b class="up">${t}</b></span></div>
    ${x.action ? `<div class="muted small">${esc(x.action)}</div>` : ''}</div>`;
}
function renderLookup(r) {
  const el = $('#scOut');
  if (!r) { el.innerHTML = ''; return; }
  if (r.error || !r.ok) { el.innerHTML = `<div class="badbox">${esc(r.error || 'No answer')}</div>`; return; }
  S.lk = r;
  const i = r.intraday, s = r.swing;
  let intra;
  if (i.found) {
    intra = `<div class="lk-verdict ${i.valid ? 'up' : 'warn'}">${esc(i.verdict)}</div>
      ${lkPlan(i, esc(i.basis))}
      <div class="lk-checks">${i.checks.map(c => `<span class="${c.ok ? 'up' : 'down'}">${c.ok ? '✓' : '✗'} ${esc(c.name)}</span>`).join('')}</div>
      ${i.extended ? '<div class="muted small">Price is already more than 1R past the entry: wait for a retest.</div>' : ''}`;
  } else {
    intra = `<div class="lk-verdict">${esc(i.verdict)}</div>${(i.plans || []).map(p => lkPlan(p, `${esc(p.level)} · ${p.away_pct}% away`)).join('')}`;
  }
  if (i.late) intra += '<div class="muted small">After 2 PM: the scanner takes no fresh intraday entries.</div>';
  const sw = s.found ? `${lkPlan(s, `Swing · ${esc(s.basis || '')}${s.score ? ' · score ' + Math.round(s.score) : ''}`)}
      ${(s.why || []).length ? `<div class="muted small">${s.why.map(esc).join(' · ')}</div>` : ''}` : `<div class="lk-verdict">${esc(s.verdict)}</div>`;
  el.innerHTML = `<div class="card lk">
    <div class="lk-head"><b>${esc(r.sym)}</b> <span>₹${px(r.price)}</span><span class="muted small">${r.live ? 'live' : 'last session'} · candles to ${esc(r.at)}${i.vwap ? ' · VWAP ' + px(i.vwap) : ''}</span>
      <button class="lk-close" aria-label="Close">✕</button></div>
    <div class="section-title">Intraday</div>${intra}
    <div class="section-title">Swing</div>${sw}

    <div class="muted small" style="margin-top:6px">By the Meridian scanner's rules. Entry is a trigger: wait for price to cross it.</div></div>`;
}
async function runLookup() {
  const sym = $('#scSym').value.trim().toUpperCase();
  if (!sym) return;
  const btn = $('#scGo'); btn.disabled = true; btn.textContent = '…';
  $('#scOut').innerHTML = `<div class="muted small" style="margin:8px 2px">Checking ${esc(sym)}…</div>`;
  let r;
  try { r = await api('/api/lookup?sym=' + encodeURIComponent(sym)); } catch (e) { r = {error: e.message}; }
  btn.disabled = false; btn.textContent = 'Check';
  renderLookup(r);
}
$('#scLook').onsubmit = e => { e.preventDefault(); $('#scSym').blur(); runLookup(); };
$('#scSym').addEventListener('change', () => { if ($('#scUls').querySelector(`option[value="${CSS.escape($('#scSym').value.trim().toUpperCase())}"]`)) runLookup(); });
$('#scOut').onclick = e => {
  if (e.target.closest('.lk-close')) { $('#scOut').innerHTML = ''; $('#scSym').value = ''; return; }
  const b = e.target.closest('.lk-trade'); if (!b || !S.lk) return;
  const x = JSON.parse(b.closest('[data-lk]').dataset.lk);
  const t = x.t2 && x.t2 !== x.t1 ? `₹${px(x.t1)} / ₹${px(x.t2)}` : `₹${px(x.t1)}`;
  openTicket(S.lk.key, x.side, {sl: String(x.sl), target: String(x.t1),
    note: `${S.lk.sym}: ${x.side === 'BUY' ? 'buy above' : 'sell below'} ₹${px(x.entry)} · SL ₹${px(x.sl)} · exit ${t}. Stop-loss and target 1 are filled in.`});
};
$('#scSeg').onclick = e => {
  const b = e.target.closest('button'); if (!b) return;
  S.scSeg = b.dataset.v; try { localStorage.setItem('mt-scSeg2', S.scSeg); } catch (er) { /* private mode */ }
  renderScreener(); if (S.scSeg === 'best') loadBest(); if (S.scSeg === 'klb') loadKlbScan(); if (S.scSeg === 'retest') loadRetest(); if (S.scSeg === 'news') loadRadar(); if (S.scSeg === 'index') loadIndex(); if (S.scSeg === 'open') loadOpenb(); if (S.scSeg === 'klbday') loadKlbDay();
};
$('#scBody').onclick = async e => {
  if (e.target.closest('#rtScanNow')) {
    try {
      await api('/api/retest/scan', {});
      S.rtScanning = true; renderScreener();   // the Retest tab is on screen: its button was just tapped
      const poll = async () => {
        await loadRetest();
        if (/^Scan now/.test((S.retest || {}).job || '')) return setTimeout(poll, 3000);
        S.rtScanning = false;
        if (S.tab === 'screener' && S.scSeg === 'retest') renderScreener();
        const n = ((S.retest || {}).live || {}).rows?.length || 0;
        toast(n ? `${n} stock${n > 1 ? 's' : ''} moving in this candle` : 'Scan done: nothing new in this candle', n ? 'ok' : '', 5000);
      };
      setTimeout(poll, 2000);
    } catch (er) { toast(er.message, 'bad'); }
    return;
  }
  if (e.target.closest('#scScanNow')) {
    try { await api('/api/screener/scan', {}); toast('Scan started. It takes about a minute.', 'ok', 5000); setTimeout(loadScreener, 20000); setTimeout(loadScreener, 70000); }
    catch (er) { toast(er.message, 'bad'); }
    return;
  }
  if (e.target.closest('#scRunBt')) {
    try { await api('/api/screener/backtest', {}); toast('Backtest started on the scanner. It takes a few minutes.', 'ok', 6000); } catch (er) { toast(er.message, 'bad'); }
    return;
  }
  if (e.target.closest('#bestLog')) return openBestLog();
  const btr = e.target.closest('[data-btrun]');
  if (btr) {
    try { await api('/api/bt/' + btr.dataset.btrun, {}); toast('Backtest started. It takes a minute or two.', 'ok', 5000); loadBt(btr.dataset.btrun); } catch (er) { toast(er.message, 'bad'); }
    return;
  }
  if (e.target.closest('.st-bt details')) return;
  if (e.target.closest('#obRunBt')) {
    try { await api('/api/openbreak/backtest', {}); toast('Backtest started. It takes a few minutes.', 'ok', 5000); loadOpenb(); } catch (er) { toast(er.message, 'bad'); }
    return;
  }
  const obs = e.target.closest('[data-obs]'), obo = e.target.closest('[data-obo]'), obc = e.target.closest('[data-obc]');
  if (obs || obo || obc) {                                  // 2D High: trade the stock or its option, or open the 5-min chart
    const x = (S.obList || [])[+(obs || obo || obc).dataset[obs ? 'obs' : obo ? 'obo' : 'obc']]; if (!x) return;
    if (obs) return openTicket(x.key, x.side, {sl: String(x.sl), target: String(x.t1), bt: 'open',
      note: `${x.sym} 2-day ${x.side === 'BUY' ? 'high' : 'low'} breakout: ${x.side === 'BUY' ? 'buy' : 'sell'} ~₹${px(x.entry)} · SL ₹${px(x.sl)} on a 5-min close · T1 ₹${px(x.t1)} book half, trail the rest on the 9 EMA.`});
    if (obo && x.opt) return openTicket(x.opt.key, 'BUY', {sl: String(x.opt.sl), target: String(x.opt.t1),
      note: `${x.opt.label}: buy ~₹${px(x.opt.entry)} · SL ₹${px(x.opt.sl)} · T1 ₹${px(x.opt.t1)} (when ${x.sym} is at ₹${px(x.entry)}).`});
    if (x.key) return openInstrument(x.key, '5');
    return;
  }
  if (e.target.closest('.ob-row details')) return;
  const kds = e.target.closest('[data-kds]'), kdo = e.target.closest('[data-kdo]'), kdc = e.target.closest('[data-kdc]');
  if (kds || kdo || kdc) {                                  // KLB Day: trade the stock or its option, or open the 5-min chart
    const x = (S.kdList || [])[+(kds || kdo || kdc).dataset[kds ? 'kds' : kdo ? 'kdo' : 'kdc']]; if (!x) return;
    if (kds) return openTicket(x.key, x.side, {sl: String(x.sl), target: String(x.tgt), bt: 'klb',
      note: `${x.sym} HTF-KLB Day: ${x.side === 'BUY' ? 'buy' : 'sell'} ~₹${px(x.entry)} · SL ₹${px(x.sl)} (the clear candle's ${x.side === 'BUY' ? 'low' : 'high'}) · target ₹${px(x.tgt)} (1:2) · at 1:1 move the SL to cost.`});
    if (kdo && x.opt) return openTicket(x.opt.key, 'BUY', {sl: String(x.opt.sl), target: String(x.opt.t1),
      note: `${x.opt.label}: buy ~₹${px(x.opt.entry)} · SL ₹${px(x.opt.sl)} · target ₹${px(x.opt.t1)} (when ${x.sym} is at ₹${px(x.entry)}).`});
    if (x.key) return openInstrument(x.key, '5');
    return;
  }
  if (e.target.closest('.kd-row details')) return;
  const ixo = e.target.closest('[data-ixo]');
  if (ixo) {                                                // Index: buy the at-the-money option at the setup's levels
    const r = (S.ixList || [])[+ixo.dataset.ixo], o = r && r.opt; if (!o) return;
    return openTicket(o.key, 'BUY', {sl: String(o.sl), target: String(o.t1),
      note: `${r.idx} ${r.side} (${r.name}): ${o.label} buy ~₹${px(o.entry)} · SL ₹${px(o.sl)} · targets ₹${px(o.t1)} / ₹${px(o.t2)}. Index SL ${px(r.stop_now || r.sl)} on a 5-min close.`});
  }
  const ixk = e.target.closest('[data-ixk]');
  if (ixk && ixk.dataset.ixk) return openInstrument(ixk.dataset.ixk, '5');
  if (e.target.closest('.ix details')) return;
  const bxl = e.target.closest('[data-bxl]');
  if (bxl) return openBestLog(null, bxl.dataset.bxl);
  const bxs = e.target.closest('[data-bxs]'), bxo = e.target.closest('[data-bxo]'), bxc = e.target.closest('[data-bxi]');
  if (bxs || bxo || bxc) {                                  // Best: trade the stock or its option, or open the chart
    const x = (S.bestList || [])[+(bxs || bxo || bxc).dataset[bxs ? 'bxs' : bxo ? 'bxo' : 'bxi']]; if (!x) return;
    const t2 = x.t2 && x.t2 !== x.t1 ? ` / ₹${px(x.t2)}` : '';
    if (bxs) return openTicket(x.key, x.side, {sl: String(x.sl), target: String(x.t1), bt: 'best',
      note: `${x.sym}: ${x.side === 'BUY' ? 'buy' : 'sell'} ~₹${px(x.entry)} · SL ₹${px(x.sl)} · targets ₹${px(x.t1)}${t2}.`});
    if (bxo && x.opt) return openTicket(x.opt.key, 'BUY', {sl: String(x.opt.sl), target: String(x.opt.t1),
      note: `${x.opt.label}: buy ~₹${px(x.opt.entry)} · SL ₹${px(x.opt.sl)} · targets ₹${px(x.opt.t1)} / ₹${px(x.opt.t2)} (when ${x.sym} is at ₹${px(x.entry)}).`});
    if (x.key) return openInstrument(x.key, '15');
    return;
  }
  const nps = e.target.closest('[data-nps]'), npo = e.target.closest('[data-npo]');
  if (nps || npo) {                                         // News: trade the stock or its option at the plan's levels
    const x = (S.nwList || [])[+(nps || npo).dataset[nps ? 'nps' : 'npo']], p = x && x.plan, lv = p && p.levels; if (!lv) return;
    if (nps) return openTicket(x.key, lv.side, {sl: String(lv.sl), target: String(lv.t1), bt: 'news',
      note: `${x.sym} (news): ${lv.side === 'BUY' ? 'buy above' : 'sell below'} ₹${px(lv.entry)} · SL ₹${px(lv.sl)} · targets ₹${px(lv.t1)} / ₹${px(lv.t2)}.`});
    if (p.opt) return openTicket(p.opt.key, 'BUY', {sl: String(p.opt.sl), target: String(p.opt.t1),
      note: `${p.opt.label}: buy ~₹${px(p.opt.entry)} · SL ₹${px(p.opt.sl)} · targets ₹${px(p.opt.t1)} / ₹${px(p.opt.t2)} (when ${x.sym} is at ₹${px(lv.entry)}).`});
    return;
  }
  const nw = e.target.closest('[data-nwi]');
  if (nw && !e.target.closest('a, button')) { const x = (S.nwList || [])[+nw.dataset.nwi]; if (x && x.key) openInstrument(x.key, '15'); return; }
  const sgl = e.target.closest('[data-sgi]');
  if (sgl) { const x = (S.sgLeads || [])[+sgl.dataset.sgi]; if (x && x.key) openInstrument(x.key, '15'); return; }
  const sxp = e.target.closest('[data-sxi]');
  if (sxp) { const p = (S.sxPicks || [])[+sxp.dataset.sxi]; if (p && p.key) openInstrument(p.key, '15'); return; }
  const rtt = e.target.closest('[data-rtt]');
  if (rtt) {                                                // a confirmed retest: the stock's ticket with its SL and target
    const r = (S.rtList || [])[+rtt.dataset.rtt]; if (!r) return;
    return openTicket(r.key, r.side, {sl: String(r.sl), target: String(r.tgt), bt: 'retest', grp: r.name,
      note: `${r.name} ${px(r.level)} broke at ${r.broke}, retested and held: ${r.side === 'BUY' ? 'buy' : 'sell'} ~₹${px(r.entry)} · SL ₹${px(r.sl)} · target ₹${px(r.tgt)}.`});
  }
  const rr = e.target.closest('[data-rti]');
  if (rr) { const r = (S.rtList || [])[+rr.dataset.rti]; if (r) openInstrument(r.key, '15'); return; }
  const kr = e.target.closest('[data-kli]');
  if (kr) { const x = (S.klbList || [])[+kr.dataset.kli]; if (x) openInstrument(x.key, '15'); return; }
  if (e.target.closest('a')) return;                        // a headline opens in the browser
  const ob = e.target.closest('[data-sco]');
  if (ob) {                                                 // the scanner's option plan: that option's ticket
    const x = (S.scList || [])[+ob.dataset.sco]; if (!x || !x.opt || !x.opt.key) return;
    const o = x.opt;
    return openTicket(o.key, 'BUY', {sl: String(o.sl), target: String(o.t1),
      note: `Screener option for ${x.sym} ${x.side === 'BUY' ? 'buy' : 'sell'}: ${o.label} · entry ₹${px(o.entry)} (when ${x.sym} crosses ₹${px(x.entry)}) · SL ₹${px(o.sl)} · T1 ₹${px(o.t1)}${o.t2 ? ' / T2 ₹' + px(o.t2) : ''}. Stop-loss and target 1 are filled in.`});
  }
  const r = e.target.closest('.sc-row'); if (!r) return;
  const x = (S.scList || [])[+r.dataset.sci]; if (!x) return;
  if (!x.key) return toast(`${x.sym} isn't in Dhan's list`, 'bad');
  if (!e.target.closest('[data-scs]')) return openInstrument(x.key, S.scSeg === 'swing' ? 'D' : '15');   // chart + option chain
  const t = x.t2 && x.t2 !== x.t1 ? `₹${px(x.t1)} / ₹${px(x.t2)}` : `₹${px(x.t1)}`;
  openTicket(x.key, x.side, {sl: String(x.sl), target: String(x.t1),
    note: `Screener: ${x.side === 'BUY' ? 'buy above' : 'sell below'} ₹${px(x.entry)} · SL ₹${px(x.sl)} · exit ${t}. Stop-loss and target 1 are filled in.`});
};
setInterval(() => { if (!document.hidden && S.tab === 'screener') { loadScreener(); if (S.scSeg === 'best') loadBest(); if (S.scSeg === 'klb') loadKlbScan(); if (S.scSeg === 'retest') loadRetest(); if (S.scSeg === 'index') loadIndex(); if (S.scSeg === 'open') loadOpenb(); if (S.scSeg === 'klbday') loadKlbDay(); } }, 20000);

async function loadQuick() {
  if (!qkUlsLoaded) {
    try { const r = await api('/api/underlyings'); $('#qkUls').innerHTML = (r.list || []).map(u => `<option value="${esc(u)}">`).join(''); qkUlsLoaded = true; } catch (e) { /* later */ }
  }
  loadQuickList();
}
async function quickPlan(dir, expiry) {
  const ul = $('#qkUl').value.trim().toUpperCase();
  $('#qkErr').textContent = '';
  if (!ul) { $('#qkErr').textContent = 'Type the stock first, e.g. RELIANCE'; return; }
  $('#qkUp').classList.toggle('on', dir === 'up'); $('#qkDown').classList.toggle('on', dir === 'down');
  $('#qkPlan').innerHTML = '<div class="card muted">Finding the strike…</div>';
  try {
    const p = await api(`/api/quick/plan?ul=${encodeURIComponent(ul)}&dir=${dir}` + (expiry ? `&expiry=${encodeURIComponent(expiry)}` : ''));
    const old = S.qk;
    S.qk = Object.assign(p, {lots: old && old.key === p.key ? old.lots : 1, product: (old && old.product) || 'INTRADAY'});
    renderQuick();
  } catch (e) { $('#qkPlan').innerHTML = ''; $('#qkErr').textContent = e.message; }
}
function qkNums() {
  const p = S.qk, price = parseFloat($('#qkPrice').value) || 0, stop = parseFloat($('#qkStop').value) || 0;
  const lots = Math.max(1, parseInt($('#qkLots').value) || 1), qty = lots * p.lot, used = price * qty;
  return {price, stop, lots, qty, used, remaining: p.available == null ? null : p.available - used, risk: stop > 0 && stop < price ? (price - stop) * qty : null};
}
function qkMoney() {
  const p = S.qk; if (!p || !$('#qkPrice')) return;
  const n = qkNums();
  p.lots = n.lots;
  $('#qkQty').textContent = `${n.lots} lot${n.lots > 1 ? 's' : ''} × ${p.lot} = ${n.qty.toLocaleString('en-IN')} qty`;
  $('#qkUsed').textContent = inr(n.used, 0);
  $('#qkRem').textContent = n.remaining == null ? '–' : inr(n.remaining, 0);
  $('#qkRem').className = n.remaining != null && n.remaining < 0 ? 'down' : '';
  $('#qkRisk').innerHTML = n.risk == null ? '<span class="down">Stop-loss must be below the buy price</span>'
    : `If the stop is hit you lose about <b class="${n.risk > 2000 ? 'down' : ''}">${inr(n.risk, 0)}</b>` + (n.risk > 2000 ? ' · more than your ₹2,000 per-trade rule' : '')
      + ` · ${(100 * (n.price - n.stop) / n.price).toFixed(0)}% under the price`;
  const short = n.remaining != null && n.remaining < 0;
  $('#qkGo').disabled = !(n.price > 0 && n.risk != null) || short;
  $('#qkGo').textContent = short ? 'Not enough money for this' : `Buy ${n.qty.toLocaleString('en-IN')} at ${inr(n.price, 2)} (limit)`;
}
function renderQuick() {
  const p = S.qk;
  const exps = (p.expiries || []).map(e => `<button data-qexp="${esc(e)}" class="${e === p.expiry ? 'on' : ''}">${esc(e.slice(5))}</button>`).join('');
  $('#qkPlan').innerHTML = `<div class="card qkp">
    <h3 class="${p.kind === 'CE' ? 'up' : 'down'}">${esc(p.name)}</h3>
    <div class="muted small">${esc(p.ul)} spot ${px(p.spot)} · at the money ${p.atm} → one strike out: <b>${p.strike} ${p.kind}</b></div>
    <div class="small" style="margin-top:6px">Last <b id="qkLtp">${px(p.ltp)}</b> · bid <span id="qkBid">${px(p.bid)}</span> · ask <span id="qkAsk">${px(p.ask)}</span> · OI ${big(p.oi)}</div>
    <div class="chips" id="qkExp" style="margin-top:8px">${exps}</div>
    <div class="grid2">
      <div><label>Limit price (₹)</label><input id="qkPrice" type="number" inputmode="decimal" step="${p.tick}" value="${p.price}"></div>
      <div><label>Lots</label><div class="qk-lots"><button id="qkMinus">−</button><input id="qkLots" type="number" inputmode="numeric" min="1" value="${p.lots}"><button id="qkPlus">＋</button></div></div>
    </div>
    <div class="muted small" id="qkQty"></div>
    <div class="grid2">
      <div><label>Stop-loss price (₹)</label><input id="qkStop" type="number" inputmode="decimal" step="${p.tick}" value="${p.stop}"></div>
      <div><label>Stop at</label><div class="chips" id="qkPct"><button data-pct="20">−20%</button><button data-pct="30">−30%</button><button data-pct="40">−40%</button></div></div>
    </div>
    <div class="small" id="qkRisk"></div>
    <div class="seg" id="qkProd" style="margin-top:10px"><button data-p="INTRADAY" class="${p.product === 'INTRADAY' ? 'on' : ''}">Intraday</button><button data-p="MARGIN" class="${p.product === 'MARGIN' ? 'on' : ''}">Carry forward</button></div>
    <div class="qk-money"><div><span class="muted small">Available</span><b>${p.available == null ? '–' : inr(p.available, 0)}</b></div>
      <div><span class="muted small">This order uses</span><b id="qkUsed"></b></div><div><span class="muted small">Remaining</span><b id="qkRem"></b></div></div>
    <button class="qk-go" id="qkGo"></button>
    <div class="muted small" style="margin-top:8px">A plain limit buy. Once it fills, a SELL stop-loss order (trigger at your stop) is placed at Dhan by itself, and your phone is told.</div>
  </div>`;
  qkMoney();
  ['qkPrice', 'qkStop', 'qkLots'].forEach(id => { $('#' + id).oninput = qkMoney; });
  $('#qkMinus').onclick = () => { $('#qkLots').value = Math.max(1, (parseInt($('#qkLots').value) || 1) - 1); qkMoney(); };
  $('#qkPlus').onclick = () => { $('#qkLots').value = (parseInt($('#qkLots').value) || 1) + 1; qkMoney(); };
  $('#qkPct').onclick = e => { const b = e.target.closest('button'); if (!b) return;
    const pr = parseFloat($('#qkPrice').value) || 0, t = p.tick || 0.05;
    $('#qkStop').value = Math.max(t, Math.round(pr * (1 - b.dataset.pct / 100) / t) * t).toFixed(2); qkMoney(); };
  $('#qkExp').onclick = e => { const b = e.target.closest('button'); if (b) quickPlan(p.direction, b.dataset.qexp); };
  $('#qkProd').onclick = e => { const b = e.target.closest('button'); if (!b) return; p.product = b.dataset.p;
    $$('#qkProd button').forEach(x => x.classList.toggle('on', x === b)); };
  $('#qkGo').onclick = quickGo;
}
async function quickGo() {
  const p = S.qk, n = qkNums();
  if (!confirm(`Buy ${n.qty} ${p.name} at ${inr(n.price, 2)} limit?\n\nUses ${inr(n.used, 0)}. Once it fills, a stop-loss sell goes in at ${inr(n.stop, 2)} (risk about ${inr(n.risk, 0)}).`)) return;
  $('#qkGo').disabled = true;
  try {
    const r = await api('/api/quick/order', {key: p.key, lots: n.lots, price: n.price, stop: n.stop, product: p.product});
    toast(r.armed ? 'Held by Rules mode: it goes in when the candle confirms.' : (r.note || 'Order sent'), 'ok', 6000);
    loadQuickList(); loadFunds();
  } catch (e) { toast(e.message, 'bad', 8000); }
  qkMoney();
}
async function quickPrices() {
  const p = S.qk; if (!p || !$('#qkLtp')) return;
  const q = S.quotes && S.quotes[p.key];
  if (q) { if (q.ltp) $('#qkLtp').textContent = px(q.ltp); if (q.bid) $('#qkBid').textContent = px(q.bid); if (q.ask) $('#qkAsk').textContent = px(q.ask); }
}
const QK_LABEL = {waiting: ['Waiting to fill', ''], partial: ['Part filled', 'warn'], done: ['Stop-loss in', 'ok'], dropped: ['Not filled', 'bad'], no_stop: ['NO STOP', 'bad'], guard: ['Stop + target in', 'ok'], closed: ['Closed', '']};
async function loadQuickList() {
  try {
    const items = (await api('/api/quick/orders')).items || [];
    $('#qkList').innerHTML = items.length ? items.map(x => { const [l, c] = QK_LABEL[x.status] || [x.status, ''];
      return `<div class="item qk-item"><div style="flex:1"><div><b>${esc(x.name)}</b> <span class="pill ${c}">${l}</span></div>
        <div class="muted small">${x.qty} @ ${inr(x.price, 2)} · stop ${inr(x.stop, 2)} · ${new Date(x.at * 1000).toLocaleTimeString('en-IN', {hour: '2-digit', minute: '2-digit'})}</div>
        <div class="note ${x.status === 'no_stop' ? 'down' : ''}">${esc(x.note)}</div></div></div>`; }).join('')
      : '<div class="empty">No quick orders yet. Type a stock, tap Up or Down, check the price and lots, and buy.</div>';
  } catch (e) { /* offline */ }
}
$('#qkUp').onclick = () => quickPlan('up');
$('#qkDown').onclick = () => quickPlan('down');
$('#qkUl').onkeydown = e => { if (e.key === 'Enter') quickPlan((S.qk && S.qk.direction) || 'up'); };

// ---- a tapped phone alert: open its screen and the card of that trade (/#retest/SBIN, /#orders/<id>) --------
function route(hash) {
  const [h, arg] = String(hash || '').replace(/^#/, '').split('/').map(x => { try { return decodeURIComponent(x || ''); } catch (e) { return x || ''; } });
  const seg = {klb: 'klb', retest: 'retest', sector: 'retest', news: 'news', best: 'best', index: 'index', open: 'open', klbday: 'klbday', intraday: 'intraday'}[h];
  S.focus = arg ? {kind: h, id: arg, until: Date.now() + 90000} : null;
  if (seg) {
    S.scSeg = seg; showTab('screener'); renderScreener();
    ({klb: loadKlbScan, retest: loadRetest, news: loadRadar, best: loadBest, index: loadIndex, open: loadOpenb, klbday: loadKlbDay, intraday: loadScreener})[seg]();   // fresh: the alert is newer than the list
  } else if (['watch', 'quick', 'screener', 'orders', 'positions', 'auto', 'insights', 'account'].includes(h)) {
    if (h === 'orders' && arg) { S.orderFilter = 'all'; $$('#orderFilter button').forEach(b => b.classList.toggle('on', b.dataset.f === 'all')); }
    showTab(h);
  } else if (h === 'market' || h === 'chain') showTab('watch');
  else if (h === 'journal') setTimeout(() => openJournal(), 800);
  else if (h === 'chart' && arg) openInstrument(arg);       // a price alert was tapped: its chart
}
function applyFocus(where) {                                // called once fresh data for `where` is on screen
  const f = S.focus; if (!f) return;
  if (Date.now() > f.until) { S.focus = null; return; }
  const want = {sector: 'retest'}[f.kind] || f.kind;
  if (want !== where) return;
  S.focus = null;
  const q = v => (window.CSS && CSS.escape) ? CSS.escape(v) : v.replace(/"/g, '');
  const sel = f.kind === 'orders' ? `#orders [data-ord="${q(f.id)}"]` : f.kind === 'sector' ? `#scBody [data-sg="${q(f.id)}"]`
    : `#scBody .sc-row[data-sym="${q(f.id)}"][data-ok], #scBody [data-sym="${q(f.id)}"]`;
  const el = $(sel);
  if (!el) return toast(`${f.id}: not on this list any more`, '', 4000);
  el.classList.add('focus');
  el.scrollIntoView({block: 'center', behavior: 'smooth'});
  S.hl = {sel, until: Date.now() + 8000};                   // a list refresh redraws the card: keepFocus puts it back
  setTimeout(() => { $$('.focus').forEach(x => x.classList.remove('focus')); S.hl = null; }, 8000);
}
function keepFocus() {
  const h = S.hl; if (!h || Date.now() > h.until) return;
  const el = $(h.sel); if (el) el.classList.add('focus');
}
window.addEventListener('hashchange', () => route(location.hash));
if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', e => {   // alert tapped, app already open
  const u = e.data && e.data.open; if (!u || !u.includes('#')) return;
  const h = u.slice(u.indexOf('#'));
  try { history.replaceState(null, '', h); } catch (er) { /* ignore */ }
  route(h);
});

// ---- start --------------------------------------------------------------------------------------------------
try { const th = localStorage.getItem('mt-theme'); if (th) document.documentElement.dataset.theme = th; } catch (e) { /* ignore */ }
(async function start() {
  try { S.pinSet = (await (await fetch('/api/pin', {headers: {'X-Requested-With': 'meridian-trade'}})).json()).set; } catch (e) { S.pinSet = false; }
  if (S.pinSet && !pinToken()) showLock();
  swReg();
  if (location.hash) setTimeout(() => route(location.hash), 0);
  loadKlbScan();                                            // the chart's HTF-KLB inputs come from the server
  await loadStatus();
  renderWlTabs(); renderWl();
  loadFunds(); loadOrders(); loadPlan(); loadMarket();
  setInterval(() => { if (!document.hidden && S.tab === 'watch') loadPlan(); }, 120000);
  setInterval(pollQuotes, 1000);
  setInterval(loadStatus, 15000);
  setInterval(loadFunds, 20000);
  setInterval(() => { if (document.hidden) return; if (S.tab === 'orders') loadOrders(); if (S.tab === 'positions') loadPositions(); }, 2500);
  setInterval(() => { if (!document.hidden && S.tab === 'auto') loadAuto(); }, 15000);
  setInterval(() => { if (!document.hidden && S.tab === 'watch') loadMarket(); }, 20000);
  setInterval(() => { if (!document.hidden && S.tab !== 'orders') loadOrders(); }, 10000);
  setInterval(() => { if (!document.hidden && S.tab === 'quick') { loadQuickList(); quickPrices(); } }, 3000);
  const qp = new URLSearchParams(location.search);
  if (qp.get('quick')) setTimeout(() => { showTab('quick'); $('#qkUl').value = qp.get('quick').toUpperCase(); quickPlan(qp.get('dir') === 'down' ? 'down' : 'up'); }, 0);
  pollQuotes();
})();
