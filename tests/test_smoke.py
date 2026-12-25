#!/usr/bin/env python3
"""Smoke tests for tradingstrategy_mcp_server.py (OpenAPI mapping + MCP JSON-RPC 2.0 handshake)."""

import json
import sys
from pathlib import Path

import httpx

OUTPUT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OUTPUT_DIR))

import tradingstrategy_mcp_server as srv  # noqa: E402


def mock_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    q = dict(request.url.params)

    if path == "/api/exchanges":
        assert q.get("chain_slug") == "ethereum"
        return httpx.Response(
            200,
            json=[
                {"exchange_slug": "uniswap-v2", "chain_slug": "ethereum", "usd_volume_30d": 125000000.0},
                {"exchange_slug": "sushiswap", "chain_slug": "ethereum", "usd_volume_30d": 42000000.0},
            ],
        )

    if path == "/api/pairs":
        assert q.get("chain_slugs") == "ethereum"
        assert q.get("exchange_slugs") == "uniswap-v2"
        assert q.get("sort") == "volume_30d"
        assert q.get("filter") == "min_liquidity_1M"
        return httpx.Response(
            200,
            json={
                "results": [
                    {"pair_id": 1, "pair_symbol": "WETH-USDC", "usd_liquidity_latest": 48500000.0},
                ],
                "total": 1,
            },
        )

    if path == "/api/pair-details":
        assert q.get("chain_slug") == "ethereum"
        assert q.get("exchange_slug") == "uniswap-v2"
        assert q.get("pair_slug") == "ETH-USDC"
        return httpx.Response(
            200,
            json={
                "summary": {
                    "pair_id": 1,
                    "pair_name": "WETH-USDC",
                    "exchange_slug": "uniswap-v2",
                    "chain_slug": "ethereum",
                },
                "additional_details": {"usd_liquidity_latest": 48500000.0},
            },
        )

    if path == "/api/candles":
        assert q.get("pair_ids") == "1"
        assert q.get("time_bucket") == "1h"
        assert q.get("candle_type") in {"price", "tvl"}
        return httpx.Response(
            200,
            json={
                "1": [
                    {"ts": "2026-12-25T10:00:00", "o": 3420.5, "h": 3440.0, "l": 3410.0, "c": 3435.2, "v": 182400.0}
                ]
            },
        )

    return httpx.Response(404, json={"detail": f"Unmocked path: {path}"})


def main() -> None:
    transport = httpx.MockTransport(mock_handler)
    client = srv.TradingStrategyClient(transport=transport)

    # 1. MCP initialize handshake
    init_resp = srv.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, client)
    assert init_resp["result"]["serverInfo"]["name"] == "tradingstrategy-open-defi"

    # 2. MCP tools/list check (must expose exactly 3 tools)
    list_resp = srv.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, client)
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert tool_names == [
        "list_exchanges_and_pairs",
        "get_pair_details",
        "get_ohlcv_or_tvl_candles",
    ], f"Unexpected tools: {tool_names}"

    # 3. Tool 1 (pairs mode)
    t1_pairs = srv.handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "list_exchanges_and_pairs",
                "arguments": {
                    "mode": "pairs",
                    "chain_slug": "ethereum",
                    "exchange_slug": "uniswap-v2",
                    "sort": "volume_30d",
                    "liquidity_filter": "min_liquidity_1M",
                },
            },
        },
        client,
    )
    assert not t1_pairs["result"]["isError"]
    p1 = json.loads(t1_pairs["result"]["content"][0]["text"])
    assert p1["endpoint"] == "/pairs"
    assert p1["requires_api_key"] is False

    # 4. Tool 1 (exchanges mode)
    t1_ex = client.list_exchanges_and_pairs(mode="exchanges", chain_slug="ethereum")
    assert t1_ex["count"] == 2

    # 5. Tool 2 (pair details & pair_id resolution)
    t2 = srv.handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "get_pair_details",
                "arguments": {
                    "chain_slug": "ethereum",
                    "exchange_slug": "uniswap-v2",
                    "pair_slug": "ETH-USDC",
                },
            },
        },
        client,
    )
    assert not t2["result"]["isError"]
    p2 = json.loads(t2["result"]["content"][0]["text"])
    assert p2["pair_id"] == 1
    assert p2["pair_name"] == "WETH-USDC"

    # 6. Tool 3 (OHLCV price candles)
    t3 = srv.handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "get_ohlcv_or_tvl_candles",
                "arguments": {
                    "pair_ids": [p2["pair_id"]],
                    "time_bucket": "1h",
                    "candle_type": "price",
                },
            },
        },
        client,
    )
    assert not t3["result"]["isError"]
    p3 = json.loads(t3["result"]["content"][0]["text"])
    assert p3["endpoint"] == "/candles"
    assert p3["data"]["1"][0]["c"] == 3435.2

    # 7. Tool 3 (TVL liquidity candles)
    t3_tvl = client.get_ohlcv_or_tvl_candles(pair_ids=[1], time_bucket="1h", candle_type="tvl")
    assert t3_tvl["candle_type"] == "tvl"

    # 8. Validation error path (invalid time_bucket must return isError=True)
    bad = srv.handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "get_ohlcv_or_tvl_candles",
                "arguments": {"pair_ids": [1], "time_bucket": "99h"},
            },
        },
        client,
    )
    assert bad["result"]["isError"] is True

    # 9. Syntax / AST sanity: verify all 8 checks passed
    client.close()
    print("ALL 8 SMOKE TESTS PASSED: initialize, tools/list, pairs, exchanges, pair-details, candles(price), candles(tvl), error-validation")


if __name__ == "__main__":
    main()
