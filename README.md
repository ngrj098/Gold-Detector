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

> **Run one command at a time.** Copy a single grey box, paste it into the server terminal,
> press Enter, and wait for it to finish before the next box. Do not paste several boxes at once.

Requirements: Ubuntu 22.04 / 24.04 or Debian 12, a user with `sudo`, outbound internet.

### Step 1: Connect to the server

On your own computer (replace the key file, user and IP with yours):

```bash
ssh -i ~/your-key.pem ubuntu@<SERVER-PUBLIC-IP>
```

### Step 2: Download Gold Detector

```bash
sudo apt-get update && sudo apt-get install -y git
```

```bash
cd ~ && git clone https://github.com/ngrj098/Gold-Detector.git
```

If it says the folder already exists, it is already downloaded; continue with Step 3.

### Step 3: Install

```bash
cd ~/Gold-Detector && sudo ./deploy/install.sh
```

It takes 1–3 minutes and ends with a box like this:

```
  Gold Detector is running
  Public URL:  https://203.0.113.10:8000/
```

The address is your server's real public IP, detected during install (never hard-coded).

### Step 4: Choose how to open it (pick ONE)

#### Option A: IP link (simplest)

1. In your provider's firewall (AWS: *security group*; others: *firewall rules*), allow
   **inbound TCP port 8000**. Set the source to your own IP if possible.
2. Open the **Public URL** from Step 3, for example `https://203.0.113.10:8000/`.
3. The browser says "Your connection is not private". This is expected: the traffic is
   encrypted, but the certificate is self-made. Click **Advanced → Proceed** (once per browser).

#### Option B: Private link that hides the server IP (Tailscale)

You get a link like `https://gd-3fa9c1d2.tail1234.ts.net/q8Zk2vYp0rT6mWbN4xLc9eHs/` with a
trusted certificate (no browser warning) and the server IP hidden. You need a free Tailscale
account (sign in with Google, Microsoft or GitHub).

1. Run this **one** command:

   ```bash
   cd ~/Gold-Detector && sudo ./deploy/tunnel.sh
   ```

2. If it prints **"To authenticate, visit: https://login.tailscale.com/…"**, open that link in
   your browser and sign in. The script continues by itself.
3. If it prints **"Funnel is not enabled on your tailnet. To enable, visit: …"**, open that link
   and click **Enable**. The script continues by itself.
4. At the end it prints **URL: https://….ts.net/<random>/**. Open that exact link, including
   the random part and the final `/`. The page may take up to a minute the first time while
   Tailscale issues the certificate.
