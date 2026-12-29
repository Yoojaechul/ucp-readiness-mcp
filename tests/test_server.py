"""In-memory MCP client tests against a local fixture storefront."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from fastmcp import Client

import ucp_readiness_mcp.checks as checks_mod
import ucp_readiness_mcp.tools as tools_mod
from ucp_readiness_mcp.server import mcp

UCP_PROFILE = {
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

PRODUCT_JSONLD = {
    "@context": "https://schema.org",
    "@type": "Product",
    "name": "Demo Running Shoe",
    "image": ["https://shop.example.com/img/shoe.png"],
    "description": "Lightweight demo shoe.",
    "sku": "DEMO-001",
    "brand": {"@type": "Brand", "name": "Demo"},
    "offers": {
        "@type": "Offer",
        "url": "https://shop.example.com/products/demo",
        "price": "89.00",
        "priceCurrency": "USD",
        "availability": "https://schema.org/InStock",
    },
}

PRODUCT_HTML = f"""<!doctype html>
<html><head>
<meta property="og:title" content="Demo Running Shoe">
<meta property="og:image" content="https://shop.example.com/img/shoe.png">
<script type="application/ld+json">{json.dumps(PRODUCT_JSONLD)}</script>
</head><body>
<form toolname="check_stock" tooldescription="Check stock for a size."></form>
</body></html>"""

HOMEPAGE_HTML = (
    """<!doctype html><html><head><title>Demo Shop</title></head><body>Hello</body></html>"""
)

SITEMAP = """<?xml version="1.0"?><urlset>
<url><loc>https://shop.example.com/products/demo</loc></url>
<url><loc>https://shop.example.com/products/second</loc></url>
<url><loc>https://shop.example.com/about</loc></url>
</urlset>"""

ROBOTS = "User-agent: *\nAllow: /\nSitemap: https://shop.example.com/sitemap.xml\n"

ROUTES = {
    "/.well-known/ucp": (200, "application/json", json.dumps(UCP_PROFILE)),
    "/robots.txt": (200, "text/plain", ROBOTS),
    "/llms.txt": (200, "text/plain", "# Demo Shop\n> Demo store summary\n"),
    "/sitemap.xml": (200, "application/xml", SITEMAP),
    "/products.json": (
        200,
        "application/json",
        json.dumps({"products": [{"id": 1}, {"id": 2}, {"id": 3}]}),
    ),
    "/products/demo": (200, "text/html; charset=utf-8", PRODUCT_HTML),
    "/": (200, "text/html; charset=utf-8", HOMEPAGE_HTML),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        route = ROUTES.get(path)
        if route is None:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"not found")
            return
        status, content_type, body = route
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # silence request logging in tests
        return


@pytest.fixture()
def site(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    async def allow_local(url):  # test-only bypass of the SSRF guard for 127.0.0.1
        return None

    monkeypatch.setattr(checks_mod, "assert_public_url", allow_local)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


async def call(tool: str, args: dict) -> dict:
    async with Client(mcp) as client:
        result = await client.call_tool(tool, args)
        return json.loads(result.content[0].text)


async def test_lists_all_tools():
    async with Client(mcp) as client:
        names = {t.name for t in await client.list_tools()}
    assert names == {
        "check_storefront_readiness",
        "validate_ucp_profile",
        "validate_product_jsonld",
        "check_webmcp_readiness",
        "generate_ucp_profile_starter",
        "get_fix_plan",
    }


async def test_perfect_fixture_store_scores_100(site):
    data = await call("check_storefront_readiness", {"url": f"{site}/products/demo"})
    assert data["ok"] is True
    assert data["al_score"] == 100
    assert data["grade"] == "A"
    assert data["critical_fixes"] == []
    assert data["remaining_fixes"] == 0
    assert data["tier"] == "free"
    assert "all_fixes" not in data
    assert data["scan"]["ucp"]["valid"] is True
    assert data["scan"]["ucp"]["summary"]["version"] == "2026-08-25"


async def test_homepage_without_product_jsonld_returns_critical_fixes(site):
    data = await call("check_storefront_readiness", {"url": f"{site}/"})
    assert data["ok"] is True
    assert data["al_score"] < 100
    assert len(data["critical_fixes"]) == 3
    assert all(f["how_to_fix"] is None for f in data["critical_fixes"])
    assert data["remaining_fixes"] > 0
    assert data["upgrade"]


async def test_invalid_url_returns_error():
    data = await call("check_storefront_readiness", {"url": "ftp://example.com"})
    assert data["ok"] is False
    assert data["error"] == "invalid_url"


async def test_blocked_localhost_is_refused_without_test_bypass():
    data = await call("check_storefront_readiness", {"url": "http://127.0.0.1:9/"})
    assert data["ok"] is False
    assert data["error"] == "fetch_failed"
    assert "blocked" in data["message"]


async def test_validate_ucp_profile_by_url_and_raw_json(site):
    by_url = await call("validate_ucp_profile", {"target": f"{site}/products/demo"})
    assert by_url["ok"] is True
    assert by_url["valid"] is True
    assert by_url["summary"]["transports"] == ["mcp"]

    by_json = await call("validate_ucp_profile", {"target": json.dumps(UCP_PROFILE)})
    assert by_json["valid"] is True

    broken = await call("validate_ucp_profile", {"target": '{"ucp": {"version": "2026-08-25"}}'})
    assert broken["valid"] is False
    assert any("payment_handlers registry is required" in e for e in broken["errors"])


async def test_validate_product_jsonld(site):
    data = await call("validate_product_jsonld", {"url": f"{site}/products/demo"})
    assert data["ok"] is True
    assert data["jsonld_blocks"] == 1
    assert data["product_nodes"] == 1
    assert data["missing_required_on_first_product"] == []
    assert data["products"][0]["price"] == "89.00"

    empty = await call("validate_product_jsonld", {"url": f"{site}/"})
    assert empty["product_nodes"] == 0
    assert empty["hint"]


async def test_check_webmcp_readiness(site):
    data = await call("check_webmcp_readiness", {"url": f"{site}/products/demo"})
    assert data["ok"] is True
    assert data["webmcp_detected"] is True
    assert data["declarative_tools"][0]["name"] == "check_stock"

    none = await call("check_webmcp_readiness", {"url": f"{site}/"})
    assert none["webmcp_detected"] is False


async def test_generate_ucp_profile_starter():
    data = await call(
        "generate_ucp_profile_starter",
        {"store_name": "Demo", "store_url": "shop.example.com", "transports": ["rest", "mcp"]},
    )
    assert data["ok"] is True
    doc = data["document"]
    assert doc["ucp"]["version"] == "2026-08-25"
    services = doc["ucp"]["services"]["dev.ucp.shopping"]
    assert [s["transport"] for s in services] == ["rest", "mcp"]
    assert doc["ucp"]["payment_handlers"] == {}
    assert data["publish_at"] == "https://shop.example.com/.well-known/ucp"
    # the starter itself must validate
    check = checks_mod.validate_ucp_document(doc)
    assert check["valid"] is True


async def test_get_fix_plan_requires_pro(site, monkeypatch):
    monkeypatch.delenv("UCP_PAID_PLAN_IDS", raising=False)
    data = await call("get_fix_plan", {"url": f"{site}/products/demo"})
    assert data["ok"] is False
    assert data["error"] == "plan_required"


async def test_pro_plan_unlocks_fix_plan_and_full_fixes(site, monkeypatch):
    monkeypatch.setenv("UCP_PAID_PLAN_IDS", "plan-pro-123")
    monkeypatch.setattr(
        tools_mod, "get_http_headers", lambda include_all=True: {"X-MCPize-Plan-ID": "plan-pro-123"}
    )

    basic = await call("check_storefront_readiness", {"url": f"{site}/"})
    assert basic["tier"] == "pro"
    assert basic["all_fixes"]
    assert basic["checks"]
    assert basic["critical_fixes"][0]["how_to_fix"]

    plan = await call("get_fix_plan", {"url": f"{site}/"})
    assert plan["ok"] is True
    assert plan["fixes"]
    assert plan["starter_ucp_profile"]["document"]["ucp"]["version"]
    assert plan["starter_product_jsonld"]["@type"] == "Product"


async def test_unknown_plan_id_stays_free(site, monkeypatch):
    monkeypatch.setenv("UCP_PAID_PLAN_IDS", "plan-pro-123")
    monkeypatch.setattr(
        tools_mod, "get_http_headers", lambda include_all=True: {"X-MCPize-Plan-ID": "other-plan"}
    )
    data = await call("check_storefront_readiness", {"url": f"{site}/"})
    assert data["tier"] == "free"
