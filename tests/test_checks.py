"""Unit tests for the parsers and validators (no network)."""

import pytest

from ucp_readiness_mcp.checks import (
    BlockedTargetError,
    analyze_html,
    analyze_product_node,
    assert_public_url,
    collect_products,
    collect_types,
    count_sitemap_product_urls,
    evaluate_ai_crawlers,
    normalize_url,
    parse_json_ld_blocks,
    parse_robots,
    robots_allows,
    validate_ucp_document,
)

PRODUCT_GROUP_JSONLD = """
{
  "@context": "https://schema.org",
  "@type": "ProductGroup",
  "productGroupID": "DIGITAL_GIFT_CARD",
  "name": "Digital Gift Card",
  "brand": {"@type": "Brand", "name": "Allbirds"},
  "description": "A gift card sent by email.",
  "image": ["https://cdn.example.com/gift.png"],
  "offers": {"@type": "Offer", "url": "https://example.com/p/1", "priceCurrency": "USD",
              "price": 15, "availability": "https://schema.org/InStock"},
  "hasVariant": [
    {"@type": "Product", "name": "Gift Card $15", "sku": "GIFTDGT015",
     "offers": {"@type": "Offer", "price": 15, "priceCurrency": "USD",
                "availability": "https://schema.org/InStock"}}
  ]
}
"""

UCP_VALID = {
    "ucp": {
        "version": "2026-08-25",
        "services": {
            "dev.ucp.shopping": [
                {
                    "version": "2026-08-25",
                    "spec": "https://ucp.dev/2026-08-25/specification/overview/",
                    "transport": "mcp",
                    "endpoint": "https://shop.example.com/api/ucp/mcp",
                    "schema": "https://ucp.dev/2026-08-25/services/shopping/mcp.openrpc.json",
                }
            ]
        },
        "capabilities": {
            "dev.ucp.shopping.checkout": [
                {
                    "version": "2026-08-25",
                    "spec": "https://ucp.dev/2026-08-25/specification/shopping/checkout/",
                    "schema": "https://ucp.dev/2026-08-25/schemas/shopping/checkout.json",
                }
            ]
        },
        "payment_handlers": {},
    }
}


def test_normalize_url_adds_scheme_and_drops_fragment():
    assert normalize_url("example.com/products/a#reviews") == "https://example.com/products/a"
    assert normalize_url("http://example.com") == "http://example.com/"
    with pytest.raises(ValueError):
        normalize_url("ftp://example.com")
    with pytest.raises(ValueError):
        normalize_url("   ")


async def test_assert_public_url_blocks_localhost():
    with pytest.raises(BlockedTargetError):
        await assert_public_url("http://localhost:8080/")


def test_parse_json_ld_blocks_handles_valid_invalid_and_graph():
    html = """
    <script type="application/ld+json">{"@type": "WebSite", "@graph": [{"@type": "Organization", "name": "X"}]}</script>
    <script type='application/ld+json; charset=utf-8'>{"@type": "Product", "name": "A"}</script>
    <script type="application/ld+json">{ not json </script>
    """
    blocks = parse_json_ld_blocks(html)
    assert len(blocks) == 3
    assert [b["ok"] for b in blocks] == [True, True, False]
    assert "Organization" in collect_types(blocks)


def test_product_group_is_found_and_scores_all_fields():
    blocks = parse_json_ld_blocks(
        f'<script type="application/ld+json">{PRODUCT_GROUP_JSONLD}</script>'
    )
    products = collect_products(blocks)
    assert products
    analysis = analyze_product_node(products[0])
    assert analysis["fields"] == {
        "name": True,
        "image": True,
        "description": True,
        "brand": True,
        "offers": True,
        "price": True,
        "availability": True,
        "id": True,
    }
    assert analysis["price"] == "15"
    assert analysis["currency"] == "USD"


