"""Makes a small test video with ffmpeg: three different pictures (red, a test card, blue), 4 seconds each,
with a tone, and serves a folder over http for yt-dlp to download.

    python3 tests/testvideo.py 3102     serves http://127.0.0.1:3102/test.mp4
Also a page with two videos on it, as a playlist: http://127.0.0.1:3102/playlist.html
"""
import functools
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


PLAYLIST = """<!DOCTYPE html><html><head><title>Colour strategy course</title></head><body>
<video controls><source src="test.mp4" type="video/mp4"></video>
<video controls><source src="test2.mp4" type="video/mp4"></video></body></html>"""


def make(folder):
    out = Path(folder) / "test.mp4"
    (Path(folder) / "playlist.html").write_text(PLAYLIST)
    if out.exists():
        return out
    f = "color=c=red:s=320x240:d=4,format=yuv420p[a];testsrc=s=320x240:d=4,format=yuv420p[b];" \
        "color=c=blue:s=320x240:d=4,format=yuv420p[c];[a][b][c]concat=n=3:v=1:a=0[v]"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-filter_complex", f,
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-map", "[v]", "-map", "0:a",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(out)], check=True)
    shutil.copy(out, Path(folder) / "test2.mp4")
    return out


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass                                        # yt-dlp closes some reads early; that's fine


def serve(port=0, folder=None):
    folder = folder or tempfile.mkdtemp()
    make(folder)
    srv = Server(("127.0.0.1", port), functools.partial(Quiet, directory=str(folder)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/test.mp4"


if __name__ == "__main__":
    srv, url = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 3102)
    print(url, flush=True)
    threading.Event().wait()
