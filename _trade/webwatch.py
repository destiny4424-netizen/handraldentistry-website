"""Web address watch (5 Dec 2026): a phone alert when one of the apps' web addresses stops answering.

Every few minutes the desk reads the apps' sites from /etc/caddy/*.caddy and asks the web server on this
machine for each one (HTTPS to 127.0.0.1:443 with that name), the same way a phone would. Two misses in a
row send one alert; it says so again when the address is back. Runs on the Dhan desk only.
"""
import glob
import http.client
import os
import socket
import ssl
import time

NAMES = {"meridian-trade": "Trading Desk", "handral-zerodha": "Zerodha desk", "orderblock-scanner": "Meridian scanner",
         "long-term-picks": "Long Term Picks", "nemotron-scanner": "Nemotron Scanner", "index-options": "Options Lab",
         "handral-books": "Books", "handral-clinic": "Clinic server"}
MISSES = 2                                              # misses in a row before an alert
BAD = (502, 503, 504)                                   # the web server answered but the app behind it didn't


def site_of(text):
    """The first site address in a Caddy file: the first line that isn't a comment and opens a block."""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.endswith("{"):
            host = s[:-1].strip().split(",")[0].strip()
            host = host.split("://")[-1].split("/")[0]
            return host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        return None
    return None


def sites(folder="/etc/caddy"):
    out = []
    for p in sorted(glob.glob(os.path.join(folder, "*.caddy"))):
        try:
            host = site_of(open(p).read())
        except OSError:
            continue
        if host and not host.startswith("("):
            app = os.path.basename(p)[:-6]
            out.append((NAMES.get(app, app), host))
    return out


def probe(host, addr="127.0.0.1", port=443, timeout=10):
    """'' when the address answers, else a short reason. A login page or 404 counts as answering."""
    ctx = ssl.create_default_context()
    try:
        raw = socket.create_connection((addr, port), timeout=timeout)
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        conn.sock = ctx.wrap_socket(raw, server_hostname=host)
        conn.request("HEAD", "/", headers={"Host": host, "User-Agent": "handral-webwatch"})
        code = conn.getresponse().status
        conn.close()
        return f"the app behind it isn't answering ({code})" if code in BAD else ""
    except ssl.SSLError as e:
        return f"secure connection failed ({getattr(e, 'reason', None) or e})"
    except OSError as e:
        return f"no answer ({e.strerror or e})"
    except Exception as e:
        return f"no answer ({e})"


class Watch:
    def __init__(self, notify, list_fn=sites, probe_fn=probe):
        self.notify, self.list_fn, self.probe_fn = notify, list_fn, probe_fn
        self.miss = {}                                  # host -> misses in a row
        self.down = {}                                  # host -> when the alert went out

    def check(self):
        for name, host in self.list_fn():
            why = self.probe_fn(host)
            if why:
                self.miss[host] = self.miss.get(host, 0) + 1
                if self.miss[host] >= MISSES and host not in self.down:
                    self.down[host] = time.time()
                    self.notify(f"{name} is not opening",
                                f"https://{host} — {why}. The web server repairs itself within 5 minutes; "
                                "if it doesn't, check the droplet.", f"web-{host}")
            else:
                self.miss.pop(host, None)
                if self.down.pop(host, None) is not None:
                    self.notify(f"{name} is back", f"https://{host} opens again.", f"web-{host}")