def test_product_missing_offer_fields():
    blocks = parse_json_ld_blocks(
        '<script type="application/ld+json">{"@type": "Product", "name": "Thing"}</script>'
    )
    analysis = analyze_product_node(collect_products(blocks)[0])
    assert analysis["fields"]["name"] is True
    assert analysis["fields"]["offers"] is False
    assert analysis["fields"]["price"] is False
    assert analysis["fields"]["image"] is False


def test_validate_ucp_document_accepts_valid_profile():
    result = validate_ucp_document(UCP_VALID)
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["summary"]["version"] == "2026-08-25"
    assert result["summary"]["transports"] == ["mcp"]
    assert result["summary"]["supports_shopping"] is True
    assert result["summary"]["has_checkout"] is True


def test_validate_ucp_document_requires_registries_and_valid_transport():
    broken = {
        "ucp": {
            "version": "not-a-date",
            "services": {
                "dev.ucp.shopping": [
                    {"version": "1", "transport": "carrier-pigeon", "endpoint": "ftp://x"}
                ]
            },
        }
    }
    result = validate_ucp_document(broken)
    assert result["valid"] is False
    joined = " | ".join(result["errors"])
    assert "payment_handlers registry is required" in joined
    assert "transport must be one of" in joined
    assert any("YYYY-MM-DD" in w for w in result["warnings"])


def test_validate_ucp_document_non_object():
    result = validate_ucp_document(["nope"])
    assert result["valid"] is False


def test_robots_parsing_and_ai_crawler_evaluation():
    robots_text = """
    User-agent: *
    Disallow: /admin
    Allow: /

    User-agent: GPTBot
    Disallow: /

    Sitemap: https://shop.example.com/sitemap.xml
    """
    parsed = parse_robots(robots_text)
    assert parsed["sitemaps"] == ["https://shop.example.com/sitemap.xml"]
    assert robots_allows(parsed, "GPTBot", "/products/a") is False
    assert robots_allows(parsed, "ClaudeBot", "/products/a") is True
    assert robots_allows(parsed, "ClaudeBot", "/admin/page") is False
    crawlers = evaluate_ai_crawlers(parsed)
    assert crawlers["GPTBot"] is False
    assert crawlers["ClaudeBot"] is True
    assert crawlers["OAI-SearchBot"] is True


def test_robots_longest_match_and_wildcard():
    parsed = parse_robots("User-agent: *\nDisallow: /shop\nAllow: /shop/products\n")
    assert robots_allows(parsed, "PerplexityBot", "/shop/cart") is False
    assert robots_allows(parsed, "PerplexityBot", "/shop/products/x") is True


def test_robots_empty_means_allow():
    parsed = parse_robots("")
    assert robots_allows(parsed, "GPTBot", "/") is True


def test_analyze_html_open_graph_and_webmcp():
    html = (
        '<meta property="og:title" content="Demo">'
        '<meta content="https://x/img.png" name="og:image">'
        '<link rel="alternate" type="application/json" href="/products.json">'
        '<form toolname="book_appointment" tooldescription="Book an appointment.">'
        "<script>document.modelContext.registerTool({name: 'x'});</script>"
        "cdn.shopify.com"
    )
    info = analyze_html(html)
    assert info["og"]["title"] == "Demo"
    assert info["og"]["image"] == "https://x/img.png"
    assert info["alternate_feeds"][0]["href"] == "/products.json"
    assert info["looks_like_shopify"] is True
    assert info["webmcp_declarative_tools"] == [
        {"name": "book_appointment", "description": "Book an appointment."}
    ]
    assert "registerTool" in info["webmcp_imperative_calls"]


def test_count_sitemap_product_urls():
    xml = """<urlset>
      <url><loc>https://example.com/products/a</loc></url>
      <url><loc>https://example.com/about</loc></url>
      <url><loc>https://example.com/products/b</loc></url>
    </urlset>"""
    assert count_sitemap_product_urls(xml) == 2
    assert count_sitemap_product_urls("") == 0
