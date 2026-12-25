#!/usr/bin/env python3
"""
Trading Strategy Open DeFi API — Minimal 3-Tool MCP Server Prototype.

Wraps the public, unauthenticated Trading Strategy real-time REST endpoints
documented in `tradingstrategy-ai/spec/open-defi-api.yaml`:
  1. GET /pairs & GET /exchanges  -> list_exchanges_and_pairs
  2. GET /pair-details            -> get_pair_details
  3. GET /candles                 -> get_ohlcv_or_tvl_candles

No API key is required for these real-time endpoints (bulk Parquet backtesting
endpoints such as /pair-universe and /candles-all require a free API key via
TRADING_STRATEGY_API_KEY in the Authorization header).

Usage (with official `mcp` package installed):
    mcp run tradingstrategy_mcp_server.py

Usage (zero-extra-deps JSON-RPC 2.0 stdio MCP mode):
    python3 tradingstrategy_mcp_server.py
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Literal, Optional
from urllib.parse import urlencode

import httpx

BASE_URL = os.environ.get("TRADING_STRATEGY_API_URL", "https://tradingstrategy.ai/api").rstrip("/")
API_KEY = os.environ.get("TRADING_STRATEGY_API_KEY", "").strip()
DEFAULT_TIMEOUT = 20.0

VALID_TIME_BUCKETS = {"1m", "5m", "15m", "1h", "4h", "1d", "7d", "30d"}
VALID_CANDLE_TYPES = {"price", "tvl"}
VALID_PAIR_SORTS = {
    "pair_id",
    "volume",
    "volume_30d",
    "price_change_24h",
    "liquidity",
    "liquidity_change_abs_24h",
    "liquidity_change_relative_24h",
    "tvl",
}
VALID_PAIR_FILTERS = {"unfiltered", "min_liquidity_100k", "min_liquidity_1M"}


class TradingStrategyClient:
    """Thin async/sync HTTP client aligned with Open DeFi API v0.1."""

    def __init__(
        self,
        base_url: str = BASE_URL,
        api_key: str = API_KEY,
        timeout: float = DEFAULT_TIMEOUT,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {
            "Accept": "application/json",
            "User-Agent": "tradingstrategy-mcp-prototype/0.1",
        }
        if api_key:
            headers["Authorization"] = api_key
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        resp = self._client.get(path, params=clean)
        resp.raise_for_status()
        return resp.json()

    # --- Tool 1: Exchange & Trading Pair Lookup ---
    def list_exchanges_and_pairs(
        self,
        mode: Literal["pairs", "exchanges"] = "pairs",
        chain_slug: Optional[str] = None,
        exchange_slug: Optional[str] = None,
        token_address: Optional[str] = None,
        sort: str = "volume_30d",
        direction: Literal["asc", "desc"] = "desc",
        liquidity_filter: str = "min_liquidity_1M",
        page: int = 0,
        page_size: int = 20,
        filter_zero_volume: bool = True,
    ) -> dict[str, Any]:
        """Query DEX venues (/exchanges) or filter active trading pairs (/pairs)."""
        if mode == "exchanges":
            ex_sort = sort if sort in {"usd_volume_30d", "pair_count"} else "usd_volume_30d"
            data = self._get(
                "/exchanges",
                {
                    "chain_slug": chain_slug,
                    "address": token_address,
                    "sort": ex_sort,
                    "direction": direction,
                    "filter_zero_volume": str(filter_zero_volume).lower(),
                },
            )
            return {
                "endpoint": "/exchanges",
                "requires_api_key": False,
                "count": len(data) if isinstance(data, list) else len(data.get("exchanges", [])),
                "data": data,
            }

        if mode != "pairs":
            raise ValueError("mode must be 'pairs' or 'exchanges'")
        if sort not in VALID_PAIR_SORTS:
            raise ValueError(f"Invalid sort '{sort}'. Expected one of: {sorted(VALID_PAIR_SORTS)}")
        if liquidity_filter not in VALID_PAIR_FILTERS:
            raise ValueError(
                f"Invalid liquidity_filter '{liquidity_filter}'. Expected one of: {sorted(VALID_PAIR_FILTERS)}"
            )
        page = max(0, min(int(page), 1000))
        page_size = max(1, min(int(page_size), 1000))

        data = self._get(
            "/pairs",
            {
                "chain_slugs": chain_slug,
                "exchange_slugs": exchange_slug,
                "token_addresses": token_address,
                "sort": sort,
                "direction": direction,
                "filter": liquidity_filter,
                "page": page,
                "page_size": page_size,
                "eligible_only": "true",
                "format": "json",
            },
        )
        return {
            "endpoint": "/pairs",
            "requires_api_key": False,
            "query": {
                "chain_slugs": chain_slug,
                "exchange_slugs": exchange_slug,
                "sort": sort,
                "direction": direction,
                "filter": liquidity_filter,
                "page": page,
                "page_size": page_size,
            },
            "data": data,
        }

    # --- Tool 2: Trading Pair Details & ID Resolution ---
    def get_pair_details(
        self,
        chain_slug: str,
        exchange_slug: str,
        pair_slug: str,
    ) -> dict[str, Any]:
        """Resolve a human-readable DEX pair (e.g. ETH-USDC) to pair_id, volume, and liquidity."""
        if not (chain_slug and exchange_slug and pair_slug):
            raise ValueError("chain_slug, exchange_slug, and pair_slug are all required")
        data = self._get(
            "/pair-details",
            {
                "chain_slug": chain_slug.strip().lower(),
                "exchange_slug": exchange_slug.strip().lower(),
                "pair_slug": pair_slug.strip(),
            },
        )
        summary = data.get("summary", {}) if isinstance(data, dict) else {}
        return {
            "endpoint": "/pair-details",
            "requires_api_key": False,
            "pair_id": summary.get("pair_id"),
            "pair_name": summary.get("pair_name"),
            "data": data,
        }

    # --- Tool 3: OHLCV Price or TVL/Liquidity Candles ---
    def get_ohlcv_or_tvl_candles(
        self,
        pair_ids: list[int] | str,
        time_bucket: str = "1h",
        candle_type: str = "price",
        start: Optional[str] = None,
        end: Optional[str] = None,
        exchange_type: Optional[str] = None,
    ) -> dict[str, Any]:
        """Fetch OHLCV price or TVL liquidity candles from /candles (max 100 pairs, 10,000 candles)."""
        if time_bucket not in VALID_TIME_BUCKETS:
            raise ValueError(
                f"Invalid time_bucket '{time_bucket}'. Expected one of: {sorted(VALID_TIME_BUCKETS)}"
            )
        if candle_type not in VALID_CANDLE_TYPES:
            raise ValueError(
                f"Invalid candle_type '{candle_type}'. Expected one of: {sorted(VALID_CANDLE_TYPES)}"
            )

        if isinstance(pair_ids, str):
            parsed_ids = [int(x.strip()) for x in pair_ids.split(",") if x.strip()]
        else:
            parsed_ids = [int(x) for x in pair_ids]

        if not parsed_ids or any(pid < 1 for pid in parsed_ids):
            raise ValueError("pair_ids must contain at least one positive integer pair ID")
        if len(parsed_ids) > 100:
            raise ValueError("pair_ids supports a maximum of 100 pair IDs per request")

        joined_ids = ",".join(str(pid) for pid in dict.fromkeys(parsed_ids))
        data = self._get(
            "/candles",
            {
                "pair_ids": joined_ids,
                "time_bucket": time_bucket,
                "candle_type": candle_type,
                "start": start,
                "end": end,
                "exchange_type": exchange_type,
            },
        )
        return {
            "endpoint": "/candles",
            "requires_api_key": False,
            "pair_ids": joined_ids,
            "time_bucket": time_bucket,
            "candle_type": candle_type,
            "data": data,
        }


# ---------------------------------------------------------------------------
# Official FastMCP registration (used when `mcp` SDK is installed)
# ---------------------------------------------------------------------------
try:
    from mcp.server.fastmcp import FastMCP  # type: ignore

    mcp = FastMCP("tradingstrategy-open-defi")
    _default_client = TradingStrategyClient()

    @mcp.tool()
    def list_exchanges_and_pairs(
        mode: Literal["pairs", "exchanges"] = "pairs",
        chain_slug: Optional[str] = None,
        exchange_slug: Optional[str] = None,
        token_address: Optional[str] = None,
        sort: str = "volume_30d",
        direction: Literal["asc", "desc"] = "desc",
        liquidity_filter: str = "min_liquidity_1M",
        page: int = 0,
        page_size: int = 20,
        filter_zero_volume: bool = True,
    ) -> dict[str, Any]:
        """List DEX exchanges (/exchanges) or filter active trading pairs (/pairs)."""
        return _default_client.list_exchanges_and_pairs(
            mode=mode,
            chain_slug=chain_slug,
            exchange_slug=exchange_slug,
            token_address=token_address,
            sort=sort,
            direction=direction,
            liquidity_filter=liquidity_filter,
            page=page,
            page_size=page_size,
            filter_zero_volume=filter_zero_volume,
        )

    @mcp.tool()
    def get_pair_details(chain_slug: str, exchange_slug: str, pair_slug: str) -> dict[str, Any]:
        """Get DEX pair metadata, pair_id, volume, and liquidity from /pair-details."""
        return _default_client.get_pair_details(
            chain_slug=chain_slug,
            exchange_slug=exchange_slug,
            pair_slug=pair_slug,
        )

    @mcp.tool()
    def get_ohlcv_or_tvl_candles(
        pair_ids: list[int],
        time_bucket: str = "1h",
        candle_type: str = "price",
        start: Optional[str] = None,
        end: Optional[str] = None,
        exchange_type: Optional[str] = None,
    ) -> dict[str, Any]:
        """Fetch OHLCV price or TVL liquidity candles from /candles."""
        return _default_client.get_ohlcv_or_tvl_candles(
            pair_ids=pair_ids,
            time_bucket=time_bucket,
            candle_type=candle_type,
            start=start,
            end=end,
            exchange_type=exchange_type,
        )

except ImportError:
    mcp = None


# ---------------------------------------------------------------------------
# Standard JSON-RPC 2.0 MCP stdio server (zero extra dependencies)
# ---------------------------------------------------------------------------
TOOL_DEFINITIONS = [
    {
        "name": "list_exchanges_and_pairs",
        "description": "List DEX exchanges (/exchanges) or query/filter active trading pairs (/pairs) on Trading Strategy Open DeFi API.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["pairs", "exchanges"], "default": "pairs"},
                "chain_slug": {"type": "string", "description": "e.g. ethereum, polygon, binance"},
                "exchange_slug": {"type": "string", "description": "e.g. uniswap-v2, pancakeswap-v2"},
                "token_address": {"type": "string"},
                "sort": {"type": "string", "default": "volume_30d"},
                "direction": {"type": "string", "enum": ["asc", "desc"], "default": "desc"},
                "liquidity_filter": {
                    "type": "string",
                    "enum": sorted(VALID_PAIR_FILTERS),
                    "default": "min_liquidity_1M",
                },
                "page": {"type": "integer", "minimum": 0, "maximum": 1000, "default": 0},
                "page_size": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 20},
                "filter_zero_volume": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "get_pair_details",
        "description": "Resolve a DEX trading pair (e.g. ETH-USDC) to internal pair_id, volume, and liquidity via /pair-details.",
        "inputSchema": {
            "type": "object",
            "required": ["chain_slug", "exchange_slug", "pair_slug"],
            "properties": {
                "chain_slug": {"type": "string"},
                "exchange_slug": {"type": "string"},
                "pair_slug": {"type": "string"},
            },
        },
    },
    {
        "name": "get_ohlcv_or_tvl_candles",
        "description": "Fetch OHLCV price or TVL liquidity candles for up to 100 pair_ids via /candles.",
        "inputSchema": {
            "type": "object",
            "required": ["pair_ids"],
            "properties": {
                "pair_ids": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                "time_bucket": {"type": "string", "enum": sorted(VALID_TIME_BUCKETS), "default": "1h"},
                "candle_type": {"type": "string", "enum": sorted(VALID_CANDLE_TYPES), "default": "price"},
                "start": {"type": "string", "description": "ISO 8601 UTC timestamp"},
                "end": {"type": "string", "description": "ISO 8601 UTC timestamp"},
                "exchange_type": {"type": "string"},
            },
        },
    },
]


def handle_jsonrpc_message(msg: dict[str, Any], client: TradingStrategyClient) -> Optional[dict[str, Any]]:
    """Handle one MCP JSON-RPC 2.0 request and return a response dict (None for notifications)."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if msg_id is None:
        return None  # notification (e.g. notifications/initialized)

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tradingstrategy-open-defi", "version": "0.1.0"},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOL_DEFINITIONS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "list_exchanges_and_pairs":
                payload = client.list_exchanges_and_pairs(**args)
            elif name == "get_pair_details":
                payload = client.get_pair_details(**args)
            elif name == "get_ohlcv_or_tvl_candles":
                payload = client.get_ohlcv_or_tvl_candles(**args)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> None:
    """Run JSON-RPC 2.0 MCP server over stdin/stdout."""
    client = TradingStrategyClient()
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue
            resp = handle_jsonrpc_message(msg, client)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()
    finally:
        client.close()


if __name__ == "__main__":
    if mcp is not None and os.environ.get("USE_FASTMCP", "1") == "1":
        mcp.run()
    else:
        serve_stdio()
