#!/usr/bin/env bash
# One-shot setup for an always-on Ubuntu VM (Oracle Cloud Always Free, Mumbai region recommended).
# Run from the project folder after copying it to the VM:
#     sudo bash deploy/setup.sh <TELEGRAM_BOT_TOKEN> <TELEGRAM_CHAT_ID>
# Installs two systemd services that restart on crash and on reboot:
#     spikes-scanner   python3 scanner.py --flow-only --quiet   (watchlist WATCH/EARLY + PRIMED)
#     spikes-listings  python3 listings.py watch                 (Upbit / Binance listing alerts)
# Alerts arrive on Telegram; the VM has no speaker.
set -euo pipefail

TOKEN="${1:?usage: sudo bash deploy/setup.sh <TELEGRAM_BOT_TOKEN> <TELEGRAM_CHAT_ID>}"
CHAT="${2:?usage: sudo bash deploy/setup.sh <TELEGRAM_BOT_TOKEN> <TELEGRAM_CHAT_ID>}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/spikes
RUNAS=spikes

echo "== checking Binance futures is reachable from this server"
code=$(curl -s -o /dev/null -w '%{http_code}' https://fapi.binance.com/fapi/v1/ping || true)
if [ "$code" != "200" ]; then
    echo "Binance futures answered HTTP $code from this server (451 = blocked region, e.g. the US)."
    echo "Pick a VM in India, Singapore, Japan or the EU and run this again."
    exit 1
fi

echo "== installing python3"
apt-get update -qq
apt-get install -y -qq python3 >/dev/null

echo "== copying the app to $APP"
id -u "$RUNAS" >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin "$RUNAS"
mkdir -p "$APP"
cp -r "$SRC/radar" "$SRC/models" "$SRC/deploy" "$APP"/
mkdir -p "$APP/cache" "$APP/logs"
[ -d "$SRC/cache/hist" ] && cp -r "$SRC/cache/hist" "$APP/cache/"
chown -R "$RUNAS:$RUNAS" "$APP"

echo "== storing Telegram credentials (readable by root only)"
umask 077
printf 'TELEGRAM_BOT_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\nPYTHONUNBUFFERED=1\n' "$TOKEN" "$CHAT" > /etc/spikes.env
chmod 600 /etc/spikes.env
umask 022

if [ ! -s "$APP/cache/hist/_meta.json" ]; then
    echo "== no history cache copied: downloading 180 days (about 40 minutes, one time)"
    sudo -u "$RUNAS" bash -c "cd $APP && HIST_WORKERS=8 python3 radar/hist.py 180"
fi

for svc in scanner listings; do
    if [ "$svc" = scanner ]; then cmd="scanner.py --flow-only --quiet"; else cmd="listings.py watch"; fi
    cat > /etc/systemd/system/spikes-$svc.service <<EOF
[Unit]
Description=crypto spikes $svc
After=network-online.target
Wants=network-online.target

[Service]
User=$RUNAS
WorkingDirectory=$APP
EnvironmentFile=/etc/spikes.env
ExecStart=/usr/bin/python3 $APP/radar/$cmd
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
done

systemctl daemon-reload
systemctl enable --now spikes-scanner spikes-listings

echo "== sending a Telegram test message"
curl -s -o /dev/null --data-urlencode "chat_id=$CHAT" \
     --data-urlencode "text=crypto spikes scanner is live on $(hostname). PRIMED arms after ~6h." \
     "https://api.telegram.org/bot$TOKEN/sendMessage" && echo "sent"

echo
echo "Done. Useful commands:"
echo "  journalctl -u spikes-scanner -f      # live scanner log"
echo "  journalctl -u spikes-listings -f     # listing watcher log"
echo "  tail -f $APP/logs/alerts.csv            # every alert fired"
echo "  sudo systemctl restart spikes-scanner"
