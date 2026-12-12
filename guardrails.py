"""Programmatic risk guardrails and capital mandates (Steve Capital OS pattern)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CapitalMandate:
    """Immutable safety boundaries enforced before any trade or paid tool call."""

    allowed_tokens: tuple[str, ...] = ("SOL", "JUP", "BONK")
    max_position_pct: float = 0.35          # Max 35% of total equity in any single volatile asset
    max_single_trade_usd: float = 250.0     # Hard dollar cap per single execution
    min_usdc_reserve_pct: float = 0.25      # Always retain >= 25% liquid USDC reserve
    max_drawdown_pct: float = 0.06          # Circuit breaker halts buys if drawdown exceeds 6%
    max_trades_per_window: int = 8          # Rate limit per rolling evaluation window
    min_signal_confidence: float = 0.35     # Reject low-conviction noisy signals
    max_x402_spend_usd: float = 0.0         # Cap on paid x402 SAP MCP tool calls (0 = free tools only)


@dataclass(frozen=True)
class GuardrailDecision:
    """Auditable verdict returned by the RiskGuardrails engine."""

    approved: bool
    adjusted_usd: float
    rule_triggered: str
    reason: str


@dataclass
class GuardrailState:
    """Rolling risk state tracked across autonomous execution cycles."""

    peak_equity_usd: float
    trades_in_window: int = 0
    x402_spent_usd: float = 0.0
    circuit_breaker_active: bool = False
    audit_log: list[dict[str, object]] = field(default_factory=list)


class RiskGuardrails:
    """Enforces capital preservation mandates before every autonomous action."""

    def __init__(self, mandate: CapitalMandate, initial_equity_usd: float) -> None:
        self.mandate = mandate
        self.state = GuardrailState(peak_equity_usd=max(0.01, initial_equity_usd))

    def update_equity(self, current_equity_usd: float) -> float:
        """Updates peak equity and computes current drawdown percentage."""
        if current_equity_usd > self.state.peak_equity_usd:
            self.state.peak_equity_usd = current_equity_usd
        drawdown = max(0.0, (self.state.peak_equity_usd - current_equity_usd) / self.state.peak_equity_usd)
        self.state.circuit_breaker_active = drawdown >= self.mandate.max_drawdown_pct
        return drawdown

    def check_x402_payment(self, cost_usd: float, tool_name: str) -> GuardrailDecision:
        """Validates whether an x402 paid SAP MCP tool call fits within the spend mandate."""
        if cost_usd <= 0:
            return GuardrailDecision(True, 0.0, "OK", f"Free SAP MCP tool call: {tool_name}")
        if self.state.x402_spent_usd + cost_usd > self.mandate.max_x402_spend_usd:
            decision = GuardrailDecision(
                approved=False,
                adjusted_usd=0.0,
                rule_triggered="MAX_X402_SPEND",
                reason=(
                    f"Blocked paid tool '{tool_name}' ({cost_usd:.4f} USD) — exceeds x402 mandate cap "
                    f"({self.mandate.max_x402_spend_usd:.2f} USD)."
                ),
            )
            self._log("X402", tool_name, decision)
            return decision
        self.state.x402_spent_usd += cost_usd
        decision = GuardrailDecision(True, cost_usd, "OK", f"Approved x402 spend for {tool_name}")
        self._log("X402", tool_name, decision)
        return decision

    def evaluate_order(
        self,
        *,
        symbol: str,
        action: str,
        requested_usd: float,
        confidence: float,
        current_equity_usd: float,
        usdc_balance: float,
        current_position_usd: float,
    ) -> GuardrailDecision:
        """Validates and caps a proposed BUY or SELL order against all active mandates."""
        sym = symbol.upper()
        act = action.upper()

        if act == "HOLD" or requested_usd <= 0:
            return GuardrailDecision(False, 0.0, "NO_OP", "No execution requested.")

        # 1. Asset whitelist
        if sym not in self.mandate.allowed_tokens:
            return self._reject(act, sym, "TOKEN_WHITELIST", f"Token {sym} is not in allowed mandate whitelist.")

        # 2. Confidence threshold
        if confidence < self.mandate.min_signal_confidence:
            return self._reject(
                act,
                sym,
                "MIN_CONFIDENCE",
                f"Signal confidence {confidence:.2f} below threshold {self.mandate.min_signal_confidence:.2f}.",
            )

        # 3. Rate limit (sells are always allowed to reduce risk!)
        if act == "BUY" and self.state.trades_in_window >= self.mandate.max_trades_per_window:
            return self._reject(
                act,
                sym,
                "RATE_LIMIT",
                f"Reached max trades per window ({self.mandate.max_trades_per_window}).",
            )

        # 4. Drawdown circuit breaker (blocks new BUY risk, allows risk-reducing SELL)
        drawdown = self.update_equity(current_equity_usd)
        if act == "BUY" and self.state.circuit_breaker_active:
            return self._reject(
                act,
                sym,
                "DRAWDOWN_CIRCUIT_BREAKER",
                f"Drawdown {drawdown * 100:.2f}% >= {self.mandate.max_drawdown_pct * 100:.1f}% cap — new buys halted.",
            )

        # 5. Per-trade dollar cap
        capped_usd = min(requested_usd, self.mandate.max_single_trade_usd)

        if act == "BUY":
            # 6. Minimum USDC reserve floor
            min_reserve_usd = current_equity_usd * self.mandate.min_usdc_reserve_pct
            available_for_buy = max(0.0, usdc_balance - min_reserve_usd)
            if available_for_buy < 5.0:
                return self._reject(
                    act,
                    sym,
                    "MIN_USDC_RESERVE",
                    f"USDC balance ({usdc_balance:.2f}) at or below mandatory reserve floor ({min_reserve_usd:.2f}).",
                )
            capped_usd = min(capped_usd, available_for_buy)

            # 7. Max single-asset concentration cap
            max_asset_usd = current_equity_usd * self.mandate.max_position_pct
            remaining_room = max(0.0, max_asset_usd - current_position_usd)
            if remaining_room < 5.0:
                return self._reject(
                    act,
                    sym,
                    "MAX_POSITION_CONCENTRATION",
                    f"{sym} position ({current_position_usd:.2f} USD) already at {self.mandate.max_position_pct * 100:.0f}% cap.",
                )
            capped_usd = min(capped_usd, remaining_room)
        else:
            # SELL cannot exceed current holdings
            if current_position_usd < 1.0:
                return self._reject(act, sym, "NO_POSITION", f"No {sym} position available to sell.")
            capped_usd = min(capped_usd, current_position_usd)

        capped_usd = round(capped_usd, 2)
        if capped_usd < 1.0:
            return self._reject(act, sym, "DUST_ORDER", "Capped order size below 1.00 USD minimum.")

        self.state.trades_in_window += 1
        decision = GuardrailDecision(
            approved=True,
            adjusted_usd=capped_usd,
            rule_triggered="APPROVED",
            reason=f"Approved {act} {sym} for {capped_usd:.2f} USD (within all mandates).",
        )
        self._log(act, sym, decision)
        return decision

    def _reject(self, action: str, symbol: str, rule: str, reason: str) -> GuardrailDecision:
        decision = GuardrailDecision(False, 0.0, rule, reason)
        self._log(action, symbol, decision)
        return decision

    def _log(self, action: str, symbol: str, decision: GuardrailDecision) -> None:
        self.state.audit_log.append(
            {
                "action": action,
                "symbol": symbol,
                "approved": decision.approved,
                "adjusted_usd": decision.adjusted_usd,
                "rule": decision.rule_triggered,
                "reason": decision.reason,
            }
        )
