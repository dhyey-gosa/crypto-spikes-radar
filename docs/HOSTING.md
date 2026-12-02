# Hosting

The scanner reads Binance futures, so where it runs matters more than anything else.

| Host | Result |
|---|---|
| Home connection (India) | ✅ Works. Scan of 200 coins in about 40s |
| VPS with its own IP outside the US (AWS, Hetzner, Lightsail, Oracle) | ✅ Expected to work. Use [`deploy/setup.sh`](../deploy/setup.sh) |
| Render free, Frankfurt | ❌ Binance 418 on 99% of requests (336 banned / 3 ok). The shared IPs are banned by other tenants' bots |
| Render free, Singapore | ❌ Same (340 / 3) |
| Streamlit Cloud, GitHub Actions, Google Cloud free tier, Vercel default | ❌ US servers: Binance returns 451 |

The listing watcher does not touch Binance futures. On Render (tested 2 Dec 2026) the **Binance announcements** poll works, but **Upbit answers 403** to Render's IPs, so Upbit listings (the MEME-type +60% minute) must be watched from a home connection or a VPS. Render service: `JOBS=listings`.

## Own VPS

```bash
scp -r crypto-spikes-radar user@SERVER:~/
ssh user@SERVER
cd crypto-spikes-radar && sudo bash deploy/setup.sh <TELEGRAM_BOT_TOKEN> <TELEGRAM_CHAT_ID>
```

The script checks that Binance answers, installs `spikes-scanner` and `spikes-listings` as systemd services (restart on crash and reboot), and sends a Telegram test message.

## Render (listing watcher)

`render.yaml` defines a free web service. `radar/server.py` unpacks the history, runs the jobs named in `JOBS` (default `scanner,listings`), restarts them on crash, pings itself every 10 minutes so the free instance never sleeps, and serves a status page at `/` (health check at `/health`).

On shared-IP hosts (`RENDER=true` or `SHARED_EGRESS=1`) a Binance 418 is retried instead of stopping the process, with fewer threads. That keeps the process alive, but it cannot make banned IPs work.

## Telegram

1. Message @BotFather, send `/newbot`, copy the token.
2. Send your bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
3. Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` before starting.
