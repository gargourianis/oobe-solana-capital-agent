"""Solana market price feeds (live public read-only APIs + deterministic offline simulator)."""

from __future__ import annotations

import json
import math
import random
from typing import Protocol
from urllib import error, request


COINGECKO_IDS = {
    "SOL": "solana",
    "JUP": "jupiter-exchange-solana",
    "BONK": "bonk",
}

DEFAULT_BASE_PRICES = {
    "SOL": 182.50,
    "JUP": 0.94,
    "BONK": 0.000032,
}


class PriceFeed(Protocol):
    def next_prices(self) -> dict[str, float]:
        ...


class SimulatedSolanaFeed:
    """Deterministic multi-regime Solana market generator (bull, pullback, recovery) for backtests."""

    def __init__(self, seed: int = 2026) -> None:
        self.rng = random.Random(seed)
        self.step = 0
        self.prices = dict(DEFAULT_BASE_PRICES)

    def next_prices(self) -> dict[str, float]:
        self.step += 1
        # Regime drift: slight uptrend with cyclical mean-reverting swings
        cycle_drift = 0.005 * math.sin(self.step / 4.5) + 0.0018
        updated: dict[str, float] = {}
        vol_map = {"SOL": 0.014, "JUP": 0.022, "BONK": 0.032}

        for sym, cur in self.prices.items():
            sigma = vol_map.get(sym, 0.018)
            shock = self.rng.gauss(cycle_drift, sigma)
            # Inject one sharp stress-test pullback around step 24 to demonstrate drawdown guardrails
            if 22 <= self.step <= 25 and sym == "BONK":
                shock -= 0.035
            next_price = max(cur * 0.5, cur * (1.0 + shock))
            updated[sym] = round(next_price, 8)

        self.prices = updated
        return dict(self.prices)


class LivePublicSolanaFeed:
    """Fetches real-time Solana token prices from public CoinGecko simple price endpoint."""

    def __init__(self, timeout_seconds: int = 12) -> None:
        self.timeout_seconds = timeout_seconds
        self.last_prices = dict(DEFAULT_BASE_PRICES)

    def next_prices(self) -> dict[str, float]:
        ids = ",".join(COINGECKO_IDS.values())
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=usd"
        req = request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "TNAgentPy-CapitalAgent/1.0"},
        )
        try:
            with request.urlopen(req, timeout=self.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except (error.URLError, error.HTTPError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Failed to fetch live CoinGecko Solana prices: {exc}") from exc

        prices = dict(self.last_prices)
        for sym, cg_id in COINGECKO_IDS.items():
            val = (data.get(cg_id) or {}).get("usd")
            if val is not None:
                prices[sym] = float(val)
        self.last_prices = prices
        return dict(prices)
