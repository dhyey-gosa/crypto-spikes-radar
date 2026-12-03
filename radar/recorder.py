"""Record what no exchange gives back later: liquidations and order-book depth.

    python radar/recorder.py              # run until stopped (Ctrl+C); safe to restart any time
    python radar/recorder.py status       # what has been recorded so far
    python radar/recorder.py --all        # order books for every Delta coin, not just the liquid ones

Standard library only. Public endpoints, no keys, never places orders. Written to rec/ (not in git):

    rec/liquidations/<day>.csv    every forced liquidation on Binance futures, all coins (WebSocket)
    rec/book_binance/<day>.csv    once a minute per coin: mid, spread, USD resting within 0.1% to 2%
    rec/book_delta/<day>.csv      the same from Delta Exchange's own book (where you trade)
    rec/delta_tickers/<day>.csv   once a minute, every Delta perp: mark, best bid/ask, OI, funding
    rec/oi_binance/<day>.csv      every 5 minutes per coin: Binance open interest

Days are UTC. A finished day is gzipped. Gaps (laptop asleep, no network) are simply missing
minutes: nothing is filled in. After a few months this is the data needed to test whether the
book and liquidations give the DIRECTION the hourly model cannot (docs/RESEARCH.md, study 14).
"""
import base64
import csv
import gzip
import json
import os
import shutil
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import feeds

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REC = os.environ.get("REC_DIR") or os.path.join(ROOT, "rec")
BANDS = (0.001, 0.0025, 0.005, 0.01, 0.02)          # distance from mid
# Binance moved futures market streams under /market in 2026; the old /ws path connects but stays silent.
LIQ_URL = "wss://fstream.binance.com/market/ws/!forceOrder@arr"
MIN_TURNOVER = 50_000                                # Delta 24h USD volume to record a coin's books
STATS = {}
_lock = threading.Lock()


def count(key, n=1):
    with _lock:
        STATS[key] = STATS.get(key, 0) + n


# ------------------------------------------------------------------ files

class Daily:
    """Append rows to rec/<name>/<UTC day>.csv; gzip the file when the day is over."""

    def __init__(self, name, header):
        self.dir, self.header, self.lock = os.path.join(REC, name), header, threading.Lock()
        self.name, self.day, self.fh = name, None, None
        os.makedirs(self.dir, exist_ok=True)

    def write(self, rows):
        if not rows:
            return
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self.lock:
            if day != self.day:
                if self.fh:
                    self.fh.close()
                    threading.Thread(target=_gzip, args=(os.path.join(self.dir, self.day + ".csv"),), daemon=True).start()
                path = os.path.join(self.dir, day + ".csv")
                new = not os.path.exists(path)
                self.fh, self.day = open(path, "a", newline="", encoding="utf-8"), day   # some symbols are not ASCII
                if new:
                    csv.writer(self.fh).writerow(self.header)
            csv.writer(self.fh).writerows(rows)
            self.fh.flush()
        count(self.name, len(rows))


def _gzip(path):
    try:
        with open(path, "rb") as a, gzip.open(path + ".gz", "wb") as b:
            shutil.copyfileobj(a, b)
        os.remove(path)
    except OSError as e:
        print(f"gzip {path}: {e}", file=sys.stderr)


# ------------------------------------------------------------------ order books

def bands(bids, asks):
    """bids/asks: [(price, usd)] best first. Returns mid, spread, USD within each band per side, and
    how far each side's levels reach (a band wider than the reach is only a lower bound)."""
    if not bids or not asks:
        return None
    bb, ba = bids[0][0], asks[0][0]
    mid = (bb + ba) / 2
    if mid <= 0 or ba < bb:
        return None
    bid = [sum(u for p, u in bids if p >= mid * (1 - b)) for b in BANDS]
    ask = [sum(u for p, u in asks if p <= mid * (1 + b)) for b in BANDS]
    return (mid, ba / bb - 1, bid, ask, 1 - bids[-1][0] / mid, asks[-1][0] / mid - 1, bids[0][1], asks[0][1])


BOOK_HEADER = (["ts", "symbol", "mid", "spread"] + [f"bid_{b:g}" for b in BANDS] + [f"ask_{b:g}" for b in BANDS]
               + ["bid_reach", "ask_reach", "best_bid_usd", "best_ask_usd"])


