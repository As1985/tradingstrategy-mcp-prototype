# Trading Strategy Open DeFi API — MCP Server Prototype

Independent, minimal **3-tool Model Context Protocol (MCP)** server prototype wrapping the public, unauthenticated real-time endpoints documented in [`tradingstrategy-ai/spec/open-defi-api.yaml`](https://github.com/tradingstrategy-ai/spec/blob/main/open-defi-api.yaml).

No API key is required for these real-time endpoints. (Bulk Parquet backtesting datasets such as `/pair-universe`, `/candles-all`, and `/liquidity-all` require a free API key from Trading Strategy via the `TRADING_STRATEGY_API_KEY` environment variable.)

## Included Tools

| Tool | Endpoint(s) | Purpose |
| --- | --- | --- |
| `list_exchanges_and_pairs` | `GET /exchanges`, `GET /pairs` | List DEX venues or filter active trading pairs by chain, exchange, sort metric (`volume_30d`, `liquidity`, `tvl`), and liquidity threshold. |
| `get_pair_details` | `GET /pair-details` | Resolve human-readable pair slugs (e.g., `ETH-USDC`) on a chain/DEX into internal `pair_id`, volume, and liquidity metadata. |
| `get_ohlcv_or_tvl_candles` | `GET /candles` | Fetch OHLCV price or TVL liquidity candles (`1m`–`30d`, up to 100 `pair_ids` per call). |

## Quickstart

### 1. Zero-extra-dependencies stdio mode (Python 3.10+ with `httpx`)

```bash
pip install httpx
python3 tradingstrategy_mcp_server.py
```

The server speaks standard MCP **JSON-RPC 2.0 over stdio** (`initialize`, `tools/list`, `tools/call`).

### 2. FastMCP mode (with the official `mcp` SDK)

```bash
pip install "mcp[cli]" httpx
mcp run tradingstrategy_mcp_server.py
```

### Claude Desktop / Cursor configuration example

```json
{
  "mcpServers": {
    "tradingstrategy": {
      "command": "python3",
      "args": ["/path/to/tradingstrategy-mcp-prototype/tradingstrategy_mcp_server.py"],
      "env": {
        "TRADING_STRATEGY_API_URL": "https://tradingstrategy.ai/api"
      }
    }
  }
}
```

## Testing & Scope Transparency

```bash
python3 tests/test_smoke.py
```

The included 8 smoke tests validate the MCP JSON-RPC 2.0 handshake, exact tool definitions, OpenAPI query parameter mapping, ticker-to-`pair_id` chaining, `price`/`tvl` candle modes, and input validation errors.

**Note:** Because this prototype was built and tested inside an isolated environment without outbound internet access, the smoke tests use `httpx.MockTransport` fixtures aligned to `open-defi-api.yaml` rather than live calls to `tradingstrategy.ai`. Live end-to-end integration tests, `/candles-jsonl` streaming support, and production packaging are next-step deliverables.

## License

MIT — see [LICENSE](LICENSE).
