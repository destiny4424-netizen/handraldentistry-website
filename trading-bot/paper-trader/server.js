const express = require('express');
const fs = require('fs');
const path = require('path');

const CFG = JSON.parse(fs.readFileSync(path.join(__dirname, 'config.json'), 'utf8'));
const PORT = CFG.port || 4000;
const SECRET = CFG.secret;
const DATA_FILE = path.join(__dirname, 'trades.json');

function loadData() {
  try { return JSON.parse(fs.readFileSync(DATA_FILE, 'utf8')); }
  catch { return { open: {}, closed: [] }; }
}
function saveData(d) { fs.writeFileSync(DATA_FILE, JSON.stringify(d, null, 2)); }

// "<SYMBOL> LONG|SHORT entry <num> | SL <num> | TP <num> | risk <num>"
const ENTRY_RE = /^([A-Z0-9._]+)\s+(LONG|SHORT)\s+entry\s+([\d.]+)\s*\|\s*SL\s+([\d.]+)\s*\|\s*TP\s+([\d.]+)(?:\s*\|\s*risk\s+([\d.]+))?/i;
// "<SYMBOL> <STATUS> <R>R net @ <price>"
const EXIT_RE = /^([A-Z0-9._]+)\s+(\S+)\s+(-?[\d.]+)R net @ ([\d.]+)/i;

const app = express();
app.use(express.text({ type: '*/*', limit: '16kb' }));

app.post('/paper/' + SECRET, (req, res) => {
  const text = (typeof req.body === 'string' ? req.body : JSON.stringify(req.body)).trim();
  const data = loadData();

  const entryM = text.match(ENTRY_RE);
  if (entryM) {
    const [, symbol, side, entry, sl, tp, risk] = entryM;
    data.open[symbol] = {
      symbol, side: side.toUpperCase(), entry: Number(entry), sl: Number(sl), tp: Number(tp),
      risk: risk ? Number(risk) : null, openedAt: Date.now()
    };
    saveData(data);
    return res.json({ ok: true, type: 'entry', symbol });
  }

  const exitM = text.match(EXIT_RE);
  if (exitM) {
    const [, symbol, status, r, exitPrice] = exitM;
    const openPos = data.open[symbol];
    const trade = {
      symbol,
      side: openPos ? openPos.side : null,
      entry: openPos ? openPos.entry : null,
      sl: openPos ? openPos.sl : null,
      tp: openPos ? openPos.tp : null,
      status,
      r: Number(r),
      exitPrice: Number(exitPrice),
      openedAt: openPos ? openPos.openedAt : null,
      closedAt: Date.now()
    };
    data.closed.push(trade);
    delete data.open[symbol];
    saveData(data);
    return res.json({ ok: true, type: 'exit', symbol, r: trade.r });
  }

  return res.status(400).json({ error: 'unrecognized alert format', text });
});

app.get('/paper/api/trades', (req, res) => {
  res.json(loadData());
});

app.use('/paper', express.static(path.join(__dirname, 'public')));

app.listen(PORT, () => console.log('paper-trader listening on :' + PORT));
