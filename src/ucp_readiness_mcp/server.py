"""MCP server entry point for UCP Readiness Check."""

import logging
import sys
from os import getenv

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import __version__
from .tools import (
    check_storefront_readiness,
    check_webmcp_readiness,
    generate_ucp_profile_starter,
    get_fix_plan,
    validate_product_jsonld,
    validate_ucp_profile,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=getenv("LOG_LEVEL", "INFO"),
)

mcp = FastMCP("UCP Readiness Check", version=__version__, mask_error_details=True)


@mcp.custom_route("/health", methods=["GET"])
async def health_check(request: Request) -> JSONResponse:
    return JSONResponse(
        {"status": "healthy", "server": "ucp-readiness-mcp", "version": __version__}
    )


# Register tools
mcp.tool()(check_storefront_readiness)
mcp.tool()(validate_ucp_profile)
mcp.tool()(validate_product_jsonld)
mcp.tool()(check_webmcp_readiness)
mcp.tool()(generate_ucp_profile_starter)
mcp.tool()(get_fix_plan)


def main_stdio() -> None:
    """Run over stdio (Claude Desktop, Cursor, Claude Code local config)."""
    mcp.run(transport="stdio", show_banner=False)


def main() -> None:
    """Run over Streamable HTTP by default (MCPize hosting), or stdio with --stdio."""
    if "--stdio" in sys.argv or getenv("MCP_TRANSPORT", "").lower() == "stdio":
        main_stdio()
        return
    mcp.run(
        transport="http",
        host=getenv("HOST", "0.0.0.0" if getenv("K_SERVICE") else "127.0.0.1"),
        port=int(getenv("PORT", "8080")),
        path="/mcp",
        stateless_http=True,
        json_response=True,
        uvicorn_config={"access_log": False},
        show_banner=False,
    )


if __name__ == "__main__":
    main()
