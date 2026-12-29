"""Tests for the AL Score weighting (pure functions, no network)."""

import copy

from ucp_readiness_mcp.scoring import CATEGORY_MAX, evaluate_checks, grade_for, summarize

ALL_FIELDS = {
    "name": True,
    "image": True,
    "description": True,
    "brand": True,
    "offers": True,
    "price": True,
    "availability": True,
    "id": True,
}

BOTS = [
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "PerplexityBot",
    "Google-Extended",
    "CCBot",
]


def perfect_scan() -> dict:
    return {
        "ucp": {
            "url": "https://shop.example.com/.well-known/ucp",
            "status": 200,
            "error": None,
            "parse_error": None,
            "doc": {
                "ucp": {
                    "version": "2026-08-25",
                    "services": {
                        "dev.ucp.shopping": [
                            {"transport": "mcp", "endpoint": "https://shop.example.com/api/ucp/mcp"}
                        ]
                    },
                    "payment_handlers": {},
                }
            },
            "validation": {
                "valid": True,
                "errors": [],
                "warnings": [],
                "summary": {
                    "version": "2026-08-25",
                    "transports": ["mcp"],
                    "service_ids": ["dev.ucp.shopping"],
                    "capability_ids": ["dev.ucp.shopping.checkout"],
                    "payment_handler_ids": [],
                    "key_count": 0,
                    "supports_shopping": True,
                    "has_checkout": True,
                },
            },
        },
        "jsonld": {
            "blocks_total": 1,
            "blocks_ok": 1,
            "blocks_failed": 0,
            "types": ["Product"],
            "products": [{"types": ["Product"], "fields": dict(ALL_FIELDS)}],
        },
        "html": {
            "og": {"title": "Demo", "image": "https://shop.example.com/i.png"},
            "alternate_feeds": [],
        },
        "robots": {"status": 200, "ok": True, "ai_crawlers": {b: True for b in BOTS}},
        "llms_txt": {"status": 200, "ok": True},
        "feed": {
            "products_json": {"status": 200, "is_feed": True, "count": 12},
            "sitemap": {"status": 200, "ok": True, "product_urls": 20},
        },
    }


def test_category_max_sums_to_100():
    assert sum(CATEGORY_MAX.values()) == 100


def test_perfect_store_scores_100_grade_a():
    checks = evaluate_checks(perfect_scan())
    assert len(checks) == 23
    summary = summarize(checks)
    assert summary["al_score"] == 100
    assert summary["grade"] == "A"
    assert summary["failed_count"] == 0


def test_empty_store_scores_zero_grade_f():
    scan = {
        "ucp": {
            "url": "https://x/.well-known/ucp",
            "status": 404,
            "error": None,
            "parse_error": None,
            "doc": None,
            "validation": None,
        },
        "jsonld": {
            "blocks_total": 0,
            "blocks_ok": 0,
            "blocks_failed": 0,
            "types": [],
            "products": [],
        },
        "html": {"og": {}, "alternate_feeds": []},
        "robots": {"status": 404, "ok": False, "ai_crawlers": {b: True for b in BOTS}},
        "llms_txt": {"status": 404, "ok": False},
        "feed": {
            "products_json": {"status": 404, "is_feed": False, "count": 0},
            "sitemap": {"status": 404, "ok": False, "product_urls": 0},
        },
    }
    summary = summarize(evaluate_checks(scan))
    # With no robots.txt the 6 crawler points count as "default allow"
    assert summary["al_score"] == 6
    assert summary["grade"] == "F"
    assert summary["failed_count"] >= 18


def test_partial_ucp_profile_gets_partial_service_points():
    scan = perfect_scan()
    scan["ucp"]["validation"]["summary"].update(
        {
            "service_ids": ["dev.ucp.common"],
            "transports": [],
            "supports_shopping": False,
            "capability_ids": [],
        }
    )
    checks = {c["id"]: c for c in evaluate_checks(scan)}
    assert checks["ucp.shopping_service"]["earned"] == 4
    assert checks["ucp.capabilities"]["earned"] == 0
    assert checks["ucp.shopping_service"]["passed"] is False


def test_ai_crawler_points_are_proportional():
    scan = perfect_scan()
    scan["robots"]["ai_crawlers"] = {b: (i < 4) for i, b in enumerate(BOTS)}
    checks = {c["id"]: c for c in evaluate_checks(scan)}
    assert checks["crawl.ai_crawlers"]["earned"] == round(6 * 4 / 7)


def test_missing_product_loses_structured_data_points():
    scan = perfect_scan()
    scan["jsonld"] = {
        "blocks_total": 1,
        "blocks_ok": 1,
        "blocks_failed": 0,
        "types": ["Organization"],
        "products": [],
    }
    summary = summarize(evaluate_checks(scan))
    assert summary["al_score"] == 70
    ids = [c["id"] for c in summary["top_fixes"]]
    assert "sd.product" in ids[:3]
    assert "sd.price" in ids[:3]
    assert "sd.jsonld" not in ids


def test_grade_thresholds():
    assert grade_for(85) == "A"
    assert grade_for(84) == "B"
    assert grade_for(70) == "B"
    assert grade_for(69) == "C"
    assert grade_for(50) == "C"
    assert grade_for(49) == "D"
    assert grade_for(30) == "D"
    assert grade_for(29) == "F"


def test_top_fixes_ranked_by_points_at_stake():
    scan = copy.deepcopy(perfect_scan())
    scan["ucp"]["status"] = 404
    scan["ucp"]["doc"] = None
    scan["ucp"]["validation"] = {"summary": {}}
    summary = summarize(evaluate_checks(scan))
    stakes = [c["points"] - c["earned"] for c in summary["top_fixes"]]
    assert stakes == sorted(stakes, reverse=True)
    assert summary["top_fixes"][0]["points"] - summary["top_fixes"][0]["earned"] == 8
