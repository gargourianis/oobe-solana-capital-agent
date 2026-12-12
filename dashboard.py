"""Standalone HTML telemetry dashboard and terminal summary for the OOBE Capital Agent."""

from __future__ import annotations

import html

from executor import RunReport


def render_terminal_summary(report: RunReport) -> str:
    approved_cnt = sum(1 for a in report.audit_log if a.get("approved"))
    blocked_cnt = sum(1 for a in report.audit_log if not a.get("approved"))

    lines = [
        f"=== OOBE PROTOCOL AUTONOMOUS CAPITAL AGENT ({report.agent_name}) ===",
        f"  Mode                : {report.mode}",
        f"  SAP MCP Endpoint    : {report.sap_mcp_url} "
        f"({'LIVE CONNECTED' if report.sap_connected_live else 'OFFLINE FALLBACK'})",
        f"  SAP Tools Discovered: {len(report.sap_tools)}",
        "",
        f"  Initial Capital     : {report.initial_capital_usd:,.2f} USDC",
        f"  Final Equity        : {report.final_equity_usd:,.2f} USD ({report.pnl_usd:+.2f} USD / {report.pnl_pct:+.2f}%)",
        f"  Liquid USDC Reserve : {report.usdc_balance:,.2f} USDC",
        f"  Max Drawdown        : {report.max_drawdown_pct:.2f}%",
        f"  Simulated DEX Fees  : {report.total_fees_usd:.4f} USD",
        f"  Guardrail Audit     : {approved_cnt} approved / {blocked_cnt} blocked",
        "",
        "  Current Allocations :",
    ]
    for sym, qty in report.positions_qty.items():
        px = report.latest_prices.get(sym, 0.0)
        val = qty * px
        lines.append(f"    - {sym:<5}: {qty:>12.6f} units (~{val:>8.2f} USD @ {px:g})")

    if report.trades:
        lines.append("")
        lines.append(f"  Recent Paper Executions ({len(report.trades)} total):")
        for tr in report.trades[-8:]:
            lines.append(
                f"    [Cycle {tr.cycle:>2}] {tr.action:<4} {tr.symbol:<4} "
                f"{tr.usd_notional:>7.2f} USD @ {tr.fill_price:g} | {tr.rationale}"
            )
    return "\n".join(lines)


def _render_equity_svg(equity_curve: list[tuple[int, float]]) -> str:
    if len(equity_curve) < 2:
        return "<p class='muted'>Not enough cycles for chart.</p>"
    w, h, pad = 700, 180, 34
    vals = [v for _, v in equity_curve]
    lo = min(vals) * 0.995
    hi = max(vals) * 1.005
    if hi <= lo:
        hi = lo + 1.0

    pts = []
    n = len(equity_curve)
    for idx, (_cyc, val) in enumerate(equity_curve):
        x = pad + (w - 2 * pad) * idx / (n - 1)
        y = h - pad - (h - 2 * pad) * ((val - lo) / (hi - lo))
        pts.append(f"{x:.1f},{y:.1f}")

    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<line x1="{pad}" y1="{h - pad}" x2="{w - pad}" y2="{h - pad}" stroke="#334155" />'
        f'<polyline fill="none" stroke="#22c55e" stroke-width="2.5" points="{" ".join(pts)}" />'
        f'<text x="{pad}" y="18" fill="#94a3b8" font-size="11">High: {max(vals):,.2f} USD</text>'
        f'<text x="{w - pad}" y="18" text-anchor="end" fill="#94a3b8" font-size="11">'
        f'Low: {min(vals):,.2f} USD</text>'
        "</svg>"
    )


