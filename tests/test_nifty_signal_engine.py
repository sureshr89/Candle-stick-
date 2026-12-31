import unittest
import pandas as pd
from nifty_signal_engine import normalize_option_chain, normalize_candles, enrich_candles

class DhanNormalizationTests(unittest.TestCase):
    def test_normalizes_dhan_option_chain(self):
        payload = {"data": {"last_price": 25000, "oc": {"25000.000000": {
            "ce": {"security_id": 1, "last_price": 100, "oi": 1000, "oi_change": 100,
                   "volume": 2000, "implied_volatility": 15, "top_bid_price": 99,
                   "top_ask_price": 100, "top_bid_quantity": 50, "top_ask_quantity": 60,
                   "greeks": {"delta": 0.5}},
            "pe": {"security_id": 2, "last_price": 90, "oi": 1200, "oi_change": 80,
                   "volume": 2200, "implied_volatility": 16, "top_bid_price": 89,
                   "top_ask_price": 90, "top_bid_quantity": 55, "top_ask_quantity": 65,
                   "greeks": {"delta": -0.5}}}}}}
        chain, spot = normalize_option_chain(payload)
        self.assertEqual(spot, 25000)
        self.assertEqual(len(chain), 1)
        self.assertEqual(chain.iloc[0]["ce_security_id"], 1)
        self.assertEqual(chain.iloc[0]["pe_delta"], -0.5)

    def test_enriches_candles(self):
        idx = pd.date_range("2026-12-01 09:15", periods=30, freq="5min", tz="Asia/Kolkata")
        close = pd.Series(range(25000, 25030), index=idx, dtype=float)
        frame = pd.DataFrame({"open": close - 1, "high": close + 2, "low": close - 2,
                              "close": close, "volume": 1000}, index=idx)
        enriched = enrich_candles(frame)
        self.assertIn("ema9", enriched)
        self.assertIn("vwap", enriched)
        self.assertIn("volume_ratio", enriched)
        self.assertTrue(enriched["ema9"].notna().any())

    def test_invalid_candles_empty(self):
        self.assertTrue(normalize_candles(pd.DataFrame({"foo": [1]})).empty)

if __name__ == "__main__":
    unittest.main()
