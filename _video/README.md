# Video Notes (any video link → written notes with pictures)

Paste a link to a video and get it back as notes you can read instead of watching. The link can be YouTube,
Instagram, Facebook, X, Vimeo, most news and other websites with a video in the page, or a plain `.mp4` link.
The video can be in any language. The notes are in English, or in another language chosen in Settings, and
show the pictures from the video next to what is said at that point.

Each report has:
- a **summary** and the **key points**;
- **the video, part by part**: a heading, what is said and shown, and the pictures for that part with captions.
  Each time links back to that moment in the video (YouTube and Vimeo);
- **text shown on screen** (slides, titles, signs, prices), translated;
- **what is said, word for word**, in the original language.

**Download** saves the report as one HTML file with the pictures inside. **Print / PDF** prints it or saves
a PDF. **Copy text** copies it without pictures. **Write again** writes it again from the saved pictures and
transcript, for example in another language, without downloading the video again.

## Playlists: one guide from a whole series
Paste a playlist link (a YouTube `playlist?list=…` link, or a video link that has `&list=…` in it). The app
reads the playlist and asks first: **Whole playlist (N videos)** or, if the link also names one video,
**Only this video**. For a whole playlist:
- every video gets its own notes, one after another, numbered V1, V2, … in the playlist's order. You can open
  each one while the rest are still being done;
- once all the videos are done, Claude reads all their notes and writes **one guide**, organised by topic
  rather than video by video. It has a summary; **Step by step**, the method as steps to follow in order;
  the key points; the guide itself, where each part names the videos it comes from (tap V3 to open that video's
  notes) and shows the best pictures; and **Where the videos differ**, where one video changes or adds an
  exception to another. Every rule, number and condition is kept, and nothing is added that the videos don't
  say;
- **Download**, **Print / PDF** and **Copy text** work on the guide as they do on a video's notes.
  **Write guide again** rewrites it, for example after changing the language. **Try failed videos again**
  appears if some videos couldn't be read; it retries them, then rewrites the guide. Deleting the playlist
  deletes the guide and every video's notes.

Up to 200 videos per playlist. Each video counts towards **Videos a day** in Settings (30 at first), so raise
that before a long playlist; the app says so if the playlist is too long for what's left today. Private and
deleted videos in the playlist are skipped. On the 1 GB droplet each video takes a minute or a few, so a
playlist of 40 videos takes an hour or two. Without a Claude key, the guide is each video's summary and key
points, one after another.

Cost: each video costs what it would on its own, plus about $0.30–2 for the guide, depending on the
playlist's length.

## 📈 Backtest a strategy from the notes
A video's notes and a playlist's guide have a **📈 Backtest** button. It opens the Index Options Lab (`_options/`, on the
same droplet) at Backtest → My strategies, and Claude there reads the notes (for a playlist, the guide and every video's
notes) and fills in the strategy builder. Check it, **Save**, then **Run** the backtest on NIFTY or BANK NIFTY. The notes
go straight from this app to the Options Lab on the droplet, so there's nothing to copy, paste or turn into a PDF. The
Options Lab's panel "📄 From a PDF or video notes" also lists every finished note and guide to pick from.

The button needs the Options Lab's address. It is worked out the way its installer picks it
(`https://options.handraldentistry.com` if that points at this droplet, else `https://options.<ip>.sslip.io`), and can be
set in Settings (**Backtest app address**).

## How it works
1. **Download** (`pipeline.py`, yt-dlp): the video at 720p or less, and the site's own subtitles in the
   spoken language if it has any.
2. **Pictures** (ffmpeg): one at every scene change (a new shot or slide), and more in between so a shot
   that keeps moving is not missed. A short video (most reels and shorts) gets one every 3 seconds or so, and
   cuts a second apart are kept. A long video gets about 12 in between, plus its scene changes. A picture
   that looks the same as the one before it (a still shot, a slide that stays up) is dropped. The most is
   36 per video, 640 pixels wide.
3. **What is said**: the site's subtitles; if it has none, speech-to-text on the droplet (faster-whisper,
   which detects the language itself). A video with no speech gets notes from the pictures only.
4. **The notes** (`analyse.py`): Claude (Opus 5.5) reads the transcript with its times and looks at every
   picture. It writes the report as structured JSON. A video up to 90 seconds is told scene by scene, with
   up to 4 pictures for each part, so most of its pictures are shown. A longer video is told in parts of
   1–3 minutes, with up to 3 pictures each. Claude leaves out pictures that are blank or repeated. If Claude's safety check declines a video, the API's fallback model writes it
   instead.

The video file is deleted as soon as the pictures and transcript are taken. The pictures, transcript and
report are kept until you tap **Delete**. Videos are done one at a time.

## iPhone: share straight from Instagram, YouTube or any app
Make a Shortcut once (the Shortcuts app, already on the iPhone). After that, tap **Share → Video Notes** on any
video and the notes start by themselves in Safari.

1. Open **Shortcuts** and tap **+** (top right) to make a new one. Tap its name at the top and call it
   **Video Notes**.
2. Tap **ⓘ** (bottom; on older iOS, the ⋯ at the top) and turn on **Show in Share Sheet**. Tap **Done**.
3. At the top, the shortcut now starts with "Receive **Any** input from **Share Sheet**":
   - Tap **Any** and keep only **URLs** and **Text**.
   - Tap **If there's no input** and choose **Get Clipboard**. Then a copied link works too, when the shortcut
     is started from the Shortcuts app or the Home Screen.
4. Tap **Search Actions** (or **Add Action**), find **URL Encode** and add it. It should read
   "URL **Encode** *Shortcut Input*".
