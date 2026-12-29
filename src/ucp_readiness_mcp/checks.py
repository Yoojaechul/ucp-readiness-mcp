"""Network fetch and parsing helpers for the UCP readiness check.

Everything in this module is read-only: it fetches public web pages (with an
SSRF guard, a size cap and a timeout) and parses the responses. Nothing is
written back to the target site.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

USER_AGENT = "UCP-Readiness-MCP/1.0 (+https://github.com/Yoojaechul/ucp-readiness-mcp)"
DEFAULT_TIMEOUT = 12.0
MAX_BYTES = 1_500_000
MAX_REDIRECTS = 5

# Crawlers that fetch storefront pages for AI answers and agent shopping.
AI_CRAWLERS = [
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "PerplexityBot",
    "Google-Extended",
    "CCBot",
]


class BlockedTargetError(ValueError):
    """The requested URL points to a private, loopback or reserved address."""


# --------------------------------------------------------------------------- #
# URL helpers
# --------------------------------------------------------------------------- #


def normalize_url(raw: str) -> str:
    """Return an absolute http(s) URL without the fragment part."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("url must be a non-empty string")
    raw = raw.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlparse(raw)
    if parts.scheme not in ("http", "https"):
        raise ValueError("only http and https URLs are supported")
    if not parts.netloc:
        raise ValueError(f"could not find a host in {raw!r}")
    path = parts.path or "/"
    return urlunparse((parts.scheme, parts.netloc, path, "", parts.query, ""))


def origin_of(url: str) -> str:
    parts = urlparse(url)
    return f"{parts.scheme}://{parts.netloc}"


def _is_forbidden_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def assert_public_url(url: str) -> None:
    """Raise BlockedTargetError when the URL host is not a public address."""
    parts = urlparse(url)
    host = (parts.hostname or "").lower().strip(".")
    if not host:
        raise BlockedTargetError("missing host")
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".local"):
        raise BlockedTargetError("local host names are not allowed")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if _is_forbidden_ip(literal):
            raise BlockedTargetError("private or reserved IP addresses are not allowed")
        return
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None)
    except Exception as exc:  # DNS failure surfaces later as a fetch error
        raise BlockedTargetError(f"could not resolve host: {exc}") from exc
    for info in infos:
        addr = str(info[4][0]).split("%")[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _is_forbidden_ip(ip):
            raise BlockedTargetError("host resolves to a private or reserved address")


# --------------------------------------------------------------------------- #
# Fetch
# --------------------------------------------------------------------------- #


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int | None = None
    content_type: str = ""
    text: str = ""
    error: str | None = None
    truncated: bool = False
    elapsed_ms: int = 0
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 300


async def fetch(
    url: str,
    *,
    allow_private: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = MAX_BYTES,
    accept: str = "*/*",
) -> FetchResult:
    """GET a public URL with redirects, an SSRF guard, a timeout and a size cap."""
    result = FetchResult(url=url)
    started = time.monotonic()
    current = url
    try:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en;q=0.8, *;q=0.5",
        }
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout),
            "follow_redirects": False,
            "headers": headers,
        }
        async with httpx.AsyncClient(**client_kwargs) as client:
            for hop in range(MAX_REDIRECTS + 1):
                if not allow_private:
                    await assert_public_url(current)
                async with client.stream("GET", current) as response:
                    result.status = response.status_code
                    result.final_url = str(response.url)
                    result.content_type = response.headers.get("content-type", "")
                    result.headers = {
                        "x-robots-tag": response.headers.get("x-robots-tag", ""),
                        "content-type": result.content_type,
                    }
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            break
                        if hop == MAX_REDIRECTS:
                            result.error = "too many redirects"
                            break
                        current = urljoin(str(response.url), location)
                        if not allow_private:
                            await assert_public_url(current)
                        continue
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        chunks.append(chunk)
                        total += len(chunk)
                        if total >= max_bytes:
                            result.truncated = True
                            break
                    raw = b"".join(chunks)
                    encoding = response.encoding or "utf-8"
                    result.text = raw.decode(encoding, "replace")
                    break
    except BlockedTargetError as exc:
        result.error = f"blocked: {exc}"
    except httpx.TimeoutException:
        result.error = "timeout"
    except httpx.HTTPError as exc:
        result.error = f"{type(exc).__name__}: {exc}"[:300]
    except Exception as exc:  # pragma: no cover - defensive
        result.error = f"{type(exc).__name__}: {exc}"[:300]
    result.elapsed_ms = int((time.monotonic() - started) * 1000)
    return result


