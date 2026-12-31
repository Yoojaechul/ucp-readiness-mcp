# UCP Readiness Check — MCP server

**Check whether a storefront is readable by AI shopping agents.** Give a URL; get an
**AL Score (0–100)** covering the Universal Commerce Protocol profile
(`/.well-known/ucp`), schema.org Product/Offer JSON-LD, product feed & sitemap, and
AI crawler access.

Built for the agentic-commerce era: Google + Shopify's **UCP** (Universal Commerce
Protocol), **WebMCP**, and the ARC / shopping agents that read structured product data
before they recommend or buy anything.

> Status: v1.0.0 · free tier + Pro plan · hosted on MCPize (free tier) · MIT license.
>
> [![MCPize](https://img.shields.io/badge/MCPize-ucp--readiness--mcp-7c3aed)](https://mcpize.com/mcp/ucp-readiness-mcp) [![Live](https://img.shields.io/badge/live-ucp--readiness--mcp.mcpize.run-22c55e)](https://ucp-readiness-mcp.mcpize.run/health)

---

## Tools

| Tool | What it does | Tier |
|---|---|---|
| `check_storefront_readiness` | Main AL Score scan of a store or product URL: score, grade, category breakdown, top 3 critical fixes | Free |
| `validate_ucp_profile` | Validate a `/.well-known/ucp` profile (URL or raw JSON) against the UCP profile structure rules | Free |
| `validate_product_jsonld` | Audit the JSON-LD on a page: every block, schema.org types, Product/Offer field completeness | Free |
| `check_webmcp_readiness` | Detect WebMCP tools on a page (declarative `toolname`/`tooldescription` forms, `document.modelContext.registerTool`) | Free |
| `generate_ucp_profile_starter` | Produce a spec-shaped `/.well-known/ucp` JSON starter for a store | Free |
| `get_fix_plan` | Full prioritised fix plan with JSON snippets and starter documents | **Pro** |

### AL Score breakdown (100 points)

| Category | Max | What is checked |
|---|---:|---|
| `ucp_profile` | 30 | `/.well-known/ucp` exists, `ucp.version`, `dev.ucp.shopping` service endpoint, capabilities (checkout/cart/order), `payment_handlers` registry, HTTPS endpoints |
| `structured_data` | 35 | JSON-LD blocks parse, Product/ProductGroup present, name, image, description, brand, offers, price + currency, availability, id (sku / gtin / mpn / productGroupID) |
| `product_feed` | 20 | XML sitemap, machine-readable product feed (`/products.json`, alternate feed link), at least one product referenced |
| `crawl_access` | 15 | robots.txt served, AI crawlers allowed (GPTBot, OAI-SearchBot, ChatGPT-User, ClaudeBot, PerplexityBot, Google-Extended, CCBot), `/llms.txt`, Open Graph title + image |

Grades: **A** ≥ 85 · **B** 70–84 · **C** 50–69 · **D** 30–49 · **F** < 30.

Pass a **product detail URL** for a full structured-data score — a homepage has no
Product node. A homepage scan still scores the UCP profile, feed and crawler access.

---

## Quick start

### Hosted (MCPize)

Live listing: <https://mcpize.com/mcp/ucp-readiness-mcp> — start free (50 calls/month)
or subscribe to Pro ($9/month, 1,000 calls/month). After signing in to MCPize you get an
API key; pass it as a Bearer token to the gateway endpoint:

```json
{
  "mcpServers": {
    "ucp-readiness": {
      "type": "http",
      "url": "https://ucp-readiness-mcp.mcpize.run",
      "headers": { "Authorization": "Bearer YOUR_MCPIZE_API_KEY" }
    }
  }
}
```

Health check: <https://ucp-readiness-mcp.mcpize.run/health>

### Local — stdio via uv (no install needed)

```bash
uvx --from git+https://github.com/Yoojaechul/ucp-readiness-mcp ucp-readiness-mcp-stdio
```

Claude Desktop / Cursor / Claude Code config:

```json
{
  "mcpServers": {
    "ucp-readiness": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/Yoojaechul/ucp-readiness-mcp",
        "ucp-readiness-mcp-stdio"
      ]
    }
  }
}
```

### Local — Streamable HTTP

```bash
git clone https://github.com/Yoojaechul/ucp-readiness-mcp.git
cd ucp-readiness-mcp
uv sync
uv run ucp-readiness-mcp        # serves http://127.0.0.1:8080/mcp, health at /health
```

Set `PORT` / `HOST` to change the listener. `MCP_TRANSPORT=stdio` or `--stdio` runs
over stdio.

### Example call

```json
{
  "tool": "check_storefront_readiness",
  "arguments": { "url": "https://www.allbirds.com/products/digital-gift-cards" }
}
```

Returns:

```json
{
  "ok": true,
  "al_score": 87,
  "grade": "A",
  "categories": {
    "ucp_profile": { "score": 30, "max": 30 },
    "structured_data": { "score": 35, "max": 35 },
    "product_feed": { "score": 20, "max": 20 },
    "crawl_access": { "score": 3, "max": 15 }
  },
  "critical_fixes": [ { "priority": 1, "id": "crawl.ai_crawlers", "title": "Allow AI crawlers to fetch storefront pages", "points_at_stake": 6, "why": "..." } ],
  "scan": { "ucp": { "valid": true, "summary": { "version": "2026-08-25", "transports": ["mcp", "embedded"] } }, "...": "..." }
}
```

(The numbers above illustrate the shape; run the tool for the live result.)

---

## Free vs Pro

- **Free** — every checker tool, the AL Score, the category breakdown, the top 3
  critical fixes and the raw scan summary.
- **Pro (US$9 / month on MCPize)** — `get_fix_plan`: the complete prioritised fix list
  with evidence per item, "why / how" remediation text, a starter `/.well-known/ucp`
  document and a starter Product JSON-LD block for the scanned store. With an active
  subscription, `check_storefront_readiness` also returns all fixes and per-check
  detail (`all_fixes`, `checks`).

Pro access is decided from the `X-MCPize-Plan-ID` header the MCPize gateway adds to
verified subscriber calls. Set the plan ids allowed by environment variable:

```bash
UCP_PAID_PLAN_IDS=<plan-id-from-mcpize-dashboard>
```

(comma-separated if you create more than one paid plan). With the variable unset,
every caller gets the free tier — nothing leaks behind a missing header.

---

## Safety & privacy

- **Read-only.** Every tool only performs HTTP GET requests against the URL you pass.
  Nothing is written back to the scanned store.
- **SSRF guard.** Only public `http`/`https` hosts are fetched; localhost, private,
  link-local, reserved and multicast IPs (and hostnames resolving to them) are blocked,
  including on redirect hops.
- **Bounded fetch.** 12 s timeout, 5 redirects, 1.5 MB per response.
- **No storage.** Requests are processed in memory and not persisted; no cookies or
  credentials are sent. The server has no database.
- **No personal data.** Examples use public storefront URLs only.

---

## Development

```bash
uv sync
uv run pytest            # unit + in-memory MCP client tests (offline, local fixture server)
uv run ruff check .
uv run ucp-readiness-mcp # local Streamable HTTP server
```

Project layout:

```
src/ucp_readiness_mcp/
  server.py      FastMCP setup, /health, tool registration, main()/main_stdio()
  tools.py       MCP tool functions (docstrings are the tool descriptions)
  scanner.py     collects UCP profile, JSON-LD, robots, sitemap, feed for one URL
  checks.py      fetch (SSRF guard) + parsers: JSON-LD, UCP profile, robots.txt, HTML
  scoring.py     AL Score weighting and fix prioritisation
  templates.py   starter UCP profile + Product JSON-LD
tests/
  test_checks.py    parser/validator unit tests
  test_scoring.py   score weights and grade thresholds
  test_server.py    in-memory MCP client tests against a local fixture storefront
```

## License

MIT
