"""CLI entry point for the OOBE Protocol Autonomous Capital Agent on Solana."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from dashboard import render_html_report, render_terminal_summary
from executor import AutonomousCapitalAgent
from guardrails import CapitalMandate
from market_data import LivePublicSolanaFeed, SimulatedSolanaFeed
from sap_mcp_client import DEFAULT_SAP_MCP_URL, OOBESAPMCPClient, SAPMCPError


BASE_DIR = Path(__file__).resolve().parent


def cmd_sap_discover(args: argparse.Namespace) -> int:
    client = OOBESAPMCPClient(endpoint_url=args.sap_url)
    print(f"=== DISCOVERING OOBE SAP MCP TOOLS ({args.sap_url}) ===")
    try:
        init_info = client.initialize()
        tools = client.list_tools()
    except SAPMCPError as exc:
        print(f"SAP MCP Error: {exc}", file=sys.stderr)
        return 1

    server_info = init_info.get("serverInfo", {}) if isinstance(init_info, dict) else {}
    print(f"Server   : {server_info.get('name', 'OOBE SAP MCP')} {server_info.get('version', '')}")
    if client.session_id:
        print(f"Session  : {client.session_id}")
    print(f"Tools    : {len(tools)} discovered\n")
    for idx, tool in enumerate(tools[: args.limit], start=1):
        desc = tool.description.replace("\n", " ")[:95]
        print(f"  {idx:>2}. {tool.name:<34} — {desc}")
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    mandate = CapitalMandate(
        max_position_pct=args.max_pos_pct,
        max_single_trade_usd=args.max_trade_usd,
        min_usdc_reserve_pct=args.min_reserve_pct,
        max_drawdown_pct=args.max_dd_pct,
    )
    agent = AutonomousCapitalAgent(
        agent_name=args.name,
        initial_capital_usd=args.capital,
        mandate=mandate,
        sap_client=OOBESAPMCPClient(endpoint_url=args.sap_url, client_name=args.name),
    )
    feed = SimulatedSolanaFeed(seed=args.seed)
    report = agent.run(
        feed=feed,
        cycles=args.cycles,
        allow_live_sap=args.live_sap,
        mode="paper-simulation",
    )
    print(render_terminal_summary(report))

    out_html = Path(args.html)
    out_html.write_text(render_html_report(report), encoding="utf-8")
    print(f"\nHTML telemetry dashboard saved to: {out_html.resolve()}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    mandate = CapitalMandate(
        max_position_pct=args.max_pos_pct,
        max_single_trade_usd=args.max_trade_usd,
        min_usdc_reserve_pct=args.min_reserve_pct,
        max_drawdown_pct=args.max_dd_pct,
    )
    agent = AutonomousCapitalAgent(
        agent_name=args.name,
        initial_capital_usd=args.capital,
        mandate=mandate,
        sap_client=OOBESAPMCPClient(endpoint_url=args.sap_url, client_name=args.name),
    )
    feed = LivePublicSolanaFeed() if args.live_prices else SimulatedSolanaFeed(seed=2026)
    mode = "live-prices-paper-execution" if args.live_prices else "live-sap-simulated-prices"
    report = agent.run(
        feed=feed,
        cycles=args.cycles,
        interval_seconds=args.interval,
        allow_live_sap=True,
        mode=mode,
    )
    print(render_terminal_summary(report))
    out_html = Path(args.html)
    out_html.write_text(render_html_report(report), encoding="utf-8")
    print(f"\nHTML telemetry dashboard saved to: {out_html.resolve()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OOBE Protocol Autonomous Capital Agent on Solana (SAP MCP + Risk Guardrails)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sap = sub.add_parser("sap-discover", help="Connect live to OOBE SAP MCP and list available tools.")
    p_sap.add_argument("--sap-url", default=DEFAULT_SAP_MCP_URL)
    p_sap.add_argument("--limit", type=int, default=25)

    for cmd_name, help_text in (
        ("simulate", "Run a deterministic offline multi-cycle paper-trading simulation."),
        ("run", "Run autonomous agent cycles with live OOBE SAP MCP discovery and optional live prices."),
    ):
        p = sub.add_parser(cmd_name, help=help_text)
        p.add_argument("--name", default="TNAgentPy-CapitalAgent")
        p.add_argument("--sap-url", default=DEFAULT_SAP_MCP_URL)
        p.add_argument("--capital", type=float, default=1000.0)
        p.add_argument("--cycles", type=int, default=30 if cmd_name == "simulate" else 5)
        p.add_argument("--max-pos-pct", type=float, default=0.35)
        p.add_argument("--max-trade-usd", type=float, default=250.0)
        p.add_argument("--min-reserve-pct", type=float, default=0.25)
        p.add_argument("--max-dd-pct", type=float, default=0.06)
        p.add_argument("--html", default=str(BASE_DIR / "capital_agent_report.html"))
        if cmd_name == "simulate":
            p.add_argument("--seed", type=int, default=2026)
            p.add_argument("--live-sap", action="store_true", help="Also query live SAP MCP during simulation.")
        else:
            p.add_argument("--interval", type=float, default=5.0, help="Seconds between live cycles.")
            p.add_argument("--live-prices", action="store_true", help="Fetch live SOL/JUP/BONK USD prices.")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    dispatch = {
        "sap-discover": cmd_sap_discover,
        "simulate": cmd_simulate,
        "run": cmd_run,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
