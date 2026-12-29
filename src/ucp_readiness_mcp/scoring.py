"""AL Score: turn a storefront scan into a 0-100 readiness score and a fix list.

The score is split into four categories:

    ucp_profile      30   UCP business profile at /.well-known/ucp
    structured_data  35   schema.org Product / Offer JSON-LD on the page
    product_feed     20   sitemap and machine-readable product feed
    crawl_access     15   robots.txt for AI crawlers, llms.txt, Open Graph

Everything here is pure: it receives the dict produced by ``scanner.scan_storefront``
and returns plain dictionaries (no network, no globals).
"""

from __future__ import annotations

from typing import Any

CATEGORY_MAX = {
    "ucp_profile": 30,
    "structured_data": 35,
    "product_feed": 20,
    "crawl_access": 15,
}

CATEGORY_LABELS = {
    "ucp_profile": "UCP profile (/.well-known/ucp)",
    "structured_data": "Product structured data (JSON-LD)",
    "product_feed": "Product feed & discovery",
    "crawl_access": "AI crawler access & discoverability",
}

# Each check: id, category, points, title, why, how, snippet key (optional)
CHECKS: list[dict[str, Any]] = [
    # ---- ucp_profile (30) -------------------------------------------------
    {
        "id": "ucp.wellknown",
        "category": "ucp_profile",
        "points": 6,
        "title": "Publish a UCP business profile at /.well-known/ucp",
        "why": "Agents discover a store's UCP capabilities by reading /.well-known/ucp first. Without it the store is invisible to UCP shopping agents.",
        "how": "Return a JSON document with an 'ucp' object from https://<store>/.well-known/ucp (HTTP 200, application/json). The starter tool generate_ucp_profile_starter builds the skeleton.",
    },
    {
        "id": "ucp.version",
        "category": "ucp_profile",
        "points": 4,
        "title": "Declare ucp.version",
        "why": "The protocol version lets platforms negotiate features and pick a compatible supported_versions entry.",
        "how": 'Set ucp.version to the protocol date you implement, e.g. "2026-08-25". Optionally list older snapshots in ucp.supported_versions.',
    },
    {
        "id": "ucp.shopping_service",
        "category": "ucp_profile",
        "points": 8,
        "title": "Advertise a dev.ucp.shopping transport endpoint",
        "why": "This is the address an agent actually calls to search the catalog, build a cart and check out.",
        "how": 'Add ucp.services["dev.ucp.shopping"] with at least one entry: {version, spec, transport: "mcp"|"rest"|"a2a"|"embedded", endpoint: "https://...", schema: "..."}.',
    },
    {
        "id": "ucp.capabilities",
        "category": "ucp_profile",
        "points": 6,
        "title": "Declare at least one commerce capability (checkout, cart, order)",
        "why": "Capabilities tell the agent which purchase steps it may attempt (e.g. dev.ucp.shopping.checkout).",
        "how": 'Add ucp.capabilities["dev.ucp.shopping.checkout"] = [{version, spec, schema}] and the related cart/order/fulfillment entries you support.',
    },
    {
        "id": "ucp.payment_handlers",
        "category": "ucp_profile",
        "points": 4,
        "title": "Include the payment_handlers registry",
        "why": "The UCP profile requires services and payment_handlers registries to be present even when empty; agents read them to know how payment can be completed.",
        "how": 'Add "payment_handlers": {} (or the handlers you support, e.g. com.google.pay) inside the ucp object.',
    },
    {
        "id": "ucp.https_endpoints",
        "category": "ucp_profile",
        "points": 2,
        "title": "Use absolute HTTPS endpoints in the profile",
        "why": "Agents refuse plain-HTTP endpoints; relative paths cannot be resolved from the profile alone.",
        "how": "Write every service endpoint as an absolute https:// URL and make sure it answers with a valid UCP response.",
    },
    # ---- structured_data (35) --------------------------------------------
    {
        "id": "sd.jsonld",
        "category": "structured_data",
        "points": 5,
        "title": "Add JSON-LD structured data to product pages",
        "why": "JSON-LD is the structured data format AI crawlers and search engines parse most reliably.",
        "how": 'Embed a <script type="application/ld+json"> block in the product page <head> or <body>.',
    },
    {
        "id": "sd.product",
        "category": "structured_data",
        "points": 5,
        "title": "Mark up a Product or ProductGroup entity",
        "why": "Without a Product/ProductGroup node an agent cannot tell which parts of the page describe the item being sold.",
        "how": 'Use @type "Product" (single SKU) or "ProductGroup" with hasVariant[] for variant products.',
    },
    {
        "id": "sd.name",
        "category": "structured_data",
        "points": 3,
        "title": "Product name",
        "why": "The name is the label an agent shows when it recommends or compares the product.",
        "how": 'Set "name" to the customer-facing product title (not the internal code).',
    },
    {
        "id": "sd.image",
        "category": "structured_data",
        "points": 3,
        "title": "Product image",
        "why": "Agents need an absolute image URL to render the product in shopping answers.",
        "how": 'Set "image" to one or more absolute image URLs (https://...).',
    },
    {
        "id": "sd.offers",
        "category": "structured_data",
        "points": 4,
        "title": "Offer object on the product",
        "why": "The offer carries price, currency, availability and the purchase URL an agent quotes to the shopper.",
        "how": 'Add "offers": {"@type": "Offer", "price": ..., "priceCurrency": "...", "availability": "https://schema.org/InStock", "url": "..."}.',
    },
    {
        "id": "sd.price",
        "category": "structured_data",
        "points": 5,
        "title": "Price and priceCurrency",
        "why": "Price is the field most shopping agents quote; missing price excludes the product from price answers.",
        "how": 'Put a numeric "price" and an ISO-4217 "priceCurrency" (e.g. "KRW", "USD") inside the offer or its priceSpecification.',
    },
    {
        "id": "sd.availability",
        "category": "structured_data",
        "points": 3,
        "title": "Availability",
        "why": "Agents check stock before sending a buyer; without availability the item may be skipped.",
        "how": 'Set "availability" to a schema.org value such as https://schema.org/InStock or PreOrder.',
    },
    {
        "id": "sd.id",
        "category": "structured_data",
        "points": 3,
        "title": "Product identifier (sku, gtin, mpn or productGroupID)",
        "why": "A stable identifier lets an agent match the product across pages, feeds and orders.",
        "how": 'Add "sku" (or gtin/mpn; productGroupID on a ProductGroup).',
    },
    {
        "id": "sd.brand",
        "category": "structured_data",
        "points": 2,
        "title": "Brand",
        "why": "Brand helps agents disambiguate products with similar names.",
        "how": 'Add "brand": {"@type": "Brand", "name": "..."}.',
    },
    {
        "id": "sd.description",
        "category": "structured_data",
        "points": 2,
        "title": "Description",
        "why": "The description is the text an agent uses to answer 'what is this product?'.",
        "how": 'Add a short plain-text "description".',
    },
    # ---- product_feed (20) ------------------------------------------------
    {
        "id": "feed.sitemap",
        "category": "product_feed",
        "points": 5,
        "title": "Publish an XML sitemap",
        "why": "Sitemaps are how crawlers and agents discover product URLs without guessing.",
        "how": "Serve /sitemap.xml (or declare Sitemap: in robots.txt) including product detail URLs.",
    },
    {
        "id": "feed.product_feed",
        "category": "product_feed",
        "points": 10,
        "title": "Expose a machine-readable product feed",
        "why": 'A feed (e.g. Shopify /products.json, /feed.xml or a <link rel="alternate"> feed) lets an agent read the catalog without scraping HTML.',
        "how": 'Expose a JSON/XML product feed and link it with <link rel="alternate" type="application/json" href="..."> in the page head.',
    },
    {
        "id": "feed.products",
        "category": "product_feed",
        "points": 5,
        "title": "Feed or sitemap lists at least one product",
        "why": "An empty or blocked feed gives an agent nothing to browse.",
        "how": "Check that /products.json (or your feed) returns products and that /sitemap.xml contains product URLs.",
    },
    # ---- crawl_access (15) ------------------------------------------------
    {
        "id": "crawl.robots",
        "category": "crawl_access",
        "points": 3,
        "title": "Serve robots.txt",
        "why": "robots.txt is the first file an AI crawler reads; a missing file leaves access rules undefined.",
        "how": "Serve /robots.txt with explicit Allow rules for AI crawlers and a Sitemap: line.",
    },
    {
        "id": "crawl.ai_crawlers",
        "category": "crawl_access",
        "points": 6,
        "title": "Allow AI crawlers to fetch storefront pages",
        "why": "If GPTBot, OAI-SearchBot, ClaudeBot or PerplexityBot are disallowed in robots.txt, shopping answers cannot cite the store.",
        "how": "In robots.txt allow the agents you want (e.g. 'User-agent: GPTBot\\nAllow: /') and do not rely on a blanket 'Disallow: /' for them.",
    },
    {
        "id": "crawl.llms_txt",
        "category": "crawl_access",
        "points": 3,
        "title": "Provide /llms.txt",
        "why": "llms.txt is a short Markdown map that tells LLM agents where the catalog, policies and support pages are.",
        "how": "Serve a plain-text /llms.txt with a one-paragraph store summary and links to catalog, shipping and returns pages.",
    },
    {
        "id": "crawl.open_graph",
        "category": "crawl_access",
        "points": 3,
        "title": "Open Graph title and image",
        "why": "og:title and og:image are the cheapest fallback metadata when an agent previews a link.",
        "how": 'Add <meta property="og:title"> and <meta property="og:image"> with absolute URLs.',
    },
]


