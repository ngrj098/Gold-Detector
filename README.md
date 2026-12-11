# Gold Detector: Options Cross Scanner

A read-only web dashboard that compares option quotes between **Delta Exchange India** (API v2)
and **Bybit** (API v5) for BTC, ETH and XAUT, calls and puts. It uses public market data only:
no API keys, no order placement.

It is not an arbitrage detector. The venues settle at different times (Bybit 08:00 UTC; Delta
12:00 UTC for BTC/ETH and 16:00 UTC for XAUT) and in different currencies (USD vs USDT). Every
row carries those risk flags.

**Server region matters.** Bybit blocks some regions, including the United States (HTTP 403).
Run it on a server in a region both exchanges serve, for example **AWS ap-south-1 (Mumbai)**.

---

## Install on AWS EC2 (Ubuntu, Mumbai region)

Requirements: Ubuntu 22.04 or 24.04 (Python 3.10+), a user with `sudo`, outbound internet.

### 1. Open the port in the EC2 security group

AWS console → **EC2** → **Instances** → your instance → **Security** tab → security group →
**Edit inbound rules** → **Add rule**:

| Type | Port | Source |
|---|---|---|
| Custom TCP | `8000` | **My IP** (only you) or `0.0.0.0/0` (anyone) |

### 2. Connect to the server

```bash
ssh -i ~/path/to/your-key.pem ubuntu@<EC2-PUBLIC-IP>
```

### 3. Install

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/ngrj098/Gold-Detector.git
cd Gold-Detector
sudo ./deploy/install.sh
```

When it finishes it prints the public URL, for example:

```
============================================================
  Gold Detector is running

  Public URL:  http://13.233.x.x:8000/
  On server:   http://127.0.0.1:8000/
  AWS region:  ap-south-1
  ...
============================================================
```

Open that URL in your browser.

### Installer options

```bash
sudo ./deploy/install.sh --port 8090                    # use another port (if 8000 is taken)
sudo ./deploy/install.sh --auth trader:MyStrongPass123  # require a login in the browser
sudo ./deploy/install.sh --no-firewall                  # do not touch ufw
```

If you change the port, change the security-group rule to the same port.

### What the installer sets up

| Item | Location |
|---|---|
| App code | `/opt/gold-detector/app` |
| Python environment | `/opt/gold-detector/venv` (FastAPI, uvicorn, requests) |
| Settings | `/etc/gold-detector.env` (`GD_HOST`, `GD_PORT`, `GD_BASIC_AUTH`, `GD_LOG_LEVEL`) |
| Service | `/etc/systemd/system/gold-detector.service`, runs as the unprivileged user `gold-detector` |

**Restart and reboot proof:** the service is enabled at boot (`WantedBy=multi-user.target`), waits
for the network (`network-online.target`), restarts 3 s after any crash (`Restart=always`), and
never gives up retrying (`StartLimitIntervalSec=0`). The background market-data threads also
recover on their own after exchange errors (exponential backoff up to 30 s).

### Everyday commands

```bash
sudo systemctl status gold-detector        # is it running?
sudo journalctl -u gold-detector -f        # live logs
sudo systemctl restart gold-detector       # restart
sudo systemctl stop gold-detector          # stop (it still starts on next boot)
sudo systemctl disable --now gold-detector # stop and do not start on boot
sudo nano /etc/gold-detector.env && sudo systemctl restart gold-detector   # change settings
```

Test reboot survival:

```bash
sudo reboot
# reconnect after ~1 minute, then:
systemctl is-active gold-detector          # -> active
curl -s http://127.0.0.1:8000/healthz      # -> {"ok":true,...}
```

### Update to the latest version

```bash
cd ~/Gold-Detector
git pull
sudo ./deploy/install.sh
```

### Uninstall

```bash
cd ~/Gold-Detector
sudo ./deploy/uninstall.sh
```

### Optional: HTTPS with your own domain

If you own a domain, point an `A` record at the EC2 public IP, open ports 80 and 443 in the
security group, and put Caddy in front (it gets a free Let's Encrypt certificate automatically):

```bash
sudo apt-get install -y caddy   # Ubuntu 24.04; on 22.04 see https://caddyserver.com/docs/install
```

```bash
echo 'scanner.example.com {
    reverse_proxy 127.0.0.1:8000
}' | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Then set `GD_HOST=127.0.0.1` in `/etc/gold-detector.env`, restart the service, and remove the
port-8000 rule from the security group. Skip this if port 80/443 is already used by another site
on the same server.

