"""Autonomous Solana Capital Agent execution loop (paper-trading engine + telemetry)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import time

from guardrails import CapitalMandate, GuardrailDecision, RiskGuardrails
from market_data import PriceFeed
from sap_mcp_client import MCPTool, OOBESAPMCPClient, SAPMCPError, fallback_sap_tools
from strategy import SignalOutput, generate_signal


@dataclass(frozen=True)
class ExecutedTrade:
    """Recorded paper-execution fill with realistic Solana DEX fee & slippage modeling."""

    cycle: int
    timestamp: str
    symbol: str
    action: str
    usd_notional: float
    fill_price: float
    quantity: float
    fee_usd: float
    rationale: str


@dataclass
class RunReport:
    """Complete telemetry summary emitted after an autonomous agent run."""

    agent_name: str
    mode: str
    sap_mcp_url: str
    sap_connected_live: bool
    sap_tools: list[MCPTool]
    sap_global_state: str
    initial_capital_usd: float
    final_equity_usd: float
    usdc_balance: float
    positions_qty: dict[str, float]
    latest_prices: dict[str, float]
    equity_curve: list[tuple[int, float]]
    trades: list[ExecutedTrade]
    audit_log: list[dict[str, object]]
    max_drawdown_pct: float
    total_fees_usd: float

    @property
    def pnl_usd(self) -> float:
        return round(self.final_equity_usd - self.initial_capital_usd, 2)

    @property
    def pnl_pct(self) -> float:
        if self.initial_capital_usd <= 0:
            return 0.0
        return round((self.pnl_usd / self.initial_capital_usd) * 100.0, 2)


class AutonomousCapitalAgent:
    """Coordinates SAP MCP tool discovery, quantitative signals, guardrails, and paper execution."""

    def __init__(
        self,
        *,
        agent_name: str = "TNAgentPy-CapitalAgent",
        initial_capital_usd: float = 1000.0,
        mandate: CapitalMandate | None = None,
        sap_client: OOBESAPMCPClient | None = None,
        dex_fee_bps: float = 10.0,
        slippage_bps: float = 15.0,
    ) -> None:
        self.agent_name = agent_name
        self.initial_capital_usd = float(initial_capital_usd)
        self.usdc_balance = float(initial_capital_usd)
        self.mandate = mandate or CapitalMandate()
        self.guardrails = RiskGuardrails(self.mandate, initial_equity_usd=self.initial_capital_usd)
        self.sap_client = sap_client or OOBESAPMCPClient(client_name=agent_name)
        self.dex_fee_rate = dex_fee_bps / 10_000.0
        self.slippage_rate = slippage_bps / 10_000.0

        self.positions: dict[str, float] = {sym: 0.0 for sym in self.mandate.allowed_tokens}
        self.price_history: dict[str, list[float]] = {sym: [] for sym in self.mandate.allowed_tokens}
        self.trades: list[ExecutedTrade] = []
        self.equity_curve: list[tuple[int, float]] = [(0, self.initial_capital_usd)]
        self.max_drawdown_pct = 0.0
        self.total_fees_usd = 0.0

    def discover_sap_tools(self, allow_live: bool = True) -> tuple[bool, list[MCPTool], str]:
        """Attempts live tool discovery + free read-only telemetry via OOBE SAP MCP."""
        if not allow_live:
            return False, fallback_sap_tools(), "Offline simulation mode (no live SAP RPC call)."
        try:
            tools = self.sap_client.list_tools()
            state_summary = "Connected to live SAP MCP server."
            tool_names = {t.name for t in tools}
            if "sap_get_global_state" in tool_names:
                try:
                    res = self.sap_client.call_tool("sap_get_global_state", {})
                    content = res.get("content", []) if isinstance(res, dict) else []
                    if isinstance(content, list) and content and isinstance(content[0], dict):
                        state_summary = str(content[0].get("text") or res)[:400]
                    else:
                        state_summary = str(res)[:400]
                except SAPMCPError as exc:
                    if exc.payment_required:
                        self.guardrails.check_x402_payment(0.01, "sap_get_global_state")
            if tools:
                return True, tools, state_summary
            return True, fallback_sap_tools(), state_summary
        except SAPMCPError as exc:
            if exc.payment_required:
                self.guardrails.check_x402_payment(0.01, "tools/list")
            return False, fallback_sap_tools(), f"Fallback catalog used ({exc})."

    def total_equity(self, prices: dict[str, float]) -> float:
        holdings_usd = sum(
            self.positions.get(sym, 0.0) * prices.get(sym, 0.0)
            for sym in self.mandate.allowed_tokens
        )
        return round(self.usdc_balance + holdings_usd, 2)

    def _execute_paper_fill(
        self,
        *,
        cycle: int,
        signal: SignalOutput,
        decision: GuardrailDecision,
    ) -> ExecutedTrade:
        usd = decision.adjusted_usd
        fee = round(usd * self.dex_fee_rate, 4)
        if signal.action == "BUY":
            fill_price = signal.price * (1.0 + self.slippage_rate)
            net_usd = max(0.0, usd - fee)
            qty = net_usd / fill_price
            self.usdc_balance = round(self.usdc_balance - usd, 4)
            self.positions[signal.symbol] = self.positions.get(signal.symbol, 0.0) + qty
        else:
            fill_price = signal.price * (1.0 - self.slippage_rate)
            qty = min(self.positions.get(signal.symbol, 0.0), usd / signal.price)
            gross_proceeds = qty * fill_price
            net_proceeds = max(0.0, gross_proceeds - fee)
            self.positions[signal.symbol] = max(0.0, self.positions.get(signal.symbol, 0.0) - qty)
            self.usdc_balance = round(self.usdc_balance + net_proceeds, 4)

        self.total_fees_usd = round(self.total_fees_usd + fee, 4)
        trade = ExecutedTrade(
            cycle=cycle,
            timestamp=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            symbol=signal.symbol,
            action=signal.action,
            usd_notional=usd,
            fill_price=round(fill_price, 8),
            quantity=round(qty, 6),
            fee_usd=fee,
            rationale=signal.rationale,
        )
        self.trades.append(trade)
        return trade

    def run(
        self,
        *,
        feed: PriceFeed,
        cycles: int = 30,
        interval_seconds: float = 0.0,
        allow_live_sap: bool = True,
        mode: str = "paper-simulation",
    ) -> RunReport:
        """Executes the autonomous Observe -> Signal -> Guardrail -> Execute -> Report loop."""
        sap_live, sap_tools, sap_global_state = self.discover_sap_tools(allow_live=allow_live_sap)
        latest_prices: dict[str, float] = {}

        for cycle in range(1, cycles + 1):
            # Reset rolling trade-rate window every 10 cycles
            if cycle % 10 == 1:
                self.guardrails.state.trades_in_window = 0

            latest_prices = feed.next_prices()
            for sym in self.mandate.allowed_tokens:
                if sym in latest_prices:
                    self.price_history[sym].append(latest_prices[sym])

            equity = self.total_equity(latest_prices)
            dd = self.guardrails.update_equity(equity)
            self.max_drawdown_pct = max(self.max_drawdown_pct, round(dd * 100.0, 2))

            for sym in self.mandate.allowed_tokens:
                history = self.price_history.get(sym, [])
                if not history:
                    continue
                pos_usd = self.positions.get(sym, 0.0) * history[-1]
                signal = generate_signal(
                    symbol=sym,
                    prices=history,
                    equity_usd=equity,
                    current_position_usd=pos_usd,
                )
                if signal.action == "HOLD":
                    continue

                decision = self.guardrails.evaluate_order(
                    symbol=sym,
                    action=signal.action,
                    requested_usd=signal.requested_usd,
                    confidence=signal.confidence,
                    current_equity_usd=equity,
                    usdc_balance=self.usdc_balance,
                    current_position_usd=pos_usd,
                )
                if decision.approved:
                    self._execute_paper_fill(cycle=cycle, signal=signal, decision=decision)
                    equity = self.total_equity(latest_prices)

            self.equity_curve.append((cycle, self.total_equity(latest_prices)))
            if interval_seconds > 0 and cycle < cycles:
                time.sleep(interval_seconds)

        final_equity = self.total_equity(latest_prices) if latest_prices else self.usdc_balance
        return RunReport(
            agent_name=self.agent_name,
            mode=mode,
            sap_mcp_url=self.sap_client.endpoint_url,
            sap_connected_live=sap_live,
            sap_tools=sap_tools,
            sap_global_state=sap_global_state,
            initial_capital_usd=self.initial_capital_usd,
            final_equity_usd=final_equity,
            usdc_balance=round(self.usdc_balance, 2),
            positions_qty={k: round(v, 6) for k, v in self.positions.items()},
            latest_prices=latest_prices,
            equity_curve=list(self.equity_curve),
            trades=list(self.trades),
            audit_log=list(self.guardrails.state.audit_log),
            max_drawdown_pct=self.max_drawdown_pct,
            total_fees_usd=round(self.total_fees_usd, 4),
        )