def grade_for(score: int) -> str:
    if score >= 85:
        return "A"
    if score >= 70:
        return "B"
    if score >= 50:
        return "C"
    if score >= 30:
        return "D"
    return "F"


def evaluate_checks(scan: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate every check against the scan data, returning earned points and evidence."""
    ucp = scan.get("ucp", {})
    validation = ucp.get("validation") or {}
    summary = validation.get("summary") or {}
    jsonld = scan.get("jsonld", {})
    products = jsonld.get("products") or []
    product = products[0] if products else None
    fields = (product or {}).get("fields", {})
    feed = scan.get("feed", {})
    robots = scan.get("robots", {})
    crawlers = robots.get("ai_crawlers") or {}
    html = scan.get("html", {})
    og = html.get("og", {})

    earned: dict[str, int] = {}
    evidence: dict[str, str] = {}

    # --- UCP profile
    doc_ok = bool(
        ucp.get("doc") is not None and ucp.get("parse_error") is None and ucp.get("status") == 200
    )
    earned["ucp.wellknown"] = 6 if doc_ok else 0
    evidence["ucp.wellknown"] = (
        f"{ucp.get('url', '')} → HTTP {ucp.get('status')}"
        if ucp.get("status") is not None
        else f"{ucp.get('url', '')} → {ucp.get('error') or 'no response'}"
    )

    version = summary.get("version")
    earned["ucp.version"] = 4 if version else 0
    evidence["ucp.version"] = f"ucp.version = {version}" if version else "ucp.version not found"

    service_ids = summary.get("service_ids") or []
    has_shopping = bool(summary.get("supports_shopping"))
    transports = summary.get("transports") or []
    if has_shopping and transports:
        earned["ucp.shopping_service"] = 8
    elif service_ids:
        earned["ucp.shopping_service"] = 4
    else:
        earned["ucp.shopping_service"] = 0
    evidence["ucp.shopping_service"] = (
        f"services={service_ids}, transports={transports}"
        if service_ids
        else "no services registry"
    )

    cap_ids = summary.get("capability_ids") or []
    shopping_caps = [c for c in cap_ids if c.startswith("dev.ucp.shopping")]
    earned["ucp.capabilities"] = 6 if shopping_caps else (2 if cap_ids else 0)
    evidence["ucp.capabilities"] = (
        f"capabilities={cap_ids}" if cap_ids else "no capabilities declared"
    )

    handlers_present = doc_ok and isinstance(summary.get("payment_handler_ids"), list)
    earned["ucp.payment_handlers"] = 4 if handlers_present else 0
    evidence["ucp.payment_handlers"] = (
        f"payment_handlers={summary.get('payment_handler_ids')}"
        if handlers_present
        else "registry missing"
    )

    endpoints = []
    if doc_ok:
        services = (ucp.get("doc") or {}).get("ucp", {}).get("services", {})
        if isinstance(services, dict):
            for entries in services.values():
                if isinstance(entries, list):
                    for entry in entries:
                        if isinstance(entry, dict) and entry.get("endpoint"):
                            endpoints.append(str(entry.get("endpoint")))
    if doc_ok and endpoints and all(e.startswith("https://") for e in endpoints):
        earned["ucp.https_endpoints"] = 2
    elif doc_ok and not endpoints and summary.get("transports"):
        earned["ucp.https_endpoints"] = 0
    else:
        earned["ucp.https_endpoints"] = 0
    evidence["ucp.https_endpoints"] = (
        f"{sum(1 for e in endpoints if e.startswith('https://'))}/{len(endpoints)} endpoint(s) on https"
    )

    # --- structured data
    blocks_ok = jsonld.get("blocks_ok", 0)
    blocks_total = jsonld.get("blocks_total", 0)
    earned["sd.jsonld"] = 5 if blocks_ok else (2 if blocks_total else 0)
    evidence["sd.jsonld"] = f"{blocks_ok} valid / {blocks_total} JSON-LD block(s)"

    earned["sd.product"] = 5 if product else 0
    evidence["sd.product"] = (
        f"types={', '.join(product.get('types', []))}"
        if product
        else "no Product/ProductGroup found on this page"
    )

    field_points = {
        "sd.name": ("name", 3),
        "sd.image": ("image", 3),
        "sd.offers": ("offers", 4),
        "sd.price": ("price", 5),
        "sd.availability": ("availability", 3),
        "sd.id": ("id", 3),
        "sd.brand": ("brand", 2),
        "sd.description": ("description", 2),
    }
    for check_id, (field, points) in field_points.items():
        ok = bool(fields.get(field))
        earned[check_id] = points if ok else 0
        evidence[check_id] = f"Product.{field} {'present' if ok else 'missing'}"

    # --- product feed
    sitemap_ok = bool(feed.get("sitemap", {}).get("ok"))
    earned["feed.sitemap"] = 5 if sitemap_ok else 0
    evidence["feed.sitemap"] = (
        f"sitemap → HTTP {feed.get('sitemap', {}).get('status')}, "
        f"{feed.get('sitemap', {}).get('product_urls', 0)} product URL(s)"
        if feed.get("sitemap", {}).get("status") is not None
        else "no sitemap response"
    )

    products_json = feed.get("products_json", {})
    alternate = html.get("alternate_feeds", [])
    feed_ok = bool(products_json.get("is_feed"))
    if feed_ok:
        earned["feed.product_feed"] = 10
        evidence["feed.product_feed"] = f"/products.json → {products_json.get('count')} product(s)"
    elif alternate:
        earned["feed.product_feed"] = 10
        evidence["feed.product_feed"] = f"alternate feed link: {alternate[0].get('href')}"
    else:
        earned["feed.product_feed"] = 0
        evidence["feed.product_feed"] = (
            f"/products.json → HTTP {products_json.get('status')}"
            if products_json.get("status")
            else "no machine-readable product feed found"
        )

    product_count = max(
        int(products_json.get("count") or 0),
        int(feed.get("sitemap", {}).get("product_urls") or 0),
        1 if product else 0,
    )
    earned["feed.products"] = 5 if product_count > 0 else 0
    evidence["feed.products"] = f"{product_count} product reference(s) found"

    # --- crawl access
    robots_exists = bool(robots.get("ok"))
    earned["crawl.robots"] = 3 if robots_exists else 0
    evidence["crawl.robots"] = (
        f"robots.txt → HTTP {robots.get('status')}"
        if robots.get("status") is not None
        else "robots.txt fetch failed"
    )

    if crawlers:
        allowed = sum(1 for v in crawlers.values() if v)
        total = len(crawlers)
        earned["crawl.ai_crawlers"] = round(6 * allowed / total)
        evidence["crawl.ai_crawlers"] = (
            f"{allowed}/{total} AI crawlers allowed: "
            + ", ".join(k for k, v in crawlers.items() if v)
            if allowed
            else f"0/{total} AI crawlers allowed"
        )
    else:
        earned["crawl.ai_crawlers"] = 6
        evidence["crawl.ai_crawlers"] = "no robots.txt rules — default allow"

    llms_ok = bool(scan.get("llms_txt", {}).get("ok"))
    earned["crawl.llms_txt"] = 3 if llms_ok else 0
    evidence["crawl.llms_txt"] = "llms.txt present" if llms_ok else "no /llms.txt"

    og_score = 0
    if og.get("title") and og.get("image"):
        og_score = 3
    elif og.get("title") or og.get("image"):
        og_score = 1
    earned["crawl.open_graph"] = og_score
    evidence["crawl.open_graph"] = (
        f"og:title={'yes' if og.get('title') else 'no'}, og:image={'yes' if og.get('image') else 'no'}"
    )

    checks: list[dict[str, Any]] = []
    for spec in CHECKS:
        cid = spec["id"]
        got = int(earned.get(cid, 0))
        checks.append(
            {
                "id": cid,
                "category": spec["category"],
                "points": spec["points"],
                "earned": got,
                "passed": got >= spec["points"],
                "title": spec["title"],
                "evidence": evidence.get(cid, ""),
                "why": None if got >= spec["points"] else spec["why"],
                "how": None if got >= spec["points"] else spec["how"],
            }
        )
    return checks


def summarize(checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate checks into the AL Score, grade and category breakdown."""
    by_category: dict[str, dict[str, Any]] = {}
    for category, maximum in CATEGORY_MAX.items():
        items = [c for c in checks if c["category"] == category]
        earned = sum(c["earned"] for c in items)
        by_category[category] = {
            "label": CATEGORY_LABELS[category],
            "score": earned,
            "max": maximum,
            "passed_items": sum(1 for c in items if c["passed"]),
            "total_items": len(items),
        }
    total = sum(v["score"] for v in by_category.values())
    total = max(0, min(100, total))
    failed = [c for c in checks if not c["passed"]]
    ranked = sorted(failed, key=lambda c: (-(c["points"] - c["earned"]), c["id"]))
    return {
        "al_score": total,
        "grade": grade_for(total),
        "categories": by_category,
        "failed_count": len(failed),
        "top_fixes": ranked,
    }
