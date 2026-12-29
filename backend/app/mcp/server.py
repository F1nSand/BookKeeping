from dataclasses import dataclass

from fastapi import FastAPI
from mcp.server.fastmcp import FastMCP
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp

from app.core.config import Settings
from app.mcp.auth import McpAuthMiddleware
from app.mcp.tools import register_tools

MCP_INSTRUCTIONS = (
    "你是“快速记账助手”的 MCP 记账工具服务。"
    "规则：1) 默认写入和查询当前密钥绑定的账本（通常为共享账本），若用户明确要求记到个人账本，请传 ledger='personal'；"
    "2) 记账前如不确定分类或标签，可先调用 get_categories / get_tags 复用已有标签；"
    "3) 修改已有账单前，请先用 query_expenses 或 get_today_expenses 定位唯一 expense_id 与 version；"
    "4) 回复用户时请清晰说明记入的账本名称、金额（元）、分类与标签。"
)


@dataclass(frozen=True)
class McpRuntime:
    server: FastMCP
    asgi_app: ASGIApp
    session_manager: StreamableHTTPSessionManager


def create_mcp_runtime(app: FastAPI, settings: Settings) -> McpRuntime:
    if settings.mcp_allowed_hosts:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(settings.mcp_allowed_hosts),
        )
    else:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)

    server = FastMCP(
        name="quick-bookkeeping",
        instructions=MCP_INSTRUCTIONS,
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        transport_security=security,
    )
    register_tools(server, allow_delete=settings.mcp_allow_delete)
    raw_http_app = server.streamable_http_app()
    wrapped = McpAuthMiddleware(raw_http_app, app, rate_limit=settings.mcp_rate_limit)
    return McpRuntime(server=server, asgi_app=wrapped, session_manager=server.session_manager)