---

## Run locally (development)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m gold_detector.server      # http://127.0.0.1:8000
```

Environment variables: `GD_HOST` (default `127.0.0.1`), `GD_PORT` (default `8000`),
`GD_BASIC_AUTH` (`user:password`, optional), `GD_LOG_LEVEL` (default `info`).
Run a single process only: the market-data poller lives inside it and is shared by all browsers.

---

## How it works

- **Background poller** (`gold_detector/poller.py`): six threads (Delta and Bybit × BTC, ETH, XAUT)
  fetch the bulk ticker endpoints about once a second; catalogs refresh every 5 minutes; order
  books are fetched only for a pair open in the Worksheet. Only matched contracts are parsed,
  and an unchanged Delta response is skipped. Polling pauses after 90 s with no viewers.
- **API** (`gold_detector/server.py`, `gold_detector/api.py`): `/api/scan`, `/api/worksheet`,
  `/api/health`, `/api/meta`, `/healthz`. All query parameters are validated.
- **UI** (`gold_detector/web/`): plain HTML/CSS/JS, no build step. The browser polls once a second
  and patches only the numbers that changed, so the page never reloads, rows keep their place
  and inputs keep focus. Settings are saved in the browser. The settings sidebar starts closed.
- Bybit prices change every second. Delta India serves `/v2/tickers` from a server-side snapshot
  that refreshes roughly every 10 seconds, so Delta prices move in steps.

| Path | Purpose |
|---|---|
| `gold_detector/server.py` | FastAPI app, security headers, optional login |
| `gold_detector/api.py` | Scanner, worksheet and health responses |
| `gold_detector/web/` | `index.html`, `app.css`, `app.js` |
| `gold_detector/poller.py` | Background polling threads |
| `gold_detector/adapters/` | Delta India and Bybit REST adapters |
| `gold_detector/engine/` | Matching, spreads, fees, sizing, scenarios |
| `deploy/install.sh`, `deploy/uninstall.sh` | EC2 install / removal |

## Column definitions

- **Diff $** = sell-venue bid − buy-venue ask, per 1 unit of underlying.
- **Diff %** = Diff / buy-venue ask × 100.
- **Net** = Diff − estimated taker fees on both legs (sidebar fee model).
- **Size** = common executable size at top of book, floored to both venues' order steps.
- **Age s** = age of the older of the two quotes.

## Fee models (sidebar)

| Preset | Delta | Bybit | GST |
|---|---|---|---|
| Documented taker + 18% GST (default) | 0.01% of index, cap 3.5% of premium | 0.03% of index, cap 7% of premium | 18% |
| Screenshot-compatible | 0.03%, cap 10% | 0.03%, cap 7% | 0% |

The reference screenshot's Net column matches the second preset (row 1: 39.20 − 3.58 − 5.25 =
30.37), which differs from Delta India's published 0.01% / 3.5% rates. Check your account tier.

## Deviations from the engineering spec

- REST bulk-ticker polling instead of WebSockets. Delta India's documented `v2/ticker`
  WebSocket channel is rejected by `public-socket.india.delta.exchange`, and the channel it
  accepts uses an undocumented compact format. Polling uses about 2,700 of Delta's
  20,000-weight / 5-minute budget.
- Not implemented: SQLite history, alerts, settings audit, fill/settlement reconciliation, and
  same-venue wing pricing.
- No full-row green highlighting (spec 12.3). Only the numbers are coloured green.
