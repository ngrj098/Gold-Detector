# Gold Detector: Options Cross Scanner

A read-only web dashboard that compares option quotes between **Delta Exchange India** (API v2)
and **Bybit** (API v5) for BTC, ETH and XAUT, calls and puts. It uses public market data only:
no API keys, no order placement.

It is not an arbitrage detector. The venues settle at different times (Bybit 08:00 UTC; Delta
12:00 UTC for BTC/ETH and 16:00 UTC for XAUT) and in different currencies (USD vs USDT). Every
row carries those risk flags.

**Server region matters.** Bybit blocks some regions, including the United States (HTTP 403).
Run it on a server in a region both exchanges serve, for example India.

---

## Install on a Linux server (any provider)

Requirements: Ubuntu 22.04 or 24.04 (or Debian 12) with Python 3.10+, a user with `sudo`,
outbound internet. Any cloud or VPS provider works.

### 1. Open the port

Allow inbound **TCP port `8000`** to the server in your provider's firewall (often called a
security group, firewall rule or network ACL). Limit the source to your own IP if you can.

### 2. Connect to the server

```bash
ssh <user>@<SERVER-PUBLIC-IP>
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

  Public URL:  http://203.0.113.10:8000/
  On server:   http://127.0.0.1:8000/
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

If you change the port, open that port in your provider's firewall instead.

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

### Resource use (safe next to a trading bot)

Measured with `/proc` on a slow test machine (Intel Celeron N3350, 2 cores). A typical modern
2 vCPU cloud server is roughly 3× faster per core, so expect lower CPU there.

| State | CPU (test machine) | RAM | Network |
|---|---|---|---|
| No browser open (idle after 90 s) | ~1% of one core | ~80 MB | none |
| 1 browser tab open | ~38% of one core (est. 10–15% of a modern vCPU) | ~80 MB | ~0.5 MB/s in from the exchanges, ~9 KB/s out per tab |
| 3 browser tabs open | ~57% of one core (est. 15–20% of a modern vCPU) | ~81 MB | exchange traffic is shared; +9 KB/s out per tab |

- **Polling stops when nobody is looking.** A hidden or background browser tab does not poll, and
  the server's exchange polling pauses 90 s after the last request.
- **Hard limits (systemd):** `CPUQuota=50%` (at most half of one vCPU), `CPUWeight=20` and `Nice=10`
  (your bot gets CPU first), `MemoryHigh=300M` / `MemoryMax=400M`, `TasksMax=64`.
- **Disk:** about 45 MB for the Python environment plus under 1 MB of code in `/opt/gold-detector`.
- **Exchange rate limits** (per server IP):
  - Bybit allows 600 requests per 5 s per IP; this app uses about 15 (≈2.5%).
  - Delta India throttles unauthenticated requests by IP and authenticated requests by user ID.
    This app only makes unauthenticated requests: about 2,700 of the IP's 20,000 weight per
    5 minutes (≈14%), plus about 900 more while a Worksheet is open. A bot using API keys is
    counted against its user ID, not this budget; any public (unauthenticated) calls the bot makes
    from the same IP do share it.
- Data sent to your browser is small (gzip). Inbound traffic from the exchanges is about
  0.5 MB/s while a tab is open; check whether your provider bills inbound traffic.

### Security next to other programs (e.g. a trading bot)

- Read-only: public market data only, no API keys, no order placement, no shell commands.
  It only connects out to `api.india.delta.exchange` and `api.bybit.com` (hard allowlist).
- Runs as its own unprivileged user with no Linux capabilities. It cannot see other processes
  (`ProtectProc=invisible`), `/home`, `/root`, or anything in `/opt`, `/srv`, `/mnt`, `/media`
  except its own folder, and the whole file system is read-only to it.
- CPU and memory are capped, so even a flood of requests cannot starve the bot.
- All web parameters are validated; responses carry strict security headers (CSP, no framing).

**Most secure way to open it (no port exposed at all):** set `GD_HOST=127.0.0.1` in
`/etc/gold-detector.env`, run `sudo systemctl restart gold-detector`, close port 8000 in your
provider's firewall, and open it through an SSH tunnel from your own computer:

```bash
ssh -L 8000:127.0.0.1:8000 <user>@<SERVER-PUBLIC-IP>
# then browse to http://localhost:8000/
```

If you keep the port open, allow only your own IP in the provider's firewall and use `--auth`. Plain
`http://` sends the password unencrypted, so use HTTPS (below) or the SSH tunnel when you can.

### Does it store any data?

No. Gold Detector has no database and writes no files: the service runs with a read-only file
system (`ProtectSystem=strict`), cannot read `/home` (`ProtectHome=true`), and runs as its own
unprivileged user, so it cannot touch your trading bot's files. Market data lives only in memory
and is gone on restart. Your browser keeps its own UI settings in `localStorage`.

The only output is log lines in the systemd journal at `warning` level (`GD_LOG_LEVEL`), which
journald rotates automatically. The service is also rate-limited to 300 log lines per minute
(`LogRateLimitBurst`). To check or trim the journal:

```bash
journalctl -u gold-detector --disk-usage       # journal size (all services)
sudo journalctl --vacuum-size=500M             # optional: shrink the whole journal to 500 MB
```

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

If you own a domain, point an `A` record at the server's public IP, open ports 80 and 443 in your
provider's firewall, and put Caddy in front (it gets a free Let's Encrypt certificate automatically):

```bash
sudo apt-get install -y caddy   # Ubuntu 24.04; on 22.04 see https://caddyserver.com/docs/install
```

```bash
echo 'scanner.example.com {
    reverse_proxy 127.0.0.1:8000
}' | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Then set `GD_HOST=127.0.0.1` in `/etc/gold-detector.env`, restart the service, and close port 8000
in your provider's firewall. Skip this if port 80/443 is already used by another site
on the same server.

---

## Run locally (development, any OS)

The app itself is plain Python 3.10+ and runs on Linux, macOS and Windows. The installer
(`deploy/install.sh`) and the always-on service are for Ubuntu/Debian with systemd only.

Linux / macOS:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m gold_detector.server      # http://127.0.0.1:8000
```

Windows (PowerShell):

```powershell
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m gold_detector.server   # http://127.0.0.1:8000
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
  Phones and tablets always show the desktop layout (fixed 1440 px viewport, pinch to zoom); the
  narrower layouts only apply to small desktop browser windows.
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
| `deploy/install.sh`, `deploy/uninstall.sh` | Server install / removal |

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