5. Add the action **Text** and type the app's address followed by `/?url=`, for example
   `https://video.handraldentistry.com/?url=`. Then, with the cursor at the end, tap **URL Encoded Text** in
   the bar above the keyboard to insert it. Use your own address if it's different: see
   `cat /etc/video-notes/login.txt` on the droplet.
6. Add the action **Open URLs**. It should read "Open *Text*". Tap **Done**.
7. Optional: in the Share sheet, scroll the row of apps to the end, tap **More → Edit**, and move
   **Video Notes** near the top.

To use it: in Instagram tap **Share (paper plane) → Share to… / Copy link**, or in YouTube tap
**Share → More**, then **Video Notes**. Safari opens the app and the notes start straight away.
If a link arrives inside some text ("Check this out https://…"), the app picks out the link itself.

## Keys and settings (⚙︎)
- **Claude API key:** on the droplet, if the clinic app already has a Claude key saved (its Settings), Video
  Notes uses that key by itself. The updater copies it once, within 5 minutes of the install or of the key
  being added to the clinic app. Only that one setting is read from the clinic's database. After that, the key
  is managed in Video Notes' Settings, and removing it there is not undone. Otherwise, make one at
  console.anthropic.com → API keys and paste it in Settings. It is kept on
  the server (`settings.json`, readable only by the app) and never sent back to the page. Without a key you
  get a plain report: the pictures with the transcript between them, no summary or translation.
- **Cost:** roughly $0.03–0.08 for a video under a minute; up to about $0.30 for a long one. Each picture is about 400 tokens, plus the transcript (about
  2,000 tokens for 10 minutes of speech) and the report. Opus 5.5 costs $4 per million tokens in and
  $20 per million out.
- **Write the notes in:** English by default.
- **Longest video:** 90 minutes by default. **Videos a day:** 30 by default, so a stranger with the address
  can't run up the Claude bill.
- **Speech-to-text accuracy:** chosen by the server's memory. "Fast (base)", about 300 MB, on a droplet
  with under 3 GB, such as the 1 GB droplet. "Good (small)", about 1 GB and better with Indian languages, on
  bigger ones. The model is loaded for each video and let go afterwards, so the memory goes back to the
  other apps. It downloads (0.1–0.5 GB) the first time it is used. A reel takes well under a minute.
- **Cookies:** YouTube asks servers in data centres to "sign in to confirm you're not a bot", and the droplet
  gets this for most YouTube videos. Instagram and Facebook also need a sign-in for many videos. Cookies let
  the app sign in as you. This needs a computer, once:
  1. Use a spare Google or Instagram account if you have one: the server acts as that account.
  2. In Chrome on the computer, install the extension **Get cookies.txt LOCALLY**.
  3. Open a **new Incognito window** and sign in to youtube.com (or instagram.com) there. Click the extension
     (allow it in Incognito under Manage extensions → Details), then **Export**.
  4. Close the Incognito window **without signing out**. YouTube changes the cookies of a window that stays
     open, and signing out ends them.
  5. Open the exported file, copy all of it, and paste it into Video Notes → ⚙︎ → Cookies → Save. Cookies for
     YouTube and Instagram can be pasted one after the other in the same box.

  Cookies last weeks to months. When a site asks to sign in again, export new ones the same way.

**Anyone with the address can open the app (no sign-in), as with the other droplet apps.** Anyone with it can
also make notes, which use the Claude key, up to the daily limit. They can't read the key.
Links to private addresses (127.0.0.1, 10.x, the droplet's other apps) are refused.

## Run it
```bash
pip install -r requirements.txt       # and ffmpeg (apt install ffmpeg / brew install ffmpeg)
python3 server.py                     # http://localhost:3100
```
Environment variables:
- `VN_PORT`, `VN_DATA_DIR`
- `ANTHROPIC_API_KEY`: used if no key is saved in Settings
- `VN_BASE_URL`: another Claude API address (tests)
- `VN_ALLOW_LOCAL=1`: allow links to this machine (tests only)

## On the droplet
```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_video/deploy/install.sh | sudo bash
```
- It installs ffmpeg, and yt-dlp, anthropic and faster-whisper in `/opt/video-notes/venv`.
- It runs as the service `video-notes` on port 3100, as its own user, at a lower priority than the other apps
  and never with more than 700 MB of memory. If a video would need more, only this app stops and restarts.
  A video that stops it twice is marked as failed instead of being tried again.
- It installs new versions of `_video/` from GitHub within 5 minutes, and rolls back by itself if one fails to
  start. It updates yt-dlp once a day, since sites change and old versions stop working.
- It serves the app at `https://video.handraldentistry.com` if that name points at the droplet. Otherwise it
  uses `https://video.<ip>.sslip.io`.
- To see the address again: `cat /etc/video-notes/login.txt`.
- Why a link failed, in full: `journalctl -u video-notes -n 30`. A link that fails because the site was slow
  or briefly refused it is tried a second time, 20 seconds later, before the app gives up.

## Tests
```bash
python3 -m unittest discover tests
```
The tests make a 12-second test video with ffmpeg (red, a test card, blue) and serve it locally. They also
run a pretend Claude API (`tests/fakeclaude.py`), so the real download, pictures, request and reply handling
are tested. Without ffmpeg, yt-dlp or anthropic installed, those tests are skipped.

The browser test runs in headless Chromium:
```bash
python3 tests/testvideo.py 3102 &
python3 tests/fakeclaude.py 3101 &
VN_ALLOW_LOCAL=1 VN_BASE_URL=http://127.0.0.1:3101 VN_DATA_DIR=$(mktemp -d) python3 server.py &
node tests/e2e.js http://127.0.0.1:3100
```

Claude can misread a picture or mishear a word, especially in noisy videos. Check anything important against
the video; each part's time links to that moment.
