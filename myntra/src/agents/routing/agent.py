"""
Routing Agent with MCP support
Uses dynamic MCP tool discovery for all routing operations
"""

import asyncio
import logging
import os
from datetime import datetime
from typing import Optional, List, Tuple
from dotenv import load_dotenv

from livekit.agents import function_tool, RunContext, ChatContext

from data.context import CustomerContext
from core.agent_base import AgentBase
from core.agent_registry import get_registry

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)

# Import MCP manager
try:
    from mcp import get_mcp_manager, ToolSpec
    MCP_AVAILABLE = True
except ImportError:
    MCP_AVAILABLE = False
    logger.error("MCP module not available - routing agent requires MCP")


class RoutingAgent(AgentBase):
    """
    Routing agent that directs customers to appropriate specialists
    
    Features:
    - Dynamic MCP tool discovery
    - Context-aware tool execution
    - LLM-driven routing based on YAML configuration
    """
    
    def __init__(self, context: CustomerContext = None, *, chat_ctx: Optional[ChatContext] = None):
        # MCP-related attributes
        self._mcp_tools = []
        self._tool_specs = []  # Store specs for reference
        self._tools_initialized = False
        
        # Call parent constructor
        super().__init__(context, chat_ctx=chat_ctx)
        
        # Ensure context has session key
        if self.context and not self.context.session_key:
            self.context.session_key = f"routing_{datetime.now().timestamp()}"
        
        # Tools will be initialized explicitly before session starts
        # Not auto-initializing to avoid race conditions
    
    async def initialize_tools(self):
        """
        Initialize tools from MCP server
        
        This method discovers tools from MCP server and creates
        context-aware FunctionTools for the agent
        """
        if self._tools_initialized:
            return
        
        # Check if MCP is available
        if not MCP_AVAILABLE:
            logger.error("MCP not available - cannot initialize routing agent")
            raise RuntimeError("MCP module required for routing agent")
        
        try:
            # Get MCP manager
            mcp_manager = get_mcp_manager()
            if not mcp_manager:
                logger.error("MCP manager not initialized")
                raise RuntimeError("MCP manager not available")
            
            # Discover tools from MCP server
            logger.info("Discovering MCP tools for routing agent...")
            tool_specs = await mcp_manager.get_tool_specs('routing')
            
            if not tool_specs:
                logger.warning("No MCP tools discovered for routing agent")
                return
            
            # Build FunctionTools from MCP specs using function_tool()
            self._mcp_tools = []
            self._tool_specs = tool_specs  # Store specs for reference
            for spec in tool_specs:
                tool = self._create_mcp_tool(spec)
                self._mcp_tools.append(tool)
            
            # Add MCP tools to agent
            if not hasattr(self, '_tools'):
                self._tools = []
            self._tools.extend(self._mcp_tools)
            
            self._tools_initialized = True
            logger.info(f"✅ Successfully registered {len(self._mcp_tools)} MCP tools")
            
        except Exception as e:
            logger.error(f"Failed to initialize MCP tools: {e}", exc_info=True)
            raise
    
    def _create_mcp_tool(self, spec: ToolSpec):
        """Create a FunctionTool from MCP spec with strict parameter validation"""
        
        # Store spec name and context in closure
        tool_name = spec.name
        agent_context = self.context
        
        # Build raw schema for the tool - be very explicit
        # Only expose parameters that LLM should provide
        if tool_name == "current_agent":
            # No parameters needed from LLM
            raw_schema = {
                "name": spec.name,
                "description": spec.description,
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False
                }
            }
        elif tool_name == "extract_orders":
            # Only user_message from LLM
            raw_schema = {
                "name": spec.name,
                "description": spec.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "user_message": {
                            "type": "string",
                            "description": "The user's message to extract order IDs from"
                        }
                    },
                    "required": ["user_message"],
                    "additionalProperties": False
                }
            }
        elif tool_name == "prefetch_orders":
            # Optional limit parameter
            raw_schema = {
                "name": spec.name,
                "description": spec.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of orders to fetch (1-20)",
                            "minimum": 1,
                            "maximum": 20,
                            "default": 10
                        }
                    },
                    "required": [],
                    "additionalProperties": False
                }
            }
        else:
            # Unknown tool - use original schema
            raw_schema = {
                "name": spec.name,
                "description": spec.description,
                "parameters": {"type": "object", "properties": {}, "required": []}
            }
        
        # Create the tool function with strict validation
        async def tool_func(raw_arguments: dict) -> str:
            """Execute MCP tool with strict parameter validation"""
            mcp_manager = get_mcp_manager()
            if not mcp_manager:
                return "MCP manager not available"
            
            try:
                # Validate and filter arguments based on tool
                validated_args = {}
                
                if tool_name == "current_agent":
                    # No arguments expected from LLM
                    if raw_arguments:
                        logger.warning(f"[MCP] Ignoring unexpected arguments for {tool_name}: {raw_arguments}")
                    
                elif tool_name == "extract_orders":
                    # Only accept user_message
                    if raw_arguments and 'user_message' in raw_arguments:
                        validated_args['user_message'] = str(raw_arguments['user_message'])
                    else:
                        logger.error(f"[MCP] Missing required 'user_message' for {tool_name}")
                        return "Error: user_message is required for extract_orders"
                    
                elif tool_name == "prefetch_orders":
                    # Optional limit parameter
                    if raw_arguments and 'limit' in raw_arguments:
                        try:
                            limit = int(raw_arguments['limit'])
                            # Validate range
                            if 1 <= limit <= 20:
                                validated_args['limit'] = limit
                            else:
                                logger.warning(f"[MCP] Limit {limit} out of range, using default")
                        except (ValueError, TypeError):
                            logger.warning(f"[MCP] Invalid limit value: {raw_arguments.get('limit')}")
                
                # Build final parameters with session_id
                mcp_params = {
                    'session_id': agent_context.session_key
                }
                mcp_params.update(validated_args)
                
                # Log the validated call
                logger.info(f"[MCP] Calling '{tool_name}' with validated params: {mcp_params}")
                if raw_arguments != validated_args:
                    logger.warning(f"[MCP] LLM args: {raw_arguments} → Validated: {validated_args}")
                
                # Execute the MCP tool
                result = await mcp_manager.call('routing', tool_name, mcp_params)
                
                # Apply context updates if present (side effect)
                if 'context_patch' in result:
                    self._apply_context_patch(result['context_patch'])
                
                # MCP Standard Format: Extract text from content array
                # According to MCP spec, tools return:
                # {"content": [{"type": "text", "text": "..."}], "isError": false}
                
                # Extract the text content
                content = result.get('content', [])
                if content and isinstance(content, list):
                    # Get first text content item
                    for item in content:
                        if isinstance(item, dict) and item.get('type') == 'text':
                            text = item.get('text', '')
                            if text:
                                logger.info(f"[MCP] Tool '{tool_name}' returned {len(text)} chars")
                                return text
                
                # Fallback if no text content found
                logger.warning(f"[MCP] Tool '{tool_name}' returned non-standard format")
                return "Tool executed successfully"
                
            except Exception as e:
                logger.error(f"Error executing MCP tool {tool_name}: {e}", exc_info=True)
                return f"Error calling {tool_name}: {str(e)}"
        
        # Use function_tool with raw_schema
        tool = function_tool(
            tool_func,
            raw_schema=raw_schema
        )
        
        return tool
    
    def _apply_context_patch(self, patch_data: dict):
        """Apply context updates from MCP server"""
        if not patch_data:
            return
        
        # Set operations
        if 'set' in patch_data:
            for key, value in patch_data['set'].items():
                setattr(self.context, key, value)
                logger.debug(f"Set context.{key}")
        
        # Add operations
        if 'add' in patch_data:
            for key, items in patch_data['add'].items():
                if key == "order_ids" and hasattr(self.context, 'add_order_id'):
                    for order_id in items:
                        self.context.add_order_id(order_id)
                    logger.debug(f"Added {len(items)} order IDs")
                elif hasattr(self.context, key):
                    current = getattr(self.context, key, [])
                    if isinstance(current, list):
                        current.extend(items)
                        setattr(self.context, key, current)
                        logger.debug(f"Added {len(items)} items to context.{key}")
        
        # Remove operations
        if 'remove' in patch_data:
            for key in patch_data['remove']:
                if hasattr(self.context, key):
                    delattr(self.context, key)
                    logger.debug(f"Removed context.{key}")
    
    def _get_instructions(self) -> str:
        """Get agent instructions with dynamic information"""
        current_date = datetime.now().strftime("%B %d, %Y")
        # Use full details if available, fall back to summary for compatibility
        order_context = getattr(self.context, 'orders_details', None) or getattr(self.context, 'orders_summary', "") or ""
        
        # Build specialist list from registry
        registry = get_registry()
        specialists = []
        allowed_ids = []
        for spec in registry.list_agents():
            if spec.id == "routing":
                continue
            meta = spec.routing or {}
            name = meta.get("name") if isinstance(meta, dict) else None
            description = meta.get("description") if isinstance(meta, dict) else None
            hints = meta.get("hints") if isinstance(meta, dict) else None
            specialists.append({
                "id": spec.id,
                "ui_type": spec.ui_type,
                "name": name or f"{spec.id.replace('_', ' ').title()} Specialist",
                "description": description or "",
                "hints": hints or [],
            })
            allowed_ids.append(spec.id)
        
        # Include tool information
        tool_info = []
        # For MCP tools, we stored the specs separately
        if self._tools_initialized and hasattr(self, '_tool_specs'):
            for spec in self._tool_specs:
                tool_info.append(f"- {spec.name}: {spec.description}")
        
        return self.render('routing', 'prompt.j2', {
            'current_date': current_date,
            'order_context': order_context,
            'specialists': specialists,
            'allowed_ids': allowed_ids,
            'available_tools': tool_info,
            'mcp_mode': True,
            'session_id': self.context.session_key
        })
    
    async def on_enter(self):
        """Called when routing agent takes control"""
        # Tools should already be initialized before session starts
        # Just verify they're ready
        if not self._tools_initialized:
            logger.warning("Tools not initialized in on_enter - this shouldn't happen")
        
        # Notify UI
        await self.notify_enter("routing", "Routing Agent")
        
        logger.info(f"Routing agent active with {len(self._mcp_tools)} MCP tools")
        
        # Introduction if needed
        if self.context.needs_introduction:
            self.context.needs_introduction = False
            intro = (
                "Thanks for getting back to me. I can help with tracking or any product issues. "
                "What would you like assistance with?"
            )
            self.reply(intro)
    
    @function_tool
    async def route_to_agent(
        self,
        context: RunContext,
        issue_type: str
    ) -> Tuple[object, str]:
        """
        Route to appropriate specialist
        
        This tool handles the actual agent switch - must remain in the agent
        because MCP servers cannot switch LiveKit agents
        """
        async with self.context.handoff_lock:
            logger.info(f"[HANDOFF] Acquired lock for routing to '{issue_type}' agent")
            
            registry = get_registry()
            
            # Canonicalize the requested type
            canonical = registry.map_ui_to_id(issue_type) or issue_type
            target_id = registry.resolve_routing_target(canonical) or canonical
            
            # Normalize tag loop synonym
            if target_id == "tag_loop":
                target_id = "seal_tag"
            
            # Default to order_tracking if unknown
            if not registry.get_by_id(target_id):
                logger.info(f"[HANDOFF] Unknown target '{target_id}', defaulting to order_tracking")
                target_id = "order_tracking"
            
            # Update context
            self.context.issue_type = target_id
            self.context.conversation_history.append(f"Routed to {target_id} agent")
            
            # Get or create customer context
            customer_context = context.userdata if context.userdata else self.context
            customer_context.issue_type = target_id
            self.context.copy_to(customer_context)
            customer_context.needs_introduction = True
            
            # Anti-bounce guard
            cooldown = int(registry.get_runtime_value("specialist_cooldown_sec", 45) or 45)
            blocked, msg = customer_context.should_block_transfer(
                target_id,
                min_cooldown_sec=cooldown,
                min_interval_sec=2.0,
            )
            if blocked and msg:
                logger.info("[HANDOFF] Blocked to prevent multiple transfers")
                return (self, msg)
            
            # Track handoff
            customer_context.record_agent_change(target_id)
            
            # Create specialist
            specialist = registry.create(target_id, customer_context, chat_ctx=self.chat_ctx)
            
            # Get appropriate message
            messages = {
                "order_tracking": "I can see you need help with your order delivery. Let me connect you with our delivery specialist who can give you the exact status.",
                "price_tag": "I understand there's an issue with the price tag. Let me connect you with our quality specialist who can help resolve this.",
                "seal_tag": "I understand your concern about product authenticity. Let me connect you with our specialist who handles these cases.",
                "escalation": "I understand this needs special attention. Let me connect you with a senior specialist who can help you better."
            }
            
            message = messages.get(target_id, "Let me connect you with the right specialist.")
            
            logger.info(f"[HANDOFF] *** HANDOFF COMPLETED to {target_id} specialist ***")
            return (specialist, message)


__all__ = ["RoutingAgent"]