"""Read-only Dhan adapter for NIFTY index candles and option-chain snapshots."""
from __future__ import annotations
import os
from datetime import datetime, timedelta
from typing import Any
import pandas as pd
from dhanhq import DhanContext, dhanhq

NIFTY_SECURITY_ID = "13"
NIFTY_EXCHANGE_SEGMENT = "IDX_I"

class DhanDataClient:
    def __init__(self, client_id: str | None = None, access_token: str | None = None):
        self.client_id = client_id or os.getenv("DHAN_CLIENT_ID", "")
        self.access_token = access_token or os.getenv("DHAN_ACCESS_TOKEN", "")
        if not self.client_id or not self.access_token:
            raise RuntimeError("Set DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in your environment.")
        self.client = dhanhq(DhanContext(self.client_id, self.access_token))

    @staticmethod
    def _success(response: dict[str, Any], operation: str) -> dict[str, Any]:
        if not isinstance(response, dict) or response.get("status") != "success":
            remarks = response.get("remarks") if isinstance(response, dict) else response
            raise RuntimeError(f"Dhan {operation} failed: {remarks or 'unexpected response'}")
        return response

    def expiries(self) -> list[str]:
        response = self._success(self.client.expiry_list(NIFTY_SECURITY_ID, NIFTY_EXCHANGE_SEGMENT), "expiry list")
        return [str(x) for x in response.get("data", [])]

    def option_chain(self, expiry: str) -> dict[str, Any]:
        return self._success(self.client.option_chain(NIFTY_SECURITY_ID, NIFTY_EXCHANGE_SEGMENT, expiry), "option chain")

    def candles(self, interval: int = 5, days: int = 2) -> pd.DataFrame:
        now = datetime.now()
        start = now - timedelta(days=days)
        response = self._success(self.client.intraday_minute_data(
            security_id=NIFTY_SECURITY_ID, exchange_segment=NIFTY_EXCHANGE_SEGMENT,
            instrument_type="INDEX", from_date=start.strftime("%Y-%m-%d %H:%M:%S"),
            to_date=now.strftime("%Y-%m-%d %H:%M:%S"), interval=interval, oi=False,
        ), "intraday candles")
        data = response.get("data") or {}
        if not data:
            return pd.DataFrame()
        frame = pd.DataFrame(data)
        if "timestamp" in frame:
            frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
        return frame
