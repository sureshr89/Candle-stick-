# NIFTY 500 Candlestick Scanner

A Streamlit app that scans the current NIFTY 500 constituents for:

- Bullish Engulfing
- Bearish Engulfing
- Hammer
- Shooting Star

Prices are downloaded from Yahoo Finance using `.NS` NSE ticker suffixes. The constituent list is fetched from the official [NIFTY Indices constituent CSV](https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv), with an NSE archives fallback.

## Run locally

Python 3.10+ is recommended.

```bash
git clone https://github.com/sureshr89/Candle-stick-.git
cd Candle-stick-
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Open the local URL printed by Streamlit (usually http://localhost:8501).

## Features

- 5-minute intraday candles (Yahoo Finance intraday history is generally limited to 60 days)
- 5-day, 30-day or 60-day intraday history
- Search signals across the current NIFTY 500 list
- Select any combination of the four patterns
- Look back across the latest 1–20 candles
- Optional prior-trend context filter
- Results table, downloadable CSV and stock candlestick chart
- Cached constituents and price data to reduce repeat requests

## Pattern definitions

- **Bullish engulfing:** a bullish candle whose real body covers the previous bearish candle's real body.
- **Bearish engulfing:** a bearish candle whose real body covers the previous bullish candle's real body.
- **Hammer:** lower shadow at least 2× the real body, small upper shadow (at most 0.6× body), and body in the upper portion of the candle range.
- **Shooting star:** upper shadow at least 2× the real body, small lower shadow (at most 0.6× body), and body in the lower portion of the candle range.

## EMA 9 confirmation

All signals use 5-minute candles and a 9-period exponential moving average calculated from 5-minute closes:

- Bullish Engulfing and Hammer are reported only when the signal candle closes **above EMA 9**.
- Bearish Engulfing and Shooting Star are reported only when the signal candle closes **below EMA 9**.

The latest intraday bar may still be forming while the market is open. Confirm the 5-minute candle has closed before treating a displayed match as a signal.

The optional trend filter uses a simple four-candle price comparison as context. It is not a predictive model.

## Notes and limitations

- Yahoo Finance is an unofficial data source. Symbols may occasionally be missing, delayed, rate-limited or unavailable.
- NIFTY 500 constituents are refreshed from the official CSV every seven days by Streamlit's cache.
- Scans run in batches to reduce request overhead; a full-universe scan may take several minutes.
- The latest available 5-minute candle is used; during market hours it may be incomplete.
- Candlestick patterns alone do not establish a trading edge. This tool is for research and education, not financial advice.

## Deployment

Deploy this repository on [Streamlit Community Cloud](https://share.streamlit.io/), select `app.py` as the entry point, and use `requirements.txt` for dependencies.


## NIFTY 50 F&O signals using Dhan

A separate read-only Streamlit dashboard is available for NIFTY index options. It analyses Dhan option-chain OI/OI-change, volume, IV, Greeks and top bid/ask alongside NIFTY candles, EMA 9/20, VWAP, ATR and candlestick patterns. It currently proposes only paper Iron Condor candidates when the configured neutral-regime, IV/RV and four-leg liquidity filters pass; otherwise it reports NO TRADE.

Install the additional dependency and follow credential setup in DHAN_SIGNAL_ENGINE.md:

    pip install -r requirements.txt -r requirements-dhan.txt
    streamlit run nifty_signal_app.py

Set DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN as local environment variables. Never commit credentials. This dashboard does not place orders and is not order-ready: lot-size/margin, costs, slippage and execution revalidation remain to be implemented and backtested.
