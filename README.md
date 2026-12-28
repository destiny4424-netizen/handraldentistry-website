# Handral Dentistry Website

## Files
- `index.html` — Public patient website (handraldentistry.com)
- `clinic/` — Staff clinic management app (handraldentistry.com/clinic). Records are kept in the cloud
  on the droplet (see "Handral Clinic cloud" below), so every tablet, phone and laptop that signs in
  sees the same patients, appointments and bills. Booking requests from the website appear on its Today page.
  Read register: a photo of a handwritten page becomes visits, bills and appointments; lines already saved are left unticked.
- `lab/` — Handral Lab (handraldentistry.com/lab): tracks cases sent to dental labs from the DEXIS scanner software.
  Opens without a login and keeps its patients, cases and labs only in the browser of the one device it is used on:
  save backups from its Settings. On an iPhone, add it to the Home Screen first and use it from there. Cases kept on the
  droplet before (`lab.db`, `/api/lab/` in `_clinic/server.py`, including the clinic app's former Lab work cases) are copied
  in from Settings → Bring in cases, or by themselves on a device that was signed in. Work emailed to a lab (Navanagar) comes in
  by itself through a read-only script in the owner's Gmail (`lab/gmail.gs`, set up once with `lab/connect.html`). The script's
  link is a secret kept only on the device: never commit it, or a lab's address.
- `ortho/` — only a redirect: Ortho Assess lives in its own repository, destiny4424-netizen/ortho-assess
  (https://destiny4424-netizen.github.io/ortho-assess/), separate from the clinic website, app and server.
- `_clinic/` — the cloud server for the clinic app (runs on the droplet; not published)
- `_trade/` — Handral Trading Desk (formerly Meridian Trade), a trading app on your Dhan account: watchlists, option chains, real orders,
  positions, and insights into your own trading (runs on the droplet; not published). See `_trade/README.md`.
- `photos/` — Clinic Photos: organise clinic and patient photos on the iPhone (handraldentistry.com/photos).
  Open it in Safari, Share → Add to Home Screen. Photos are picked from the Photo Library and kept only on
  that phone (nothing is uploaded); use ⋯ → Save backup to keep a copy in Files / iCloud Drive.
  **From Gmail** imports photos and PDFs from matching emails (and Google Drive links in them) straight
  to the phone after a Google sign-in; it needs a Google OAuth Client ID (web app, origin
  https://handraldentistry.com, Gmail API and Drive API enabled), pasted into the app once.

- `_video/` — Video Notes: paste any video link (any site, any language) and get it back as written notes with
  pictures from the video (runs on the droplet; not published). See `_video/README.md`.

## Deploy to GitHub Pages

1. Create repo on GitHub named `handraldentistry-website`
2. Upload all files
3. Settings → Pages → Source: main branch / root
4. Add custom domain: handraldentistry.com

## DNS Setup (at your domain registrar)
Add these DNS records:
```
Type: A      Name: @    Value: 185.199.108.153
Type: A      Name: @    Value: 185.199.109.153
Type: A      Name: @    Value: 185.199.110.153
Type: A      Name: @    Value: 185.199.111.153
Type: CNAME  Name: www  Value: YOUR-USERNAME.github.io
```

## Before Going Live - Update These
1. Replace all `+91 94480 XXXXX` with real phone numbers
2. Replace `https://wa.me/919448000000` with real WhatsApp number
3. Add real clinic addresses if needed
4. Add real photos to replace placeholders

## Handral Clinic cloud (clinic app data on the droplet)

`_clinic/server.py` keeps the clinic app's records in one SQLite database on the droplet
(Python standard library only). It sits next to Handral Books and does not touch it.

### One-time setup
1. At your domain registrar add a DNS record: type **A**, name **clinicapi**, value = the droplet's IP
   (the same IP as handraldentistry.com's books address, if you use one).
2. SSH in to the droplet and run:
```
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_clinic/deploy/install.sh | sudo bash
```
It prints the doctor's username and password at the end (to see them again:
`sudo cat /etc/handral-clinic/login.txt`). If the DNS record wasn't ready, run `sudo handral-clinic-web`
once it is.
3. Open https://handraldentistry.com/clinic/ on the clinic tablet that has the old records and sign in.
   Tap **Move them to the cloud** on the Today page. Do this on each device that was used before.
   Without the password: this prints a one-time link (24 hours) that turns on Face ID on the phone that opens it:
```
sudo -u clinic env CLINIC_DB=/var/lib/handral-clinic/clinic.db python3 /opt/handral-clinic/repo/_clinic/server.py face-link doctor
```
4. In the app, Settings → **Who can sign in**: add a login for each staff member (leave the password empty to send
   a one-time Face ID set-up link instead; Ortho Assess still signs in with a password), and paste the Claude AI key
   if you use "Read register".

### After that
- Starts on boot, restarts itself, installs new versions of `_clinic/` from GitHub within 5 minutes
  (rolls back if one fails) and backs up the database 4 times a day to `/var/lib/handral-clinic/backups`.
- Served at https://clinicapi.handraldentistry.com via Caddy (automatic certificate).
- Every change is also kept in a history table, with who made it and when.
- Website booking requests are sent to the same server; if it can't be reached the visitor is sent to WhatsApp.
- After sending the form the visitor sees that clinic's free times and can confirm one (opening hours, days off and the
  on/off switch and start day, 1 January 2027 by default: Settings → WhatsApp & Instagram assistant). It is booked in the app, and phones with Settings →
  Notifications turned on are told. If no time is picked within 10 minutes they get a "Please call" notification.

## WhatsApp & Instagram assistant (part of the clinic server)

`_clinic/assistant.py` answers patients on WhatsApp and Instagram, day and night: it quotes your
starting prices, offers free times and books them into the clinic app, sends a WhatsApp reminder the
day before, puts patients on a waiting list when a day is full and, when someone cancels (by message or
in the app), offers the slot to the first person waiting. Anything urgent, a complaint or a request for
a person is handed to the staff: it shows on the Today page and under **More → WhatsApp assistant**,
where the staff can read every conversation, reply, pause the assistant for a patient, manage the
waiting list and practise with the assistant (nothing is booked or sent while practising).

### Setting it up (once)
1. Clinic app → Settings: add the Claude AI key (if not already), then in **WhatsApp & Instagram assistant**
   type your price list, hours and days, and save.
2. WhatsApp: in developers.facebook.com create a Meta app (type Business), add **WhatsApp**, add and verify
   the clinic's number (a number used in the normal WhatsApp app has to be moved to the WhatsApp Business
   Platform first). Create a permanent access token (Business settings → System users) with
   `whatsapp_business_messaging`. Paste the token, the phone number ID and the app secret
   (App settings → Basic) into the clinic app's Settings.
3. In the Meta app → WhatsApp → Configuration → Webhook: Callback URL
   `https://clinicapi.handraldentistry.com/api/meta/webhook` and the verify token shown in Settings.
   Subscribe to **messages**.
4. Reminders and waiting-list offers to patients who have not written in the last 24 hours need two
   approved WhatsApp *utility* templates, each with 4 blanks: {{1}} name, {{2}} date, {{3}} time,
   {{4}} clinic (e.g. "Hello {{1}}, reminder of your appointment at Handral Dentistry on {{2}} at {{3}},
   {{4}}. Reply YES to confirm." and "Hello {{1}}, a slot opened on {{2}} at {{3}}, {{4}}. Reply YES to
   book it."). Put their names in Settings. Without them those messages are skipped and stay on the Today
   page as before.
5. Instagram (optional): add Instagram messaging to the same Meta app with the clinic's Instagram
   professional account, subscribe the same webhook to `messages`, and paste the Instagram access token.
   Instagram only allows replies within 24 hours of the patient's message, so reminders go by WhatsApp.
6. Turn on **Answer patients automatically** and send the clinic a WhatsApp message to check.

Meta charges per template message (reminders, offers); replies to patients' own messages are free.
Each answer is one or two Claude requests on your Anthropic account (model `claude-opus-5-5`, change with
`CLINIC_ASSISTANT_MODEL` in `/etc/default/handral-clinic`). The keys are kept on the droplet only.

Tests: `cd _clinic && python3 -m unittest discover tests`, and from the repository root
`node _clinic/tests/e2e_assistant.js` (starts the server, a pretend Claude and Meta, and headless Chromium).

## Handral Books (bookkeeping app on the droplet)

The app lives in `_books/books.py` (folders starting with `_` are not published by GitHub Pages).

### One-time setup on the droplet
SSH in once and run:
```
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_books/deploy/install.sh | sudo bash
```
It finds your existing `books.db`, copies it into `/var/lib/handral-books/` (the original
stays where it was), stops any copy you started by hand, and installs it as a service.
To point it at a specific file: `... | sudo BOOKS_OLD_DB=/root/books.db bash`.

### After that, nothing to run
- Starts on boot and restarts itself within seconds if it ever stops.
- Every 5 minutes it checks GitHub. Edit or upload `_books/books.py` on GitHub and the
  droplet picks it up by itself. It backs up the database first, and if the new version
  fails to start it goes back to the previous one automatically.
- Backs up the database every night to `/var/lib/handral-books/backups` (45 days kept).
- Keeps Node.js patched if anything on the droplet installed it (these apps don't use it):
  it is updated to a release with the latest security fixes and the services using it are
  restarted. What it did is in `journalctl -u handral-books-update`.
- Served at a secure `https://` address with a username and password (via Caddy, which
  renews the certificate by itself). The setup prints the address and password at the
  end; to see them again: `sudo cat /etc/handral-books/login.txt`.

### Signing in: Face ID, password, forgot password
The app has its own sign-in page. Sign in once with the password (the one in
`/etc/handral-books/login.txt`); it then offers **Turn on Face ID**, and after that the phone or laptop
signs in with Face ID, Touch ID, fingerprint or Windows Hello. Each device stays signed in for 30 days
while it's used. **🔒 Sign-in** (top of the Books app; 🔒 in the Tally view) lists the devices with Face ID,
adds or removes one, changes the password and signs out.
**Forgot password?** puts a reset link (valid 30 minutes, works once) in the Gmail inbox connected for
statements. Without Gmail, or as a last resort, run on the droplet
`sudo BOOKS_NEW_PASSWORD=1 handral-books-web`: it prints a new password and signs every device out.
After 8 wrong passwords from one place, sign-in waits 15 minutes.
The droplet moves over by itself: the next update hands the existing password to the app and then
takes away the browser's own password box (only once the app's sign-in is confirmed running).

### Moving the books from the laptop copy
If Handral Books was also run on the laptop (localhost:3020), open `/move` on the droplet's address
(also linked from 🔒 Sign-in), close the laptop copy, pick its `books.db` and compare the two copies
(accounts, entries, dates) side by side before tapping **Use the laptop's books**. The droplet's copy is
saved first as `books-before-move-<date>.db` in `/var/lib/handral-books`; its sign-in (password, Face ID)
stays. Up to 150 MB.

### Opening it on the Windows laptop
Open the printed address in Chrome or Edge, log in, and let the browser save the
password. To make it feel like an app: in Edge, menu, Apps, "Install this site as an
app" (Chrome: menu, Cast save and share, "Install page as app"). It then has its own
Start menu and taskbar icon.

### What's in the app
Banking (with **Cash collections**: cash received, by date and amount with an optional
note, counted as patient receipts), Sort, Entries, **Trading** (yearly P&L per broker, entered from each broker's
Tax P&L report, with money moved to and from your banks filled in), **Assets** (mutual
funds, shares, gold, plot, house, FD and so on, with gains and short or long term on
sale; **Upload statement** reads CAMS/KFintech CAS PDFs, capital gains statements
and Groww/Coin/Kuvera transaction lists, matches sales oldest units first and shows short
and long term gains and holdings), **Loans** (each car, jewel, personal, home, education or business loan with
its bank text, EMIs, interest from the certificate or estimated from rate and EMI,
outstanding and the tax treatment), **Insurance** (term, LIC, health, vehicle and clinic policies with their bank
text; premiums filed under the right head, renewals due in 30 days, 80C used and 80D
claimable within the limits), **Salaries** (add each staff member once; their bank payments are filed under
Staff salaries automatically, with a month-by-month table), Consultants, Rules and ITR. School fees are a category under tax deductions
(80C); bank payments mentioning SCHOOL or VIDYALAYA are sorted there automatically.
The ITR summary and Excel download include the trading and investment figures.
In the ITR tab, **Upload ITR** takes previous returns (the JSON from the income-tax
portal, or the ITR / ITR-V PDF). It shows a year-by-year comparison with this year's
books and checks for anything missed: deductions claimed before, income heads, bank
accounts not added, the 44ADA scheme and advance tax.

### Statements from Gmail
Banking → **Statements from Gmail** reads HDFC statement emails every 6 hours over IMAP
with a Gmail App Password (myaccount.google.com/apppasswords) and imports them:
combined monthly statements (PDF attached; split by account), single-account
SmartStatements (the link is opened with the saved password; HDFC keeps these for about
3 months), and credit card statements (PDF attached). Statement passwords are typed into
the app, one per line, and stay on the droplet. Only the accounts listed are imported;
the daughter's account numbers are added under Daughter. Statements that fail are listed
with the reason and the PDF, and are tried again on every check.

The same check also reads, with **Other banks, CAS and tax documents** ticked (on by default):
- statements from other banks and card issuers that come **attached** as PDF, Excel or CSV (SBI, ICICI,
  Axis, Kotak, IDFC First, Yes, IndusInd, Federal, Canara, Union, Bank of Baroda, PNB, Karnataka Bank,
  KVB, AU, RBL, Amex, SBI Card and others). The account is found from the last 4 digits in the subject or
  the statement and added the first time (e.g. "SBI 7891"). List digits under **Don't import** to leave
  an account or card out. A bank that only sends a link still has to be downloaded from net banking;
- mutual fund **CAS** from CAMS / KFintech / MF Central (into Assets → Mutual funds) and NSDL / CDSL CAS;
- **Form 16 / 16A, TDS, interest, insurance premium and home loan certificates, tax challans** and mails
  from the income-tax department, which are kept as documents.

Add your **PAN** (CAS password) and **date of birth as DDMMYYYY** to the statement passwords. Lower-case
PAN, PAN + date of birth and lower-case NAME+DDMM are tried by themselves.
Every file that comes in is kept in the **Statements vault** of the Tally view, by financial year, and
**Download all** gives the year's files in one zip, a folder per kind, for the CA. The first check after
this update also goes back over emails read earlier to keep their files. AIS and Form 26AS can't be
fetched by themselves (the portal asks for an OTP): download them and upload them in AIS vs Books.

### Tally view
`/tally` (the **Tally view ↗** link at the top of the app) shows the books the way Tally does, worked with
the keyboard: a Gateway menu (the red letter opens each item), Balance Sheet, Profit & Loss A/c,
Trial Balance, Day Book and Ledgers, with Enter to drill into a group or ledger's vouchers and Esc to go
back; Computation of Income (every regime and 44ADA/books option), the ITR filing guide, AIS vs Books,
TDS and tax paid, and the Statements vault. F2 changes the year, F3 the person, F5 fetches statements now,
F12 shows every ledger and narration, Alt+E exports (TallyPrime XML, Excel workbook, ITR filing sheet,
statements zip) and Alt+P prints. It works on the phone too, with the keys as buttons at the bottom.

**Return filing desk** (R, the first item on the Gateway) takes one year's return from start to finish,
starting with FY 2025-26 (AY 2026-27): connect Gmail right there (address, App Password, statement
passwords) and fetch every statement of the year; a month-by-month grid of every bank and card account
(✓ in, ✗ statement missing); the tax documents still needed (AIS/26AS, Form 16, CAS, broker P&L,
certificates); unsorted entries; the form, regime and balance to pay; and each step ticked as it is done
(Enter opens the screen for it). It knows the time limits: on time until 31 July (31 October with a tax
audit), then a belated return u/s 139(4) until 31 December, new regime only (unless Form 10-IEA was filed
in time), with the 234F late fee, 234A/234B interest estimates and no carry-forward of losses; after that
only ITR-U. If the government extends the due date, enter the new date on the desk.

Sign-in test: with `BOOKS_DB=/tmp/login.db BOOKS_PORT=3028 BOOKS_LOGIN_PASSWORD=demo-password-1 python3 books.py`
running, `node tests/e2e_login.js http://localhost:3028` (a virtual authenticator stands in for Face ID).

Tests: from `_books/`, `python3 -m unittest discover tests`; then with
`BOOKS_DB=/tmp/demo.db python3 tests/demo_db.py` and `BOOKS_DB=/tmp/demo.db BOOKS_PORT=3029 python3 books.py`
running, `node tests/e2e_tally.js http://127.0.0.1:3029` (headless Chromium, made-up data).

### Incentives and nicknames
The **Incentives** tab keeps incentives apart from fixed salary (Tally ledger Staff Incentives). Enter each
person's fixed monthly salary (or the app uses the amount paid most months); a bank payment above it is
listed so the extra can be filed as incentive, splitting that entry in two. Cash incentives get a voucher,
alone or with the month's cash salary, and any month's cash amount can be changed. **Merge names** (Sort,
Salaries, Consultants) puts different spellings of one person under one nickname, now and on every import;
Rules lists the nicknames with Undo.

### Tax to pay
The ITR tab works out the year's income tax from the books for both regimes, with clinic income
either at 50% of receipts (section 44ADA) or from the books (receipts less expenses and
depreciation): salary after standard deduction, F&O as business income with losses set off
(never against salary) and carried forward, intraday as speculative, capital gains at their own
rates, interest and dividends, 80C/80D/80G/80TTA in the old regime, 87A rebate, surcharge and 4%
cess, less tax already paid from the bank. It shows the cheapest legal option, the full working,
losses to carry forward and audit or ITR-form notes. It is an estimate for the CA to confirm.

### File on the income-tax portal
The ITR tab names the form (ITR-4 or ITR-3, and why), the regime (with the Form 10-IEA note for the
old regime) and the due date, gives the steps on incometax.gov.in, and lists every figure to enter
schedule by schedule (S, BP / 44ADA with bank and cash receipts, financial particulars, OS, CG,
VI-A, CFL, TDS, IT challans, tax computation, bank accounts). **Upload Form 26AS / AIS** reads the
TRACES text (zip) or PDF, or the AIS JSON or PDF, and counts the TDS and TCS in the tax; lines can
also be added by hand. **Download filing sheet (Excel)** has the sheet, the tax working, the TDS
list and the steps. The portal's own JSON is not generated: the return is filled online (mostly
prefilled) or by the CA.

### Clinic equipment and depreciation
Payments to dental suppliers of Rs 50,000 or more (changeable in Assets) are filed as fixed assets,
not expenses. In Assets, Clinic equipment and depreciation lists each one; pick what it is from a list
of modern dental equipment and its income-tax block follows (plant and machinery 15%, computers 40%,
furniture and interiors 10%, life-saving equipment 40%). Depreciation is worked out every year on
the WDV method, half rate for equipment used under 180 days in its first year, and counted as a
clinic expense in the ITR working and the Tally P&L.

### For the CA (Tally terms)
Heads are Tally ledgers under Tally groups (Direct/Indirect Incomes and Expenses, Purchase
Accounts, Capital Account with Drawings, Secured/Unsecured Loans, Current Liabilities,
Investments, Loans & Advances, Bank Accounts, Cash-in-Hand, Suspense A/c, and the rest of Tally's
predefined groups: Fixed Assets, Deposits, Duties & Taxes, Bank OD A/c, Sundry Creditors and Sundry
Debtors, where each supplier or debtor gets its own party ledger). Each entry is a
Receipt, Payment or Contra voucher; clinics are cost centres. The ITR tab shows the Profit &
Loss A/c and Trial Balance, the Excel download has them plus the Day Book, and **Download for
Tally (XML)** gives masters and vouchers to import into TallyPrime.

### Web address
By default it uses `books.handraldentistry.com` if that name points at the droplet,
otherwise a free `<droplet-ip>.sslip.io` address that needs no DNS changes. To use the
nicer name, add a DNS **A** record `books` pointing at the droplet IP at your domain
registrar, then run the setup command again. Re-running keeps the same password;
add `BOOKS_NEW_PASSWORD=1` after `sudo` for a new one.

If something ever looks wrong: `systemctl status handral-books` or
`journalctl -u handral-books -u handral-books-update -n 50`.

## OrderBlock Scanner (F&O scanner on the droplet)

`_scanner/` is a scanner for NSE F&O stocks using Dhan market data (it never places orders):
order blocks, HTF key level breakouts on 15-minute candles, and **Intraday** picks, the best 5–6
trades after sector, risk:reward and futures-OI filters, each with entry, stop-loss and targets.
Like `_books/`, the folder is not published by GitHub Pages. Details: `_scanner/README.md`.

### One-time setup on the droplet
Open the droplet's console (DigitalOcean → the droplet → **Access → Launch Droplet Console**)
and run:
```
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_scanner/deploy/install.sh | sudo bash
```
At the end it prints the scanner's address (`https://scanner.<droplet-ip>.sslip.io`, or
`scanner.handraldentistry.com` if a DNS **A** record `scanner` points at the droplet) and its
password. To see them again: `sudo cat /etc/orderblock-scanner/login.txt`.
It sits next to Handral Books in the same Caddy web server and doesn't touch Books.

