"""Render (or any PaaS) entry point: keeps the scanner and the listing watcher running 24/7.

    python server.py

- Unpacks deploy/hist.tar.gz into cache/hist on first boot (the disk on free hosts is wiped on restart).
- Runs `scanner.py --flow-only --quiet` and `listings.py watch` as child processes, restarting either
  one if it dies.
- Serves a status page on $PORT (watchlist, recent alerts, recent log lines) and /health.
- Pings its own public URL every 10 minutes so a free Render instance never idles into sleep.
Alerts go to Telegram when TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set.
"""
import collections
import html
import http.server
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
PORT = int(os.environ.get("PORT", "10000"))
JOBS = {"scanner": ["scanner.py", "--flow-only", "--quiet"], "listings": ["listings.py", "watch"]}
# JOBS=listings (env) runs a subset, e.g. when this host's IPs are banned by Binance futures.
JOBS = {k: v for k, v in JOBS.items() if k in os.environ.get("JOBS", ",".join(JOBS)).split(",")}
LOG = collections.deque(maxlen=400)
STATE = {name: {"proc": None, "starts": 0, "since": 0.0} for name in JOBS}
BOOT = time.time()
STOP = threading.Event()


def log(line):
    line = time.strftime("%m-%d %H:%M:%S ") + line.rstrip()
    LOG.append(line)
    print(line, flush=True)


def unpack_history():
    dest = os.path.join(ROOT, "cache", "hist")
    tgz = os.path.join(ROOT, "deploy", "hist.tar.gz")
    if os.path.exists(os.path.join(dest, "_meta.json")) or not os.path.exists(tgz):
        return
    log("unpacking history cache")
    os.makedirs(os.path.join(ROOT, "cache"), exist_ok=True)
    with tarfile.open(tgz) as tf:
        tf.extractall(os.path.join(ROOT, "cache"), filter="data")
    log(f"history ready: {len(os.listdir(dest))} files")


def pump(name, proc):
    for raw in proc.stdout:
        log(f"[{name}] " + raw.decode("utf-8", "replace"))


def supervise(name):
    """Run one job forever; back off if it keeps crashing."""
    while not STOP.is_set():
        st = STATE[name]
        st["starts"] += 1
        st["since"] = time.time()
        log(f"starting {name} (start #{st['starts']})")
        proc = subprocess.Popen([sys.executable, "-u"] + JOBS[name], cwd=HERE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        st["proc"] = proc
        pump(name, proc)
        code = proc.wait()
        if STOP.is_set():
            return
        ran = time.time() - st["since"]
        log(f"{name} exited with code {code} after {ran:.0f}s")
        STOP.wait(30 if ran > 300 else 300)       # quick crash = likely a Binance ban: back off


def keep_awake():
    url = os.environ.get("RENDER_EXTERNAL_URL")
    if not url:
        return
    while not STOP.wait(600):
        try:
            urllib.request.urlopen(url.rstrip("/") + "/health", timeout=20).read()
        except Exception as e:
            log(f"self-ping failed: {e}")


def recent_alerts(n=40):
    path = os.path.join(ROOT, "logs", "alerts.csv")
    if not os.path.exists(path):
        return "no alerts yet"
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    return "\n".join(lines[:1] + lines[1:][-n:])


def page():
    up = time.time() - BOOT
    jobs = []
    for name, st in STATE.items():
        p = st["proc"]
        alive = p is not None and p.poll() is None
        jobs.append(f"{name}: {'running' if alive else 'DOWN'}, starts {st['starts']}, "
                    f"up {(time.time() - st['since']) / 3600:.1f}h")
    watch = next((l for l in reversed(LOG) if "watchlist" in l), "watchlist: building...")
    scan = next((l for l in reversed(LOG) if " scanned " in l), "no scan yet")
    tg = "on" if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID") else "OFF (set env vars)"
    body = (f"<h2>crypto spikes radar</h2><p>up {up / 3600:.1f}h | telegram {tg} | "
            f"PRIMED arms ~6h after boot</p>"
            f"<pre>{html.escape(chr(10).join(jobs))}\n\n{html.escape(watch)}\n{html.escape(scan)}</pre>"
            f"<h3>alerts</h3><pre>{html.escape(recent_alerts())}</pre>"
            f"<h3>log</h3><pre>{html.escape(chr(10).join(list(LOG)[-120:]))}</pre>")
    return ("<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=60>"
            "<title>spikes radar</title><style>body{font:14px system-ui;margin:20px;background:#111;color:#ddd}"
            "pre{white-space:pre-wrap;background:#1b1b1b;padding:10px}</style>" + body)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/health"):
            data, kind = b"ok", "text/plain"
        else:
            data, kind = page().encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


def shutdown(*_):
    STOP.set()
    for st in STATE.values():
        if st["proc"] and st["proc"].poll() is None:
            st["proc"].terminate()
    sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, shutdown)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"status page on port {PORT}")
    unpack_history()
    for name in JOBS:
        threading.Thread(target=supervise, args=(name,), daemon=True).start()
    threading.Thread(target=keep_awake, daemon=True).start()
    while not STOP.wait(3600):
        pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        shutdown()
