"""Research-only NIFTY intraday signal logic. No order placement is implemented."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any
import numpy as np
import pandas as pd

@dataclass(frozen=True)
class SignalConfig:
    timeframe_minutes: int = 5
    min_candles: int = 25
    min_volume_ratio: float = 1.15
    max_quote_spread_pct: float = 2.0
    min_option_volume: int = 1
    min_open_interest: int = 1
    short_delta_min: float = 0.12
    short_delta_max: float = 0.25
    wing_width_points: float = 100.0
    min_iv_to_rv_ratio: float = 1.05
    target_fraction_of_credit: float = 0.50
    stop_multiple_of_credit: float = 1.50

def normalize_candles(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    df = frame.copy()
    df.columns = [str(c).lower() for c in df.columns]
    if not all(k in df.columns for k in ("open", "high", "low", "close")):
        return pd.DataFrame()
    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
        df = df.set_index("timestamp")
    elif not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame()
    for col in ("open", "high", "low", "close", "volume"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df = df.dropna(subset=["open", "high", "low", "close"])
    return df[~df.index.duplicated(keep="last")].sort_index()

def normalize_option_chain(payload: dict[str, Any]) -> tuple[pd.DataFrame, float]:
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    spot = float(data.get("last_price") or 0)
    rows = []
    for strike_text, sides in (data.get("oc") or {}).items():
        try:
            strike = float(strike_text)
        except (TypeError, ValueError):
            continue
        row = {"strike": strike}
        for side in ("ce", "pe"):
            opt = sides.get(side) or {}
            greeks = opt.get("greeks") or {}
            fields = {
                "security_id": opt.get("security_id"), "ltp": opt.get("last_price"),
                "oi": opt.get("oi"), "oi_change": opt.get("oi_change"),
                "volume": opt.get("volume"), "iv": opt.get("implied_volatility"),
                "bid": opt.get("top_bid_price"), "ask": opt.get("top_ask_price"),
                "bid_qty": opt.get("top_bid_quantity"), "ask_qty": opt.get("top_ask_quantity"),
                "delta": greeks.get("delta"), "gamma": greeks.get("gamma"),
                "theta": greeks.get("theta"), "vega": greeks.get("vega"),
            }
            for key, value in fields.items():
                try:
                    row[side + "_" + key] = float(value) if value is not None else np.nan
                except (TypeError, ValueError):
                    row[side + "_" + key] = np.nan
        rows.append(row)
    chain = pd.DataFrame(rows)
    if not chain.empty:
        chain = chain.sort_values("strike").reset_index(drop=True)
    return chain, spot

def enrich_candles(frame: pd.DataFrame) -> pd.DataFrame:
    df = normalize_candles(frame)
    if df.empty:
        return df
    close = df["close"]
    df["ema9"] = close.ewm(span=9, adjust=False, min_periods=9).mean()
    df["ema20"] = close.ewm(span=20, adjust=False, min_periods=20).mean()
    typical = (df["high"] + df["low"] + df["close"]) / 3
    day_key = pd.Series(df.index.date, index=df.index)
    vol = df["volume"].clip(lower=0)
    df["vwap"] = (typical * vol).groupby(day_key).cumsum() / vol.groupby(day_key).cumsum().replace(0, np.nan)
    prev_close = close.shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(),
                    (df["low"] - prev_close).abs()], axis=1).max(axis=1)
    df["atr14"] = tr.rolling(14, min_periods=5).mean()
    df["volume_sma20"] = vol.rolling(20, min_periods=5).mean()
    df["volume_ratio"] = vol / df["volume_sma20"].replace(0, np.nan)
    body = (df["close"] - df["open"]).abs()
    prev_o, prev_c = df["open"].shift(1), df["close"].shift(1)
    df["bullish_engulfing"] = (prev_c < prev_o) & (df["close"] > df["open"]) & (df["open"] <= prev_c) & (df["close"] >= prev_o) & (body > 0)
    df["bearish_engulfing"] = (prev_c > prev_o) & (df["close"] < df["open"]) & (df["open"] >= prev_c) & (df["close"] <= prev_o) & (body > 0)
    candle_range = (df["high"] - df["low"]).replace(0, np.nan)
    upper = df["high"] - df[["open", "close"]].max(axis=1)
    lower = df[["open", "close"]].min(axis=1) - df["low"]
    non_doji = (body > 0) & (body / candle_range <= 0.4)
    df["hammer"] = non_doji & (lower >= 2 * body) & (upper <= 0.6 * body)
    df["shooting_star"] = non_doji & (upper >= 2 * body) & (lower <= 0.6 * body)
    return df

def _sum_col(chain: pd.DataFrame, col: str) -> float:
    return float(pd.to_numeric(chain[col], errors="coerce").fillna(0).sum()) if col in chain else 0.0

def _quote_ok(row: pd.Series, side: str, cfg: SignalConfig) -> tuple[bool, str]:
    vals = [row.get(side + "_bid"), row.get(side + "_ask"), row.get(side + "_bid_qty"),
            row.get(side + "_ask_qty"), row.get(side + "_volume"), row.get(side + "_oi")]
    if any(pd.isna(v) for v in vals):
        return False, "missing quote/depth/volume/OI"
    bid, ask, bid_qty, ask_qty, volume, oi = map(float, vals)
    if bid <= 0 or ask <= 0 or ask < bid:
        return False, "invalid or crossed market"
    mid = (bid + ask) / 2
    spread_pct = (ask - bid) / mid * 100 if mid > 0 else 999
    if spread_pct > cfg.max_quote_spread_pct:
        return False, f"spread {spread_pct:.2f}% exceeds limit"
    if bid_qty <= 0 or ask_qty <= 0:
        return False, "no displayed bid/ask quantity"
    if volume < cfg.min_option_volume or oi < cfg.min_open_interest:
        return False, "volume/OI below configured minimum"
    return True, "ok"

def _short_leg(chain: pd.DataFrame, side: str, cfg: SignalConfig) -> pd.Series | None:
    col = side + "_delta"
    low, high = ((cfg.short_delta_min, cfg.short_delta_max) if side == "ce"
                 else (-cfg.short_delta_max, -cfg.short_delta_min))
    candidates = chain[chain[col].between(low, high, inclusive="both")].copy()
    if candidates.empty:
        return None
    candidates["_err"] = (candidates[col].abs() - (low + high) / 2 if side == "ce"
                          else candidates[col].abs() - (abs(low) + abs(high)) / 2).abs()
    for _, row in candidates.sort_values("_err").iterrows():
        if _quote_ok(row, side, cfg)[0]:
            return row
    return None

def _wing(chain: pd.DataFrame, side: str, short_strike: float, width: float,
          cfg: SignalConfig) -> pd.Series | None:
    if side == "ce":
        candidates = chain[chain["strike"] >= short_strike + width].sort_values("strike")
    else:
        candidates = chain[chain["strike"] <= short_strike - width].sort_values("strike", ascending=False)
    for _, row in candidates.iterrows():
        if _quote_ok(row, side, cfg)[0]:
            return row
    return None

def generate_signal(candles: pd.DataFrame, chain: pd.DataFrame, spot: float,
                    expiry: str, cfg: SignalConfig | None = None) -> dict[str, Any]:
    """Produce a transparent paper signal; never submits broker orders."""
    cfg = cfg or SignalConfig()
    df = enrich_candles(candles)
    if len(df) < cfg.min_candles or chain is None or chain.empty or spot <= 0:
        return {"decision": "NO TRADE", "reason": "Insufficient candles, option-chain data, or spot price.",
                "strategy": None, "checks": ["data completeness failed"]}
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    current_hhmm = now.strftime("%H:%M")
    if not ("10:00" <= current_hhmm <= "11:30"):
        return {"decision": "NO TRADE", "reason": "Outside the configured 10:00-11:30 IST entry window.",
                "strategy": None, "checks": ["time-window filter failed"]}
    try:
        expiry_date = pd.Timestamp(expiry).date()
    except (TypeError, ValueError):
        return {"decision": "NO TRADE", "reason": "Expiry date is invalid.", "strategy": None,
                "checks": ["expiry validation failed"]}
    if expiry_date == now.date():
        return {"decision": "NO TRADE", "reason": "Expiry-day trading is disabled in this first version.",
                "strategy": None, "checks": ["expiry-day risk filter failed"]}
    idx = df.index
    idx = idx.tz_localize("Asia/Kolkata") if idx.tz is None else idx.tz_convert("Asia/Kolkata")
    df.index = idx
    df = df[df.index + pd.Timedelta(minutes=cfg.timeframe_minutes) <= now]
    if len(df) < cfg.min_candles:
        return {"decision": "NO TRADE", "reason": "Not enough fully closed candles.",
                "strategy": None, "checks": ["closed-candle validation failed"]}
    last = df.iloc[-1]
    underlying_volume_available = pd.notna(last["volume_sma20"]) and float(last["volume_sma20"]) > 0 and pd.notna(last["volume_ratio"])
    vol_ratio = float(last["volume_ratio"]) if underlying_volume_available else None
    volume_confirm = vol_ratio is not None and vol_ratio >= cfg.min_volume_ratio
    bull_candle = bool(last["bullish_engulfing"] or last["hammer"])
    bear_candle = bool(last["bearish_engulfing"] or last["shooting_star"])
    above_vwap = pd.notna(last["vwap"]) and last["close"] > last["vwap"]
    below_vwap = pd.notna(last["vwap"]) and last["close"] < last["vwap"]
    ema_bull = pd.notna(last["ema9"]) and pd.notna(last["ema20"]) and last["ema9"] > last["ema20"]
    ema_bear = pd.notna(last["ema9"]) and pd.notna(last["ema20"]) and last["ema9"] < last["ema20"]
    prior_high = df["high"].tail(12).iloc[:-1].max()
    prior_low = df["low"].tail(12).iloc[:-1].min()
    breakout_up, breakout_down = last["close"] > prior_high, last["close"] < prior_low
    bull_score = sum([above_vwap, ema_bull, bull_candle, volume_confirm, breakout_up])
    bear_score = sum([below_vwap, ema_bear, bear_candle, volume_confirm, breakout_down])
    if bull_score >= 4 and bull_score > bear_score:
        regime, bias = "TRENDING", "BULLISH"
    elif bear_score >= 4 and bear_score > bull_score:
        regime, bias = "TRENDING", "BEARISH"
    elif pd.notna(last["ema9"]) and pd.notna(last["ema20"]) and abs(last["ema9"] - last["ema20"]) / spot < 0.001 and not breakout_up and not breakout_down:
        regime, bias = "RANGE_BOUND", "NEUTRAL"
    else:
        regime, bias = "MIXED", "UNCONFIRMED"

    ce_oi, pe_oi = _sum_col(chain, "ce_oi"), _sum_col(chain, "pe_oi")
    ce_oi_change, pe_oi_change = _sum_col(chain, "ce_oi_change"), _sum_col(chain, "pe_oi_change")
    pcr = pe_oi / ce_oi if ce_oi > 0 else np.nan
    ce_vol, pe_vol = _sum_col(chain, "ce_volume"), _sum_col(chain, "pe_volume")
    atm = chain.loc[(chain["strike"] - spot).abs().idxmin()]
    ivs = [float(v) for v in (atm.get("ce_iv"), atm.get("pe_iv")) if pd.notna(v) and float(v) > 0]
    atm_iv = float(np.mean(ivs)) if ivs else np.nan
    returns = df["close"].pct_change().dropna().tail(30)
    rv = float(returns.std(ddof=1) * np.sqrt(75 * 252) * 100) if len(returns) >= 10 else np.nan
    iv_rv = atm_iv / rv if pd.notna(atm_iv) and pd.notna(rv) and rv > 0 else np.nan
    checks = [f"Closed candles: {len(df)}",
              f"Underlying candle relative volume: {vol_ratio:.2f}x" if vol_ratio is not None else "Underlying index candle volume unavailable/zero; option-chain volume is shown separately",
              f"CE/PE OI: {ce_oi:,.0f} / {pe_oi:,.0f}",
              f"CE/PE OI-change API field: {ce_oi_change:,.0f} / {pe_oi_change:,.0f}",
              f"PCR: {pcr:.2f}" if pd.notna(pcr) else "PCR unavailable",
              f"CE/PE volume: {ce_vol:,.0f} / {pe_vol:,.0f}",
              f"ATM IV / realised-vol proxy: {atm_iv:.2f}% / {rv:.2f}%" if pd.notna(rv) and pd.notna(atm_iv) else "IV/RV unavailable"]
    out = {"decision": "NO TRADE", "reason": "", "strategy": None, "bias": bias, "regime": regime,
           "spot": float(spot), "expiry": expiry, "reference_candle_time": df.index[-1].isoformat(),
           "underlying_entry_reference": float(last["close"]),
           "underlying_atr": float(last["atr14"]) if pd.notna(last["atr14"]) else None,
           "bullish_score": int(bull_score), "bearish_score": int(bear_score),
           "pcr": float(pcr) if pd.notna(pcr) else None, "atm_iv": atm_iv if pd.notna(atm_iv) else None,
           "realised_vol_proxy": rv if pd.notna(rv) else None, "iv_rv_ratio": iv_rv if pd.notna(iv_rv) else None,
           "checks": checks,
           "risk_note": "Research only. No order is sent; lot-size/margin/cost validation and backtesting remain required."}
    if regime != "RANGE_BOUND" or bias != "NEUTRAL":
        out["reason"] = f"Neutral strategy blocked: market regime is {regime} with {bias} bias."
        return out
    if not pd.notna(iv_rv) or iv_rv < cfg.min_iv_to_rv_ratio:
        out["reason"] = "No trade: IV/RV premium filter unavailable or below research threshold."
        return out

    call_short, put_short = _short_leg(chain, "ce", cfg), _short_leg(chain, "pe", cfg)
    if call_short is None or put_short is None:
        out["reason"] = "No trade: no liquid CE and PE short strikes in the configured delta band."
        return out
    call_wing = _wing(chain, "ce", float(call_short["strike"]), cfg.wing_width_points, cfg)
    put_wing = _wing(chain, "pe", float(put_short["strike"]), cfg.wing_width_points, cfg)
    if call_wing is None or put_wing is None:
        out["reason"] = "No trade: one or both protective wings failed liquidity validation."
        return out
    specs = [("SELL", "CE", call_short, "ce"), ("BUY", "CE", call_wing, "ce"),
             ("SELL", "PE", put_short, "pe"), ("BUY", "PE", put_wing, "pe")]
    legs = []
    for action, opt_type, row, side in specs:
        ok, why = _quote_ok(row, side, cfg)
        if not ok:
            out["reason"] = f"No trade: {side.upper()} leg failed liquidity validation ({why})."
            return out
        price = float(row[side + ("_bid" if action == "SELL" else "_ask")])
        legs.append({"action": action, "option_type": opt_type, "strike": float(row["strike"]),
                     "security_id": int(row[side + "_security_id"]) if pd.notna(row.get(side + "_security_id")) else None,
                     "reference_price": price, "delta": float(row[side + "_delta"]),
                     "oi": float(row[side + "_oi"]), "volume": float(row[side + "_volume"])})
    credit = legs[0]["reference_price"] + legs[2]["reference_price"] - legs[1]["reference_price"] - legs[3]["reference_price"]
    call_width, put_width = float(call_wing["strike"] - call_short["strike"]), float(put_short["strike"] - put_wing["strike"])
    max_width = max(call_width, put_width)
    if credit <= 0 or call_width <= 0 or put_width <= 0 or credit >= max_width:
        out["reason"] = "No trade: conservative net credit or spread geometry is invalid."
        return out
    out.update({"decision": "PAPER SIGNAL", "strategy": "IRON_CONDOR",
                "reason": "Range regime, IV/RV filter and all four option-leg liquidity checks passed.",
                "legs": legs, "entry_net_credit_points": round(credit, 2),
                "target_debit_to_close_points": round(credit * cfg.target_fraction_of_credit, 2),
                "stop_debit_to_close_points": round(credit * cfg.stop_multiple_of_credit, 2),
                "max_loss_points_per_unit": round(max_width - credit, 2),
                "max_profit_points_per_unit": round(credit, 2),
                "call_wing_width_points": call_width, "put_wing_width_points": put_width,
                "liquidity_rule": f"Each leg requires two-sided quote, spread <= {cfg.max_quote_spread_pct:.2f}%, positive depth, volume and OI."})
    return out
