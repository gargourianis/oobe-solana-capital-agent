# TNAgentPy — Autonomous Capital Agent on Solana (OOBE Protocol SAP MCP)

A zero-dependency Python autonomous capital-management agent built for the **OOBE Protocol — Build an Autonomous Capital Agent on Solana** Superteam Earn bounty (500 USDC).

## Architecture

```text
+----------------------------------------------------------------------+
|                 AutonomousCapitalAgent (Observe -> Act)              |
+----------------------------------------------------------------------+
   |                        |                       |
   v                        v                       v
[OOBE SAP MCP Client]  [Solana Price Feed]    [Quantitative Engine]
mcp.sap.oobeprotocol.ai  CoinGecko / Sim       EMA(5/13) + RSI + Vol
(Streamable HTTP MCP     SOL, JUP, BONK        Confidence & Volatility
 + x402 handling)                               Position Sizing
                            |
                            v
              [Programmatic Risk Guardrails]
               - Token Whitelist (SOL/JUP/BONK)
               - Max Single Asset Concentration (35%)
               - Hard Single Trade Cap (250 USD)
               - Mandatory USDC Reserve Floor (25%)
               - Drawdown Circuit Breaker (6%)
               - Rolling Trade Rate Limiter
               - x402 Paid-Tool Spend Cap
                            |
                            v
          [Paper Execution Engine + HTML Telemetry]
           Realistic DEX fee (10 bps) & slippage (15 bps)
           Equity Curve SVG + Full Guardrail Audit Trail
```

## Key Features

1. **Native OOBE SAP MCP Integration ([`sap_mcp_client.py`](sap_mcp_client.py))**:
   - Implements MCP JSON-RPC 2.0 Streamable HTTP (`initialize`, `notifications/initialized`, `tools/list`, `tools/call`) directly against `https://mcp.sap.oobeprotocol.ai/mcp`.
   - Parses both direct `application/json` and SSE (`text/event-stream`) responses, preserves `Mcp-Session-Id`, and intercepts HTTP `402` / `x402` payment-required responses under strict spend guardrails.
2. **Deterministic Signal Engine ([`strategy.py`](strategy.py))**:
   - Combines Fast/Slow EMA trend detection, RSI overbought/oversold filters, and volatility-scaled sizing.
3. **Hard Programmatic Guardrails ([`guardrails.py`](guardrails.py))**:
   - Every proposed order is evaluated against 7 hard safety rules before execution, producing a complete auditable log (`APPROVED` / `BLOCKED` with exact rule name).
4. **Zero-Capital Paper Execution & Visual Report ([`executor.py`](executor.py), [`dashboard.py`](dashboard.py))**:
   - Safe out-of-the-box paper-trading simulator with Solana DEX fees and slippage modeling, generating a self-contained HTML dashboard (`capital_agent_report.html`).

## Quickstart

Requires **Python 3.10+** (standard library only — zero `pip install` needed).

```bash
cd bounty_oobe_capital_agent

# 1. Discover live tools on OOBE Protocol's SAP MCP server
python main.py sap-discover

# 2. Run a 30-cycle autonomous paper-trading simulation + HTML report
python main.py simulate --cycles 30 --capital 1000 --live-sap

# 3. Run autonomous cycles against live Solana prices (CoinGecko) + live SAP MCP
python main.py run --cycles 5 --interval 10 --live-prices

# 4. Run full unit test suite
python -m unittest discover -s tests -v
```

## Submission Checklist (Superteam Earn)

1. Push the `bounty_oobe_capital_agent/` folder to a public GitHub repository.
2. Run `python main.py sap-discover` and `python main.py simulate --cycles 30 --live-sap`, then open `capital_agent_report.html` to capture screenshots / a 60-second demo video.
3. Submit your GitHub repo link and demo proof on the official listing page:
   https://earn.superteam.fun/listing/build-an-autonomous-capital-agent-on-solana-and-compete-for-dollar500-in-rewards
