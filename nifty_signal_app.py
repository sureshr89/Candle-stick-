"""Streamlit dashboard for Dhan NIFTY F&O research signals (paper-only)."""
from __future__ import annotations
import json
from datetime import datetime
import pandas as pd
import streamlit as st
from dhan_nifty_adapter import DhanDataClient
from nifty_signal_engine import generate_signal, normalize_option_chain

st.set_page_config(page_title="NIFTY F&O Signal Engine", page_icon="📊", layout="wide")
st.title("NIFTY 50 F&O — Dhan Signal Engine")
st.caption("Read-only research dashboard. It does not place, modify or cancel orders.")
with st.sidebar:
    st.header("Connection")
    st.write("Credentials are read from environment variables:")
    st.code("DHAN_CLIENT_ID\nDHAN_ACCESS_TOKEN", language="text")
    interval = st.selectbox("Candle timeframe", [5, 15], index=0)
    history_days = st.selectbox("Candle history (calendar days)", [2, 5], index=0)
    expiry_override = st.text_input("Expiry override (YYYY-MM-DD, optional)", value="").strip()
    refresh = st.button("Fetch Dhan data & generate signal", type="primary", use_container_width=True)
    st.caption("Dhan Data API plan and a valid current access token are required.")

if "last_signal" not in st.session_state:
    st.session_state.last_signal = None
if refresh:
    try:
        with st.spinner("Connecting to Dhan and reading NIFTY data…"):
            client = DhanDataClient()
            expiries = client.expiries()
            if not expiries:
                raise RuntimeError("Dhan returned no available NIFTY option expiries.")
            expiry = expiry_override or expiries[0]
            if expiry not in expiries:
                raise ValueError("Expiry is not in the available Dhan expiry list.")
            chain, spot = normalize_option_chain(client.option_chain(expiry))
            candles = client.candles(interval=interval, days=history_days)
            signal = generate_signal(candles, chain, spot, expiry)
            st.session_state.last_signal = {"signal": signal, "chain": chain, "candles": candles,
                                            "fetched_at": datetime.now().astimezone().isoformat()}
    except Exception as exc:
        st.error(f"Could not generate signal: {exc}")
        st.info("Check your Dhan Data API plan, current token, network and API permissions. Never paste your token into this chat.")

snapshot = st.session_state.last_signal
if snapshot:
    signal = snapshot["signal"]
    st.caption(f"Data fetched: {snapshot['fetched_at']} · Expiry: {signal.get('expiry', '—')}")
    if signal.get("decision") == "PAPER SIGNAL":
        st.success("PAPER SIGNAL — IRON CONDOR candidate. No order was sent.")
    else:
        st.warning(f"{signal.get('decision', 'NO TRADE')}: {signal.get('reason', 'No eligible setup.')}")
    cols = st.columns(4)
    cols[0].metric("NIFTY spot", f"{signal.get('spot', 0):,.2f}" if signal.get("spot") else "—")
    cols[1].metric("Market regime", signal.get("regime", "—"))
    cols[2].metric("Price bias", signal.get("bias", "—"))
    cols[3].metric("PCR", f"{signal['pcr']:.2f}" if signal.get("pcr") is not None else "—")
    st.subheader("Signal analysis")
    st.write("**Reason:**", signal.get("reason"))
    for item in signal.get("checks", []):
        st.write("•", item)
    if signal.get("legs"):
        st.subheader("Four-leg liquidity-checked candidate")
        st.dataframe(pd.DataFrame(signal["legs"]), use_container_width=True, hide_index=True)
        metrics = st.columns(4)
        metrics[0].metric("Net credit", f"{signal['entry_net_credit_points']:.2f} pts")
        metrics[1].metric("Target close debit", f"{signal['target_debit_to_close_points']:.2f} pts")
        metrics[2].metric("Stop close debit", f"{signal['stop_debit_to_close_points']:.2f} pts")
        metrics[3].metric("Max loss", f"{signal['max_loss_points_per_unit']:.2f} pts/unit")
        st.caption("Point-based payoff only. Lot size, margin, brokerage, taxes, slippage and order-book persistence are not included. Not order-ready.")
    st.subheader("Option-chain snapshot")
    st.dataframe(snapshot["chain"], use_container_width=True, hide_index=True)
    st.subheader("Latest candle rows")
    st.dataframe(snapshot["candles"].tail(10), use_container_width=True)
    st.download_button("Download signal JSON", json.dumps(signal, indent=2, default=str),
                       file_name="nifty_signal.json", mime="application/json")
else:
    st.info("Set Dhan credentials in your local environment, then click Fetch Dhan data & generate signal.")
st.divider()
st.warning("Research only. Heuristic signals are unvalidated. No guaranteed returns. Paper-trade and backtest with realistic costs before considering live trading.")
