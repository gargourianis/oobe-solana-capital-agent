"""Deterministic quantitative signal engine: EMA Crossover + RSI + Volatility Regime."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class SignalOutput:
    """Structured decision produced by the quantitative strategy."""

    symbol: str
    price: float
    action: str  # "BUY" | "SELL" | "HOLD"
    confidence: float  # 0.0 .. 1.0
    requested_usd: float
    ema_fast: float
    ema_slow: float
    rsi: float
    volatility_pct: float
    rationale: str


def compute_ema(prices: list[float], period: int) -> float:
    """Computes Exponential Moving Average over the price series."""
    if not prices:
        return 0.0
    k = 2.0 / (period + 1.0)
    ema = prices[0]
    for price in prices[1:]:
        ema = price * k + ema * (1.0 - k)
    return ema


def compute_rsi(prices: list[float], period: int = 14) -> float:
    """Computes Relative Strength Index (0..100)."""
    if len(prices) < 2:
        return 50.0
    window = prices[-(period + 1) :]
    gains = 0.0
    losses = 0.0
    for prev, curr in zip(window, window[1:]):
        diff = curr - prev
        if diff > 0:
            gains += diff
        elif diff < 0:
            losses += -diff
    if losses == 0.0:
        return 100.0 if gains > 0 else 50.0
    rs = gains / losses
    return 100.0 - (100.0 / (1.0 + rs))


def compute_volatility_pct(prices: list[float], window: int = 10) -> float:
    """Computes short-horizon realized return volatility (in %)."""
    sample = prices[-window:]
    if len(sample) < 3:
        return 0.0
    returns = [
        (curr - prev) / prev
        for prev, curr in zip(sample, sample[1:])
        if prev > 0
    ]
    if len(returns) < 2:
        return 0.0
    mean_r = sum(returns) / len(returns)
    variance = sum((r - mean_r) ** 2 for r in returns) / len(returns)
    return math.sqrt(variance) * 100.0


def generate_signal(
    *,
    symbol: str,
    prices: list[float],
    equity_usd: float,
    current_position_usd: float,
    fast_period: int = 5,
    slow_period: int = 13,
    rsi_period: int = 10,
) -> SignalOutput:
    """Generates a deterministic BUY / SELL / HOLD allocation signal."""
    price = prices[-1]
    ema_fast = compute_ema(prices, fast_period)
    ema_slow = compute_ema(prices, slow_period)
    rsi = compute_rsi(prices, rsi_period)
    vol_pct = compute_volatility_pct(prices, window=10)

    if len(prices) < slow_period or ema_slow <= 0:
        return SignalOutput(
            symbol=symbol,
            price=price,
            action="HOLD",
            confidence=0.0,
            requested_usd=0.0,
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            rsi=rsi,
            volatility_pct=vol_pct,
            rationale="Warming up price history before activating signals.",
        )

    trend_spread_pct = ((ema_fast - ema_slow) / ema_slow) * 100.0

    # Volatility scaling: shrink position requests when short-term volatility spikes
    vol_scale = max(0.35, min(1.0, 2.5 / max(1.0, vol_pct)))

    # Bullish regime: fast EMA above slow EMA and RSI not overbought
    if trend_spread_pct > 0.35 and rsi < 72.0:
        trend_strength = min(1.0, trend_spread_pct / 2.0)
        rsi_bonus = 0.25 if rsi < 48.0 else 0.10
        confidence = round(min(0.95, 0.35 + 0.45 * trend_strength + rsi_bonus), 3)
        requested_usd = round(equity_usd * 0.18 * confidence * vol_scale, 2)
        return SignalOutput(
            symbol=symbol,
            price=price,
            action="BUY",
            confidence=confidence,
            requested_usd=requested_usd,
            ema_fast=round(ema_fast, 6),
            ema_slow=round(ema_slow, 6),
            rsi=round(rsi, 2),
            volatility_pct=round(vol_pct, 2),
            rationale=f"Bullish EMA crossover (+{trend_spread_pct:.2f}%), RSI={rsi:.1f}, vol={vol_pct:.2f}%.",
        )

    # Mean-reversion dip entry when deeply oversold
    if rsi <= 30.0:
        confidence = round(min(0.85, 0.45 + (30.0 - rsi) / 50.0), 3)
        requested_usd = round(equity_usd * 0.14 * confidence * vol_scale, 2)
        return SignalOutput(
            symbol=symbol,
            price=price,
            action="BUY",
            confidence=confidence,
            requested_usd=requested_usd,
            ema_fast=round(ema_fast, 6),
            ema_slow=round(ema_slow, 6),
            rsi=round(rsi, 2),
            volatility_pct=round(vol_pct, 2),
            rationale=f"Oversold mean-reversion signal (RSI={rsi:.1f}).",
        )

    # Bearish / take-profit exit when holding a position
    if current_position_usd > 1.0 and (trend_spread_pct < -0.35 or rsi >= 74.0):
        sell_ratio = 0.60 if rsi >= 74.0 else 0.50
        confidence = round(min(0.95, 0.50 + abs(trend_spread_pct) / 4.0), 3)
        requested_usd = round(current_position_usd * sell_ratio, 2)
        reason = (
            f"Overbought profit-taking (RSI={rsi:.1f})"
            if rsi >= 74.0
            else f"Bearish EMA cross ({trend_spread_pct:.2f}%)"
        )
        return SignalOutput(
            symbol=symbol,
            price=price,
            action="SELL",
            confidence=confidence,
            requested_usd=requested_usd,
            ema_fast=round(ema_fast, 6),
            ema_slow=round(ema_slow, 6),
            rsi=round(rsi, 2),
            volatility_pct=round(vol_pct, 2),
            rationale=reason,
        )

    return SignalOutput(
        symbol=symbol,
        price=price,
        action="HOLD",
        confidence=0.20,
        requested_usd=0.0,
        ema_fast=round(ema_fast, 6),
        ema_slow=round(ema_slow, 6),
        rsi=round(rsi, 2),
        volatility_pct=round(vol_pct, 2),
        rationale=f"Neutral regime (EMA spread={trend_spread_pct:+.2f}%, RSI={rsi:.1f}).",
    )