async def fetch_many(
    urls: list[str],
    *,
    allow_private: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
    accept: str = "*/*",
) -> list[FetchResult]:
    """Fetch several URLs concurrently, preserving order."""
    tasks = [fetch(u, allow_private=allow_private, timeout=timeout, accept=accept) for u in urls]
    return list(await asyncio.gather(*tasks))


# --------------------------------------------------------------------------- #
# JSON-LD / schema.org
# --------------------------------------------------------------------------- #

_JSONLD_RE = re.compile(
    r'<script[^>]*\btype\s*=\s*["\']application/ld\+json[^"\']*["\'][^>]*>(.*?)</script\s*>',
    re.IGNORECASE | re.DOTALL,
)
_OG_RE = re.compile(
    r'<meta[^>]+(?:property|name)\s*=\s*["\']og:([a-z:]+)["\'][^>]*content\s*=\s*["\']([^"\']*)["\']',
    re.IGNORECASE,
)
_OG_RE_REVERSED = re.compile(
    r'<meta[^>]+content\s*=\s*["\']([^"\']*)["\'][^>]*(?:property|name)\s*=\s*["\']og:([a-z:]+)["\']',
    re.IGNORECASE,
)
_ALT_FEED_RE = re.compile(r'<link[^>]+rel\s*=\s*["\']alternate["\'][^>]*>', re.IGNORECASE)
_HREF_RE = re.compile(r'href\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_TYPE_ATTR_RE = re.compile(r'\btype\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_FORM_TOOL_RE = re.compile(r"<form\b[^>]*>", re.IGNORECASE)
_TOOLNAME_RE = re.compile(r'\btoolname\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_TOOLDESC_RE = re.compile(r'\btooldescription\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_MODELCONTEXT_RE = re.compile(
    r"(?:document|navigator)\.modelContext(?:\.(registerTool|provideContext))?\s*\(", re.IGNORECASE
)


def parse_json_ld_blocks(html: str) -> list[dict[str, Any]]:
    """Return every application/ld+json block on the page with its parse result."""
    blocks: list[dict[str, Any]] = []
    if not html:
        return blocks
    for match in _JSONLD_RE.finditer(html):
        raw = match.group(1).strip()
        raw = re.sub(r"^\s*<!--", "", raw)
        raw = re.sub(r"-->\s*$", "", raw).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
            blocks.append({"ok": True, "data": data, "error": None})
        except Exception as exc:
            blocks.append({"ok": False, "data": None, "error": str(exc)[:200]})
    return blocks


def _types_of(node: dict[str, Any]) -> list[str]:
    raw = node.get("@type")
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [str(x) for x in raw]
    return []


def iter_nodes(data: Any):
    """Yield every dict node including @graph members and lists."""
    if isinstance(data, list):
        for item in data:
            yield from iter_nodes(item)
    elif isinstance(data, dict):
        yield data
        if "@graph" in data:
            yield from iter_nodes(data["@graph"])
        # hasVariant / itemListElement hold nested entities worth visiting
        for key in ("hasVariant", "itemListElement", "item"):
            if key in data:
                yield from iter_nodes(data[key])


def collect_products(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collect Product / ProductGroup / ProductModel nodes from parsed JSON-LD."""
    products: list[dict[str, Any]] = []
    seen: set[int] = set()
    for block in blocks:
        if not block.get("ok"):
            continue
        for node in iter_nodes(block.get("data")):
            types = {t.lower() for t in _types_of(node)}
            if types & {"product", "productgroup", "productmodel"} and id(node) not in seen:
                seen.add(id(node))
                products.append(node)
    return products


def collect_types(blocks: list[dict[str, Any]]) -> list[str]:
    """All @type values present in the page's JSON-LD blocks."""
    found: list[str] = []
    for block in blocks:
        if not block.get("ok"):
            continue
        for node in iter_nodes(block.get("data")):
            for t in _types_of(node):
                if t not in found:
                    found.append(t)
    return found


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _first_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("name", "@value", "url", "contentUrl"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key].strip()
        return ""
    if isinstance(value, list):
        for item in value:
            text = _first_text(item)
            if text:
                return text
    return ""


def _first_offer(node: dict[str, Any]) -> dict[str, Any] | None:
    offers = node.get("offers")
    candidates: list[Any] = []
    if offers is not None:
        candidates.extend(_as_list(offers))
    for variant in _as_list(node.get("hasVariant")):
        if isinstance(variant, dict) and variant.get("offers") is not None:
            candidates.extend(_as_list(variant.get("offers")))
    for candidate in candidates:
        if isinstance(candidate, dict):
            return candidate
    return None


def _offer_price(offer: dict[str, Any]) -> tuple[Any, str]:
    price = offer.get("price")
    currency = offer.get("priceCurrency", "")
    if price is None:
        spec = offer.get("priceSpecification")
        if isinstance(spec, list) and spec:
            spec = spec[0]
        if isinstance(spec, dict):
            price = spec.get("price")
            currency = currency or spec.get("priceCurrency", "")
    if price is None:
        price = offer.get("lowPrice")
    return price, str(currency or "")


def analyze_product_node(node: dict[str, Any]) -> dict[str, Any]:
    """Check the schema.org fields an AI shopping agent needs on a product."""
    types = _types_of(node)
    offer = _first_offer(node) or {}
    price, currency = _offer_price(offer)
    availability = offer.get("availability") or node.get("availability") or ""

    ids = {
        "sku": node.get("sku") or offer.get("sku"),
        "gtin": node.get("gtin") or node.get("gtin13") or node.get("gtin14") or node.get("gtin8"),
        "mpn": node.get("mpn") or offer.get("mpn"),
        "productGroupID": node.get("productGroupID"),
    }
    has_id = any(str(v).strip() for v in ids.values() if v)

    fields = {
        "name": bool(_first_text(node.get("name"))),
        "image": bool(_first_text(node.get("image"))),
        "description": bool(_first_text(node.get("description"))),
        "brand": bool(_first_text(node.get("brand"))),
        "offers": bool(offer),
        "price": price not in (None, "") and bool(currency.strip()),
        "availability": bool(str(availability).strip()),
        "id": has_id,
    }
    return {
        "types": types,
        "fields": fields,
        "price": str(price) if price is not None else None,
        "currency": currency.strip() or None,
        "availability": str(availability) if availability else None,
        "name": _first_text(node.get("name"))[:120],
    }


# --------------------------------------------------------------------------- #
# UCP profile (/.well-known/ucp)
# --------------------------------------------------------------------------- #

UCP_TRANSPORTS = {"rest", "mcp", "a2a", "embedded"}
_VERSION_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_ucp_document(doc: Any) -> dict[str, Any]:
    """Validate a UCP profile document against the published structure rules."""
    errors: list[str] = []
    warnings: list[str] = []
    summary: dict[str, Any] = {
        "version": None,
        "transports": [],
        "service_ids": [],
        "capability_ids": [],
        "payment_handler_ids": [],
        "key_count": 0,
        "supports_shopping": False,
        "has_checkout": False,
    }

    if not isinstance(doc, dict):
        return {
            "valid": False,
            "errors": ["profile is not a JSON object"],
            "warnings": [],
            "summary": summary,
        }
    ucp = doc.get("ucp")
    if not isinstance(ucp, dict):
        errors.append("missing 'ucp' object at the top level")
        return {"valid": False, "errors": errors, "warnings": warnings, "summary": summary}

    version = ucp.get("version")
    if not isinstance(version, str) or not version.strip():
        errors.append("ucp.version is required")
    else:
        summary["version"] = version
        if not _VERSION_RE.match(version):
            warnings.append(
                f"ucp.version {version!r} does not look like a YYYY-MM-DD protocol date"
            )

    services = ucp.get("services")
    if not isinstance(services, dict):
        errors.append("ucp.services registry is required (it may be an empty object)")
    else:
        summary["service_ids"] = sorted(services.keys())
        if not services:
            warnings.append("ucp.services is empty: no transport is advertised")
        transports: list[str] = []
        for service_id, entries in services.items():
            if not isinstance(entries, list) or not entries:
                errors.append(f"service {service_id!r} must be a non-empty array")
                continue
            for idx, entry in enumerate(entries):
                where = f"ucp.services['{service_id}'][{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{where} must be an object")
                    continue
                if not entry.get("version"):
                    errors.append(f"{where}.version is required")
                if not entry.get("spec"):
                    warnings.append(f"{where}.spec is missing")
                transport = entry.get("transport")
                if transport not in UCP_TRANSPORTS:
                    errors.append(
                        f"{where}.transport must be one of {sorted(UCP_TRANSPORTS)} (got {transport!r})"
                    )
                    continue
                if transport not in transports:
                    transports.append(transport)
                endpoint = entry.get("endpoint")
                if transport != "embedded":
                    if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
                        errors.append(f"{where}.endpoint must be an absolute https URL")
                elif endpoint and not str(endpoint).startswith("https://"):
                    warnings.append(f"{where}.endpoint is not https")
        summary["transports"] = transports
        summary["supports_shopping"] = any(
            k == "dev.ucp.shopping" or k.startswith("dev.ucp.shopping") for k in services
        )
        if not summary["supports_shopping"]:
            warnings.append("no dev.ucp.shopping service is advertised")

    capabilities = ucp.get("capabilities")
    if capabilities is not None:
        if not isinstance(capabilities, dict):
            errors.append("ucp.capabilities must be an object when present")
        else:
            summary["capability_ids"] = sorted(capabilities.keys())
            for cap_id, entries in capabilities.items():
                if not isinstance(entries, list) or not entries:
                    errors.append(f"capability {cap_id!r} must be a non-empty array")
                    continue
                for idx, entry in enumerate(entries):
                    where = f"ucp.capabilities['{cap_id}'][{idx}]"
                    if not isinstance(entry, dict):
                        errors.append(f"{where} must be an object")
                        continue
                    if not entry.get("version"):
                        errors.append(f"{where}.version is required")
                    if not entry.get("spec"):
                        errors.append(f"{where}.spec is required")
                    extends = entry.get("extends")
                    targets = (
                        extends if isinstance(extends, list) else ([extends] if extends else [])
                    )
                    for target in targets:
                        if isinstance(target, str) and target not in capabilities:
                            warnings.append(
                                f"{where}.extends references {target!r} which is not declared"
                            )
            summary["has_checkout"] = any(
                "checkout" in c or c.endswith(".cart") or c.endswith(".order")
                for c in summary["capability_ids"]
            )
    else:
        warnings.append("ucp.capabilities is omitted: no commerce capability is advertised")

    handlers = ucp.get("payment_handlers")
    if not isinstance(handlers, dict):
        errors.append("ucp.payment_handlers registry is required (it may be an empty object)")
    else:
        summary["payment_handler_ids"] = sorted(handlers.keys())
        for handler_id, entries in handlers.items():
            if not isinstance(entries, list) or not entries:
                errors.append(f"payment handler {handler_id!r} must be a non-empty array")
                continue
            for idx, entry in enumerate(entries):
                where = f"ucp.payment_handlers['{handler_id}'][{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{where} must be an object")
                    continue
                if not entry.get("id"):
                    errors.append(f"{where}.id is required")
                if not entry.get("version"):
                    errors.append(f"{where}.version is required")
                if not entry.get("spec"):
                    warnings.append(f"{where}.spec is missing")

    keys = doc.get("keys")
    legacy_keys = doc.get("signing_keys")
    key_list = keys if keys is not None else legacy_keys
    if legacy_keys is not None and keys is None:
        warnings.append(
            "signing keys are published under 'signing_keys'; the current spec names the "
            "top-level array 'keys'"
        )
    if key_list is not None:
        if not isinstance(key_list, list):
            errors.append("top-level keys must be an array")
        else:
            summary["key_count"] = len(key_list)
            for idx, key in enumerate(key_list):
                if not isinstance(key, dict) or not key.get("kty"):
                    errors.append(f"keys[{idx}] is not a JWK object with kty")

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "summary": summary,
    }


