from __future__ import annotations

import pandas as pd

from .signals import SignalConfig, enrich_candles


def backtest_long_options(
    underlying: pd.DataFrame,
    option_bars: pd.DataFrame,
    lot_size: int,
    capital: float,
    cfg: SignalConfig | None = None,
    slippage_bps: float = 10.0,
    cost_per_order: float = 20.0,
) -> pd.DataFrame:
    """Conservative single-leg CE/PE buying backtest on timestamp-aligned historical bars.

    option_bars columns: side (CE/PE), strike, delta, open, high, low, close.
    One expiry/session should be supplied at a time. Entries use next bar open plus
    slippage. If stop and target are both touched in one candle, stop is assumed first.
    """
    cfg = cfg or SignalConfig()
    if lot_size <= 0:
        raise ValueError("lot_size must be the current contract lot size.")
    if capital <= 0:
        raise ValueError("capital must be positive.")
    if underlying.empty or option_bars.empty:
        return pd.DataFrame()

    u = enrich_candles(underlying, cfg)
    o = option_bars.copy()
    o.columns = [str(c).lower() for c in o.columns]
    required = {"side", "strike", "delta", "open", "high", "low", "close"}
    if not required.issubset(o.columns):
        raise ValueError(f"option_bars must contain {sorted(required)}")
    o = o.sort_index()
    o["side"] = o["side"].astype(str).str.upper()
    trades = []
    last_exit_time = None
    if u.empty:
        return pd.DataFrame()

    for i in range(1, len(u) - 1):
        bar, prev = u.iloc[i], u.iloc[i - 1]
        bullish = (
            bar["close"] > bar["vwap"] and bar["ema_fast"] > bar["ema_slow"]
            and bar["close"] > prev["high"] and bar["volume_ratio"] >= cfg.volume_multiple
            and bar["close"] > bar["open"]
        )
        bearish = (
            bar["close"] < bar["vwap"] and bar["ema_fast"] < bar["ema_slow"]
            and bar["close"] < prev["low"] and bar["volume_ratio"] >= cfg.volume_multiple
            and bar["close"] < bar["open"]
        )
        if bullish == bearish:
            continue
        side = "CE" if bullish else "PE"
        signal_time = u.index[i]
        if last_exit_time is not None and signal_time <= last_exit_time:
            continue
        future_options = o[(o.index > signal_time) & (o["side"] == side)].copy()
        if future_options.empty:
            continue
        entry_time = future_options.index.min()
        entry_candidates = future_options[future_options.index == entry_time].copy()
        target_delta = 0.55 if side == "CE" else -0.55
        entry_candidates["delta_distance"] = (entry_candidates["delta"].astype(float) - target_delta).abs()
        contract = entry_candidates.sort_values("delta_distance").iloc[0]
        strike = float(contract["strike"])
        contract_bars = future_options[future_options["strike"].astype(float) == strike]
        contract_bars = contract_bars[
            (contract_bars.index >= entry_time) &
            (contract_bars.index.date == entry_time.date())
        ]
        if contract_bars.empty:
            continue

        entry = float(contract_bars.iloc[0]["open"]) * (1 + slippage_bps / 10000)
        if entry <= 0:
            continue
        stop = entry * (1 - cfg.stop_loss_pct / 100)
        risk_unit = entry - stop
        risk_budget = capital * cfg.max_risk_pct_capital / 100
        max_qty = int(risk_budget // risk_unit) if risk_unit > 0 else 0
        qty = (max_qty // lot_size) * lot_size
        if qty < lot_size:
            continue
        target = entry + risk_unit * cfg.target_r_multiple
        exit_price, exit_time, reason = None, None, "SESSION_END"
        for ts, candle in contract_bars.iterrows():
            low, high = float(candle["low"]), float(candle["high"])
            if low <= stop:
                exit_price, exit_time, reason = stop * (1 - slippage_bps / 10000), ts, "STOP"
                break
            if high >= target:
                exit_price, exit_time, reason = target * (1 - slippage_bps / 10000), ts, "TARGET"
                break
        if exit_price is None:
            last = contract_bars.iloc[-1]
            exit_price = float(last["close"]) * (1 - slippage_bps / 10000)
            exit_time = contract_bars.index[-1]
        gross = (exit_price - entry) * qty
        costs = 2 * cost_per_order
        net = gross - costs
        last_exit_time = exit_time
        trades.append({
            "signal_time": signal_time, "entry_time": entry_time, "exit_time": exit_time,
            "side": side, "strike": strike, "entry": entry, "stop": stop,
            "target": target, "exit": exit_price, "quantity": qty,
            "exit_reason": reason, "gross_pnl": gross, "estimated_costs": costs,
            "net_pnl": net,
        })
    return pd.DataFrame(trades)