### After that
- **Schedule:**
  - **Intraday:** one setup only. A 15-minute candle has to close through a key level on 1.5× the usual
    volume, hold the level, and agree with VWAP and Supertrend. The key levels are yesterday's high/low,
    last week's high/low and swing highs/lows. Closing above one is a buy, closing below one is a sell.
    Scans every 15 minutes from 9:30 to 14:00. Every breakout goes into **Today's breakouts**,
    each stock once, newest first, and is followed until 3:15. Order blocks stay on their own tab.
  - **Bank Nifty options (monthly expiry):** top of the Swing tab. The trigger is one of:
    - a daily FVG pullback with a price-action candle
    - a squeeze (inside day / NR7, tight bands)

    It also needs:
    - the trend agreeing
    - India VIX at 22 or lower
    - an option chain that leaves room to the target (PCR, call/put walls, OI change)
    - 5-day futures OI and the big banks agreeing

    It buys the monthly option with more than 15 days left, delta near 0.6. The trade is held up to 6 sessions,
    with a debit-spread alternative. The rule variants are backtested daily.
  - **Swing (replaced BTST):** daily chart, held for up to 10 sessions. A stock qualifies when:
    - it is trending (HH/HL or a fresh BOS/CHoCH, above the 50-day EMA)
    - it has come back into a Fair Value Gap zone (FVG, inverse FVG, BPR or price gap) and closed back above its middle
    - it printed a price-action candle there (hammer, engulfing or strong close)
    - 5-day futures OI agrees

    Entry above the trigger day's high within 3 sessions. Stop below the zone. T1/T2 at the next swing levels;
    after T1, half is booked and the stop moves to cost; a time stop applies after 10 sessions. The 3 PM list is locked in.