def render_html_report(report: RunReport) -> str:
    approved_cnt = sum(1 for a in report.audit_log if a.get("approved"))
    blocked_cnt = sum(1 for a in report.audit_log if not a.get("approved"))
    pnl_color = "#22c55e" if report.pnl_usd >= 0 else "#f87171"

    tools_rows = "".join(
        f"<tr><td><code>{html.escape(t.name)}</code></td><td>{html.escape(t.description[:140])}</td></tr>"
        for t in report.sap_tools[:15]
    )
    trade_rows = "".join(
        "<tr>"
        f"<td>#{tr.cycle}</td>"
        f"<td><strong>{html.escape(tr.action)}</strong></td>"
        f"<td>{html.escape(tr.symbol)}</td>"
        f"<td class='num'>{tr.usd_notional:,.2f} USD</td>"
        f"<td class='num'>{tr.fill_price:g}</td>"
        f"<td class='num'>{tr.fee_usd:.4f} USD</td>"
        f"<td>{html.escape(tr.rationale)}</td>"
        "</tr>"
        for tr in report.trades[-20:]
    ) or "<tr><td colspan='7' class='muted'>No trades executed in this run.</td></tr>"

    audit_parts = []
    for a in report.audit_log[-20:]:
        bg = "#16a34a" if a["approved"] else "#dc2626"
        verdict = "APPROVED" if a["approved"] else "BLOCKED"
        audit_parts.append(
            "<tr>"
            f"<td>{html.escape(str(a['action']))}</td>"
            f"<td>{html.escape(str(a['symbol']))}</td>"
            f"<td><span class='badge' style='background:{bg}'>{verdict}</span></td>"
            f"<td><code>{html.escape(str(a['rule']))}</code></td>"
            f"<td>{html.escape(str(a['reason']))}</td>"
            "</tr>"
        )
    audit_rows = "".join(audit_parts) or "<tr><td colspan='5' class='muted'>No guardrail events recorded.</td></tr>"

    sap_status = "LIVE SAP MCP CONNECTED" if report.sap_connected_live else "OFFLINE SIMULATION CATALOG"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(report.agent_name)} — OOBE Autonomous Capital Agent</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0b1120; color: #f8fafc; margin: 0; padding: 28px;
    }}
    .wrap {{ max-width: 1020px; margin: 0 auto; }}
    h1 {{ margin: 0 0 6px 0; font-size: 25px; }}
    .sub {{ color: #94a3b8; margin: 0 0 20px 0; font-size: 14px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-bottom: 20px; }}
    .card, .panel {{ background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 16px; }}
    .panel {{ margin-bottom: 18px; }}
    .panel h2 {{ margin: 0 0 12px 0; font-size: 16px; }}
    .lbl {{ color: #94a3b8; font-size: 11px; text-transform: uppercase; letter-spacing: .05em; }}
    .val {{ font-size: 24px; font-weight: 700; margin-top: 6px; }}
    .muted {{ color: #94a3b8; font-size: 13px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 8px 6px; border-bottom: 1px solid #334155; text-align: left; }}
    th {{ color: #94a3b8; font-size: 11px; text-transform: uppercase; }}
    td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; color: #fff; }}
    code {{ background: #0f172a; padding: 2px 6px; border-radius: 4px; font-size: 12px; }}
    .chart {{ width: 100%; height: auto; display: block; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>{html.escape(report.agent_name)} — Autonomous Solana Capital Agent</h1>
    <p class="sub">OOBE Protocol SAP MCP Integration ({html.escape(sap_status)}) · {html.escape(report.sap_mcp_url)}</p>

    <div class="grid">
      <div class="card">
        <div class="lbl">Final Equity (Paper)</div>
        <div class="val" style="color:{pnl_color}">{report.final_equity_usd:,.2f} USD</div>
        <div class="muted">PnL: {report.pnl_usd:+.2f} USD ({report.pnl_pct:+.2f}%)</div>
      </div>
      <div class="card">
        <div class="lbl">Liquid USDC Reserve</div>
        <div class="val" style="color:#38bdf8">{report.usdc_balance:,.2f} USDC</div>
        <div class="muted">Mandatory reserve floor enforced</div>
      </div>
      <div class="card">
        <div class="lbl">Max Drawdown</div>
        <div class="val">{report.max_drawdown_pct:.2f}%</div>
        <div class="muted">Circuit breaker armed at 6.0%</div>
      </div>
      <div class="card">
        <div class="lbl">Guardrail Audit</div>
        <div class="val">{approved_cnt} / {approved_cnt + blocked_cnt}</div>
        <div class="muted">{approved_cnt} approved · {blocked_cnt} blocked</div>
      </div>
    </div>

    <div class="panel">
      <h2>Equity Curve</h2>
      {_render_equity_svg(report.equity_curve)}
    </div>

    <div class="panel">
      <h2>OOBE SAP MCP Catalog ({len(report.sap_tools)} Tools Discovered)</h2>
      <p class="muted"><strong>Live <code>sap_get_global_state</code> telemetry:</strong> <code>{html.escape(report.sap_global_state)}</code></p>
      <table>
        <thead><tr><th>Tool Name</th><th>Description</th></tr></thead>
        <tbody>{tools_rows}</tbody>
      </table>
    </div>

    <div class="panel">
      <h2>Paper Execution Log</h2>
      <table>
        <thead>
          <tr><th>Cycle</th><th>Action</th><th>Token</th><th style="text-align:right">Notional</th><th style="text-align:right">Fill Price</th><th style="text-align:right">Fee</th><th>Rationale</th></tr>
        </thead>
        <tbody>{trade_rows}</tbody>
      </table>
    </div>

    <div class="panel">
      <h2>Programmatic Risk Guardrail Audit</h2>
      <table>
        <thead><tr><th>Action</th><th>Token</th><th>Verdict</th><th>Rule</th><th>Details</th></tr></thead>
        <tbody>{audit_rows}</tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""