def book_row(ts, sym, x):
    mid, spread, bid, ask, br, ar, b0, a0 = x
    return ([ts, sym, f"{mid:.8g}", f"{spread:.6f}"] + [round(v) for v in bid] + [round(v) for v in ask]
            + [f"{br:.4f}", f"{ar:.4f}", round(b0), round(a0)])


DEPTH_LIMIT = {}                                     # per coin: 100 levels, more if they do not reach 1%


def binance_book(sym):
    limit = DEPTH_LIMIT.get(sym, 100)
    j = feeds.get(feeds.BINANCE, "/fapi/v1/depth", tries=2, symbol=sym, limit=limit)
    x = bands([(float(p), float(p) * float(q)) for p, q in j["bids"]],
              [(float(p), float(p) * float(q)) for p, q in j["asks"]])
    if x and min(x[4], x[5]) < 0.01 and limit < 1000:  # fine-tick coins: ask for a deeper book next time
        DEPTH_LIMIT[sym] = 500 if limit == 100 else 1000
    return x


def delta_book(dsym, cv):
    r = feeds.get(feeds.DELTA, "/l2orderbook/" + dsym, tries=2)["result"]
    side = lambda xs: [(float(x["price"]), float(x["price"]) * float(x["size"]) * cv) for x in xs]
    return bands(side(r["buy"]), side(r["sell"]))


# ------------------------------------------------------------------ WebSocket (stdlib)

class WS:
    """Minimal WebSocket client: text frames in, pings answered. Enough for a public stream."""

    def __init__(self, url, timeout=600):
        u = urllib.parse.urlparse(url)
        raw = socket.create_connection((u.hostname, u.port or 443), timeout=30)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise ConnectionError("closed during handshake")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(head.split(b"\r\n", 1)[0].decode(errors="replace"))
        self.s.settimeout(timeout)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, op, payload=b""):
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv(self):
        parts = []
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            op = b0 & 0x0F
            if op == 9:                                   # ping -> pong
                self._send(10, data)
            elif op == 8:
                raise ConnectionError("server closed the stream")
            elif op in (0, 1, 2):
                parts.append(data)
                if b0 & 0x80:
                    return b"".join(parts).decode()

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def liq_rows(msg):
    """forceOrder message(s) -> rows. side SELL = a long was liquidated, BUY = a short."""
    j = json.loads(msg)
    out = []
    for m in j if isinstance(j, list) else [j]:
        o = m.get("o") or {}
        if not o:
            continue
        px, qty = float(o.get("ap") or o.get("p") or 0), float(o.get("z") or o.get("q") or 0)
        out.append([o.get("T") or m.get("E"), o.get("s"), "long" if o.get("S") == "SELL" else "short",
                    f"{px:.8g}", f"{qty:.8g}", round(px * qty, 2)])
    return out


def liquidations(stop):
    out = Daily("liquidations", ["ts_ms", "symbol", "liquidated", "price", "qty", "usd"])
    while not stop.is_set():
        ws = None
        try:
            ws = WS(LIQ_URL)
            count("liq connects")
            t0 = time.time()
            while not stop.is_set() and time.time() - t0 < 23 * 3600:    # Binance drops streams at 24h
                try:
                    out.write(liq_rows(ws.recv()))
                except TimeoutError:                       # 10 quiet minutes: the stream is dead
                    raise ConnectionError("no data for 10 minutes")
        except Exception as e:
            count("liq errors")
            print(f"{time.strftime('%H:%M:%S')} liquidation stream: {e}; reconnecting", file=sys.stderr, flush=True)
            stop.wait(5)
        finally:
            if ws:
                ws.close()


# ------------------------------------------------------------------ polling loops

def every(stop, seconds, fn, name):
    while not stop.is_set():
        t = time.time()
        try:
            fn()
        except feeds.Banned:
            print(f"{name}: Binance has banned this IP for now; stopping the recorder", file=sys.stderr, flush=True)
            stop.set()
        except Exception as e:
            count(name + " errors")
            print(f"{time.strftime('%H:%M:%S')} {name}: {e}", file=sys.stderr, flush=True)
        stop.wait(max(1.0, seconds - (time.time() - t) - time.time() % 1))


