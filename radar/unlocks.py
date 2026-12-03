"""Token unlock cliffs: do coins fall into (or after) large scheduled unlocks, beyond the market?

    python radar/unlocks.py

Unlock schedules come from DefiLlama's public dataset files (one per protocol; the name map below
is hand-made, so coverage is partial). A cliff = one day adding 1%+ to the unlocked supply and 5x
the usual daily amount. Returns are Binance closes, compared with the median coin over the same days.
"""
import json
import os
import urllib.request

import numpy as np

import lab

OUT = os.path.join(lab.ROOT, "cache", "unlocks")
os.makedirs(OUT, exist_ok=True)
SLUG = {"ARB":"arbitrum","OP":"optimism","SUI":"sui","APT":"aptos","STRK":"starknet","TIA":"celestia","ZRO":"layerzero","W":"wormhole",
 "ENA":"ethena","JTO":"jito","PYTH":"pyth-network","SEI":"sei","DYDX":"dydx","IMX":"immutablex","AVAX":"avalanche","WLD":"worldcoin","BLUR":"blur",
 "JUP":"jupiter","EIGEN":"eigenlayer","ONDO":"ondo-finance","ZK":"zksync","MANTA":"manta","ALT":"altlayer","PIXEL":"pixels","AEVO":"aevo",
 "ETHFI":"ether.fi","SAGA":"saga","OMNI":"omni-network","TNSR":"tensor","REZ":"renzo","BB":"bouncebit","IO":"io.net","NOT":"notcoin","ME":"magic-eden",
 "MOVE":"movement","BERA":"berachain","INIT":"initia","KAITO":"kaito","LAYER":"solayer","S":"sonic","HYPE":"hyperliquid","PENGU":"pudgy-penguins",
 "TRUMP":"official-trump","WLFI":"world-liberty-financial","APE":"apecoin","GMT":"stepn","SAND":"the-sandbox","AXS":"axie-infinity","GALA":"gala",
 "ID":"space-id","HOOK":"hooked","MAGIC":"treasure","CYBER":"cyberconnect","ARKM":"arkham","PENDLE":"pendle","LDO":"lido","UNI":"uniswap","AAVE":"aave",
 "CRV":"curve-dao","SNX":"synthetix","GMX":"gmx","INJ":"injective","NEAR":"near","FIL":"filecoin","ICP":"internet-computer","DOT":"polkadot",
 "ATOM":"cosmos","SOL":"solana","ADA":"cardano","LINK":"chainlink","RNDR":"render","FET":"fetch-ai","AGIX":"singularitynet","OCEAN":"ocean-protocol",
 "MINA":"mina","FLOW":"flow","EGLD":"multiversx","KAVA":"kava","ROSE":"oasis-network","ZETA":"zetachain","DYM":"dymension","PORTAL":"portal",
 "STRAX":"stratis","ACE":"fusionist","NFP":"nfprompt","AI":"sleepless-ai","XAI":"xai","MEME":"memecoin","ORDI":"ordi","BOME":"book-of-meme",
 "ENS":"ethereum-name-service","1INCH":"1inch","COMP":"compound","MKR":"maker","SUSHI":"sushi","YGG":"yield-guild-games","ILV":"illuvium",
 "HFT":"hashflow","ACH":"alchemy-pay","RDNT":"radiant","SSV":"ssv-network","LQTY":"liquity","HIGH":"highstreet","T":"threshold","GAL":"galxe",
 "OPN":"opinion","SOPH":"sophon","PARTI":"particle-network","BMT":"bubblemaps","SHELL":"myshell","RED":"redstone","NIL":"nillion","BABY":"babylon",
 "HAEDAL":"haedal","SIGN":"sign","HUMA":"huma-finance","SXT":"space-and-time","RESOLV":"resolv","SAHARA":"sahara-ai","NEWT":"newton","H":"humanity",
 "ERA":"caldera","PROVE":"succinct","LINEA":"linea","PUMP":"pump.fun","XPL":"plasma","ASTER":"aster","MON":"monad","MMT":"momentum"}
ds = np.load(os.path.join(lab.LAB, "panel.npz"))
syms = [str(s) for s in ds["syms"]]; t0 = int(ds["t0"]); c = ds["c"]; T = c.shape[0]
events, got = [], 0
for base, slug in SLUG.items():
    sym = base + "USDT"
    if sym not in syms:
        continue
    path = os.path.join(OUT, slug + ".json")
    if not os.path.exists(path):
        try:
            b = urllib.request.urlopen(urllib.request.Request("https://defillama-datasets.llama.fi/emissions/" + slug, headers={"User-Agent": "Mozilla/5.0"}), timeout=40).read()
            open(path, "wb").write(b)
        except Exception:
            open(path, "wb").write(b"{}")
    try:
        j = json.load(open(path, encoding="utf-8"))
        series = j["documentedData"]["data"]
    except Exception:
        continue
    got += 1
    tot = {}
    for lab_ in series:
        for p in lab_["data"]:
            tot[p["timestamp"]] = tot.get(p["timestamp"], 0) + (p.get("unlocked") or 0)
    ts = sorted(tot)
    v = np.array([tot[t] for t in ts], float)
    d = np.diff(v, prepend=v[0])
    med = np.median(d[d > 0]) if (d > 0).any() else 0
    for k in range(30, len(ts)):
        if v[k - 1] > 0 and d[k] / v[k - 1] >= 0.01 and d[k] >= 5 * max(med, 1e-9):
            events.append((syms.index(sym), ts[k], d[k] / v[k - 1]))
print(f"coins with unlock data: {got}; cliff events (1%+ of unlocked supply in one day): {len(events)}")
mkt = np.nanmedian(c, axis=1)
def win(j, a, b):
    if a < 0 or b >= T or np.isnan(c[a, j]) or np.isnan(c[b, j]):
        return None
    return c[b, j] / c[a, j] - 1, mkt[b] / mkt[a] - 1
for name, (da, db) in (("30d before -> unlock", (-30, 0)), ("14d before -> unlock", (-14, 0)), ("7d before -> unlock", (-7, 0)),
                       ("3d before -> unlock", (-3, 0)), ("unlock -> 3d after", (0, 3)), ("unlock -> 7d after", (0, 7)), ("unlock -> 14d after", (0, 14))):
    for lab2, sel in (("all", lambda s: True), ("5%+ of supply", lambda s: s >= 0.05)):
        raw, ab = [], []
        for j, ts_, size in events:
            if not sel(size):
                continue
            i = (ts_ - t0) // 3600
            w = win(j, i + da * 24, i + db * 24)
            if w:
                raw.append(w[0]); ab.append(w[0] - w[1])
        if len(ab) < 10:
            continue
        ab = np.array(ab); raw = np.array(raw)
        print(f"  {name:22} {lab2:14} n={len(ab):4}  coin {raw.mean():+6.1%}  vs market {ab.mean():+6.1%} (t {ab.mean() / (ab.std() / np.sqrt(len(ab))):4.1f})  down vs market {np.mean(ab < 0):4.0%}")