- **Options:** each intraday and BTST pick also shows a stock option to trade instead:
  - a call for a buy, a put for a sell, at the money (or one strike in the money if that is thin)
  - next month's expiry when this month's is 7 days away or less
  - option entry, SL, T1 and T2 worked out from Dhan's option chain (delta/gamma) at the stock's own levels
  - the lot size and the ₹ risk per lot
- **Events:** the Market panel shows an event-risk level (Low / Medium / High) with:
  - FOMC and RBI policy days, and the Union Budget
  - MCX crude oil and USD/INR moves
  - world and market headlines (war, sanctions, tariffs...)

  Picks are tagged when crude, the rupee, an RBI day or the company's quarterly results affect them,
  with the company's latest news. BTST leaves out stocks whose results come before the next session.
  Before a big overnight event or on high-risk days, BTST shows only the strongest 3.
  Dates live in `_scanner/events.py`; headlines come from Google News and results dates from NSE,
  and both are skipped if those sites can't be reached.
- The app looks like the TradingView app:
  - a dark theme, with a candle chart drawn by TradingView's own Lightweight Charts library
    (no volume bars), with entry, stop and target lines, a crosshair and an OHLC readout
  - an **Open in TradingView** button that opens the same stock in the TradingView app on Android and iPhone
    or on tradingview.com on a computer. The iPhone doesn't let web pages open apps, so the first tap shows how to
    make a one-step Apple Shortcut named **TradingView Chart** (Open App → TradingView). After that the button
    copies the symbol (e.g. NSE:SBIN) and opens the app; paste it in the app's search. Change it under Settings.
  - a watchlist on the right
  - a bottom bar on the iPhone: Intraday, Swing, Trades, Market, Stats
