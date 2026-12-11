"""Options Cross Scanner - Delta Exchange India vs Bybit (read-only, public data).

Run:  streamlit run app.py

Data flow: a background Poller (one thread per venue/asset feed) keeps an
in-memory snapshot fresh. The page itself is static; only st.fragment blocks
re-render every second, reading that snapshot without touching the network.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import pandas as pd
import streamlit as st

from gold_detector.config import (ASSETS, BYBIT_INR_PER_USDT_EXAMPLE, CALL, CATALOG_TTL_S,
                                  DELTA_INR_PER_USD, DIR_BYBIT_LONG, DIR_DELTA_LONG, IST)
from gold_detector.engine import scenarios
from gold_detector.engine.fees import PRESETS, FeeRule
from gold_detector.engine.matcher import EXACT, Pair
from gold_detector.engine.quantities import floor_to, fx_weighted_qty, native_qty, walk
from gold_detector.engine.spreads import Candidate, build
from gold_detector.help_text import H
from gold_detector.poller import Poller

REFRESH_S = 1
D = Decimal

st.set_page_config(page_title="Options Cross Scanner", page_icon="📈", layout="wide")

st.markdown("""
<style>
/* Leave room for Streamlit's fixed top toolbar so the title is never clipped. */
header[data-testid="stHeader"] {background: transparent;}
.block-container {padding-top: 3.75rem; padding-bottom: 2rem; max-width: 1500px;}
h1.ocs-title {font-size: 1.5rem; font-weight: 700; line-height: 1.35; margin: 0 0 .2rem 0; padding: 0;}
.ocs-sub {color: #9aa0a6; font-size: .9rem; margin-bottom: 1rem;}
/* Live refresh: no dimming, fading or "running" spinner on each 1 s update. */
[data-stale="true"], .stale-element, [data-testid="stElementContainer"][data-stale="true"] {
    opacity: 1 !important; transition: none !important;}
[data-testid="stStatusWidget"] {visibility: hidden;}
div[data-testid="stMetric"] {background: #111318; border: 1px solid #23262d;
    border-radius: 8px; padding: .65rem .95rem;}
div[data-testid="stMetricLabel"] p {color: #9aa0a6; font-size: .8rem;}
div[data-testid="stMetricValue"] {font-size: 1.45rem; font-variant-numeric: tabular-nums;}
.ocs-status {color: #b8bcc2; font-size: .85rem; margin: .45rem 0 .6rem 0; min-height: 1.3rem;
    font-variant-numeric: tabular-nums;}
.ocs-status span.item {margin-right: 1.1rem; white-space: nowrap; cursor: help;}
.dot {display:inline-block; width:.55rem; height:.55rem; border-radius:50%; margin-right:.3rem;}
.dot.ok {background:#2ecc71;} .dot.warn {background:#f0b429;} .dot.bad {background:#e74c3c;}
.ocs-warn {color:#f0b429; font-size:.82rem; min-height: 1.1rem;}

/* ---------------- responsive ---------------- */
/* Tablet / small laptop: wrap the 8-wide filter row and 5-wide card row into a grid. */
@media (max-width: 1100px) {
  .block-container {padding-left: 1.2rem; padding-right: 1.2rem;}
  div[data-testid="stHorizontalBlock"] {flex-wrap: wrap !important; row-gap: .6rem;}
  div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
      flex: 1 1 calc(25% - 1rem) !important; min-width: calc(25% - 1rem) !important;}
}
/* Phone: two controls / cards per row, compact type. */
@media (max-width: 640px) {
  .block-container {padding: 3.5rem .7rem 1.5rem .7rem;}
  h1.ocs-title {font-size: 1.2rem;}
  .ocs-sub {font-size: .8rem;}
  div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
      flex: 1 1 calc(50% - .5rem) !important; min-width: calc(50% - .5rem) !important;}
  div[data-testid="stMetric"] {padding: .45rem .6rem;}
  div[data-testid="stMetricValue"] {font-size: 1.15rem;}
  div[data-testid="stMetricLabel"] p {font-size: .72rem;}
  .ocs-status {font-size: .75rem;}
  .ocs-status span.item {display: inline-block; margin: 0 .7rem .2rem 0;}
}
/* Very narrow phones: one card per row. */
@media (max-width: 380px) {
  div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
      flex: 1 1 100% !important; min-width: 100% !important;}
}
</style>
""", unsafe_allow_html=True)

SORTS = ["Biggest diff $", "Biggest diff %", "Best net", "Soonest expiry"]
ASSET_OPTS = {"BTC + ETH + XAUT": ASSETS, "BTC": ("BTC",), "ETH": ("ETH",), "XAUT": ("XAUT",)}
TYPE_OPTS = {"Calls + Puts": ("CALL", "PUT"), "Calls": ("CALL",), "Puts": ("PUT",)}
DIR_OPTS = {
    "Both directions": (DIR_DELTA_LONG, DIR_BYBIT_LONG),
    "Buy Delta → sell Bybit": (DIR_DELTA_LONG,),
    "Buy Bybit → sell Delta": (DIR_BYBIT_LONG,),
}


@st.cache_resource(show_spinner=False)
def get_poller() -> Poller:
    """One poller per server process, shared by every viewer."""
    return Poller(ASSETS)


def now_ms() -> int:
    return int(time.time() * 1000)


def fmt_ts(ms: int) -> str:
    utc = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return f"{utc:%Y-%m-%d %H:%M} UTC · {utc.astimezone(IST):%Y-%m-%d %H:%M} IST"


def countdown(ms: int) -> str:
    s = (ms - now_ms()) // 1000
    if s <= 0:
        return "expired"
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    return f"{d}d {h}h {rem // 60}m" if d else f"{h}h {rem // 60}m {rem % 60}s"


def f(x):
    return float(x) if x is not None else None


def esc(s: str) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


poller = get_poller()
if not poller.wait_ready(30):
    st.error("Could not load instrument catalogs from the exchanges yet. Retrying in the background…")
    time.sleep(2)
    st.rerun()

# ---------------------------------------------------------------- sidebar settings
st.session_state.setdefault("paused", False)

with st.sidebar:
    st.header("Settings")
    direction_label = st.radio("Direction", list(DIR_OPTS), index=0, help=H["direction"])
    directions = DIR_OPTS[direction_label]
    max_age = st.number_input("Max quote age (s)", 3, 120, 15, help=H["max_age"])
    show_stale = st.checkbox("Show stale rows (diagnostic)", False, help=H["show_stale"])
    hide_calls_risk = st.checkbox("Hide short-call rows", False, help=H["hide_calls"])

    st.subheader("Fees (taker estimate)")
    preset = st.selectbox("Fee model", list(PRESETS), index=0, help=H["fee_model"])
    p = PRESETS[preset]
    c1, c2 = st.columns(2)
    d_rate = c1.number_input("Delta rate %", 0.0, 1.0, float(p["DELTA"].rate * 100), 0.005,
                             format="%.3f", key=f"dr_{preset}", help=H["d_rate"])
    d_cap = c2.number_input("Delta cap %", 0.0, 100.0, float(p["DELTA"].cap * 100), 0.5,
                            key=f"dc_{preset}", help=H["d_cap"])
    b_rate = c1.number_input("Bybit rate %", 0.0, 1.0, float(p["BYBIT"].rate * 100), 0.005,
                             format="%.3f", key=f"br_{preset}", help=H["b_rate"])
    b_cap = c2.number_input("Bybit cap %", 0.0, 100.0, float(p["BYBIT"].cap * 100), 0.5,
                            key=f"bc_{preset}", help=H["b_cap"])
    gst = st.number_input("GST % on fees", 0.0, 50.0, float(p["DELTA"].gst * 100), 1.0,
                          key=f"gst_{preset}", help=H["gst"])
    g = D(str(gst)) / 100
    fee_rules = {"DELTA": FeeRule(D(str(d_rate)) / 100, D(str(d_cap)) / 100, g),
                 "BYBIT": FeeRule(D(str(b_rate)) / 100, D(str(b_cap)) / 100, g)}

    st.subheader("FX (worksheet only)")
    fx_delta = D(str(st.number_input("Delta INR per USD", 1.0, 500.0, float(DELTA_INR_PER_USD), 0.5,
                                     help=H["fx_delta"])))
    fx_bybit = D(str(st.number_input("Bybit INR per USDT (your assumption)", 1.0, 500.0,
                                     float(BYBIT_INR_PER_USDT_EXAMPLE), 0.5, help=H["fx_bybit"])))
    st.divider()
    st.caption("Read-only scanner. Public market data, no API keys, no order placement. "
               "Nothing here is guaranteed arbitrage or financial advice.")

# ---------------------------------------------------------------- header + filters
st.markdown('<h1 class="ocs-title">Options Cross Scanner</h1>', unsafe_allow_html=True)
st.markdown('<div class="ocs-sub">Delta Exchange India vs Bybit · BTC, ETH &amp; XAUT · '
            'cross-venue option spreads in both directions · live every second · '
            'public data, no API keys</div>', unsafe_allow_html=True)

snap0 = poller.snapshot()
cols = st.columns([1.5, 1.2, 1.1, 1.3, 1, 1, 1, 0.8], vertical_alignment="bottom")
asset_label = cols[0].selectbox("Asset", list(ASSET_OPTS), help=H["asset"])
assets = ASSET_OPTS[asset_label]
all_pairs = [pr for a in assets for pr in snap0.pairs.get(a, [])]
expiry_dates = sorted({pr.expiry_date_ist for pr in all_pairs})
expiry_label = cols[1].selectbox("Expiry", ["All expiries"] + [d.isoformat() for d in expiry_dates],
                                 help=H["expiry"])
type_label = cols[2].selectbox("Type", list(TYPE_OPTS), help=H["type"])
sort_label = cols[3].selectbox("Sort", SORTS, help=H["sort"])
min_diff = D(str(cols[4].number_input("Min diff ($)", 0.0, value=0.0, step=1.0, help=H["min_diff"])))
min_pct = D(str(cols[5].number_input("Min diff (%)", 0.0, value=0.0, step=5.0, help=H["min_pct"])))
min_price = D(str(cols[6].number_input("Min price ($)", 0.0, value=0.0, step=1.0, help=H["min_price"])))


def _toggle_pause():
    st.session_state.paused = not st.session_state.paused


cols[7].button("Resume" if st.session_state.paused else "Pause", type="primary",
               on_click=_toggle_pause, width="stretch", help=H["pause"])

types = TYPE_OPTS[type_label]


def current_pairs(snap) -> list[Pair]:
    return [pr for a in assets for pr in snap.pairs.get(a, [])
            if pr.option_type in types
            and (expiry_label == "All expiries" or pr.expiry_date_ist.isoformat() == expiry_label)]


def risk_text(c: Candidate) -> str:
    parts = ["Exact expiry" if c.pair.match_class == EXACT
             else f"Calendar {c.pair.offset_s / 3600:+.1f}h"]
    labels = {"CURRENCY_BASIS": "USD/USDT", "STALE": "STALE", "SIZE_INCOMPATIBLE": "no size",
              "FEE_UNVERIFIED": "fee ?", "SHORT_CALL_UNBOUNDED": "short call"}
    parts += [labels[fl] for fl in c.flags if fl in labels]
    return " · ".join(parts)


def sort_key(c: Candidate):
    if sort_label == "Biggest diff %":
        k = -c.diff_pct
    elif sort_label == "Best net":
        k = -(c.net if c.net is not None else D("-1e18"))
    elif sort_label == "Soonest expiry":
        k = min(c.pair.delta.expiry_ms, c.pair.bybit.expiry_ms)
    else:
        k = -c.diff
    return (k, c.opportunity_id)  # deterministic tie-break, no flicker


def scan(snap):
    pairs = current_pairs(snap)
    dq, bq = snap.venue_quotes("DELTA", assets), snap.venue_quotes("BYBIT", assets)
    cands, stats = build(pairs, dq, bq, fee_rules, directions, now_ms(), float(max_age))
    positive = [c for c in cands if c.diff > 0]
    shown = [c for c in positive
             if c.diff >= min_diff and c.diff_pct >= min_pct and c.long_ask >= min_price
             and (show_stale or "STALE" not in c.flags)
             and not (hide_calls_risk and c.pair.option_type == CALL)]
    shown.sort(key=sort_key)
    return pairs, cands, positive, shown, stats


COLS = ["Asset", "Expiry", "Strike", "C/P", "Delta bid", "Delta ask", "Bybit bid", "Bybit ask",
        "Buy on", "Diff $", "Diff %", "Net", "Risk", "Size", "Age s"]
NUM = st.column_config.NumberColumn
COLUMN_CONFIG = {
    "Asset": st.column_config.TextColumn("Asset", help=H["c_asset"], width="small"),
    "Expiry": st.column_config.TextColumn("Expiry", help=H["c_expiry"]),
    "Strike": NUM("Strike", help=H["c_strike"]),
    "C/P": st.column_config.TextColumn("C/P", help=H["c_cp"], width="small"),
    "Delta bid": NUM("Delta bid", help=H["c_dbid"]),
    "Delta ask": NUM("Delta ask", help=H["c_dask"]),
    "Bybit bid": NUM("Bybit bid", help=H["c_bbid"]),
    "Bybit ask": NUM("Bybit ask", help=H["c_bask"]),
    "Buy on": st.column_config.TextColumn("Buy on", help=H["c_buy"], width="small"),
    "Diff $": NUM("Diff $", help=H["c_diff"]),
    "Diff %": NUM("Diff %", help=H["c_pct"]),
    "Net": NUM("Net", help=H["c_net"]),
    "Risk": st.column_config.TextColumn("Risk", help=H["c_risk"], width="medium"),
    "Size": NUM("Size", help=H["c_size"]),
    "Age s": NUM("Age s", help=H["c_age"], width="small"),
}
FORMATS = {"Strike": "{:,.0f}", "Delta bid": "{:,.2f}", "Delta ask": "{:,.2f}", "Bybit bid": "{:,.2f}",
           "Bybit ask": "{:,.2f}", "Diff $": "{:,.2f}", "Diff %": "{:,.2f}%", "Net": "{:,.2f}",
           "Size": "{:,.3f}", "Age s": "{:.1f}"}


def _num_color(v):
    if v is None or v != v:  # None / NaN
        return "color:#6b7078"
    return "color:#3ddc84;font-weight:600" if v > 0 else "color:#8a8f98"


def style_table(df: pd.DataFrame):
    sty = df.style.format(FORMATS, na_rep="—")
    sty = sty.map(_num_color, subset=["Diff $", "Diff %", "Net"])
    sty = sty.map(lambda v: "color:#ff6b6b" if v == "Put" else "color:#3ddc84", subset=["C/P"])
    sty = sty.map(lambda v: "color:#f0b429" if ("Calendar" in v or "STALE" in v) else "", subset=["Risk"])
    return sty


def to_frame(shown: list[Candidate]) -> pd.DataFrame:
    rows = []
    for c in shown:
        dqt, bqt = (c.long_q, c.short_q) if c.direction == DIR_DELTA_LONG else (c.short_q, c.long_q)
        rows.append((c.pair.asset, c.pair.expiry_date_ist.isoformat(), f(c.pair.strike),
                     "Call" if c.pair.option_type == CALL else "Put",
                     f(dqt.bid), f(dqt.ask), f(bqt.bid), f(bqt.ask),
                     "Delta" if c.direction == DIR_DELTA_LONG else "Bybit",
                     f(c.diff), f(c.diff_pct), f(c.net), risk_text(c), f(c.top_size),
                     round(c.quote_age_s, 1)))
    return pd.DataFrame(rows, columns=COLS)


def csv_safe(df: pd.DataFrame) -> bytes:
    out = df.copy()
    for col in out.columns:  # neutralise spreadsheet formula injection in text cells
        out[col] = out[col].map(lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v)
    return out.to_csv(index=False).encode()


def status_line(snap, t: int) -> str:
    cat = {(s.venue, s.asset): s for s in snap.cat_status}
    items = []
    for a in assets:
        for venue, name in (("DELTA", "Delta"), ("BYBIT", "Bybit")):
            c = cat.get((venue, a))
            q = snap.quote_status.get((venue, a))
            age = (t - q.fetched_ms) / 1000 if q else None
            if c and c.ok and q and q.ok and age is not None and age <= max_age:
                cls, text = "ok", f"{name} {a}: {c.count:,} contracts"
                tip = (f"{name} {a}: {c.count:,} live option products in the catalog (refreshed every "
                       f"{CATALOG_TTL_S // 60} min). Ticker feed OK, last poll {age:.1f}s ago, "
                       f"{q.count:,} tickers.")
            elif c and c.ok and (q is None or q.ok):
                cls, text = "warn", f"{name} {a}: {c.count:,} contracts (waiting for quotes)"
                tip = f"{name} {a}: catalog loaded; ticker feed is slow or not polled yet."
            else:
                err = (q.error if q and not q.ok else (c.error if c else "no data"))
                cls, text = "bad", f"{name} {a}: {err}"
                tip = (f"{name} {a} feed problem: {err}. Its rows are excluded or flagged STALE "
                       "until the feed recovers (automatic retry with backoff).")
            items.append(f'<span class="item" title="{esc(tip)}"><span class="dot {cls}"></span>'
                         f'{esc(text)}</span>')
    upd = datetime.fromtimestamp(t / 1000, tz=IST).strftime("%I:%M:%S %p IST")
    items.append(f'<span class="item" title="Time of this refresh (IST). The view refreshes every '
                 f'second while not paused.">Updated {upd}</span>')
    return f'<div class="ocs-status">{"".join(items)}</div>'


# ---------------------------------------------------------------- views
view = st.segmented_control("View", ["Scanner", "Worksheet", "System health", "Risks & notes"],
                            default="Scanner", key="view", label_visibility="collapsed") or "Scanner"
run_every = None if st.session_state.paused else REFRESH_S


@st.fragment(run_every=run_every)
def scanner_view():
    snap = poller.snapshot()
    t = now_ms()
    pairs, cands, positive, shown, stats = scan(snap)
    nets = [c.net for c in shown if c.net is not None]
    dearer = {(DIR_DELTA_LONG,): "Bybit dearer than Delta",
              (DIR_BYBIT_LONG,): "Delta dearer than Bybit"}.get(directions, "Positive cross spreads")

    m = st.columns(5)
    m[0].metric("Matched contracts", f"{len(pairs):,}", help=H["m_matched"])
    m[1].metric(dearer, f"{len(positive):,}", help=H["m_dearer"])
    m[2].metric("Rows shown (filtered)", f"{len(shown):,}", help=H["m_rows"])
    m[3].metric("Best net edge (USD)", f"{max(nets):,.2f}" if nets else "—", help=H["m_best"])
    m[4].metric("Next refresh", "Paused" if st.session_state.paused else f"{REFRESH_S}s",
                help=H["m_refresh"])
    st.markdown(status_line(snap, t), unsafe_allow_html=True)
    blocked = sorted({s.venue.title() for s in list(snap.cat_status) + list(snap.quote_status.values())
                      if s.asset in assets and not s.ok and "403" in s.error})
    if blocked:
        st.error(f"{' and '.join(blocked)} refused this server's requests (HTTP 403). Exchanges block "
                 "some regions; Bybit blocks the United States, where Streamlit Community Cloud runs. "
                 "No pairs can be matched until the app runs on a server in a region the exchange "
                 "serves (for example India). See README → Hosting.")
    warn = ""
    if stats["stale"] or stats["invalid"]:
        warn = (f'{stats["stale"]} pair(s) with stale quotes, {stats["invalid"]} quarantined '
                "(crossed/malformed book).")
    st.markdown(f'<div class="ocs-warn">{warn}</div>', unsafe_allow_html=True)

    df = to_frame(shown)
    # Height only changes in coarse steps so the layout does not jump each second.
    height = 38 + 35 * min(max(len(df), 10), 18)
    st.dataframe(style_table(df), hide_index=True, width="stretch", height=height,
                 column_config=COLUMN_CONFIG, key="scanner_table")
    if df.empty:
        st.caption("No rows match the current filters." if pairs else
                   "No common contracts between the venues for this selection (NO_COMMON_CONTRACTS).")
    c1, c2 = st.columns([1, 6], vertical_alignment="center")
    c1.download_button("Export CSV", csv_safe(df), "options_cross_scanner.csv", "text/csv",
                       on_click="ignore", help="Download the rows currently shown, as CSV.")
    c2.caption("Diff $ = sell-venue bid − buy-venue ask, per 1 unit of underlying. Net = Diff − "
               "estimated taker fees. Delta prices are USD, Bybit USDT, and the venues settle at "
               "different times (4–8 h apart), so a positive Diff is a calendar/basis spread, not "
               "guaranteed arbitrage. Hover any header, card or control for details.")
    st.session_state.last_shown = [(c.opportunity_id, c.pair, c.direction) for c in shown]


def ws_label(pair: Pair, direction: str) -> str:
    buy = "Delta" if direction == DIR_DELTA_LONG else "Bybit"
    return (f"{pair.asset} {pair.expiry_date_ist} {pair.strike:,} "
            f"{'C' if pair.option_type == CALL else 'P'} · buy {buy}")


@st.fragment(run_every=run_every)
def worksheet_live(pair: Pair, direction: str):
    snap = poller.snapshot()
    dq, bq = snap.venue_quotes("DELTA", (pair.asset,)), snap.venue_quotes("BYBIT", (pair.asset,))
    found, _ = build([pair], dq, bq, fee_rules, (direction,), now_ms(), float(max_age))
    long_i, short_i = (pair.delta, pair.bybit) if direction == DIR_DELTA_LONG else (pair.bybit, pair.delta)
    st.markdown(f"**{pair.asset} {pair.strike:,} {'Call' if pair.option_type == CALL else 'Put'}** · "
                f"buy **{long_i.venue.title()}** `{long_i.symbol}` · sell **{short_i.venue.title()}** "
                f"`{short_i.symbol}`")
    first = "Bybit" if pair.bybit.expiry_ms < pair.delta.expiry_ms else "Delta"
    t1, t2 = st.columns(2)
    t1.markdown(f"**Delta expiry** {fmt_ts(pair.delta.expiry_ms)}  \nin {countdown(pair.delta.expiry_ms)}",
                help="Exact Delta Exchange India settlement time and countdown.")
    t2.markdown(f"**Bybit expiry** {fmt_ts(pair.bybit.expiry_ms)}  \nin {countdown(pair.bybit.expiry_ms)}",
                help="Exact Bybit settlement time and countdown.")
    if pair.match_class != EXACT:
        st.warning(f"CALENDAR_OFFSET: {first} settles {abs(pair.offset_s) / 3600:.1f} h earlier. "
                   "If the short leg settles first in the money you pay it in full, and the later "
                   "long can still expire worthless. If the long settles first, the short is left "
                   "uncovered. This is not arbitrage.")
    if short_i.option_type == CALL:
        st.warning("Short call: loss is open-ended if the legs do not offset (no same-venue wing).")
    if not found:
        st.info("This pair has no executable quote in this direction right now (missing ask/bid "
                "or quarantined book). It will reappear when quotes return.")
        return
    c = found[0]
    grid = pair.grid

    a, b = st.columns([1, 2])
    default_q = float(c.top_size or grid.min_qty)
    target = D(str(a.number_input(f"Target size ({pair.asset})", float(grid.min_qty), None,
                                  default_q, float(grid.step), format="%.3f",
                                  key=f"tq_{c.opportunity_id}", help=H["ws_target"])))
    mode = b.radio("Sizing", ["Underlying-matched", "INR-exposure-matched"], horizontal=True,
                   key="ws_mode", help=H["ws_mode"])
    if mode == "Underlying-matched":
        q_delta = q_bybit = floor_to(target, grid.step)
        residual = D(0)
    else:
        q_delta = floor_to(target, pair.delta.base_step)
        q_bybit, residual = fx_weighted_qty(q_delta, fx_delta, fx_bybit, pair.bybit.base_step)
    if q_delta < pair.delta.min_qty_base or q_bybit < pair.bybit.min_qty_base or q_bybit <= 0:
        st.error("SIZE_INCOMPATIBLE: no feasible size on both venues' order grids for this target.")
        return
    if residual:
        st.caption(f"Bybit leg floored to {q_bybit} {pair.asset}; residual {residual:.6f} "
                   f"{pair.asset} unhedged in INR terms.")

    d_book, b_book = poller.watch_pair(pair)
    if d_book is None or b_book is None:
        st.info("Loading order books… (polled every second while this worksheet is open)")
        return
    if d_book.error or b_book.error:
        st.error(f"Order book unavailable: {d_book.error or b_book.error}")
        return
    is_dl = long_i.venue == "DELTA"
    long_book, short_book = (d_book, b_book) if is_dl else (b_book, d_book)
    q_long, q_short = (q_delta, q_bybit) if is_dl else (q_bybit, q_delta)
    fx_long, fx_short = (fx_delta, fx_bybit) if is_dl else (fx_bybit, fx_delta)
    lf, sf = walk(long_book.asks, q_long), walk(short_book.bids, q_short)
    if lf.insufficient or sf.insufficient:
        st.error(f"INSUFFICIENT_DEPTH: visible depth supports only {lf.filled} {pair.asset} on the "
                 f"buy leg and {sf.filled} {pair.asset} on the sell leg. No full-size estimate shown.")
        return

    gross = scenarios.gross_credit_inr(q_long, lf.vwap, fx_long, q_short, sf.vwap, fx_short)
    fee_l = fee_rules[long_i.venue].for_fills(c.long_q.index_price, lf.consumed)
    fee_s = fee_rules[short_i.venue].for_fills(c.short_q.index_price, sf.consumed)
    fees_inr = (fee_l * fx_long + fee_s * fx_short) if fee_l is not None and fee_s is not None else None
    net = gross - fees_inr if fees_inr is not None else None
    paid = q_long * lf.vwap * fx_long

    k = st.columns(4)
    k[0].metric("Gross entry credit (INR)", f"₹{gross:,.2f}", help=H["ws_gross"])
    k[1].metric("Entry fees incl. GST (INR)", f"₹{fees_inr:,.2f}" if fees_inr is not None else "unknown",
                help=H["ws_fees"])
    k[2].metric("Net opening credit (INR)", f"₹{net:,.2f}" if net is not None else "unknown", help=H["ws_net"])
    k[3].metric("Net premium ratio", f"{net / paid * 100:,.2f}%" if net is not None and paid else "—",
                help=H["ws_ratio"])

    st.markdown("**Manual order instructions** (you place both orders yourself; legs are not atomic)",
                help="Limit prices are the worst book level the size would consume right now.")
    unit_l = "contracts" if is_dl else pair.asset
    unit_s = pair.asset if is_dl else "contracts"
    st.markdown(
        f"1. **{long_i.venue.title()}**: BUY {native_qty(long_i, q_long).normalize():,f} {unit_l} of "
        f"`{long_i.symbol}` (≈{q_long} {pair.asset}), limit ≤ {lf.worst_price:,}, "
        f"VWAP {lf.vwap:,.4f} {long_i.quote_ccy}\n"
        f"2. **{short_i.venue.title()}**: SELL {native_qty(short_i, q_short).normalize():,f} {unit_s} of "
        f"`{short_i.symbol}` (≈{q_short} {pair.asset}), limit ≥ {sf.worst_price:,}, "
        f"VWAP {sf.vwap:,.4f} {short_i.quote_ccy}")
    st.caption("Margin not verified: each venue needs its own collateral; a profitable leg on one "
               "exchange cannot stop liquidation on the other. Revalidate quotes right before entry.")

    st.markdown("**Settlement scenarios (INR)**", help=H["ws_grid"])
    sc1, sc2 = st.columns([1, 2])
    center_on = sc1.radio("Centre grid on", ["Strike", "Current index"], horizontal=True,
                          key="ws_center", help=H["ws_center"])
    shocks_txt = sc2.text_input("Shocks %", "-20,-10,-5,-3,-1,1,3,5,10,20", key="ws_shocks",
                                help=H["ws_shocks"])
    try:
        shocks = [D(x.strip()) for x in shocks_txt.split(",") if x.strip()][:25]
    except InvalidOperation:
        st.error("Shocks must be comma-separated numbers.")
        return
    center = pair.strike if center_on == "Strike" else (c.long_q.index_price or pair.strike)
    lv = scenarios.levels(center, shocks)
    fees_for_pnl = fees_inr or D(0)
    grid_rows = {}
    for s_short in lv:
        grid_rows[f"{short_i.venue.title()} settles {s_short:,.2f}"] = {
            f"{long_i.venue.title()} {s_long:,.2f}": float(scenarios.settlement_pnl_inr(
                pair.option_type, pair.strike, gross, q_long, s_long, fx_long,
                q_short, s_short, fx_short, fees_for_pnl)["total"])
            for s_long in lv}
    sdf = pd.DataFrame(grid_rows).T
    st.dataframe(sdf.style.format("₹{:,.0f}").map(
        lambda v: "color:#3ddc84" if v > 0 else ("color:#ff6b6b" if v < 0 else "")),
        width="stretch", key="ws_grid_table")
    st.caption(f"Rows: sell-leg settlement; columns: buy-leg settlement. Scenario minimum "
               f"₹{sdf.min().min():,.0f} is only the minimum of this grid, not the worst case, "
               "and implies no probability. Includes entry fees; excludes delivery fees, "
               "liquidation and FX moves.")


@st.fragment(run_every=run_every)
def health_view():
    snap = poller.snapshot()
    t = now_ms()
    srcs = list(snap.cat_status) + list(snap.quote_status.values())
    st.dataframe(pd.DataFrame([{
        "Venue": s.venue, "Asset": s.asset, "Feed": s.kind, "State": s.state,
        "OK": s.ok, "Rows": s.count, "Age s": round((t - s.fetched_ms) / 1000, 1), "Error": s.error,
    } for s in srcs]), hide_index=True, width="stretch", key="health_table", column_config={
        "Feed": st.column_config.TextColumn(help="catalog = instrument list (every 5 min); quotes = bulk tickers (about every 1 s)."),
        "State": st.column_config.TextColumn(help="LIVE_REST = polling fine; RATE_LIMITED = venue returned HTTP 429, backing off; DISCONNECTED = network/HTTP error."),
        "Rows": st.column_config.NumberColumn(help="Instruments or tickers received in the last successful poll."),
        "Age s": st.column_config.NumberColumn(help="Seconds since this feed last finished a poll."),
        "Error": st.column_config.TextColumn(help="Last error message, if any. HTTP 403 from Bybit usually means the server's region is blocked."),
    })
    pairs, cands, positive, shown, stats = scan(snap)
    st.write(f"Matched pairs: {len(pairs)} · candidates: {len(cands)} · no quote: {stats['no_quote']} · "
             f"stale: {stats['stale']} · quarantined: {stats['invalid']} · "
             f"catalog version {snap.catalog_version} · quote updates {snap.quote_version:,}")
    api_rates = sorted({(i.taker_rate, i.premium_cap) for a in ASSETS for i in snap.delta_cat.get(a, [])
                        if i.taker_rate is not None}, key=str)
    st.write("Delta India products API fee fields (taker rate / premium cap): "
             + ", ".join(f"{r} / {c_}" for r, c_ in api_rates))
    if any(r != fee_rules["DELTA"].rate or c_ != fee_rules["DELTA"].cap for r, c_ in api_rates):
        st.markdown('<div class="ocs-warn">FEE_UNVERIFIED: configured Delta fee differs from the '
                    'rates the Delta API reports.</div>', unsafe_allow_html=True)
    st.caption("Transport: REST polling in background threads (no WebSocket). One poller per server "
               "process serves all viewers; it pauses after 90 s without viewers. Delta limit is "
               "20,000 weight / 5 min per IP; polling uses about 2,700.")


if view == "Scanner":
    scanner_view()

elif view == "Worksheet":
    snap = poller.snapshot()
    pair_by_id = {pr.pair_id: pr for a in ASSETS for pr in snap.pairs.get(a, [])}
    if "last_shown" not in st.session_state:
        st.session_state.last_shown = [(c.opportunity_id, c.pair, c.direction) for c in scan(snap)[3]]
    options = {oid: (pr, d) for oid, pr, d in st.session_state.last_shown}
    sel = st.session_state.get("ws_pick")
    if sel and sel not in options:  # keep the user's pick even if it left the scanner
        pid, _, d = sel.rpartition("|")
        if pid in pair_by_id:
            options = {sel: (pair_by_id[pid], d), **options}
    if not options:
        st.info("No scanner rows right now. Rows from the Scanner view appear here.")
    else:
        pick = st.selectbox("Opportunity", list(options), key="ws_pick",
                            format_func=lambda o: ws_label(*options[o]), help=H["ws_pick"])
        st.caption("The list is taken from the Scanner when you open this view; the worksheet "
                   "itself refreshes every second.")
        worksheet_live(*options[pick])

elif view == "System health":
    health_view()

else:
    st.markdown("""
**What this tool is.** A read-only scanner of public quotes. It never asks for API keys and never
places orders.

**Why a positive Diff is not free money.**
- Delta BTC/ETH options settle at 12:00 UTC (XAUT 16:00 UTC); Bybit options settle at 08:00 UTC.
  Same IST date ≠ same settlement instant (`CALENDAR_OFFSET`).
- Delta India prices in USD (INR at a fixed rate); Bybit settles in USDT (`CURRENCY_BASIS`).
- Each venue uses its own settlement index, margin and liquidation engine. Collateral is not shared.
- Top-of-book size is shown liquidity, not reserved liquidity, and is shared with every other viewer.
- Fees are estimates for a default tier; Net is unknown when an input is missing.

**How the live refresh works.** A background poller fetches each venue's bulk ticker feed for each
asset about once a second (6 feeds, in parallel threads). The page is drawn once; only the cards,
status line and table re-render every second from memory, so the page does not reload.
""")