def run(all_coins=False, interval=60):
    stop = threading.Event()
    uni = {"rows": [], "t": 0}
    f_bb, f_db = Daily("book_binance", BOOK_HEADER), Daily("book_delta", BOOK_HEADER)
    f_tk = Daily("delta_tickers", ["ts", "symbol", "mark", "best_bid", "best_ask", "bid_size", "ask_size",
                                   "oi_usd", "turnover_usd", "funding"])
    f_oi = Daily("oi_binance", ["ts", "symbol", "open_interest"])
    pool = ThreadPoolExecutor(8)

    def universe():
        if time.time() - uni["t"] > 600:                  # one Delta tickers call: also the ticker snapshot
            uni["rows"], uni["t"] = feeds.universe(), time.time()
        return uni["rows"]

    def books():
        ts = int(time.time())
        rows = universe()
        pick = [(d, b, t) for d, b, t in rows if b and (all_coins or float(t.get("turnover_usd") or 0) >= MIN_TURNOVER)]

        def one(d, b, t):
            out = [None, None]
            try:
                x = binance_book(b)
                out[0] = book_row(ts, b, x) if x else None
            except feeds.Banned:
                raise
            except Exception:
                count("book_binance misses")
            try:
                x = delta_book(d, t["contract_value"])
                out[1] = book_row(ts, d, x) if x else None
            except Exception:
                count("book_delta misses")
            return out
        res = [f.result() for f in [pool.submit(one, *p) for p in pick]]
        f_bb.write([r[0] for r in res if r[0]])
        f_db.write([r[1] for r in res if r[1]])

    def tickers():
        ts = int(time.time())
        out = []
        for t in feeds.get(feeds.DELTA, "/tickers", contract_types="perpetual_futures")["result"]:
            q = t.get("quotes") or {}
            out.append([ts, t["symbol"], t.get("mark_price"), q.get("best_bid"), q.get("best_ask"), q.get("bid_size"),
                        q.get("ask_size"), t.get("oi_value_usd"), t.get("turnover_usd"), t.get("funding_rate")])
        f_tk.write(out)

    def open_interest():
        ts = int(time.time())

        def one(b):
            try:
                return [ts, b, feeds.get(feeds.BINANCE, "/fapi/v1/openInterest", tries=2, symbol=b)["openInterest"]]
            except feeds.Banned:
                raise
            except Exception:
                return None
        f_oi.write([r for r in pool.map(one, sorted({b for _, b, _ in universe() if b})) if r])

    def status():
        with _lock:
            s = dict(STATS)
        print(time.strftime("%Y-%m-%d %H:%M") + " recorded: " + ", ".join(f"{k} {v}" for k, v in sorted(s.items())), flush=True)

    jobs = [(liquidations, (stop,)), (every, (stop, interval, books, "books")), (every, (stop, interval, tickers, "delta_tickers")),
            (every, (stop, 300, open_interest, "oi_binance")), (every, (stop, 600, status, "status"))]
    threads = [threading.Thread(target=fn, args=args, daemon=True) for fn, args in jobs]
    print(f"recording to {REC} (books every {interval}s; Ctrl+C to stop)", flush=True)
    for t in threads:
        t.start()
    try:
        while not stop.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    stop.set()
    status()


def status_report():
    """Days, rows and size per stream, and how many minutes of each day were captured."""
    if not os.path.isdir(REC):
        print("nothing recorded yet")
        return
    for name in sorted(os.listdir(REC)):
        d = os.path.join(REC, name)
        if not os.path.isdir(d):
            continue
        files = sorted(os.listdir(d))
        size = sum(os.path.getsize(os.path.join(d, f)) for f in files)
        print(f"{name}: {len(files)} day(s), {size / 1e6:.1f} MB")
        for f in files[-3:]:
            op = gzip.open if f.endswith(".gz") else open
            with op(os.path.join(d, f), "rt", newline="", encoding="utf-8") as fh:
                rows = list(csv.reader(fh))[1:]
            unit = 60000 if name == "liquidations" else 60
            mins = {int(r[0]) // unit for r in rows if r and r[0].isdigit()}
            print(f"   {f.split('.')[0]}: {len(rows)} rows, {len(mins)} of 1440 minutes with data")


if __name__ == "__main__":
    if "status" in sys.argv[1:]:
        status_report()
    else:
        run(all_coins="--all" in sys.argv)