# --------------------------------------------------------------------------- #
# robots.txt
# --------------------------------------------------------------------------- #


def parse_robots(text: str) -> dict[str, Any]:
    """Parse robots.txt into groups of (user-agent, allow/disallow rules)."""
    groups: list[dict[str, Any]] = []
    sitemaps: list[str] = []
    current: dict[str, Any] | None = None
    in_agents = False
    for raw_line in (text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "sitemap":
            if value:
                sitemaps.append(value)
            continue
        if key == "user-agent":
            if current is None or not in_agents:
                current = {"agents": [], "rules": []}
                groups.append(current)
            current["agents"].append(value)
            in_agents = True
            continue
        in_agents = False
        if key in ("allow", "disallow") and current is not None and value:
            current["rules"].append({"allow": key == "allow", "path": value})
    return {"groups": groups, "sitemaps": sitemaps}


def _rule_matches(pattern: str, path: str) -> bool:
    regex = re.escape(pattern).replace(r"\*", ".*")
    if regex.endswith(r"\$"):
        regex = regex[:-2] + "$"
    try:
        return re.match(regex, path) is not None or re.match("^" + regex, path) is not None
    except re.error:  # pragma: no cover - defensive
        return path.startswith(pattern)


def robots_allows(robots: dict[str, Any], agent: str, path: str = "/") -> bool:
    """Standard longest-match evaluation for one crawler; default allow."""
    agent_l = agent.lower()
    chosen: list[dict[str, Any]] = []
    for group in robots.get("groups", []):
        names = {str(a).lower() for a in group.get("agents", [])}
        if agent_l in names:
            chosen.append(group)
    if not chosen:
        for group in robots.get("groups", []):
            names = {str(a).lower() for a in group.get("agents", [])}
            if "*" in names:
                chosen.append(group)
    if not chosen:
        return True
    best_len = -1
    allowed = True
    for group in chosen:
        for rule in group.get("rules", []):
            pattern = rule["path"]
            if _rule_matches(pattern, path) and (
                len(pattern) > best_len or (len(pattern) == best_len and not rule["allow"])
            ):
                best_len = len(pattern)
                allowed = bool(rule["allow"])
    return allowed


def evaluate_ai_crawlers(robots: dict[str, Any], path: str = "/") -> dict[str, bool]:
    return {bot: robots_allows(robots, bot, path) for bot in AI_CRAWLERS}


# --------------------------------------------------------------------------- #
# HTML analysis
# --------------------------------------------------------------------------- #


def analyze_html(html: str) -> dict[str, Any]:
    """Pull Open Graph tags, alternate feeds and WebMCP markers from HTML."""
    og: dict[str, str] = {}
    for m in _OG_RE.finditer(html or ""):
        og.setdefault(m.group(1).lower(), m.group(2).strip())
    for m in _OG_RE_REVERSED.finditer(html or ""):
        og.setdefault(m.group(2).lower(), m.group(1).strip())

    feeds: list[dict[str, str]] = []
    for tag in _ALT_FEED_RE.findall(html or ""):
        href_match = _HREF_RE.search(tag)
        type_match = _TYPE_ATTR_RE.search(tag)
        if not href_match:
            continue
        type_value = (type_match.group(1) if type_match else "").lower()
        href_value = href_match.group(1)
        is_feed_type = any(
            t in type_value
            for t in (
                "application/json",
                "application/xml",
                "text/xml",
                "application/rss+xml",
                "application/atom+xml",
            )
        )
        # hreflang-only alternates point at other language pages, not feeds
        is_feed_href = bool(
            re.search(r"(products\.json|feed\.(xml|json)|/feed/?$|rss\.xml|atom\.xml)", href_value)
        )
        if is_feed_type or (is_feed_href and "hreflang" not in tag.lower()):
            feeds.append({"href": href_value, "type": type_value})

    is_shopify = ("cdn.shopify.com" in (html or "")) or ("Shopify" in (html or ""))

    # WebMCP: declarative form annotations and imperative script calls
    declarative: list[dict[str, str]] = []
    for tag in _FORM_TOOL_RE.findall(html or ""):
        name_match = _TOOLNAME_RE.search(tag)
        if name_match:
            desc_match = _TOOLDESC_RE.search(tag)
            declarative.append(
                {
                    "name": name_match.group(1),
                    "description": desc_match.group(1) if desc_match else "",
                }
            )
    imperative_calls = [m.group(1) or "modelContext" for m in _MODELCONTEXT_RE.finditer(html or "")]

    return {
        "og": og,
        "alternate_feeds": feeds,
        "looks_like_shopify": is_shopify,
        "webmcp_declarative_tools": declarative,
        "webmcp_imperative_calls": sorted(set(imperative_calls)),
    }


def count_sitemap_product_urls(text: str) -> int:
    """Count <loc> URLs that look like product detail pages in a sitemap."""
    if not text:
        return 0
    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text, re.IGNORECASE)
    markers = ("/products/", "/product/", "/goods/", "/item/", "/shop/", "/p/")
    return sum(1 for loc in locs if any(m in loc.lower() for m in markers))
