import pandas as pd

from dhan_signal_engine.signals import SignalConfig, enrich_candles, liquidity_check


def test_enrich_candles_adds_trend_and_volume_columns():
    idx = pd.date_range("2026-01-01 09:15", periods=40, freq="5min")
    close = pd.Series(range(100, 140), index=idx, dtype=float)
    frame = pd.DataFrame({
        "open": close - 0.5,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 1000,
    }, index=idx)
    result = enrich_candles(frame, SignalConfig())
    assert "ema_fast" in result
    assert "ema_slow" in result
    assert "vwap" in result
    assert "volume_ratio" in result
    assert "bullish_engulfing" in result


def test_liquidity_rejects_wide_spread():
    option = pd.Series({
        "bid": 9.0, "ask": 11.0, "volume": 5000, "oi": 50000,
        "iv": 20, "bid_qty": 100, "ask_qty": 100,
    })
    ok, reasons = liquidity_check(option, SignalConfig(max_spread_pct=1.0))
    assert not ok
    assert any("Spread" in reason for reason in reasons)
