from __future__ import annotations

import io
import time
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import yfinance as yf

st.set_page_config(
    page_title="NIFTY 500 Candle Scanner",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

NIFTY500_URLS = [
    "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
]
PATTERNS = [
    "Bullish Engulfing",
    "Bearish Engulfing",
    "Hammer",
    "Shooting Star",
]


def normalize_ohlc(frame: pd.DataFrame) -> pd.DataFrame:
    """Return a clean OHLCV frame regardless of yfinance's column layout."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    df = frame.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # Caller should select a ticker before passing a multi-ticker frame.
        return pd.DataFrame()
    df.columns = [str(c).strip().title() for c in df.columns]
    required = ["Open", "High", "Low", "Close"]
    if not all(c in df.columns for c in required):
        return pd.DataFrame()
    keep = required + (["Volume"] if "Volume" in df.columns else [])
    df = df[keep].copy()
    for col in keep:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=required)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def extract_ticker_frame(download: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if download is None or download.empty:
        return pd.DataFrame()
    if not isinstance(download.columns, pd.MultiIndex):
        return normalize_ohlc(download)
    for level in (0, 1):
        values = download.columns.get_level_values(level)
        if ticker in values:
            return normalize_ohlc(download.xs(ticker, axis=1, level=level))
    return pd.DataFrame()


def candle_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """Add four transparent, body/wick-based candlestick pattern flags."""
    out = normalize_ohlc(df)
    if out.empty or len(out) < 2:
        return out.assign(**{p: False for p in PATTERNS})

    o, h, l, c = (out[x] for x in ["Open", "High", "Low", "Close"])
    body = (c - o).abs()
    candle_range = (h - l).replace(0, pd.NA)
    upper = h - pd.concat([o, c], axis=1).max(axis=1)
    lower = pd.concat([o, c], axis=1).min(axis=1) - l
    prev_o, prev_c = o.shift(1), c.shift(1)

    prev_bear = prev_c < prev_o
    prev_bull = prev_c > prev_o
    curr_bull = c > o
    curr_bear = c < o

    # Engulfing: current real body fully covers previous real body.
    bullish = (
        prev_bear & curr_bull &
        (o <= prev_c) & (c >= prev_o) &
        (body > 0)
    )
    bearish = (
        prev_bull & curr_bear &
        (o >= prev_c) & (c <= prev_o) &
        (body > 0)
    )

    # Avoid tiny/doji bodies; wick must dominate the real body.
    non_doji = (body > 0) & ((body / candle_range) <= 0.40)
    hammer = (
        non_doji & (lower >= 2.0 * body) &
        (upper <= 0.60 * body) &
        ((pd.concat([o, c], axis=1).max(axis=1) - l) / candle_range >= 0.60)
    )
    shooting = (
        non_doji & (upper >= 2.0 * body) &
        (lower <= 0.60 * body) &
        ((h - pd.concat([o, c], axis=1).min(axis=1)) / candle_range >= 0.60)
    )

    out["Bullish Engulfing"] = bullish.fillna(False)
    out["Bearish Engulfing"] = bearish.fillna(False)
    out["Hammer"] = hammer.fillna(False)
    out["Shooting Star"] = shooting.fillna(False)
    # EMA is calculated from the same 5-minute close series used by the scanner.
    out["EMA 9"] = c.ewm(span=9, adjust=False, min_periods=9).mean()
    # Simple context only; it is descriptive, not part of pattern recognition.
    out["Trend Context"] = "Sideways"
    down = c.shift(1) < c.shift(4)
    up = c.shift(1) > c.shift(4)
    out.loc[down.fillna(False), "Trend Context"] = "Prior downtrend"
    out.loc[up.fillna(False), "Trend Context"] = "Prior uptrend"
    return out


@st.cache_data(ttl=7 * 24 * 60 * 60, show_spinner=False)
def load_constituents() -> pd.DataFrame:
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/csv,application/csv,*/*",
        "Referer": "https://www.niftyindices.com/",
    }
    errors = []
    for url in NIFTY500_URLS:
        try:
            response = requests.get(url, headers=headers, timeout=20)
            response.raise_for_status()
            raw = pd.read_csv(io.BytesIO(response.content))
            raw.columns = [str(c).strip() for c in raw.columns]
            symbol_col = next((c for c in raw.columns if c.lower() == "symbol"), None)
            name_col = next((c for c in raw.columns if c.lower() == "company name"), None)
            if not symbol_col:
                raise ValueError("CSV does not contain a Symbol column")
            cols = {"Symbol": symbol_col}
            if name_col:
                cols["Company"] = name_col
            else:
                raw["Company"] = raw[symbol_col]
                cols["Company"] = "Company"
            result = raw[[cols["Symbol"], cols["Company"]]].copy()
            result.columns = ["Symbol", "Company"]
            result["Symbol"] = result["Symbol"].astype(str).str.strip()
            result["Company"] = result["Company"].astype(str).str.strip()
            result = result[result["Symbol"].str.match(r"^[A-Z0-9&-]+$")]
            result = result.drop_duplicates("Symbol").reset_index(drop=True)
            if len(result) < 400:
                raise ValueError(f"Expected around 500 constituents, received {len(result)}")
            return result
        except Exception as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("Could not load the official NIFTY 500 constituent CSV. " + " | ".join(errors))


@st.cache_data(ttl=15 * 60, show_spinner=False)
def download_prices(symbols: tuple[str, ...], period: str, interval: str) -> dict:
    """Download in batches to reduce Yahoo Finance requests."""
    result = {}
    batch_size = 40
    for start in range(0, len(symbols), batch_size):
        batch = list(symbols[start:start + batch_size])
        tickers = [f"{symbol}.NS" for symbol in batch]
        try:
            data = yf.download(
                tickers=tickers,
                period=period,
                interval=interval,
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=True,
                timeout=30,
            )
            for symbol, ticker in zip(batch, tickers):
                frame = extract_ticker_frame(data, ticker)
                if not frame.empty:
                    result[symbol] = frame
        except Exception:
            # A failed batch should not stop the rest of the universe.
            for symbol, ticker in zip(batch, tickers):
                try:
                    one = yf.download(
                        ticker, period=period, interval=interval,
                        auto_adjust=False, progress=False, threads=False,
                        timeout=20,
                    )
                    frame = extract_ticker_frame(one, ticker)
                    if not frame.empty:
                        result[symbol] = frame
                    time.sleep(0.15)
                except Exception:
                    continue
    return result


def scan_universe(
    constituents: pd.DataFrame,
    period: str,
    interval: str,
    lookback: int,
    selected_patterns: list[str],
    progress_bar,
    status,
) -> tuple[pd.DataFrame, int]:
    symbols = tuple(constituents["Symbol"].astype(str).tolist())
    price_data = download_prices(symbols, period, interval)
    rows = []
    scanned = len(price_data)
    company_map = dict(zip(constituents["Symbol"], constituents["Company"]))
    for i, (symbol, frame) in enumerate(price_data.items(), start=1):
        enriched = candle_patterns(frame)
        if enriched.empty:
            continue
        recent = enriched.tail(lookback)
        for pattern in selected_patterns:
            hits = recent[recent[pattern]].copy()
            # Bullish patterns must close above EMA 9; bearish patterns below it.
            if pattern in ("Bullish Engulfing", "Hammer"):
                hits = hits[hits["Close"] > hits["EMA 9"]]
            else:
                hits = hits[hits["Close"] < hits["EMA 9"]]
            for timestamp, candle in hits.iterrows():
                rows.append({
                    "Date": pd.Timestamp(timestamp).strftime("%Y-%m-%d"),
                    "Symbol": symbol,
                    "Company": company_map.get(symbol, symbol),
                    "Pattern": pattern,
                    "Close": float(candle["Close"]),
                    "EMA 9": float(candle["EMA 9"]) if pd.notna(candle["EMA 9"]) else None,
                    "Change %": (
                        float((candle["Close"] / enriched["Close"].shift(1).loc[timestamp] - 1) * 100)
                        if timestamp in enriched.index and enriched.index.get_loc(timestamp) > 0
                        else None
                    ),
                    "Volume": int(candle["Volume"]) if "Volume" in candle.index and pd.notna(candle["Volume"]) else 0,
                    "Trend Context": candle.get("Trend Context", "—"),
                })
        if i % 20 == 0 or i == scanned:
            progress_bar.progress(i / max(scanned, 1))
            status.write(f"Evaluated {i:,} of {scanned:,} downloaded symbols…")
    results = pd.DataFrame(rows)
    if not results.empty:
        results = results.sort_values(["Date", "Pattern", "Symbol"], ascending=[False, True, True])
    return results, scanned


def render_candlestick_chart(frame: pd.DataFrame, symbol: str):
    data = normalize_ohlc(frame).tail(100)
    fig = go.Figure(data=[go.Candlestick(
        x=data.index, open=data["Open"], high=data["High"],
        low=data["Low"], close=data["Close"], name=symbol,
        increasing_line_color="#16a34a", decreasing_line_color="#dc2626",
    )])
    fig.update_layout(
        title=f"{symbol} · latest 100 candles",
        xaxis_title="Date", yaxis_title="Price (INR)",
        height=480, xaxis_rangeslider_visible=False,
        margin=dict(l=10, r=10, t=50, b=10),
    )
    st.plotly_chart(fig, use_container_width=True)


st.title("📈 NIFTY 500 Candlestick Scanner")
st.caption("Scan NSE-listed NIFTY 500 stocks for bullish/bearish engulfing, hammer and shooting star patterns using Yahoo Finance OHLC data.")

with st.sidebar:
    st.header("Scan settings")
    interval_label = "5-minute"
    interval = "5m"
    period_label = st.selectbox("Intraday history", ["5 days", "30 days", "60 days"], index=1)
    period = {"5 days": "5d", "30 days": "1mo", "60 days": "60d"}[period_label]
    st.caption("Yahoo Finance generally limits 5-minute history to the most recent 60 days.")
    lookback = st.slider("Find patterns from last N candles", 1, 20, 5)
    selected_patterns = st.multiselect("Patterns", PATTERNS, default=PATTERNS)
    trend_filter = st.checkbox("Apply reversal trend context filter", value=False)
    run_scan = st.button("🔍 Scan NIFTY 500", type="primary", use_container_width=True)
    st.divider()
    st.caption("Data sources: NSE Indices (constituents) + Yahoo Finance (prices).")

st.markdown(
    "**Signal rules (5-minute candles):** Bullish Engulfing and Hammer require the candle close "
    "to be above EMA 9. Bearish Engulfing and Shooting Star require the candle close to be below EMA 9. "
    "EMA 9 is calculated from 5-minute closing prices. These are technical pattern flags, not trade recommendations."
)

if "scan_results" not in st.session_state:
    st.session_state.scan_results = None
if "scan_meta" not in st.session_state:
    st.session_state.scan_meta = None

if run_scan:
    if not selected_patterns:
        st.warning("Select at least one candlestick pattern.")
    else:
        try:
            with st.spinner("Loading current NIFTY 500 constituents…"):
                constituents = load_constituents()
            st.info(f"Loaded {len(constituents):,} current constituents. Downloading Yahoo Finance prices in batches…")
            progress = st.progress(0)
            status = st.empty()
            results, scanned = scan_universe(
                constituents, period, interval, lookback,
                selected_patterns, progress, status,
            )
            if trend_filter and not results.empty:
                allowed = {
                    "Hammer": "Prior downtrend",
                    "Bullish Engulfing": "Prior downtrend",
                    "Shooting Star": "Prior uptrend",
                    "Bearish Engulfing": "Prior uptrend",
                }
                results = results[
                    results.apply(lambda r: r["Trend Context"] == allowed.get(r["Pattern"]), axis=1)
                ]
            st.session_state.scan_results = results
            st.session_state.scan_meta = {
                "universe": len(constituents), "downloaded": scanned,
                "period": period_label, "timeframe": interval_label,
                "lookback": lookback, "asof": date.today().isoformat(),
            }
            progress.empty()
            status.empty()
        except Exception as exc:
            st.error(f"Scan could not be completed: {exc}")

results = st.session_state.scan_results
meta = st.session_state.scan_meta
if meta:
    st.caption(
        f"Last scan: {meta['asof']} · {meta['timeframe']} candles · {meta['period']} history · "
        f"last {meta['lookback']} candles · {meta['downloaded']}/{meta['universe']} symbols downloaded"
    )
if results is not None:
    if results.empty:
        st.warning("No selected patterns found in the chosen lookback window, or Yahoo Finance returned no usable data.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total signals", f"{len(results):,}")
        c2.metric("Stocks with signals", f"{results['Symbol'].nunique():,}")
        c3.metric("Bullish signals", int(results["Pattern"].isin(["Bullish Engulfing", "Hammer"]).sum()))
        c4.metric("Bearish signals", int(results["Pattern"].isin(["Bearish Engulfing", "Shooting Star"]).sum()))

        st.subheader("Pattern matches")
        pattern_filter = st.multiselect("Filter results", PATTERNS, default=PATTERNS, key="result_patterns")
        display = results[results["Pattern"].isin(pattern_filter)].copy()
        display["Close"] = display["Close"].map(lambda x: f"₹{x:,.2f}")
        display["EMA 9"] = display["EMA 9"].map(lambda x: "—" if pd.isna(x) else f"₹{x:,.2f}")
        display["Change %"] = display["Change %"].map(lambda x: "—" if pd.isna(x) else f"{x:+.2f}%")
        st.dataframe(display, use_container_width=True, hide_index=True)
        csv = results.to_csv(index=False).encode("utf-8")
        st.download_button("⬇️ Download signals as CSV", csv, "nifty500_candlestick_signals.csv", "text/csv")

        st.subheader("Inspect a stock")
        choices = sorted(results["Symbol"].unique().tolist())
        selected_symbol = st.selectbox("Stock", choices)
        if selected_symbol:
            try:
                chart_data = yf.download(
                    f"{selected_symbol}.NS", period=period, interval=interval,
                    auto_adjust=False, progress=False, threads=False,
                )
                chart_frame = extract_ticker_frame(chart_data, f"{selected_symbol}.NS")
                if not chart_frame.empty:
                    render_candlestick_chart(chart_frame, selected_symbol)
                else:
                    st.info("Chart data is currently unavailable for this symbol.")
            except Exception as exc:
                st.info(f"Could not load chart: {exc}")

st.divider()
st.caption(
    "Important: Yahoo Finance data may be delayed, incomplete or unavailable for some symbols. "
    "The scanner uses Yahoo Finance 5-minute data; the newest bar may still be forming during market hours. "
    "Wait for the 5-minute candle to close before acting. Intraday data may be delayed, incomplete or rate-limited. "
    "Verify signals independently before making investment decisions. Not financial advice."
)
