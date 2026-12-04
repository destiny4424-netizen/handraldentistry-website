"""One speed limit for every app on this machine that talks to the same Dhan account.

Dhan counts requests per account: the Data API (candles) allows 5 a second and the option chain 1 every
3 seconds, whichever app sends them. The scanner and the Trading Desk both fetch candles for every F&O stock
just after each 15-minute candle closes, so on their own each stays under the limit but together they go
over it and Dhan answers "rate limited" (DH-904).

Each request takes the next free slot from a small shared file in /dev/shm (one per kind of request):
under a file lock it reads the time the next request may go, books its slot, and sleeps until then outside
the lock. A rate-limit answer pushes the shared clock back for everyone (penalty), so all the apps pause
together instead of each retrying into the limit.

The same file is copied in _scanner/ and _trade/ (they are deployed separately); keep the two identical.
If /dev/shm can't be used, each app falls back to pacing only itself.
"""
import os
import struct
import threading
import time

try:
    import fcntl
except ImportError:                                    # Windows (local runs): pace this process only
    fcntl = None

DIR = os.environ.get("DHAN_PACE_DIR", "/dev/shm")
GAPS = {"data": 0.22, "chain": 3.1, "quote": 1.05}     # seconds between requests, all apps together
_local = {}
_lock = threading.Lock()


def group_of(path):
    """Which limit a Dhan v2 path counts against (None: no shared limit, e.g. orders)."""
    if path.startswith("/charts"):
        return "data"
    if path.startswith("/optionchain"):
        return "chain"
    if path.startswith("/marketfeed"):
        return "quote"
    return None


def _book(group, gap, push=0.0):
    """Book the next slot for `group`; returns the time it starts. push > 0: move the clock back by that
    many seconds from now (a rate-limit penalty) and book nothing."""
    now = time.time()
    path = os.path.join(DIR, f"dhan-pace-{group}")
    if fcntl:
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
            try:
                try:
                    os.fchmod(fd, 0o666)               # the other app runs as another user
                except OSError:
                    pass
                fcntl.flock(fd, fcntl.LOCK_EX)
                raw = os.pread(fd, 8, 0)
                nxt = struct.unpack("d", raw)[0] if len(raw) == 8 else 0.0
                if not 0 <= nxt - now < 600:           # garbage or a clock jump
                    nxt = 0.0
                if push:
                    start, nxt = now, max(nxt, now + push)
                else:
                    start = max(now, nxt)
                    nxt = start + gap
                os.pwrite(fd, struct.pack("d", nxt), 0)
                return start
            finally:
                os.close(fd)                           # closing releases the lock
        except OSError:
            pass
    with _lock:                                        # fallback: this process only
        nxt = _local.get(group, 0.0)
        if push:
            _local[group] = max(nxt, now + push)
            return now
        start = max(now, nxt)
        _local[group] = start + gap
        return start


def wait(path):
    """Call before each Dhan request: sleeps until this request's turn."""
    g = group_of(path)
    if not g:
        return
    start = _book(g, GAPS[g])
    d = start - time.time()
    if d > 0:
        time.sleep(d)


def penalty(path, seconds):
    """Dhan said "rate limited": hold every app's requests of this kind for `seconds`."""
    g = group_of(path)
    if g:
        _book(g, GAPS[g], push=seconds)
