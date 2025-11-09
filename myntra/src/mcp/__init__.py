"""
MCP (Model Context Protocol) Module
Provides dynamic tool discovery and execution for agents
"""

from .manager import MCPManager, get_mcp_manager, set_mcp_manager
from .schema import ToolSpec, ContextPatch, StreamEvent, MCPServerConfig
from .errors import MCPError, MCPErrorCode

__all__ = [
    'MCPManager',
    'get_mcp_manager',
    'set_mcp_manager',
    'ToolSpec',
    'ContextPatch',
    'StreamEvent',
    'MCPServerConfig',
    'MCPError',
    'MCPErrorCode',
]