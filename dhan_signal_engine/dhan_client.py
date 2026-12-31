from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import requests


class DhanAPIError(RuntimeError):
    pass


class DhanClient:
    """Small read-only DhanHQ v2 client. It never places or modifies orders."""

    BASE_URL = "https://api.dhan.co/v2"

    def __init__(self, client_id: str | None = None, access_token: str | None = None,
                 timeout: int = 15):
        self.client_id = client_id or os.getenv("DHAN_CLIENT_ID", "")
        self.access_token = access_token or os.getenv("DHAN_ACCESS_TOKEN", "")
        self.timeout = timeout
        if not self.client_id or not self.access_token:
            raise DhanAPIError(
                "Set DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in your local environment. "
                "Never commit credentials or paste them into chat."
            )
        self.session = requests.Session()
        self.session.headers.update({
            "access-token": self.access_token,
            "client-id": self.client_id,
            "Content-Type": "application/json",
            "Accept": "application/json",
        })

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = self.session.post(
            f"{self.BASE_URL}{path}", json=payload, timeout=self.timeout
        )
        if response.status_code >= 400:
            raise DhanAPIError(
                f"Dhan API {path} returned HTTP {response.status_code}: "
                f"{response.text[:500]}"
            )
        data = response.json()
        if isinstance(data, dict) and str(data.get("status", "")).lower() == "failure":
            raise DhanAPIError(f"Dhan API {path} failed: {data}")
        return data

    def option_chain(self, underlying_security_id: int, underlying_segment: str,
                     expiry: str) -> dict[str, Any]:
        """Fetch one expiry's option chain with OI, Greeks, volume and top bid/ask."""
        return self._post("/optionchain", {
            "UnderlyingScrip": int(underlying_security_id),
            "UnderlyingSeg": underlying_segment,
            "Expiry": expiry,
        })

    def quote(self, securities: dict[str, list[int]]) -> dict[str, Any]:
        """Fetch full quote snapshots; keys are Dhan exchange segments."""
        return self._post("/marketfeed/quote", securities)

    def intraday_candles(self, security_id: int, exchange_segment: str,
                         instrument: str, from_date: str, to_date: str,
                         interval: int = 5, oi: bool = False) -> dict[str, Any]:
        if interval not in (1, 5, 15, 25, 60):
            raise ValueError("Dhan intraday interval must be 1, 5, 15, 25 or 60 minutes.")
        return self._post("/charts/intraday", {
            "securityId": str(security_id),
            "exchangeSegment": exchange_segment,
            "instrument": instrument,
            "interval": interval,
            "oi": bool(oi),
            "fromDate": from_date,
            "toDate": to_date,
        })

    @staticmethod
    def token_expiry_note() -> str:
        return "Dhan access tokens are time-limited; refresh/renew through Dhan's official flow."
