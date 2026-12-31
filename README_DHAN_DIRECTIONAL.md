# Dhan directional option-buy signal engine

This module adds a **directional long-options research workflow** to the existing candlestick scanner.

## Scope
- NIFTY 50 and BANK NIFTY index option buying (BUY CE / BUY PE).
- DhanHQ v2 read-only market data: option chain, quotes and intraday candles.
- Trend/price-action confirmation: EMA 9/21, VWAP, prior-candle breakout, relative volume and simple candlestick patterns.
- Option selection: near-ATM delta preference, premium band and liquidity filters.
- Output: paper signal, option side/strike, estimated entry, stop, targets, quantity and reasons.
- No order placement, modification or cancellation is implemented.

## Install
```bash
pip install -r requirements.txt
```

## Credentials
Set credentials locally; never commit tokens:
```bash
export DHAN_CLIENT_ID="your-client-id"
export DHAN_ACCESS_TOKEN="your-access-token"
streamlit run directional_options_app.py
```
On Windows PowerShell:
```powershell
$env:DHAN_CLIENT_ID="your-client-id"
$env:DHAN_ACCESS_TOKEN="your-access-token"
streamlit run directional_options_app.py
```

## Configure carefully
In the app, verify the current underlying security IDs, exchange segments, option expiry and lot size against Dhan's current security master. Defaults are examples only and must not be assumed correct. Index candle data and option-chain underlying identifiers can use different segments/IDs.

## Signal rules
A bullish candidate requires close above VWAP, EMA 9 above EMA 21, a close above the prior candle high and relative volume confirmation. A bearish candidate mirrors those conditions. OI is only supporting context: the current option-chain snapshot provides OI but not reliable intraday OI change history by itself. Do not infer call writing/put writing from a single OI snapshot.

A qualifying candidate must also pass bid/ask, spread, volume, OI, IV and premium checks. Option buying uses the ask as a conservative entry estimate. The app computes an illustrative premium stop and R-multiple targets. Actual fill, slippage, brokerage, taxes, lot size, market depth and risk must be verified before any manual trade.

## Known limitations / next engineering steps
- The first UI is a read-only snapshot workflow, not a persistent websocket stream.
- The in-progress candle exclusion assumes Dhan candle timestamps represent candle start; verify this against the current API response for the selected interval.
- A CSV-based intraday backtester is included in `dhan_signal_engine/backtest.py`. It expects timestamp-aligned underlying candles and option candles (one expiry/session at a time), enters on the next option bar open, models slippage, and assumes stop-first if stop and target are both touched in one bar. It is not yet an automated Dhan expired-options downloader.
- MCX can be selected in the UI, but requires a valid commodity future underlying security ID, MCX_COMM segment, expiry and current contract lot size from Dhan's instrument master. Validate commodity option-chain response fields separately before use.
- The app uses manually refreshed REST snapshots, not a persistent WebSocket stream. OI change is estimated between manual refreshes in the same Streamlit session; the first refresh has no OI-change comparison.
- Current risk sizing is a research guardrail, not a guarantee of maximum loss; gaps, slippage, spread widening and execution can exceed estimates.

## Run tests
```bash
pytest -q
```
