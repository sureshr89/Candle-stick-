# Dhan NIFTY 50 F&O signal generation

This is an additional read-only Streamlit dashboard. It does not change the existing NIFTY 500 candlestick scanner.

## Install and run

Python 3.10+:

    pip install -r requirements.txt -r requirements-dhan.txt

Set credentials locally; never commit them.

macOS/Linux:

    export DHAN_CLIENT_ID="your-client-id"
    export DHAN_ACCESS_TOKEN="your-current-access-token"
    streamlit run nifty_signal_app.py

Windows PowerShell:

    $env:DHAN_CLIENT_ID="your-client-id"
    $env:DHAN_ACCESS_TOKEN="your-current-access-token"
    streamlit run nifty_signal_app.py

A Dhan Data API plan and valid current access token are required for market-data calls. Follow Dhan's current authentication/token renewal rules.

## Signal design

- NIFTY index candles: 5-minute by default; only fully closed candles are evaluated. New entries are restricted to 10:00-11:30 IST, and expiry-day entries are disabled.
- Indicators: EMA 9/20, session VWAP, ATR(14), relative volume, engulfing/hammer/shooting-star patterns.
- Option chain: CE/PE OI, OI-change field if returned, volume, IV, Greeks, top bid/ask and displayed quantities.
- Market context: price/VWAP/EMA alignment, recent breakout, candle pattern and relative volume.
- First strategy version proposes only a defined-risk Iron Condor candidate in a range-bound/neutral regime when ATM IV is above a realised-volatility proxy by the configured research threshold.
- Strike selection: CE/PE short legs use absolute-delta bands; protective wings are selected at the configured distance.
- Liquidity: every leg must have valid two-sided quotes, non-crossed market, spread within the configured percentage, positive displayed quantities, volume and OI.
- Premium estimates use bid prices for sells and ask prices for buys.

## Important limitations

- A current option-chain response is a snapshot. This app does not persist an intraday time series of option-chain snapshots. Do not interpret the broker's oi_change field as an intraday delta unless Dhan explicitly defines it that way.
- Not order-ready: lot size, margin, brokerage, statutory charges, slippage and revalidation immediately before execution are not calculated.
- Four-leg quote checks do not guarantee simultaneous fills. No order placement is included.
- IV/RV comparison and regime thresholds are unvalidated heuristics, not demonstrated trading edges. Backtest with expired options and paper-trade before considering live capital.
- Missing, stale or incomplete data, or any leg failing liquidity checks, must result in NO TRADE.
