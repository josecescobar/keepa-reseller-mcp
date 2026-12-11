# keepa-reseller-mcp

Read-only Keepa tools for AI agents. Plug it into Grok, Claude or any MCP client and
your agent can check real Amazon price and sales-rank history before it tells you a
deal is good.

I built this for my own resale business. My agents use it to check sneaker and
retail deals before I buy. This public version contains only the Keepa part: no seller
account, no listings, nothing that can buy, list or change anything.

## Tools

| Tool | What it does | Keepa cost |
|---|---|---|
| `keepa_lookup` | Up to 10 ASINs or UPC/EAN barcodes: current new price, buy box, sales rank, 30/90-day rank drops, and the min/max/last of price and rank history | ~3 tokens per product (buy box data included) |
| `keepa_finder` | Product Finder by title words, brand, price range, best rank and minimum 30-day rank drops. Returns ASINs. | ~10+ tokens |
| `keepa_tokens` | Tokens left and refill rate | free |
| `profit_check` | Plain math, no API call: fees, payout, profit, ROI, and the highest buy cost that still clears your rules | none |

Keepa answers include `tokens_left`, so the agent can pace itself. Prices are Amazon.com, in US dollars.

## Safety

- **Read-only.** Keepa's API can't buy or list, and the server exposes only the four tools above (a test checks this).
- **Your key stays yours.** It's read from the `KEEPA_API_KEY` environment variable, never returned, and scrubbed from every error message, labeled or not (also tested).
- **A blank cost isn't $0.** `profit_check` without `buy_cost` answers "the most you should pay", never "it was free".

## Run it

You need [uv](https://docs.astral.sh/uv/) and a [Keepa API key](https://keepa.com/#!api).

```bash
export KEEPA_API_KEY=your-key
uv run --script keepa_mcp.py      # speaks MCP over stdio
```

### Grok Build

```bash
grok mcp add keepa -- env KEEPA_API_KEY=your-key uv run --script /path/to/keepa_mcp.py
grok mcp doctor keepa
```

Or add it to `~/.grok/config.toml` like any other local MCP server.

### Claude Code / Claude Desktop / Cursor

```json
{
  "mcpServers": {
    "keepa": {
      "command": "uv",
      "args": ["run", "--script", "/path/to/keepa_mcp.py"],
      "env": { "KEEPA_API_KEY": "your-key" }
    }
  }
}
```

## Example prompts

- "Check UPC 194955862419 on Keepa. Is the buy box steady, and how often does it sell?"
- "Find Nike items under $80 with rank under 50,000 and at least 10 sales drops in 30 days. Look up the best five."
- "It sells for $129.99 with a $6.50 FBA fee. What's the most I should pay for 30% ROI and $10 profit?"

## Tests

The tests fake Keepa, so they need no key and no network:

```bash
uv run --with pytest --with "mcp>=1.2,<2" python -m pytest -q tests
```

## License

MIT
