"""MCP tool implementations for UCP Readiness Check."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlparse

from fastmcp.server.dependencies import get_http_headers

from .checks import (
    analyze_html,
    analyze_product_node,
    collect_products,
    collect_types,
    fetch,
    normalize_url,
    origin_of,
    parse_json_ld_blocks,
    validate_ucp_document,
)
from .scanner import public_scan_view, scan_storefront
from .scoring import evaluate_checks, summarize
from .templates import build_product_jsonld_starter, build_ucp_profile_starter

UPGRADE_HINT = (
    "Full step-by-step fix plan with JSON snippets: get_fix_plan (Pro plan, $9/month on MCPize)."
)


def _plan_context() -> dict[str, Any]:
    """Read the MCPize caller headers (absent for stdio / unauthorised callers)."""
    try:
        headers = get_http_headers(include_all=True) or {}
    except Exception:  # pragma: no cover - no HTTP request context
        headers = {}
    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    plan_id = lowered.get("x-mcpize-plan-id", "").strip()
    user_id = lowered.get("x-mcpize-user-id", "").strip()
    paid_ids = {p.strip() for p in os.getenv("UCP_PAID_PLAN_IDS", "").split(",") if p.strip()}
    is_pro = bool(plan_id and plan_id in paid_ids)
    return {
        "tier": "pro" if is_pro else "free",
        "plan_id": plan_id or None,
        "user_id": user_id or None,
    }


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": code, "message": message}
    payload.update(extra)
    return payload


async def check_storefront_readiness(url: str) -> dict[str, Any]:
    """Scan a storefront URL and return its AL Score (0-100) for AI-agent readiness.

    The scan checks four things an AI shopping agent needs:
    1. a UCP business profile at /.well-known/ucp (30 pts),
    2. schema.org Product/Offer JSON-LD on the page (35 pts),
    3. a sitemap and a machine-readable product feed (20 pts),
    4. AI crawler access in robots.txt, /llms.txt and Open Graph tags (15 pts).

    Pass a product detail URL for a full structured-data score (a homepage has no
    Product node to score). Always read-only: the server only performs GET requests.
    The free tier returns the score, category breakdown and the top 3 critical fixes.
    """
    try:
        target = normalize_url(url)
    except ValueError as exc:
        return _error("invalid_url", str(exc))

    scan = await scan_storefront(target)
    page = scan["page"]
    if page.get("error") or not (page.get("status") and 200 <= page["status"] < 400):
        return _error(
            "fetch_failed",
            f"Could not fetch {target}: {page.get('error') or 'HTTP ' + str(page.get('status'))}",
            url=target,
        )

    checks = evaluate_checks(scan)
    summary = summarize(checks)
    ctx = _plan_context()

    top = summary["top_fixes"][:3]
    critical = [
        {
            "priority": idx + 1,
            "id": c["id"],
            "title": c["title"],
            "points_at_stake": c["points"] - c["earned"],
            "why": c["why"],
            "how_to_fix": (c["how"] if ctx["tier"] == "pro" else None),
        }
        for idx, c in enumerate(top)
    ]
    response: dict[str, Any] = {
        "ok": True,
        "url": target,
        "final_url": scan["final_url"],
        "origin": scan["origin"],
        "scanned_at": scan["scanned_at"],
        "al_score": summary["al_score"],
        "grade": summary["grade"],
        "grade_scale": {"A": ">=85", "B": "70-84", "C": "50-69", "D": "30-49", "F": "<30"},
        "categories": summary["categories"],
        "critical_fixes": critical,
        "remaining_fixes": max(0, summary["failed_count"] - len(critical)),
        "tier": ctx["tier"],
        "upgrade": None if ctx["tier"] == "pro" else UPGRADE_HINT,
        "scan": public_scan_view(scan),
    }
    if ctx["tier"] == "pro":
        response["all_fixes"] = [
            {
                "id": c["id"],
                "category": c["category"],
                "title": c["title"],
                "points_at_stake": c["points"] - c["earned"],
                "evidence": c["evidence"],
                "why": c["why"],
                "how_to_fix": c["how"],
            }
            for c in summary["top_fixes"]
        ]
        response["checks"] = checks
    return response


async def validate_ucp_profile(target: str) -> dict[str, Any]:
    """Validate a UCP business profile.

    Pass either a storefront URL (the server fetches https://<host>/.well-known/ucp)
    or the raw JSON text of a profile. Returns validity, errors, warnings and a
    summary of the declared services, transports, capabilities and payment handlers.
    """
    raw = (target or "").strip()
    if not raw:
        return _error("invalid_argument", "pass a store URL or a raw UCP profile JSON")

    doc: Any = None
    url: str | None = None
    status: int | None = None
    fetch_error: str | None = None

    if raw.startswith("{"):
        try:
            doc = json.loads(raw)
        except Exception as exc:
            return _error("invalid_json", f"profile JSON could not be parsed: {exc}")
    else:
        try:
            normalized = normalize_url(raw)
        except ValueError as exc:
            return _error("invalid_url", str(exc))
        parts = urlparse(normalized)
        if parts.path.rstrip("/").endswith("/.well-known/ucp"):
            url = normalized
        else:
            url = origin_of(normalized) + "/.well-known/ucp"
        res = await fetch(url, accept="application/json")
        status = res.status
        fetch_error = res.error
        if res.status == 200 and res.text.strip():
            try:
                doc = json.loads(res.text)
            except Exception as exc:
                return {
                    "ok": False,
                    "url": url,
                    "status": status,
                    "valid": False,
                    "errors": [f"profile is not valid JSON: {str(exc)[:200]}"],
                    "warnings": [],
                    "summary": {},
                }
        else:
            return {
                "ok": False,
                "url": url,
                "status": status,
                "fetch_error": fetch_error,
                "valid": False,
                "errors": [
                    "no UCP profile found at /.well-known/ucp (HTTP "
                    + str(status if status is not None else "error")
                    + ")"
                ],
                "warnings": [],
                "summary": {},
            }

    result = validate_ucp_document(doc)
    out: dict[str, Any] = {
        "ok": True,
        "url": url,
        "status": status,
        "valid": result["valid"],
        "errors": result["errors"],
        "warnings": result["warnings"],
        "summary": result["summary"],
    }
    if url is None:
        out["input"] = "raw-json"
    return out


async def validate_product_jsonld(url: str) -> dict[str, Any]:
    """Inspect the product structured data (JSON-LD) on one page.

    Returns every JSON-LD block parse result, the schema.org types found, and for
    each Product / ProductGroup node the schema.org fields an AI shopping agent needs
    (name, image, description, brand, offers, price+currency, availability, id).
    """
    try:
        target = normalize_url(url)
    except ValueError as exc:
        return _error("invalid_url", str(exc))

    res = await fetch(target, accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.5")
    if res.error or res.status != 200:
        return _error(
            "fetch_failed",
            f"Could not fetch {target}: {res.error or 'HTTP ' + str(res.status)}",
            url=target,
        )

    blocks = parse_json_ld_blocks(res.text)
    nodes = collect_products(blocks)
    analyses = [analyze_product_node(node) for node in nodes[:10]]
    required = ["name", "image", "offers", "price"]
    missing_required: list[str] = []
    if analyses:
        first_fields = analyses[0]["fields"]
        missing_required = [f for f in required if not first_fields.get(f)]

    out: dict[str, Any] = {
        "ok": True,
        "url": res.final_url or target,
        "status": res.status,
        "jsonld_blocks": len(blocks),
        "jsonld_blocks_valid": sum(1 for b in blocks if b.get("ok")),
        "jsonld_parse_errors": [b["error"] for b in blocks if not b.get("ok")],
        "schema_types": collect_types(blocks),
        "product_nodes": len(nodes),
        "products": analyses,
        "missing_required_on_first_product": missing_required,
        "hint": None
        if analyses
        else "No Product/ProductGroup JSON-LD on this page. If this is a homepage or category page, pass a product detail URL.",
    }
    return out


async def check_webmcp_readiness(url: str) -> dict[str, Any]:
    """Check whether a page exposes WebMCP tools for browser AI agents.

    Detects the declarative API (form attributes toolname / tooldescription) and the
    imperative API calls (document.modelContext.registerTool / provideContext) that
    appear in the server-returned HTML. WebMCP is in Chrome origin trial from Chrome 149.
    Note: JavaScript loaded from external bundle files is not inspected, so a page
    built with a JS framework may use WebMCP without an inline trace.
    """
    try:
        target = normalize_url(url)
    except ValueError as exc:
        return _error("invalid_url", str(exc))

    res = await fetch(target, accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.5")
    if res.error or res.status != 200:
        return _error(
            "fetch_failed",
            f"Could not fetch {target}: {res.error or 'HTTP ' + str(res.status)}",
            url=target,
        )

    info = analyze_html(res.text)
    declarative = info["webmcp_declarative_tools"]
    imperative = info["webmcp_imperative_calls"]
    ready = bool(declarative or imperative)
    return {
        "ok": True,
        "url": res.final_url or target,
        "status": res.status,
        "webmcp_detected": ready,
        "declarative_tools": declarative,
        "imperative_api_calls": imperative,
        "html_bytes_scanned": len(res.text or ""),
        "notes": [
            'Declarative tools are <form toolname="..." tooldescription="..."> annotations.',
            "Imperative tools call document.modelContext.registerTool() or provideContext().",
            "Only server-returned HTML is scanned; external JS bundles are not downloaded.",
            "WebMCP is available from Chrome 149 origin trial (chrome://flags/#enable-webmcp-testing for local testing).",
        ],
        "hint": None
        if ready
        else "No WebMCP tool markers found in the HTML. Add toolname/tooldescription to your key form, or register a tool with document.modelContext.registerTool().",
    }


def generate_ucp_profile_starter(
    store_name: str,
    store_url: str,
    endpoint_url: str | None = None,
    transports: list[str] | None = None,
    capabilities: list[str] | None = None,
) -> dict[str, Any]:
    """Generate a starter UCP business profile (/.well-known/ucp) for a store.

    Args:
        store_name: Store display name (used in notes only).
        store_url: Storefront URL or domain, e.g. "example.com".
        endpoint_url: Base URL of the store's UCP endpoint (defaults to <origin>/ucp/v1).
        transports: Transports to advertise, any of "mcp", "rest", "a2a", "embedded" (default ["mcp"]).
        capabilities: Capability ids to advertise (default ["dev.ucp.shopping.checkout"]).
            Supported: dev.ucp.shopping.checkout, dev.ucp.shopping.cart,
            dev.ucp.shopping.order, dev.ucp.shopping.fulfillment, dev.ucp.shopping.discount.

    Returns the ready-to-publish JSON document plus publishing notes. This tool is free;
    use check_storefront_readiness afterwards to see the profile scored.
    """
    try:
        normalized = normalize_url(store_url)
    except ValueError as exc:
        return _error("invalid_url", str(exc))
    result = build_ucp_profile_starter(
        store_name,
        normalized,
        endpoint_url=endpoint_url,
        transports=transports,
        capabilities=capabilities,
    )
    result["ok"] = True
    result["store_url"] = normalized
    return result


async def get_fix_plan(url: str) -> dict[str, Any]:
    """Pro: return the complete prioritised fix plan with JSON snippets for a storefront.

    Requires an active MCPize subscription plan for this server (the gateway passes the
    plan id in the X-MCPize-Plan-ID header). Without it this returns a plan_required
    error and the free check_storefront_readiness tool can still be used.
    """
    ctx = _plan_context()
    if ctx["tier"] != "pro":
        return {
            "ok": False,
            "error": "plan_required",
            "message": "get_fix_plan needs an active Pro subscription ($9/month). "
            "check_storefront_readiness stays free and returns the AL Score plus top 3 fixes.",
            "tier": ctx["tier"],
            "free_tool": "check_storefront_readiness",
        }

    try:
        target = normalize_url(url)
    except ValueError as exc:
        return _error("invalid_url", str(exc))

    scan = await scan_storefront(target)
    page = scan["page"]
    if page.get("error") or not (page.get("status") and 200 <= page["status"] < 400):
        return _error(
            "fetch_failed",
            f"Could not fetch {target}: {page.get('error') or 'HTTP ' + str(page.get('status'))}",
            url=target,
        )

    checks = evaluate_checks(scan)
    summary = summarize(checks)
    fixes = []
    for idx, c in enumerate(summary["top_fixes"]):
        fixes.append(
            {
                "priority": idx + 1,
                "id": c["id"],
                "category": c["category"],
                "title": c["title"],
                "points_at_stake": c["points"] - c["earned"],
                "evidence": c["evidence"],
                "why": c["why"],
                "how_to_fix": c["how"],
            }
        )

    host = origin_of(scan["final_url"])
    starter_profile = build_ucp_profile_starter("Store name", host)
    starter_product = build_product_jsonld_starter(
        url=scan["final_url"],
        image=f"{host}/path/to/product-image.jpg",
    )
    return {
        "ok": True,
        "url": target,
        "final_url": scan["final_url"],
        "scanned_at": scan["scanned_at"],
        "al_score": summary["al_score"],
        "grade": summary["grade"],
        "categories": summary["categories"],
        "fixes": fixes,
        "starter_ucp_profile": starter_profile,
        "starter_product_jsonld": starter_product,
        "tier": ctx["tier"],
    }
