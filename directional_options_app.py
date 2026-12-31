from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from dhan_signal_engine.dhan_client import DhanAPIError, DhanClient
from dhan_signal_engine.signals import SignalConfig, generate_directional_signal

st.set_page_config(page_title="Dhan Directional Options Signals", page_icon="📊", layout="wide")
st.title("📊 Dhan Directional Options Signal Engine")
st.caption("NIFTY / BANK NIFTY / configured MCX CE-PE buying research · Dhan data · paper signals only")

st.warning(
    "Research and paper-trading only. This app does not place orders. "
    "Signals are not guaranteed to be profitable. Do not trade from an unverified or incomplete candle."
)

with st.sidebar:
    st.header("Connection & contract")
    client_id = st.text_input("Dhan Client ID", value=os.getenv("DHAN_CLIENT_ID", ""))
    token = st.text_input("Dhan Access Token", value=os.getenv("DHAN_ACCESS_TOKEN", ""), type="password")
    market = st.selectbox("Market", ["NIFTY 50", "BANK NIFTY", "MCX Commodity (configure contract)"])
    expiry = st.text_input("Expiry (YYYY-MM-DD)", placeholder="Set current listed expiry")
    default_segment = "MCX_COMM" if market.startswith("MCX") else "IDX_I"
    underlying_segment = st.selectbox("Option-chain underlying segment", ["IDX_I", "NSE_FNO", "MCX_COMM"], index=["IDX_I", "NSE_FNO", "MCX_COMM"].index(default_segment))
    underlying_id = st.number_input("Underlying security ID (verify Dhan scrip master)", min_value=0, step=1, value=0)
    candle_segment = st.selectbox("Candle exchange segment", ["IDX_I", "NSE_FNO", "MCX_COMM"], index=["IDX_I", "NSE_FNO", "MCX_COMM"].index(default_segment))
    instrument_options = ["INDEX", "FUTIDX", "FUTCOM"] if market.startswith("MCX") else ["INDEX", "FUTIDX"]
    instrument_type = st.selectbox("Candle instrument type", instrument_options, index=2 if market.startswith("MCX") else 0)
    candle_security_id = st.number_input("Underlying candle security ID (verify Dhan scrip master)", min_value=0, step=1, value=0)
    lot_size = st.number_input("Option lot size (verify current contract master)", min_value=0, step=1, value=0)
    capital = st.number_input("Trading capital (₹)", min_value=1000, value=75000, step=5000)
    risk_pct = st.slider("Maximum planned risk per trade (% capital)", 0.25, 2.0, 1.0, 0.25)
    timeframe = st.selectbox("Signal timeframe", [1, 5, 15], index=1)
    run = st.button("Fetch data & generate signal", type="primary", use_container_width=True)

st.markdown(
    "**Signal model:** closed-candle breakout + EMA 9/21 trend + VWAP + relative volume + "
    "candlestick confirmation, with option-chain OI as supporting context and hard liquidity gates."
)

