"""Ready-to-paste starter documents for a UCP profile and Product JSON-LD."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

DEFAULT_UCP_VERSION = "2026-08-25"

_CAPABILITY_SPECS: dict[str, dict[str, str]] = {
    "dev.ucp.shopping.checkout": {
        "spec": "https://ucp.dev/2026-08-25/specification/shopping/checkout/",
        "schema": "https://ucp.dev/2026-08-25/schemas/shopping/checkout.json",
    },
    "dev.ucp.shopping.cart": {
        "spec": "https://ucp.dev/2026-08-25/specification/shopping/cart/",
        "schema": "https://ucp.dev/2026-08-25/schemas/shopping/cart.json",
    },
    "dev.ucp.shopping.order": {
        "spec": "https://ucp.dev/2026-08-25/specification/shopping/order/",
        "schema": "https://ucp.dev/2026-08-25/schemas/shopping/order.json",
    },
    "dev.ucp.shopping.fulfillment": {
        "spec": "https://ucp.dev/2026-08-25/specification/shopping/extensions/fulfillment/",
        "schema": "https://ucp.dev/2026-08-25/schemas/shopping/fulfillment.json",
        "extends": "dev.ucp.shopping.checkout",
    },
    "dev.ucp.shopping.discount": {
        "spec": "https://ucp.dev/2026-08-25/specification/shopping/extensions/discount/",
        "schema": "https://ucp.dev/2026-08-25/schemas/shopping/discount.json",
        "extends": "dev.ucp.shopping.checkout",
    },
}

_TRANSPORT_SCHEMA = {
    "rest": "https://ucp.dev/2026-08-25/services/shopping/rest.openapi.json",
    "mcp": "https://ucp.dev/2026-08-25/services/shopping/mcp.openrpc.json",
    "embedded": "https://ucp.dev/2026-08-25/services/shopping/embedded.openrpc.json",
}


def _host(url: str) -> str:
    parts = urlparse(url if "://" in url else "https://" + url)
    return parts.netloc or url


def build_ucp_profile_starter(
    store_name: str,
    store_url: str,
    *,
    endpoint_url: str | None = None,
    transports: list[str] | None = None,
    capabilities: list[str] | None = None,
    ucp_version: str = DEFAULT_UCP_VERSION,
) -> dict[str, Any]:
    """Build a spec-shaped starter /.well-known/ucp document.

    All values are placeholders where the store has to fill in its own data.
    """
    host = _host(store_url)
    base = f"https://{host}"
    endpoint = endpoint_url or f"{base}/ucp/v1"
    transport_list = [t for t in (transports or ["mcp"]) if t in ("rest", "mcp", "embedded", "a2a")]
    if not transport_list:
        transport_list = ["mcp"]

    services: list[dict[str, Any]] = []
    for transport in transport_list:
        entry: dict[str, Any] = {
            "version": ucp_version,
            "spec": "https://ucp.dev/2026-08-25/specification/overview/",
            "transport": transport,
        }
        if transport == "embedded":
            entry["schema"] = _TRANSPORT_SCHEMA["embedded"]
        elif transport == "a2a":
            entry["endpoint"] = f"{base}/.well-known/agent-card.json"
        elif transport == "mcp":
            entry["endpoint"] = endpoint if endpoint_url else f"{base}/ucp/mcp"
            entry["schema"] = _TRANSPORT_SCHEMA["mcp"]
        else:
            entry["endpoint"] = endpoint
            entry["schema"] = _TRANSPORT_SCHEMA["rest"]
        services.append(entry)

    cap_list = capabilities or ["dev.ucp.shopping.checkout"]
    caps: dict[str, list[dict[str, Any]]] = {}
    for cap in cap_list:
        spec = _CAPABILITY_SPECS.get(cap)
        if not spec:
            continue
        entry = {"version": ucp_version, "spec": spec["spec"], "schema": spec["schema"]}
        if spec.get("extends"):
            entry["extends"] = spec["extends"]
        caps[cap] = [entry]

    document = {
        "ucp": {
            "version": ucp_version,
            "services": {"dev.ucp.shopping": services},
            "capabilities": caps,
            "payment_handlers": {},
        }
    }
    notes = [
        f"Publish this JSON at {base}/.well-known/ucp as application/json (HTTP 200).",
        "payment_handlers is intentionally empty: add the payment handler entries your PSP provides (for example com.google.pay) when checkout is live.",
        "Replace the endpoint URLs with the real endpoints your platform exposes, then re-run check_storefront_readiness to confirm the profile validates.",
        f"Store name in this starter: {store_name!r}. The profile itself does not carry the store name; keep it in Organization JSON-LD on the site.",
    ]
    return {"document": document, "publish_at": f"{base}/.well-known/ucp", "notes": notes}


def build_product_jsonld_starter(
    *,
    name: str = "Example Product",
    url: str = "https://example.com/products/example",
    image: str = "https://example.com/images/example.jpg",
    price: Any = "19.99",
    currency: str = "USD",
    availability: str = "https://schema.org/InStock",
    sku: str = "SKU-001",
    brand: str = "Example Brand",
    description: str = "Short plain-text description of the product.",
) -> dict[str, Any]:
    """Minimal complete Product + Offer JSON-LD an agent can read."""
    return {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": name,
        "image": [image],
        "description": description,
        "sku": sku,
        "brand": {"@type": "Brand", "name": brand},
        "offers": {
            "@type": "Offer",
            "url": url,
            "price": price,
            "priceCurrency": currency,
            "availability": availability,
            "itemCondition": "https://schema.org/NewCondition",
        },
    }