- Runs 24/7 on the droplet, whether your PC is on or off. It scans during
  market hours (9:15–15:30 IST, Mon–Fri), starts on boot and restarts itself if it ever stops.
- An intraday trade is listed when a 15-minute candle closes beyond yesterday's high/low on volume.
  It then says "Buy above …" (the breakout candle's high) with the stop just beyond the broken level.
  Stocks close to the level go on the Watchlist.
- **Phone layout:**
  - every tab opens on its stock list; tap a stock to scroll down to its chart
  - a market strip stays at the top: NIFTY, GEX regime, VIX, breadth, risk status and event risk; tap it for the full Market panel, which opens with the verdict and GEX first
  - pick cards are short: entry, stop, targets and size, with checks, score, option and news under a tap ("Checks, score, option & news")
  - the bottom bar has a **More** button for Order Blocks, Breakouts, Gold & Silver, GEX, the scan funnel and Settings
  - Compare rules shows each variant as a card instead of a wide table
- **Liquid stocks only:** F&O stocks are scanned only if, over the last 20 sessions, they traded at least
  ₹200 crore and 5 lakh shares a day on average. Thin stocks are skipped before any intraday data is fetched.
  Change both under Settings → Intraday; 0 switches a check off. Settings also lists the stocks left out today. Each pick shows its ₹ cr/day.
  Stocks with an open trade are still followed.
- **Supertrend (10, 3) on 15 minutes** is part of the score; a pick shows ✓ when it agrees.
- **Momentum review:** at every 15-minute close after entry, a trade is checked against VWAP and Supertrend.
  - If both turn against it, the trade is exited.
  - If one turns, Target 2 is cut to Target 1 and the stop goes to cost once the trade is 0.5R up. If Target 1 is already booked, the rest is booked.
  - The Trades list marks these "↻ revised".
- **Performance tab (Stats on the iPhone):** every intraday pick and BTST trade for the month is shown, including:
  - win rate and total R
  - profit factor
  - an equity curve
  - a day-by-day table
  Pick the month at the top, and enter ₹ per trade to see rupees.
- Open the address on the iPhone in Safari, sign in with the password (it stays signed in for
  90 days), then **Share → Add to Home Screen** for an app icon.
- **Dhan token:** tap **Settings** (or **Connect Dhan**) and paste the Client ID and access token
  **once**. Dhan tokens last 24 hours, but the scanner renews it by itself (Dhan's RenewToken) when
  less than 4 hours are left, so it keeps going without daily pasting. Settings shows "Valid until …
  · renews automatically". Only if the droplet was off long enough for the token to expire does it
  need pasting again; the button then turns green and says **Update token**.
- Every 5 minutes the droplet checks GitHub. Changes to `_scanner/` are installed by themselves,
  and if a new version fails to start, the previous one comes back automatically.
- New password: `curl -fsSL .../_scanner/deploy/install.sh | sudo SCANNER_NEW_PASSWORD=1 bash`
  (signs every device out).

If something ever looks wrong: `systemctl status orderblock-scanner` or
`journalctl -u orderblock-scanner -u orderblock-scanner-update -n 50`.

## Index Options Lab (NIFTY and BANK NIFTY options on the droplet)

`_options/` is a separate app for NIFTY (weekly) and BANK NIFTY (monthly) options: seller walls, money flow, option-pricing
maths, intraday small-stop plans, hedged sells and a backtest on Dhan's expired options. It never places orders and uses
Meridian's Dhan keys when Meridian is on the same droplet. Details: `_options/README.md`.

```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_options/deploy/install.sh | sudo bash
```

## Long Term Picks (long-term stock picker on the droplet)

`_longterm/` is a separate app for finding Indian stocks worth holding for years. It scores every NSE stock out of 100 on
fundamentals (quality, growth, financial strength, value) and the long-term trend, lists red flags, offers ready-made
screens (Coffee Can, Magic Formula, quality at a fair price, debt-free growers and more), and has a search bar for a full
report on any one stock. A Funds tab does the same for mutual funds (every Direct Growth fund scored within its
category, a SIP / lump-sum plan, fund holdings and alerts), and an IPO tab says whether to apply and whether to sell on
listing, hold short term or hold long term. It never places orders. Fundamentals come from Screener.in,
prices from Dhan (Meridian's keys when Meridian is on the same droplet), fund NAVs from AMFI and mfapi.in.
Details: `_longterm/README.md`.

```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_longterm/deploy/install.sh | sudo bash
```

## Nemotron Scanner (F&O picks reviewed by NVIDIA Nemotron, on the droplet)

`_nemotron/` scans every NSE F&O stock on Dhan data for intraday (5-minute VWAP / EMA / opening-range / volume) and swing
(daily trend with a 20-day breakout or a pullback to the 20 EMA) setups. It then sends the 10 best longs and shorts of each
to NVIDIA's Nemotron model, which marks each one Take, Watch or Skip, with why and the main risk. It never places orders,
uses Meridian's Dhan keys when Meridian is on the same droplet, and needs an NVIDIA API key (build.nvidia.com) pasted in
its Settings. Details: `_nemotron/README.md`.

```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_nemotron/deploy/install.sh | sudo bash
```

## Handral Trading Desk (trading app on the droplet)

`_trade/` is a personal trading app on your Dhan account, in its own service, separate from the scanner.
It covers every stock, index, future and option. It has option chains and **places real orders**, always after a
confirm screen and safety checks. It shows your positions, holdings and funds, and **Insights**: your own trading
history from Dhan, your real P&L after charges, and the habits that cost you money. The **Auto** tab trades for you:
swing buys on MTF, the top one or two setups only, 1% risk each, with the stop held at Dhan. It starts on paper, and
goes live only after its backtest shows an edge on unseen days and 10 paper sessions. Details: `_trade/README.md`.

### One-time setup on the droplet
```
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_trade/deploy/install.sh | sudo bash
```
It prints the address (`https://trade.<droplet-ip>.sslip.io`, or `trade.handraldentistry.com` with a DNS **A**
record `trade`), the password, and the droplet's IP. Set that IP as your **static IP** on web.dhan.co → Access
DhanHQ APIs (Dhan accepts API orders only from it). Then paste your Client ID and access token under Account →
Dhan login. To see the address and password again: `sudo cat /etc/meridian-trade/login.txt`.

If something ever looks wrong: `journalctl -u meridian-trade -u meridian-trade-update -n 50`.
