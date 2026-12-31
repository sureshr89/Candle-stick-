from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


@dataclass
class SignalConfig:
    ema_fast: int = 9
    ema_slow: int = 21
    volume_lookback: int = 20
    volume_multiple: float = 1.4
    min_score: int = 70
    max_spread_pct: float = 1.5
    min_option_volume: int = 1000
    min_option_oi: int = 10000
    max_option_iv: float = 80.0
    max_option_ltp: float = 500.0
    min_option_ltp: float = 5.0
    stop_loss_pct: float = 25.0
    target_r_multiple: float = 1.5
    second_target_r_multiple: float = 2.0
    max_risk_pct_capital: float = 0.5
    min_depth_qty_multiple: float = 1.0


def enrich_candles(frame: pd.DataFrame, cfg: SignalConfig) -> pd.DataFrame:
    """Expect closed OHLCV candles. VWAP is session cumulative if volume exists."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    df = frame.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]
    required = {"open", "high", "low", "close", "volume"}
    if not required.issubset(df.columns):
        raise ValueError(f"Candles must contain {sorted(required)}")
    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=list(required)).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if len(df) < max(cfg.ema_slow + 2, cfg.volume_lookback + 2):
        return pd.DataFrame()

    df["ema_fast"] = df["close"].ewm(span=cfg.ema_fast, adjust=False).mean()
    df["ema_slow"] = df["close"].ewm(span=cfg.ema_slow, adjust=False).mean()
    typical = (df["high"] + df["low"] + df["close"]) / 3
    vol = df["volume"].clip(lower=0)
    # Reset VWAP at each trading session; never carry yesterday's volume into today's VWAP.
    session_key = pd.Index(df.index.date)
    cumulative_pv = (typical * vol).groupby(session_key).cumsum()
    cumulative_volume = vol.groupby(session_key).cumsum().replace(0, np.nan)
    df["vwap"] = cumulative_pv / cumulative_volume
    df["volume_median"] = vol.shift(1).rolling(cfg.volume_lookback).median()
    df["volume_ratio"] = vol / df["volume_median"].replace(0, np.nan)

    body = (df["close"] - df["open"]).abs()
    candle_range = (df["high"] - df["low"]).replace(0, np.nan)
    upper_wick = df["high"] - df[["open", "close"]].max(axis=1)
    lower_wick = df[["open", "close"]].min(axis=1) - df["low"]
    prev_open, prev_close = df["open"].shift(1), df["close"].shift(1)

    df["bullish_engulfing"] = (
        (prev_close < prev_open) & (df["close"] > df["open"]) &
        (df["open"] <= prev_close) & (df["close"] >= prev_open) & (body > 0)
    )
    df["bearish_engulfing"] = (
        (prev_close > prev_open) & (df["close"] < df["open"]) &
        (df["open"] >= prev_close) & (df["close"] <= prev_open) & (body > 0)
    )
    valid_body = (body > 0) & (body / candle_range <= 0.4)
    df["hammer"] = valid_body & (lower_wick >= 2 * body) & (upper_wick <= 0.6 * body)
    df["shooting_star"] = valid_body & (upper_wick >= 2 * body) & (lower_wick <= 0.6 * body)
    df["bullish_candle"] = df["bullish_engulfing"] | df["hammer"]
    df["bearish_candle"] = df["bearish_engulfing"] | df["shooting_star"]
    return df


def _option_side(chain: dict[str, Any], side: str) -> pd.DataFrame:
    """Normalize Dhan option-chain oc map into rows; side is 'ce' or 'pe'."""
    data = chain.get("data", chain)
    oc = data.get("oc", {}) if isinstance(data, dict) else {}
    rows = []
    for strike_text, strike_data in (oc or {}).items():
        option = (strike_data or {}).get(side)
        if not isinstance(option, dict):
            continue
        greeks = option.get("greeks") or {}
        bid = option.get("top_bid_price", option.get("bid_price", 0))
        ask = option.get("top_ask_price", option.get("ask_price", 0))
        rows.append({
            "strike": float(strike_text),
            "side": side.upper(),
            "security_id": option.get("security_id"),
            "ltp": _num(option.get("last_price", option.get("ltp"))),
            "bid": _num(bid),
            "ask": _num(ask),
            "bid_qty": _num(option.get("top_bid_quantity", option.get("bid_qty"))),
            "ask_qty": _num(option.get("top_ask_quantity", option.get("ask_qty"))),
            "volume": _num(option.get("volume")),
            "oi": _num(option.get("oi")),
            "oi_change": _num(option.get("oi_change", option.get("change_in_oi"))) if ("oi_change" in option or "change_in_oi" in option) else None,
            "iv": _num(option.get("implied_volatility", option.get("iv"))),
            "delta": _num(greeks.get("delta")),
            "theta": _num(greeks.get("theta")),
            "gamma": _num(greeks.get("gamma")),
            "vega": _num(greeks.get("vega")),
        })
    return pd.DataFrame(rows)


def _num(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def normalize_option_chain(chain: dict[str, Any]) -> tuple[float, pd.DataFrame, pd.DataFrame]:
    data = chain.get("data", chain)
    spot = _num(data.get("last_price", data.get("underlying_ltp", 0)))
    return spot, _option_side(chain, "ce"), _option_side(chain, "pe")


def liquidity_check(option: pd.Series, cfg: SignalConfig) -> tuple[bool, list[str]]:
    reasons = []
    bid, ask = _num(option.get("bid")), _num(option.get("ask"))
    mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0
    spread_pct = ((ask - bid) / mid * 100) if mid > 0 and ask >= bid else 999
    if bid <= 0 or ask <= 0 or ask < bid:
        reasons.append("Missing/invalid two-sided quote")
    if spread_pct > cfg.max_spread_pct:
        reasons.append(f"Spread {spread_pct:.2f}% exceeds limit")
    if _num(option.get("volume")) < cfg.min_option_volume:
        reasons.append("Option volume below minimum")
    if _num(option.get("oi")) < cfg.min_option_oi:
        reasons.append("Open interest below minimum")
    if _num(option.get("iv")) <= 0 or _num(option.get("iv")) > cfg.max_option_iv:
        reasons.append("IV missing or above configured ceiling")
    if _num(option.get("ask_qty")) <= 0:
        reasons.append("No ask depth available")
    return not reasons, reasons


def _oi_context(ce: pd.DataFrame, pe: pd.DataFrame, spot: float, side: str) -> tuple[int, list[str]]:
    """Only use actual OI-change fields if Dhan supplies them; static OI is not directional."""
    notes = []
    if ce.empty or pe.empty or spot <= 0:
        return 0, ["Option-chain OI context unavailable"]
    ce_atm = ce.iloc[(ce["strike"] - spot).abs().argsort()[:3]]
    pe_atm = pe.iloc[(pe["strike"] - spot).abs().argsort()[:3]]
    if (
        "oi_change" not in ce_atm or "oi_change" not in pe_atm
        or ce_atm["oi_change"].notna().sum() == 0
        or pe_atm["oi_change"].notna().sum() == 0
    ):
        return 0, ["Static OI recorded; intraday OI change requires timestamped snapshots, so no directional OI points awarded"]
    ce_change = pd.to_numeric(ce_atm["oi_change"], errors="coerce").sum()
    pe_change = pd.to_numeric(pe_atm["oi_change"], errors="coerce").sum()
    if side == "CE" and pe_change > 0 and ce_change < 0:
        notes.append("ATM put OI increased while call OI decreased (supportive OI-change confirmation)")
        return 5, notes
    if side == "PE" and ce_change > 0 and pe_change < 0:
        notes.append("ATM call OI increased while put OI decreased (supportive OI-change confirmation)")
        return 5, notes
    return 0, ["OI-change snapshot does not confirm this direction"]


def generate_directional_signal(candles: pd.DataFrame, chain: dict[str, Any],
                                capital: float, lot_size: int,
                                cfg: SignalConfig | None = None) -> dict[str, Any]:
    """Create a directional long-option candidate. No order is sent."""
    cfg = cfg or SignalConfig()
    enriched = enrich_candles(candles, cfg)
    if enriched.empty:
        return {"status": "NO_TRADE", "reason": "Not enough completed candles for indicators."}

    # The caller must pass only fully closed bars. Use latest and prior completed bars.
    last, prev = enriched.iloc[-1], enriched.iloc[-2]
    spot, ce, pe = normalize_option_chain(chain)
    if spot <= 0:
        return {"status": "NO_TRADE", "reason": "Underlying spot missing from option chain."}

    bullish = (
        last["close"] > last["vwap"] and last["ema_fast"] > last["ema_slow"] and
        last["close"] > prev["high"] and last["volume_ratio"] >= cfg.volume_multiple and
        bool(last["bullish_candle"] or last["close"] > last["open"])
    )
    bearish = (
        last["close"] < last["vwap"] and last["ema_fast"] < last["ema_slow"] and
        last["close"] < prev["low"] and last["volume_ratio"] >= cfg.volume_multiple and
        bool(last["bearish_candle"] or last["close"] < last["open"])
    )
    if bullish == bearish:
        return {"status": "NO_TRADE", "reason": "No unambiguous directional confirmation.",
                "spot": spot, "volume_ratio": _num(last["volume_ratio"])}

    side = "CE" if bullish else "PE"
    options = ce if bullish else pe
    if options.empty:
        return {"status": "NO_TRADE", "reason": f"No {side} option-chain rows."}

    # Prefer near-ATM options with a long-option delta; avoid far OTM lottery contracts.
    target_delta = 0.55 if side == "CE" else -0.55
    options = options.copy()
    options["delta_distance"] = (options["delta"] - target_delta).abs()
    options = options.sort_values(["delta_distance"])
    selected = None
    rejected = []
    for _, candidate in options.iterrows():
        ok, reasons = liquidity_check(candidate, cfg)
        if ok and cfg.min_option_ltp <= candidate["ask"] <= cfg.max_option_ltp:
            selected = candidate
            break
        rejected.append({"strike": candidate["strike"], "reasons": reasons or ["Premium outside configured band"]})
    if selected is None:
        return {"status": "NO_TRADE", "reason": f"No liquid, eligible {side} contract.",
                "rejected_candidates": rejected[:8]}

    oi_score, oi_notes = _oi_context(ce, pe, spot, side)
    score = 0
    notes = []
    score += 25; notes.append("Underlying is on the correct side of VWAP")
    score += 20; notes.append("Fast EMA confirms trend over slow EMA")
    score += 20; notes.append("Closed candle broke prior candle high/low")
    score += 15; notes.append(f"Volume is {last['volume_ratio']:.2f}x prior median")
    if bool(last["bullish_candle"] if side == "CE" else last["bearish_candle"]):
        score += 10; notes.append("Directional candlestick pattern confirmed")
    score += oi_score; notes.extend(oi_notes)
    # 10 points reserved for liquidity; candidate has already passed hard liquidity gates.
    score += 10

    score = min(score, 100)
    if score < cfg.min_score:
        return {"status": "NO_TRADE", "reason": f"Signal score {score} below threshold {cfg.min_score}.",
                "score": score, "notes": notes}

    entry = _num(selected["ask"])  # conservative buy-side estimate; actual fills may differ
    stop = entry * (1 - cfg.stop_loss_pct / 100)
    risk_per_unit = entry - stop
    risk_budget = capital * cfg.max_risk_pct_capital / 100
    max_qty = int(risk_budget // risk_per_unit) if risk_per_unit > 0 else 0
    quantity = (max_qty // lot_size) * lot_size if lot_size > 0 else 0
    if quantity < lot_size:
        return {"status": "NO_TRADE", "reason": "One lot exceeds configured risk budget.",
                "score": score, "entry_estimate": entry, "stop_loss_estimate": stop,
                "risk_budget": risk_budget, "lot_size": lot_size, "notes": notes}
    # Require visible size on both sides to cover the intended position and a plausible exit.
    if _num(selected.get("ask_qty")) < quantity or _num(selected.get("bid_qty")) < quantity:
        return {"status": "NO_TRADE", "reason": "Top-of-book bid/ask depth is smaller than the planned quantity.",
                "score": score, "planned_quantity": quantity,
                "bid_qty": _num(selected.get("bid_qty")),
                "ask_qty": _num(selected.get("ask_qty")), "notes": notes}

    target1 = entry + risk_per_unit * cfg.target_r_multiple
    target2 = entry + risk_per_unit * cfg.second_target_r_multiple
    mid = (_num(selected["bid"]) + _num(selected["ask"])) / 2
    spread_pct = ((_num(selected["ask"]) - _num(selected["bid"])) / mid * 100) if mid else None
    return {
        "status": "PAPER_SIGNAL",
        "direction": "BULLISH" if side == "CE" else "BEARISH",
        "instrument_side": side,
        "underlying_spot": spot,
        "score": int(score),
        "option": selected.to_dict(),
        "entry_estimate": round(entry, 2),
        "stop_loss_estimate": round(stop, 2),
        "target_1_estimate": round(target1, 2),
        "target_2_estimate": round(target2, 2),
        "quantity": quantity,
        "lot_size": lot_size,
        "risk_budget": round(risk_budget, 2),
        "max_planned_loss": round(risk_per_unit * quantity, 2),
        "spread_pct": round(spread_pct, 2) if spread_pct is not None else None,
        "notes": notes,
        "warning": "Paper signal only. Entry uses ask-side estimate; confirm live quote, completed candle, contract lot size and actual fill before any manual trade.",
    }
