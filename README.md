# Gold Detector: Options Cross Scanner

A read-only Streamlit dashboard that compares option quotes between **Delta Exchange India**
(API v2) and **Bybit** (API v5) for BTC, ETH and XAUT, calls and puts. It uses public market
data only. It needs no API keys and places no orders.

It is not an arbitrage detector. The venues settle at different times (Bybit 08:00 UTC; Delta
12:00 UTC for BTC/ETH and 16:00 UTC for XAUT) and in different currencies (USD vs USDT). Every
row carries those risk flags.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py          # http://localhost:8501
```

## Layout

| Path | Purpose |
|---|---|
| `app.py` | Streamlit UI: scanner, worksheet, system health, risk notes |
| `gold_detector/poller.py` | Background threads that poll each venue/asset feed about once a second |
| `gold_detector/help_text.py` | Tooltip text for every control, card and column |
| `gold_detector/adapters/delta_india.py` | `/v2/products` (paginated), `/v2/tickers`, `/v2/l2orderbook` |
| `gold_detector/adapters/bybit.py` | `/v5/market/instruments-info` (cursor), `/v5/market/tickers`, `/v5/market/orderbook` |
| `gold_detector/engine/matcher.py` | Pairs on asset + type + strike + IST expiry date; flags calendar offsets |
| `gold_detector/engine/spreads.py` | Diff $, Diff %, Net, top-of-book size, risk flags |
| `gold_detector/engine/fees.py` | `min(rate × index, cap × premium) × (1 + GST)` with presets |
| `gold_detector/engine/quantities.py` | LCM size grid, FX-weighted sizing, depth VWAP |
| `gold_detector/engine/scenarios.py` | INR credit and two-settlement P&L grid |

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

## Hosting

- **Streamlit Community Cloud runs on US servers, and Bybit blocks US IPs** (expect HTTP 403).
  If that happens, the Bybit dots in the status line turn red with a "region may be blocked"
  message. Self-host on a VPS in a region Bybit serves, for example:
  `streamlit run app.py --server.address 127.0.0.1 --server.port 8501` behind nginx/Caddy with HTTPS
  and authentication.
- One background poller per server process serves every viewer, so extra viewers do not
  multiply exchange requests. It pauses after 90 s with no viewers.

## Live refresh

The page is drawn once. Only the cards, status line and table (`st.fragment`) re-render every
second, reading an in-memory snapshot, so the page never reloads or waits on the network.
Six background threads (Delta and Bybit × BTC, ETH, XAUT) poll the bulk ticker endpoints about
once a second. Only matched contracts are parsed, and a Delta response identical to the
previous one is skipped.

Bybit quotes change every second. Delta India serves `/v2/tickers` from a server-side snapshot
that refreshes roughly every 10 seconds, so Delta prices move in steps even though the table
refreshes every second.

## Deviations from the engineering spec

- REST bulk-ticker polling instead of WebSockets. Delta India's documented `v2/ticker`
  WebSocket channel is rejected by `public-socket.india.delta.exchange`, and the channel it
  accepts uses an undocumented compact format. Polling uses about 2,700 of Delta's
  20,000-weight / 5-minute budget.
- Python 3.11 is used (spec suggests 3.13+).
- Not implemented: SQLite history, alerts, settings audit, fill/settlement reconciliation, and
  same-venue wing pricing.
- No full-row green highlighting (spec 12.3). Only the numbers are coloured green.
