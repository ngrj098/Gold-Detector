"""Tooltip text for every control, card and column. Markdown is allowed."""

H = {
    # ---------------------------------------------------------------- filters
    "asset": (
        "Which underlying to scan. Delta Exchange India and Bybit both list BTC, ETH and XAUT "
        "(tokenised gold) options. Only contracts listed on **both** venues can appear. "
        "Changing this reloads the page; quotes for all three assets are polled in the "
        "background anyway, so switching is instant."),
    "expiry": (
        "Filter by expiry **date in IST** (DD-MM-YYYY). Contracts are matched when asset, call/put, strike and "
        "IST expiry date are equal. The exact settlement times can still differ: Bybit settles "
        "at 08:00 UTC (13:30 IST); Delta settles BTC/ETH at 12:00 UTC (17:30 IST) and XAUT at "
        "16:00 UTC (21:30 IST)."),
    "type": "Calls, puts or both. A call and a put are never matched with each other.",
    "sort": (
        "Row order. **Biggest diff $**: largest sell bid − buy ask per 1 unit of underlying. "
        "**Biggest diff %**: diff relative to the price you pay. **Best net**: diff after "
        "estimated fees (rows with unknown fees go last). **Soonest expiry**: earliest of the two "
        "settlement times first. Ties are broken by symbol so rows do not jump around."),
    "min_diff": (
        "Hide rows whose Diff $ (sell-venue bid − buy-venue ask, USD per 1 unit of underlying) "
        "is below this value. Only positive diffs are shown at all."),
    "min_pct": "Hide rows whose Diff % (Diff $ ÷ buy-venue ask × 100) is below this value.",
    "min_price": (
        "Hide rows where the option you would buy costs less than this (its ask, USD per 1 unit "
        "of underlying). Useful to drop very cheap far-OTM options whose % looks huge."),
    "pause": (
        "Freeze the live refresh so you can read the table. Background polling keeps running; "
        "press Resume to jump back to the latest data."),
    # ---------------------------------------------------------------- sidebar
    "direction": (
        "**Buy Delta → sell Bybit**: Diff = Bybit bid − Delta ask. "
        "**Buy Bybit → sell Delta**: Diff = Delta bid − Bybit ask. "
        "**Both**: evaluates each matched contract in both directions; the *Buy on* column "
        "says which venue you would buy on."),
    "max_age": (
        "A row is flagged STALE when the older of its two quotes is older than this many seconds "
        "(measured from the exchange timestamp to now). Stale rows are hidden unless "
        "'Show stale rows' is ticked. Delta's ticker snapshot itself is typically ~3 s old."),
    "show_stale": "Show rows whose quotes are older than Max quote age, for diagnosis. Their Age s value shows how old they are; they are not actionable.",
    "hide_calls": (
        "Hide rows that would sell a call. If the two legs get out of sync (different settlement "
        "times or indices, one leg liquidated), a short call's loss has no upper limit."),
    "fee_model": (
        "Preset for the taker-fee estimate used in **Net**. Formula per leg, per 1 unit of "
        "underlying: min(rate × index price, cap × option premium) × (1 + GST). "
        "**Documented**: Delta India 0.01% / 3.5% cap, Bybit 0.03% / 7% cap, +18% GST. "
        "**Screenshot-compatible**: reproduces the reference image's Net column "
        "(Delta 0.03% / 10% cap, no GST). Every value below can be edited."),
    "d_rate": "Delta fee as a % of the index (spot) price per 1 unit of underlying. Delta's API reports 0.01% taker.",
    "d_cap": "Delta fee cap as a % of the option premium. The fee is the smaller of the rate-based fee and this cap.",
    "b_rate": "Bybit fee as a % of the index price per 1 unit of underlying. Non-VIP taker is 0.03%.",
    "b_cap": "Bybit fee cap as a % of the option premium (7% standard; Bybit sometimes runs lower caps for short-dated options).",
    "gst": "Indian GST added on top of the trading fee of both legs (18% by default). Applied to fees only, never to premium or profit.",
    "fx_delta": "INR per USD used to value the Delta leg. Delta Exchange India converts at a fixed rate (85).",
    "fx_bybit": (
        "INR per USDT used to value the Bybit leg. This is **your assumption**: 104 is the spec's "
        "example, not a live rate. Used only in the Worksheet."),
    # ---------------------------------------------------------------- metric cards
    "m_matched": (
        "Number of contract pairs listed on both venues for the current Asset / Expiry / Type "
        "filters (same asset, call/put, strike and IST expiry date)."),
    "m_dearer": (
        "How many matched pairs currently have a positive Diff in the selected direction(s), "
        "before your Min diff / Min % / Min price filters."),
    "m_rows": "Rows left after all filters, i.e. what the table shows.",
    "m_best": (
        "Largest estimated **Net** among shown rows with the same exact expiry, fresh quotes "
        "and compatible size. Calendar spreads do not qualify. Currency and execution risk remain."),
    "m_refresh": (
        "The table refreshes in place every second from an in-memory snapshot. A background "
        "poller fetches each venue/asset ticker feed about once a second, shared by all viewers."),
    # ---------------------------------------------------------------- table columns
    "c_asset": "Underlying: BTC, ETH or XAUT.",
    "c_expiry": "Expiry date in IST (DD-MM-YYYY). Cal marks contracts with different settlement times; see Risks & notes.",
    "c_strike": "Strike price in USD. Must be identical on both venues to match.",
    "c_cp": "Call or Put.",
    "c_dbid": "Best bid on Delta Exchange India, USD per 1 unit of underlying (Delta contracts are 0.001 BTC, 0.01 ETH, 0.001 XAUT).",
    "c_dask": "Best ask on Delta Exchange India, USD per 1 unit of underlying.",
    "c_bbid": "Best bid on Bybit, USDT per 1 unit of underlying.",
    "c_bask": "Best ask on Bybit, USDT per 1 unit of underlying.",
    "c_buy": "Venue where you would buy (pay the ask). You would sell on the other venue (hit its bid).",
    "c_diff": "Sell-venue bid − buy-venue ask, per 1 unit of underlying. Green when positive.",
    "c_pct": "Diff $ ÷ buy-venue ask × 100. A premium ratio, not a return on margin or capital.",
    "c_net": (
        "Diff $ − estimated taker fees on both legs (sidebar fee model, including GST). "
        "Empty if an index price was missing, so the fee is unknown."),
    "c_risk": (
        "Why this is not risk-free. **Calendar ±Nh**: Delta minus Bybit settlement time. "
        "**USD/USDT**: legs settle in different currencies. **short call**: open-ended loss if "
        "legs desync. **no size**: top-of-book sizes do not fit both order grids. **STALE**: old quote."),
    "c_size": (
        "Largest size, in underlying units, available at the top of both books (buy-venue ask "
        "size vs sell-venue bid size), floored to a step both venues accept (e.g. 0.01 BTC). "
        "Visible liquidity only; it is shared with everyone else."),
    "c_age": "Age in seconds of the older of the two quotes, from the exchange timestamp.",
    # ---------------------------------------------------------------- worksheet
    "ws_pick": "Pick a scanner row. Its quotes, order books and P&L grid then refresh every second.",
    "ws_target": (
        "Size in underlying units. It is floored to a step both venues accept: Delta trades in "
        "contracts (0.001 BTC each), Bybit in 0.01 BTC steps for BTC."),
    "ws_mode": (
        "**Underlying-matched**: same coin amount on both venues. "
        "**INR-exposure-matched**: Bybit size = Delta size × Delta FX ÷ Bybit FX, floored to "
        "Bybit's step, so both legs have similar INR exposure; the leftover is shown."),
    "ws_gross": "Premium received on the sell leg minus premium paid on the buy leg, each walked through the visible order book and converted to INR.",
    "ws_fees": "Taker fees for every order-book level consumed, plus GST, converted to INR. Settlement/delivery fees are not included.",
    "ws_net": "Gross entry credit − entry fees. This is what you collect up front, not a locked-in profit.",
    "ws_ratio": "Net opening credit ÷ premium paid on the buy leg. Not a return on the margin both venues will demand.",
    "ws_center": "Centre the scenario grid on the strike or on the current index price.",
    "ws_shocks": "Comma-separated % moves applied to the centre level, used for both venues' settlement prices.",
    "ws_grid": (
        "Total INR P&L if the sell venue settles at the row price and the buy venue at the column "
        "price. Because the venues settle at different times, the two prices can differ. "
        "Includes entry credit and fees; excludes delivery fees, FX moves and liquidation."),
}