5. Remove the port 8000 rule from your provider's firewall (it is no longer used).
6. In the [Tailscale admin console → Machines](https://login.tailscale.com/admin/machines), open
   the `gd-…` machine → **⋯** → **Disable key expiry**. Without this, Tailscale asks you to sign
   in again after about 180 days and the link stops until you do.

**Restarts and reboots:** the private link survives both, with the same address and nothing to
re-run. Tailscale (`tailscaled`) starts at boot and remembers the Funnel setting, and Gold Detector
starts at boot with the same random path from `/etc/gold-detector.env`. The link only changes if
you run `tunnel.sh --new-link`, and stops if you run `tunnel.sh --off`, sign the machine out of
Tailscale, or its key expires (step 6).

Run `tunnel.sh` again any time to print the same link. Other tunnel commands (run only if needed):

| Goal | Command |
|---|---|
| Show the link again | `cd ~/Gold-Detector && sudo ./deploy/tunnel.sh` |
| Make a new random link (old one stops working) | `cd ~/Gold-Detector && sudo ./deploy/tunnel.sh --new-link` |
| Turn the private link off, back to Option A | `cd ~/Gold-Detector && sudo ./deploy/tunnel.sh --off` |
| Sign in with a Tailscale auth key instead of the browser | `cd ~/Gold-Detector && sudo ./deploy/tunnel.sh --authkey <your-tskey>` |

If the server already uses Tailscale (e.g. for another bot), the script keeps its machine name and
only adds the link. Anyone with the full link can open it; keep it private.

### Step 5 (optional): Add a login

```bash
cd ~/Gold-Detector && sudo ./deploy/install.sh --auth trader:YourStrongPassword
```

The browser then asks for that user name and password. The setting is remembered.

### Other install options (run only if you need one)

Each option is remembered in `/etc/gold-detector.env`; a plain re-run of `install.sh` keeps it.

| Goal | Command |
|---|---|
| Use another port (8000 is taken) | `sudo ./deploy/install.sh --port 8090` |
| Trusted HTTPS with your own domain (Let's Encrypt) | `sudo ./deploy/install.sh --domain scanner.example.com --email you@example.com` |
| Use a certificate you already have | `sudo ./deploy/install.sh --cert /path/fullchain.pem --key /path/privkey.pem` |
| Back to the default self-signed certificate | `sudo ./deploy/install.sh --self-signed` |
| Plain HTTP, no encryption (not recommended) | `sudo ./deploy/install.sh --no-ssl` |
| Do not change ufw | `sudo ./deploy/install.sh --no-firewall` |

Run these from `~/Gold-Detector`. If you change the port, open that port in your provider's
firewall instead of 8000. Let's Encrypt needs a domain whose `A` record points at the server and
port 80 free and open; if port 80 is used by another site, use Option B instead.

### Troubleshooting

| Problem | Fix |
|---|---|
| IP link does not load at all | Allow inbound TCP 8000 in the provider's firewall. Check `sudo systemctl status gold-detector` shows `active (running)`. |
| "Your connection is not private" | Expected with Option A. Click Advanced → Proceed, or use Option B. |
| Private link shows "Not found" | The random part or the final `/` is missing. Run `sudo ./deploy/tunnel.sh` to print the full link. |
| Private link does not load | Run `tailscale funnel status`; it must list your `….ts.net` name. If not, run `sudo ./deploy/tunnel.sh` again. |
| IP link stopped working after `tunnel.sh` | Normal: the private link closes the port. Use the private link, or run `sudo ./deploy/tunnel.sh --off`. |
| Bybit dots are red, "HTTP 403" | The server's region is blocked by Bybit; use a server in another region (e.g. India). |
| Anything else | `sudo journalctl -u gold-detector -n 50 --no-pager` shows the last log lines. |

### HTTPS details

| Mode | Browser warning | Notes |
|---|---|---|
| Self-signed (default) | Once per browser | Encrypted. Re-issued automatically when the public IP changes or within 30 days of expiry. |
| Private Tailscale link | None | Hides the server IP; random URL; certificate from Tailscale. |
| Let's Encrypt (`--domain`) | None | Renews automatically. |
| Your own certificate (`--cert`/`--key`) | None | Re-run with new files when it expires. |

With a trusted certificate (Let's Encrypt or your own) the app also sends HSTS. Certificates live in
`/etc/gold-detector/tls/`, readable only by root and the service.

### What the installer sets up

| Item | Location |
|---|---|
| App code | `/opt/gold-detector/app` |
| Python environment | `/opt/gold-detector/venv` (FastAPI, uvicorn, requests) |
| Settings | `/etc/gold-detector.env` (`GD_HOST`, `GD_PORT`, `GD_BASIC_AUTH`, `GD_SSL_*`, `GD_URL_TOKEN`, `GD_HSTS`, `GD_LOG_LEVEL`) |
| HTTPS certificate | `/etc/gold-detector/tls/cert.pem`, `key.pem` |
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
- HTTPS by default (self-signed, Let's Encrypt or your own certificate); optional random secret URL
  path and private Tailscale link that hides the server IP.

**Most secure way to open it (no port exposed at all):** set `GD_HOST=127.0.0.1` in
`/etc/gold-detector.env`, run `sudo systemctl restart gold-detector`, close port 8000 in your
provider's firewall, and open it through an SSH tunnel from your own computer:

```bash
ssh -L 8000:127.0.0.1:8000 <user>@<SERVER-PUBLIC-IP>
# then browse to http://localhost:8000/
```

If you keep the port open, allow only your own IP in the provider's firewall and use `--auth`.
HTTPS is on by default, so the password and data are encrypted in transit. A private Tailscale
link (`deploy/tunnel.sh`) also hides the server IP and closes the port.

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

Each command is separate; run only the one you need.

| Goal | Command |
|---|---|
| Is it running? | `sudo systemctl status gold-detector` |
| Live logs (press Ctrl+C to stop watching) | `sudo journalctl -u gold-detector -f` |
| Restart | `sudo systemctl restart gold-detector` |
| Stop (it still starts on next boot) | `sudo systemctl stop gold-detector` |
| Stop and do not start on boot | `sudo systemctl disable --now gold-detector` |
| Print the link again | `cd ~/Gold-Detector && sudo ./deploy/install.sh` |
| Edit settings, then apply with Restart | `sudo nano /etc/gold-detector.env` |

Test reboot survival:

```bash
sudo reboot
```

Reconnect after about 1 minute, then run these one at a time:

```bash
systemctl is-active gold-detector
```

```bash
curl -sk https://127.0.0.1:8000/healthz
```

```bash
tailscale funnel status
```

Expected: `active`, then `{"ok":true,...}`, then (only if you use the private link) your
`https://….ts.net` name. Open your usual link in the browser; it is unchanged.

### Update to the latest version

```bash
cd ~/Gold-Detector && git pull && sudo ./deploy/install.sh
```

Your settings, certificate and private link are kept.

### Uninstall

**Normal uninstall** (service, app, settings, certificates, private-link setting, service user).
It asks for confirmation:

```bash
cd ~/Gold-Detector && sudo ./deploy/uninstall.sh
```

**Complete removal.** After the normal uninstall, run only the boxes that apply to you, one at a
time.

Close the firewall port (if ufw is active), then also delete the port 8000 rule in your provider's
firewall:

```bash
sudo ufw delete allow 8000/tcp
```

Remove Tailscale (**skip if anything else on this server uses Tailscale**):

```bash
sudo tailscale logout && sudo apt-get purge -y tailscale
```

Remove the Let's Encrypt certificate (only if you used `--domain`; use your domain name):

```bash
sudo certbot delete --cert-name scanner.example.com
```

Delete the downloaded repository:

```bash
cd ~ && rm -rf ~/Gold-Detector
```

Check nothing is left (expected: "could not be found" and "No such file or directory"):

```bash
systemctl status gold-detector --no-pager; ls /opt/gold-detector /etc/gold-detector /etc/gold-detector.env
```

If the repository was already deleted before uninstalling, remove Gold Detector by hand:

```bash
sudo systemctl disable --now gold-detector; sudo rm -f /etc/systemd/system/gold-detector.service; sudo systemctl daemon-reload; sudo rm -rf /opt/gold-detector /etc/gold-detector /etc/gold-detector.env /etc/letsencrypt/renewal-hooks/deploy/gold-detector.sh; sudo userdel gold-detector
```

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
`GD_BASIC_AUTH` (`user:password`, optional), `GD_SSL_CERT` / `GD_SSL_KEY` (PEM files; HTTPS when
both are set), `GD_URL_TOKEN` (serve only under `/<token>/`, 16+ letters/digits/`-`/`_`),
`GD_HSTS` (`1` with a trusted certificate), `GD_LOG_LEVEL` (default `info`).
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
  Phones and tablets always show the desktop layout (fixed 1200 px viewport, pinch to zoom); the
  narrower layouts only apply to small desktop browser windows. Expiry dates show as DD-MM-YYYY.
  Risk labels are explained in the **Risks & notes** tab (the table has no Risk column).
- Bybit prices change every second. Delta India serves `/v2/tickers` from a server-side snapshot
  that refreshes roughly every 10 seconds, so Delta prices move in steps. If a venue briefly omits
  one side of a quote, the last real bid/ask is kept for up to 5 s so the table does not blink.

| Path | Purpose |
|---|---|
| `gold_detector/server.py` | FastAPI app, security headers, optional login |
| `gold_detector/api.py` | Scanner, worksheet and health responses |
| `gold_detector/web/` | `index.html`, `app.css`, `app.js` |
| `gold_detector/poller.py` | Background polling threads |
| `gold_detector/adapters/` | Delta India and Bybit REST adapters |
| `gold_detector/engine/` | Matching, spreads, fees, sizing, scenarios |
| `deploy/install.sh`, `deploy/uninstall.sh` | Server install / removal |
| `deploy/tunnel.sh` | Private Tailscale Funnel link that hides the server IP |

## Column definitions

- **Expiry** = expiry date in IST, DD-MM-YYYY.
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
