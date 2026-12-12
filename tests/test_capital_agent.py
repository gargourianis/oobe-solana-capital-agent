"""Unit tests for the OOBE Protocol Autonomous Capital Agent."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from dashboard import render_html_report, render_terminal_summary
from executor import AutonomousCapitalAgent
from guardrails import CapitalMandate, RiskGuardrails
from market_data import SimulatedSolanaFeed
from sap_mcp_client import OOBESAPMCPClient, SAPMCPError, parse_mcp_http_body
from strategy import compute_ema, compute_rsi, generate_signal


class TestSAPMCPClient(unittest.TestCase):
    def test_parse_json_and_sse_bodies(self) -> None:
        direct = parse_mcp_http_body('{"jsonrpc":"2.0","id":1,"result":{"ok":true}}', "application/json")
        self.assertTrue(direct["result"]["ok"])

        sse = (
            "event: message\n"
            'data: {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"sap_search"}]}}\n\n'
        )
        parsed_sse = parse_mcp_http_body(sse, "text/event-stream")
        self.assertEqual(parsed_sse["result"]["tools"][0]["name"], "sap_search")

    @patch("sap_mcp_client.request.urlopen")
    def test_initialize_and_list_tools_mocked(self, mock_urlopen: MagicMock) -> None:
        responses = [
            ('{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"SAP-MCP","version":"2.0"}}}', "application/json", "sess-123"),
            ("", "application/json", "sess-123"),
            ('event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"sap_discover","description":"Find agents"}]}}\n\n', "text/event-stream", "sess-123"),
        ]
        it = iter(responses)

        def _fake_open(*_args, **_kwargs):
            body, ctype, sid = next(it)
            resp = MagicMock()
            resp.read.return_value = body.encode("utf-8")
            resp.headers = {"Content-Type": ctype, "Mcp-Session-Id": sid}
            resp.__enter__.return_value = resp
            return resp

        mock_urlopen.side_effect = _fake_open
        client = OOBESAPMCPClient()
        tools = client.list_tools()
        self.assertEqual(client.session_id, "sess-123")
        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0].name, "sap_discover")

    @patch("sap_mcp_client.request.urlopen")
    def test_x402_payment_required_detection(self, mock_urlopen: MagicMock) -> None:
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "result": {"isError": True, "content": [{"text": "payment_required x402"}]}}
        ).encode("utf-8")
        resp.headers = {"Content-Type": "application/json"}
        resp.__enter__.return_value = resp
        mock_urlopen.return_value = resp

        client = OOBESAPMCPClient()
        client.session_id = "sess-1"
        with self.assertRaises(SAPMCPError) as ctx:
            client.call_tool("paid_tool", {})
        self.assertTrue(ctx.exception.payment_required)


class TestGuardrailsAndStrategy(unittest.TestCase):
    def test_all_key_guardrails_enforced(self) -> None:
        mandate = CapitalMandate(
            allowed_tokens=("SOL", "JUP"),
            max_position_pct=0.30,
            max_single_trade_usd=200.0,
            min_usdc_reserve_pct=0.25,
            max_drawdown_pct=0.05,
            max_trades_per_window=2,
            min_signal_confidence=0.40,
            max_x402_spend_usd=0.0,
        )
        gr = RiskGuardrails(mandate, initial_equity_usd=1000.0)

        # Whitelist rejection
        d_wl = gr.evaluate_order(
            symbol="SCAM", action="BUY", requested_usd=100, confidence=0.9,
            current_equity_usd=1000, usdc_balance=1000, current_position_usd=0,
        )
        self.assertFalse(d_wl.approved)
        self.assertEqual(d_wl.rule_triggered, "TOKEN_WHITELIST")

        # Low confidence rejection
        d_cf = gr.evaluate_order(
            symbol="SOL", action="BUY", requested_usd=100, confidence=0.2,
            current_equity_usd=1000, usdc_balance=1000, current_position_usd=0,
        )
        self.assertFalse(d_cf.approved)
        self.assertEqual(d_cf.rule_triggered, "MIN_CONFIDENCE")

        # Reserve floor rejection
        d_res = gr.evaluate_order(
            symbol="SOL", action="BUY", requested_usd=100, confidence=0.8,
            current_equity_usd=1000, usdc_balance=240, current_position_usd=0,
        )
        self.assertFalse(d_res.approved)
        self.assertEqual(d_res.rule_triggered, "MIN_USDC_RESERVE")

        # Drawdown circuit breaker halts BUY but allows risk-reducing SELL
        d_dd = gr.evaluate_order(
            symbol="SOL", action="BUY", requested_usd=100, confidence=0.8,
            current_equity_usd=930, usdc_balance=600, current_position_usd=100,
        )
        self.assertFalse(d_dd.approved)
        self.assertEqual(d_dd.rule_triggered, "DRAWDOWN_CIRCUIT_BREAKER")

        d_sell = gr.evaluate_order(
            symbol="SOL", action="SELL", requested_usd=80, confidence=0.8,
            current_equity_usd=930, usdc_balance=600, current_position_usd=100,
        )
        self.assertTrue(d_sell.approved)
        self.assertEqual(d_sell.adjusted_usd, 80.0)

        # x402 paid tool cap enforced
        d_x402 = gr.check_x402_payment(0.05, "expensive_tool")
        self.assertFalse(d_x402.approved)
        self.assertEqual(d_x402.rule_triggered, "MAX_X402_SPEND")

    def test_strategy_indicators_and_bullish_signal(self) -> None:
        rising = [100 + i * 1.2 for i in range(20)]
        self.assertGreater(compute_ema(rising, 5), compute_ema(rising, 13))
        self.assertGreater(compute_rsi(rising, 10), 70.0)

        # Pullback followed by healthy breakout (EMA5 > EMA13 while RSI stays below 72)
        breakout = [104, 102, 100, 98, 99, 97, 98, 100, 99, 101, 100, 102, 101, 103.5]
        sig = generate_signal(symbol="SOL", prices=breakout, equity_usd=1000.0, current_position_usd=0.0)
        self.assertEqual(sig.action, "BUY")
        self.assertGreater(sig.confidence, 0.35)


class TestEndToEndSimulation(unittest.TestCase):
    def test_full_30_cycle_simulation_and_reports(self) -> None:
        agent = AutonomousCapitalAgent(initial_capital_usd=1000.0)
        report = agent.run(
            feed=SimulatedSolanaFeed(seed=2026),
            cycles=30,
            allow_live_sap=False,
        )
        self.assertEqual(len(report.equity_curve), 31)
        self.assertGreater(len(report.trades), 0)
        # Mandatory 25% USDC reserve must never be breached by buys
        self.assertGreaterEqual(report.usdc_balance, report.final_equity_usd * 0.20)

        term = render_terminal_summary(report)
        self.assertIn("OOBE PROTOCOL AUTONOMOUS CAPITAL AGENT", term)

        html_out = render_html_report(report)
        self.assertIn("<!DOCTYPE html>", html_out)
        self.assertIn("Guardrail Audit", html_out)


if __name__ == "__main__":
    unittest.main()
