"""Collect everything the AL Score needs from one storefront URL."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin

from .checks import (
    AI_CRAWLERS,
    analyze_html,
    analyze_product_node,
    collect_products,
    collect_types,
    count_sitemap_product_urls,
    evaluate_ai_crawlers,
    fetch,
    fetch_many,
    normalize_url,
    origin_of,
    parse_json_ld_blocks,
    parse_robots,
    validate_ucp_document,
)

SITEMAP_PATH = "/sitemap.xml"
PRODUCTS_JSON_PATH = "/products.json?limit=10"


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def scan_storefront(
    url: str,
    *,
    allow_private: bool = False,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Fetch a storefront URL and its well-known files, returning a scan dict."""
    target = normalize_url(url)
    page = await fetch(
        target,
        allow_private=allow_private,
        timeout=timeout,
        accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
    )
    base = page.final_url if page.final_url else target
    origin = origin_of(base)
    ucp_url = origin + "/.well-known/ucp"

    ucp_res, robots_res, llms_res, sitemap_res, products_res = await fetch_many(
        [
            ucp_url,
            origin + "/robots.txt",
            origin + "/llms.txt",
            origin + "/sitemap.xml",
            origin + "/products.json?limit=10",
        ],
        allow_private=allow_private,
        timeout=timeout,
    )
    # fetch_many uses a generic accept header; content type checks below rely on parsing.

    # ---- UCP profile
    ucp_doc = None
    ucp_parse_error = None
    if ucp_res.status == 200 and ucp_res.text.strip():
        try:
            ucp_doc = json.loads(ucp_res.text)
        except Exception as exc:
            ucp_parse_error = str(exc)[:200]
    ucp_validation = validate_ucp_document(ucp_doc) if ucp_doc is not None else None

    # ---- HTML page analysis
    html = page.text or ""
    blocks = parse_json_ld_blocks(html)
    blocks_ok = sum(1 for b in blocks if b.get("ok"))
    products = []
    for node in collect_products(blocks):
        try:
            products.append(analyze_product_node(node))
        except Exception:  # pragma: no cover - defensive
            continue
    html_info = analyze_html(html)

    # ---- robots.txt
    robots_exists = robots_res.status == 200 and bool(robots_res.text.strip())
    robots_parsed = (
        parse_robots(robots_res.text) if robots_exists else {"groups": [], "sitemaps": []}
    )
    crawler_rules = evaluate_ai_crawlers(robots_parsed, "/") if robots_exists else {}
    if not robots_exists:
        # No robots.txt means no restrictions (default allow)
        crawler_rules = {bot: True for bot in AI_CRAWLERS}

    # ---- product feed
    products_info: dict[str, Any] = {
        "status": products_res.status,
        "is_feed": False,
        "count": 0,
        "error": products_res.error,
    }
    if products_res.status == 200 and products_res.text.strip():
        try:
            data = json.loads(products_res.text)
            if isinstance(data, dict) and isinstance(data.get("products"), list):
                products_info["is_feed"] = True
                products_info["count"] = len(data["products"])
        except Exception:
            pass

    alternate_feeds = html_info.get("alternate_feeds", [])
    alt_count = 0
    alt_href = None
    for alt in alternate_feeds[:2]:
        href = urljoin(base, alt.get("href", ""))
        if not href.startswith(("http://", "https://")):
            continue
        alt_res = await fetch(href, allow_private=allow_private, timeout=timeout)
        if alt_res.status == 200 and alt_res.text.strip():
            try:
                data = json.loads(alt_res.text)
                items = (
                    data.get("products")
                    if isinstance(data, dict)
                    else (data if isinstance(data, list) else None)
                )
                if isinstance(items, list):
                    alt_count = max(alt_count, len(items))
            except Exception:
                alt_count = max(alt_count, 1)
        if alt_href is None:
            alt_href = href

    sitemap_info = {
        "status": sitemap_res.status,
        "ok": sitemap_res.status == 200 and bool(sitemap_res.text.strip()),
        "product_urls": count_sitemap_product_urls(sitemap_res.text),
        "is_index": "<sitemapindex" in (sitemap_res.text or "").lower(),
        "sitemaps_in_robots": robots_parsed.get("sitemaps", []),
    }
    if sitemap_info["is_index"] and sitemap_info["product_urls"] == 0:
        # Count sub-sitemap URLs and flag the index form
        sitemap_info["child_sitemaps"] = (sitemap_res.text or "").lower().count("<sitemap>")

    llms_ok = llms_res.status == 200 and bool(llms_res.text.strip())
    llms_head = llms_res.text.strip()[:220] if llms_ok else ""

    scan: dict[str, Any] = {
        "scanned_at": _now_iso(),
        "input_url": target,
        "final_url": base,
        "origin": origin,
        "page": {
            "status": page.status,
            "error": page.error,
            "content_type": page.content_type,
            "bytes": len(page.text or ""),
            "truncated": page.truncated,
            "elapsed_ms": page.elapsed_ms,
        },
        "ucp": {
            "url": ucp_url,
            "status": ucp_res.status,
            "error": ucp_res.error,
            "parse_error": ucp_parse_error,
            "doc": ucp_doc,
            "validation": ucp_validation,
        },
        "jsonld": {
            "blocks_total": len(blocks),
            "blocks_ok": blocks_ok,
            "blocks_failed": len(blocks) - blocks_ok,
            "types": collect_types(blocks),
            "products": products,
        },
        "html": html_info,
        "robots": {
            "status": robots_res.status,
            "ok": robots_exists,
            "error": robots_res.error,
            "sitemaps": robots_parsed.get("sitemaps", []),
            "ai_crawlers": crawler_rules,
        },
        "llms_txt": {"status": llms_res.status, "ok": llms_ok, "head": llms_head},
        "feed": {
            "products_json": products_info,
            "sitemap": sitemap_info,
            "alternate_feed_count": alt_count,
            "alternate_feed_href": alt_href,
        },
    }
    return scan


def public_scan_view(scan: dict[str, Any]) -> dict[str, Any]:
    """A compact, JSON-serializable view of the scan without the raw UCP document."""
    ucp = scan.get("ucp", {})
    validation = ucp.get("validation") or {}
    return {
        "scanned_at": scan.get("scanned_at"),
        "input_url": scan.get("input_url"),
        "final_url": scan.get("final_url"),
        "ucp": {
            "url": ucp.get("url"),
            "status": ucp.get("status"),
            "error": ucp.get("error"),
            "parse_error": ucp.get("parse_error"),
            "valid": validation.get("valid"),
            "errors": validation.get("errors", []),
            "warnings": validation.get("warnings", []),
            "summary": validation.get("summary", {}),
        },
        "jsonld": {
            "blocks_total": scan.get("jsonld", {}).get("blocks_total"),
            "blocks_ok": scan.get("jsonld", {}).get("blocks_ok"),
            "types": scan.get("jsonld", {}).get("types", []),
            "products": scan.get("jsonld", {}).get("products", [])[:3],
        },
        "robots": {
            "status": scan.get("robots", {}).get("status"),
            "ai_crawlers": scan.get("robots", {}).get("ai_crawlers", {}),
        },
        "llms_txt": {
            "status": scan.get("llms_txt", {}).get("status"),
            "ok": scan.get("llms_txt", {}).get("ok"),
        },
        "feed": scan.get("feed", {}),
        "webmcp": {
            "declarative_tools": scan.get("html", {}).get("webmcp_declarative_tools", []),
            "imperative_calls": scan.get("html", {}).get("webmcp_imperative_calls", []),
        },
    }
