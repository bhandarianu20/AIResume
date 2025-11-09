"""
Generic MCP-backed Agent

This agent discovers tools from the MCP manager for its own agent_id
and renders instructions from agents/<agent_id>/templates/prompt.j2.

Usage:
  - In agents.yaml, set class: agents.generic.agent.GenericMCPAgent
  - Provide routing metadata and optional prompt template.
  - Ensure an MCP server is configured in mcp.yaml with agent_id matching this id.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional, List, Dict, Any

from livekit.agents import function_tool, ChatContext

from core.agent_base import AgentBase
from core.agent_registry import get_registry
from data.context import CustomerContext

logger = logging.getLogger(__name__)

try:
    from mcp import get_mcp_manager, ToolSpec
    MCP_AVAILABLE = True
except Exception:
    MCP_AVAILABLE = False
    ToolSpec = object  # type: ignore


class GenericMCPAgent(AgentBase):
    """Reusable MCP agent that binds to a registry agent_id.

    Tools are discovered dynamically for self.agent_id via MCPManager.
    """

    def __init__(self, context: CustomerContext | None = None, *, chat_ctx: Optional[ChatContext] = None, agent_id: Optional[str] = None):
        self.agent_id = agent_id or "generic"
        self._tool_specs: List[ToolSpec] = []
        self._mcp_tools: List[Any] = []  # function_tool instances
        self._tools_initialized = False
        super().__init__(context, chat_ctx=chat_ctx)

    async def initialize_tools(self):
        if self._tools_initialized:
            return
        if not MCP_AVAILABLE:
            logger.warning("MCP not available; running without tools")
            self._tools_initialized = True
            return
        m = get_mcp_manager()
        if not m:
            logger.warning("MCP manager not initialized; running without tools")
            self._tools_initialized = True
            return
        try:
            specs = await m.get_tool_specs(self.agent_id)
            self._tool_specs = specs or []
            tools = []
            for spec in self._tool_specs:
                tools.append(self._wrap_mcp_tool(spec))
            if not hasattr(self, '_tools'):
                self._tools = []
            self._tools.extend(tools)
            self._mcp_tools = tools
            self._tools_initialized = True
            logger.info(f"GenericMCPAgent[{self.agent_id}] registered {len(self._mcp_tools)} tools")
        except Exception as e:
            logger.error(f"Failed to initialize MCP tools for {self.agent_id}: {e}", exc_info=True)
            self._tools_initialized = True

    def _wrap_mcp_tool(self, spec: ToolSpec):
        raw_schema = {
            "name": getattr(spec, 'name', ''),
            "description": getattr(spec, 'description', ''),
            "parameters": getattr(spec, 'parameters', {"type": "object", "properties": {}, "required": []}),
        }

        async def tool_func(args: dict) -> str:
            try:
                m = get_mcp_manager()
                if not m:
                    return "MCP manager not available"
                # Prepare arguments with session_id
                session_id = getattr(self.context, 'session_key', None)
                params = {'session_id': session_id}
                if isinstance(args, dict):
                    params.update(args)

                result = await m.call(self.agent_id, raw_schema['name'], params)

                # Apply optional context patch
                patch = result.get('context_patch') if isinstance(result, dict) else None
                if patch:
                    self._apply_context_patch(patch)

                # Extract text from MCP standard content array
                content = result.get('content') if isinstance(result, dict) else None
                if isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get('type') == 'text':
                            return item.get('text') or ""
                return ""
            except Exception as e:
                logger.error(f"MCP tool error [{self.agent_id}:{raw_schema['name']}]: {e}", exc_info=True)
                return f"Error: {e}"

        return function_tool(tool_func, raw_schema=raw_schema)

    def _apply_context_patch(self, patch_data: dict):
        if not patch_data:
            return
        # Set operations
        if 'set' in patch_data:
            for key, value in patch_data['set'].items():
                try:
                    setattr(self.context, key, value)
                except Exception:
                    pass
        # Add operations
        if 'add' in patch_data:
            for key, items in patch_data['add'].items():
                try:
                    current = getattr(self.context, key, None)
                    if isinstance(current, list):
                        current.extend(items)
                    elif current is None:
                        setattr(self.context, key, list(items))
                except Exception:
                    pass
        # Remove operations
        if 'remove' in patch_data:
            for key in patch_data['remove']:
                if hasattr(self.context, key):
                    try:
                        delattr(self.context, key)
                    except Exception:
                        pass

    def _get_instructions(self) -> str:
        # Provide a generic rendering context; templates can specialize.
        current_date = datetime.now().strftime("%B %d, %Y")
        tool_list = [f"- {getattr(ts, 'name', '')}: {getattr(ts, 'description', '')}" for ts in getattr(self, '_tool_specs', [])]
        data = {
            'current_date': current_date,
            'session_id': getattr(self.context, 'session_key', None),
            'available_tools': tool_list,
            'order_context': getattr(self.context, 'orders_summary', '') or '',
        }
        # Render agents/<agent_id>/templates/prompt.j2
        return self.render(self.agent_id, 'prompt.j2', data)

    async def on_enter(self):
        # Ensure tools are initialized on activation
        if not self._tools_initialized:
            try:
                await self.initialize_tools()
            except Exception:
                pass
        # Notify UI using registry metadata
        try:
            spec = get_registry().get_by_id(self.agent_id)
            ui = spec.ui_type if spec else self.agent_id
            name = (spec.routing.get('name') if spec and spec.routing else None) or f"{self.agent_id.replace('_',' ').title()} Specialist"
            await self.notify_enter(ui, name)
        except Exception:
            await self.notify_enter(self.agent_id, f"{self.agent_id.title()} Specialist")

        # Intro if needed
        if getattr(self.context, 'needs_introduction', False):
            self.context.needs_introduction = False
            self.reply("Hello, I’m here to help. How can I assist you today?")


__all__ = ["GenericMCPAgent"]

