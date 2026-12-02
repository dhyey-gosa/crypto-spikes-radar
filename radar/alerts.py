"""Alert sinks: console, beep, CSV log, optional Telegram.

Telegram is off unless you set both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (your own bot,
made with @BotFather). Nothing else leaves the machine.
"""
import csv
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
LOG = os.path.join(ROOT, "logs", "alerts.csv")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
FIELDS = ["time_ist", "tier", "delta", "binance", "price", "delta_mark", "vol_ratio", "ret15",
          "oi30", "buy", "ret24", "day_qv", "delta_funding", "fs_ratio", "spot_venues",
          "oi30_bybit", "oi30_gate", "oi_up", "oi_venues", "fut_heavy", "flow_rank", "depth_vol"]


def _fmt(a):
    pct = lambda v: "-" if v is None else f"{v:+.1%}"
    tag = ((f" IN-FLOW #{a['flow_rank']}" if a.get("flow_rank") else "") + (" FUT-HEAVY" if a.get("fut_heavy") else "")
           + (" THIN-BOOK" if a.get("depth_vol") is not None and a["depth_vol"] <= 0.083 else ""))
    parts = [
        f"[{a['time_ist']}] {a['tier']:9} {a['delta']:12}{tag}",
        f"px {a['price']:.6g}",
        f"vol x{a['vol_ratio']:.1f}" if a.get("vol_ratio") else f"book/1h-vol {a.get('depth_vol', 0):.3f}",
        f"15m {pct(a['ret15'])}",
        f"OI30m {pct(a['oi30'])}",
        f"buy {a['buy']:.0%}" if a.get("buy") is not None else "buy -",
        f"24h {pct(a['ret24'])}",
        f"24h vol ${a['day_qv'] / 1e6:.1f}M",
    ]
    if "fs_ratio" in a:
        parts.append("fut/spot " + ("NO SPOT" if a["fs_ratio"] is None else f"{a['fs_ratio']:.0f}x"))
        parts.append(f"OI up on {a['oi_up']}/{a['oi_venues']} venues (bybit {pct(a.get('oi30_bybit'))})")
    if a.get("delta_mark"):
        parts.append(f"Delta mark {a['delta_mark']:.6g}")
    if a.get("delta_funding") is not None:
        parts.append(f"fund {a['delta_funding']}")
    return "  ".join(parts)


def _telegram(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    body = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", body, timeout=10)
    except Exception as e:  # an alert sink failing must never stop the scanner
        print(f"telegram failed: {e}", file=sys.stderr)


def _beep(tier):
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION if tier == "CONFIRMED" else winsound.MB_OK)
    except Exception:
        print("\a", end="", flush=True)


def send(a, beep=True, log=LOG):
    """a: dict with the FIELDS keys; 'time' is the bar's open time in epoch seconds.
    The time shown is the bar close, the moment the signal became knowable."""
    a = dict(a)
    a["time_ist"] = dt.datetime.fromtimestamp(a["time"] + 300, IST).strftime("%m-%d %H:%M")
    line = _fmt(a)
    print(line, flush=True)
    if beep:
        _beep(a["tier"])
    if log:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        new = not os.path.exists(log)
        with open(log, "a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(a)
    _telegram(line)
    return line
