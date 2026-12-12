"""Streamable HTTP MCP client for OOBE Protocol's Synapse Agent Protocol (SAP MCP).

Connects natively to https://mcp.sap.oobeprotocol.ai/mcp using JSON-RPC 2.0 over HTTP
(supporting both direct application/json responses and text/event-stream SSE frames),
plus graceful handling of HTTP 402 / x402 payment_required responses under strict spend guardrails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any
from urllib import error, request


DEFAULT_SAP_MCP_URL = "https://mcp.sap.oobeprotocol.ai/mcp"


class SAPMCPError(RuntimeError):
    """Error raised when communicating with the OOBE SAP MCP server."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        payment_required: bool = False,
        raw_payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payment_required = payment_required
        self.raw_payload = raw_payload


@dataclass(frozen=True)
class MCPTool:
    """Descriptor for a tool discovered from the OOBE SAP MCP catalog."""

    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)


def parse_mcp_http_body(raw_body: str, content_type: str = "") -> dict[str, Any]:
    """Parses either standard JSON-RPC payloads or SSE `data:` frames."""
    text = raw_body.strip()
    if not text:
        return {}

    if "text/event-stream" in content_type.lower() or text.startswith("event:") or text.startswith("data:"):
        last_json: dict[str, Any] | None = None
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("data:"):
                payload = stripped[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    parsed = json.loads(payload)
                    if isinstance(parsed, dict):
                        last_json = parsed
                except json.JSONDecodeError:
                    continue
        if last_json is not None:
            return last_json
        raise SAPMCPError(f"Unable to parse SSE stream payload from SAP MCP: {text[:200]}")

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SAPMCPError(f"Invalid JSON payload from SAP MCP: {text[:200]}") from exc
    if not isinstance(parsed, dict):
        raise SAPMCPError(f"Unexpected non-object JSON-RPC response: {type(parsed).__name__}")
    return parsed


class OOBESAPMCPClient:
    """Official-spec Streamable HTTP MCP client for OOBE Protocol SAP MCP."""

    def __init__(
        self,
        endpoint_url: str = DEFAULT_SAP_MCP_URL,
        *,
        client_name: str = "TNAgentPy-CapitalAgent",
        client_version: str = "1.0.0",
        timeout_seconds: int = 15,
    ) -> None:
        self.endpoint_url = endpoint_url.strip() or DEFAULT_SAP_MCP_URL
        self.client_name = client_name
        self.client_version = client_version
        self.timeout_seconds = timeout_seconds
        self.session_id: str | None = None
        self.server_info: dict[str, Any] = {}
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        notification: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notification:
            body["id"] = self._next_id()
        if params is not None:
            body["params"] = params

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"{self.client_name}/{self.client_version}",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        req = request.Request(
            url=self.endpoint_url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with request.urlopen(req, timeout=self.timeout_seconds) as resp:
                resp_session = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if resp_session:
                    self.session_id = resp_session.strip()
                content_type = resp.headers.get("Content-Type", "")
                raw = resp.read().decode("utf-8", errors="replace")
        except error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 402:
                raise SAPMCPError(
                    f"x402 Payment Required for {method}: {err_body[:250]}",
                    status_code=402,
                    payment_required=True,
                    raw_payload=err_body,
                ) from exc
            raise SAPMCPError(
                f"HTTP {exc.code} from SAP MCP on {method}: {err_body[:250]}",
                status_code=exc.code,
                raw_payload=err_body,
            ) from exc
        except error.URLError as exc:
            raise SAPMCPError(f"Network error contacting {self.endpoint_url}: {exc.reason}") from exc

        if notification and not raw.strip():
            return {}

        parsed = parse_mcp_http_body(raw, content_type=content_type)
        if "error" in parsed and parsed["error"] is not None:
            err_obj = parsed["error"]
            err_str = json.dumps(err_obj)
            is_x402 = "payment_required" in err_str.lower() or "402" in err_str
            raise SAPMCPError(
                f"SAP MCP RPC error on {method}: {err_str[:250]}",
                payment_required=is_x402,
                raw_payload=err_obj,
            )

        result = parsed.get("result", {})
        if isinstance(result, dict):
            # MCP SDK compatibility: x402 payment_required sometimes wrapped inside isError tool result
            result_str = json.dumps(result)
            if result.get("isError") and "payment_required" in result_str.lower():
                raise SAPMCPError(
                    f"SAP MCP x402 payment required on {method}",
                    status_code=402,
                    payment_required=True,
                    raw_payload=result,
                )
        return result if isinstance(result, dict) else {"value": result}

    def initialize(self) -> dict[str, Any]:
        """Performs the MCP initialize handshake against OOBE SAP MCP."""
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "clientInfo": {
                    "name": self.client_name,
                    "version": self.client_version,
                },
            },
        )
        self.server_info = result.get("serverInfo", {}) if isinstance(result, dict) else {}
        try:
            self._rpc("notifications/initialized", notification=True)
        except SAPMCPError:
            # Some stateless HTTP MCP endpoints ignore notification calls.
            pass
        return result

    def list_tools(self) -> list[MCPTool]:
        """Discovers available tools published on the OOBE SAP MCP server."""
        if not self.server_info and not self.session_id:
            self.initialize()
        result = self._rpc("tools/list", {})
        raw_tools = result.get("tools", []) if isinstance(result, dict) else []
        tools: list[MCPTool] = []
        for item in raw_tools:
            if not isinstance(item, dict):
                continue
            tools.append(
                MCPTool(
                    name=str(item.get("name") or ""),
                    description=str(item.get("description") or "").strip(),
                    input_schema=item.get("inputSchema") or {},
                )
            )
        return tools

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invokes a discovered OOBE SAP MCP tool."""
        if not self.server_info and not self.session_id:
            self.initialize()
        return self._rpc(
            "tools/call",
            {
                "name": tool_name,
                "arguments": arguments or {},
            },
        )


def fallback_sap_tools() -> list[MCPTool]:
    """Deterministic fallback catalog used only during offline simulations/tests."""
    return [
        MCPTool(
            name="sap_discover_agents",
            description="Discover registered autonomous agents and capabilities on Synapse Agent Protocol (Solana).",
        ),
        MCPTool(
            name="sap_get_registry_stats",
            description="Query global SAP registry metrics, verified tools, and active agent escrows.",
        ),
        MCPTool(
            name="sap_search_tools",
            description="Search typed on-chain DeFi & analytics tools published by OOBE ecosystem providers.",
        ),
    ]