if run:
    if not (client_id and token and expiry and int(underlying_id) > 0 and int(candle_security_id) > 0 and int(lot_size) > 0):
        st.error("Enter credentials locally, expiry, valid Dhan security IDs and the current exchange lot size.")
    else:
        try:
            dhan = DhanClient(client_id, token)
            chain = dhan.option_chain(int(underlying_id), underlying_segment, expiry)
            # Compare this chain snapshot with the previous manual refresh to estimate OI change.
            # First snapshot has no OI-change confirmation; static OI is never treated as buildup.
            snapshot_key = (market, int(underlying_id), expiry, underlying_segment)
            if (
                st.session_state.get("previous_option_chain_key") == snapshot_key
                and "previous_option_chain" in st.session_state
            ):
                previous = st.session_state["previous_option_chain"]
                current_data = chain.get("data", chain)
                previous_data = previous.get("data", previous)
                current_oc = current_data.get("oc", {})
                previous_oc = previous_data.get("oc", {})
                for strike, sides in current_oc.items():
                    old_sides = previous_oc.get(strike, {})
                    for opt_side in ("ce", "pe"):
                        if opt_side in sides and opt_side in old_sides:
                            now_oi = sides[opt_side].get("oi")
                            old_oi = old_sides[opt_side].get("oi")
                            if now_oi is not None and old_oi is not None:
                                sides[opt_side]["oi_change"] = float(now_oi) - float(old_oi)
            st.session_state["previous_option_chain"] = chain
            st.session_state["previous_option_chain_key"] = snapshot_key
            now = datetime.now(ZoneInfo("Asia/Kolkata"))
            start = (now - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
            end = now.strftime("%Y-%m-%d %H:%M:%S")
            candle_response = dhan.intraday_candles(
                int(candle_security_id), candle_segment, instrument_type,
                start, end, interval=int(timeframe), oi=False
            )
            candle_data = candle_response.get("data", candle_response)
            if not all(k in candle_data for k in ("open", "high", "low", "close", "volume", "timestamp")):
                raise DhanAPIError("Unexpected candle response. Check selected security ID, segment and instrument type.")
            candles = pd.DataFrame({
                "open": candle_data["open"], "high": candle_data["high"],
                "low": candle_data["low"], "close": candle_data["close"],
                "volume": candle_data["volume"],
            }, index=pd.to_datetime(candle_data["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata"))
            # Exclude the in-progress candle to avoid look-ahead / repainting.
            if not candles.empty:
                latest = candles.index[-1]
                # Dhan candle timestamps represent candle start; discard a bar that has not closed.
                if latest + timedelta(minutes=int(timeframe)) > now:
                    candles = candles.iloc[:-1]
            cfg = SignalConfig(max_risk_pct_capital=float(risk_pct))
            result = generate_directional_signal(candles, chain, float(capital), int(lot_size), cfg)
            st.subheader("Signal decision")
            if result.get("status") == "PAPER_SIGNAL":
                st.success(f"{result['direction']} · BUY {result['instrument_side']} · Score {result['score']}/100")
                cols = st.columns(4)
                cols[0].metric("Option entry estimate", f"₹{result['entry_estimate']:.2f}")
                cols[1].metric("Stop loss", f"₹{result['stop_loss_estimate']:.2f}")
                cols[2].metric("Target 1", f"₹{result['target_1_estimate']:.2f}")
                cols[3].metric("Target 2", f"₹{result['target_2_estimate']:.2f}")
                st.write({
                    "Strike": result["option"]["strike"],
                    "Option": result["instrument_side"],
                    "Delta": result["option"]["delta"],
                    "IV": result["option"]["iv"],
                    "Spread %": result["spread_pct"],
                    "Quantity": result["quantity"],
                    "Lot size": result["lot_size"],
                    "Planned max loss": result["max_planned_loss"],
                })
            else:
                st.info(f"NO TRADE: {result.get('reason', 'No qualifying setup.')}")
            with st.expander("Signal evidence / diagnostics"):
                st.json(result)
            st.caption("Data retrieved from Dhan. Confirm exchange timestamps and contract master before relying on output.")
        except Exception as exc:
            st.error(f"Could not generate signal: {exc}")

st.divider()
st.subheader("Initial operating rules")
st.markdown(
    "- Primary entry window to evaluate: 10:00–11:30 IST; scan outside this window for context only.\n"
    "- Direction must be unambiguous; no signal in sideways or conflicting conditions.\n"
    "- Buy near-ATM options with meaningful delta; avoid far-OTM low-premium contracts.\n"
    "- Reject wide spreads, missing quotes, low volume/OI, stale data and insufficient lot risk budget.\n"
    "- Daily loss cap and trade-count limits must be enforced by the operator during paper testing.\n"
    "- MCX option-chain analysis requires the selected commodity's current underlying future security ID, MCX_COMM segment, expiry and lot size from Dhan's current contract master. Do not reuse NSE index defaults."
)
