"""
MCP Manager
Central manager for MCP servers with tool discovery and execution
"""

import asyncio
import logging
import yaml
import os
from typing import Dict, List, Optional, Any, AsyncIterator
from pathlib import Path
import httpx
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

from .schema import ToolSpec, MCPServerConfig, ContextPatch, StreamEvent
from .transports.streamable_http import MCPServerStreamableHTTP
from .errors import MCPError, MCPErrorCode

logger = logging.getLogger(__name__)

# Global manager instance
_mcp_manager: Optional['MCPManager'] = None


def get_mcp_manager() -> Optional['MCPManager']:
    """Get global MCP manager instance"""
    return _mcp_manager


def set_mcp_manager(manager: 'MCPManager') -> None:
    """Set global MCP manager instance"""
    global _mcp_manager
    _mcp_manager = manager


class MCPManager:
    """
    Central manager for MCP servers with Streamable HTTP support
    
    Key responsibilities:
    - Initialize and manage MCP server connections
    - Discover tool specifications from servers
    - Forward tool execution requests to servers
    - Cache tool specs for performance
    
    Note: This manager returns ToolSpecs, NOT FunctionTools.
    The agent is responsible for building FunctionTools with context access.
    """
    
    def __init__(self):
        self.servers: Dict[str, Any] = {}  # agent_id -> server instance
        self.spec_cache: Dict[str, List[ToolSpec]] = {}  # Cache tool specs
        self.config: Dict[str, Any] = {}
        self._initialized = False
        
    async def initialize(self, config_path: str = "myntra/config/mcp.yaml"):
        """
        Load configuration and initialize MCP servers
        
        Args:
            config_path: Path to YAML configuration file
        """
        if self._initialized:
            logger.warning("MCP Manager already initialized")
            return
            
        logger.info(f"Initializing MCP Manager from {config_path}")
        
        # Find config file
        config_file = None
        candidates = [
            Path(config_path),
            Path.cwd() / config_path,
            Path(__file__).parent.parent.parent / config_path,
        ]
        
        for candidate in candidates:
            if candidate.exists():
                config_file = candidate
                break
        
        if not config_file:
            logger.error(f"MCP config file not found: {config_path}")
            raise FileNotFoundError(f"MCP config not found: {config_path}")
        
        # Load configuration
        with open(config_file, 'r') as f:
            self.config = yaml.safe_load(f)
        
        # Process environment variables in config
        self._process_env_vars(self.config)
        
        # Initialize servers
        for server_config in self.config.get('servers', []):
            if not server_config.get('enabled', True):
                logger.info(f"Skipping disabled server: {server_config['id']}")
                continue
                
            try:
                config = MCPServerConfig.from_dict(server_config)
                server = await self._create_server(config)
                self.servers[config.agent_id] = server
                logger.info(f"Initialized MCP server for {config.agent_id}")
            except Exception as e:
                logger.error(f"Failed to initialize server {server_config['id']}: {e}")
                # Continue with other servers
        
        self._initialized = True
        logger.info(f"MCP Manager initialized with {len(self.servers)} active servers")
    
    def _process_env_vars(self, config: Any):
        """Recursively process environment variables in config"""
        if isinstance(config, dict):
            for key, value in config.items():
                if isinstance(value, str) and value.startswith('${') and value.endswith('}'):
                    env_var = value[2:-1]
                    default = None
                    if ':' in env_var:
                        env_var, default = env_var.split(':', 1)
                    config[key] = os.getenv(env_var, default or '')
                else:
                    self._process_env_vars(value)
        elif isinstance(config, list):
            for item in config:
                self._process_env_vars(item)
    
    async def _create_server(self, config: MCPServerConfig) -> Any:
        """
        Create appropriate server instance based on transport
        
        Args:
            config: Server configuration
            
        Returns:
            Server instance
        """
        if config.transport in ["streamable_http", "STREAMABLE_HTTP"]:
            server = MCPServerStreamableHTTP(
                url=config.url,
                headers=config.headers or {},
                session_timeout=config.session_timeout,
                retry_attempts=config.retry_attempts,
                retry_delay=config.retry_delay
            )
            await server.connect()
            return server
            
        elif config.transport in ["stdio", "STDIO"]:
            # Import only if needed
            try:
                from .transports.stdio import MCPServerStdio
                server = MCPServerStdio(
                    command=config.command,
                    env=config.headers or {}
                )
                await server.connect()
                return server
            except ImportError:
                logger.error("Stdio transport not implemented yet")
                raise NotImplementedError("Stdio transport not implemented")
            
        else:
            raise ValueError(f"Unsupported transport: {config.transport}")
    
    async def get_tool_specs(self, agent_id: str) -> List[ToolSpec]:
        """
        Get tool specifications from MCP server
        
        Returns specifications only - the agent will build FunctionTools
        with access to its own context
        
        Args:
            agent_id: Agent identifier (e.g., 'routing')
            
        Returns:
            List of ToolSpec objects (not FunctionTools)
        """
        # Check spec cache first
        cache_key = f"specs_{agent_id}"
        if cache_key in self.spec_cache:
            logger.debug(f"Returning {len(self.spec_cache[cache_key])} cached specs for {agent_id}")
            return self.spec_cache[cache_key]
        
        server = self.servers.get(agent_id)
        if not server:
            logger.warning(f"No MCP server configured for agent: {agent_id}")
            return []
        
        try:
            # List tools from server
            mcp_tools = await server.list_tools()
            logger.info(f"Discovered {len(mcp_tools)} tools from {agent_id} MCP server")
            
            # Convert to ToolSpecs (not FunctionTools)
            tool_specs = []
            for tool in mcp_tools:
                spec = ToolSpec(
                    name=tool['name'],
                    description=tool.get('description', ''),
                    parameters=tool.get('inputSchema', {})
                )
                tool_specs.append(spec)
                logger.debug(f"  - Discovered spec: {spec.name}")
            
            # Cache the specs with TTL
            self.spec_cache[cache_key] = tool_specs
            
            # Schedule cache invalidation
            if self.config.get('settings', {}).get('tool_cache_ttl'):
                ttl = self.config['settings']['tool_cache_ttl']
                asyncio.create_task(self._invalidate_cache_after(cache_key, ttl))
            
            return tool_specs
            
        except Exception as e:
            logger.error(f"Failed to discover tools for {agent_id}: {e}", exc_info=True)
            return []
    
    async def _invalidate_cache_after(self, cache_key: str, ttl: int):
        """Invalidate cache entry after TTL"""
        await asyncio.sleep(ttl)
        if cache_key in self.spec_cache:
            del self.spec_cache[cache_key]
            logger.debug(f"Invalidated cache for {cache_key}")
    
    async def call(
        self,
        agent_id: str,
        tool_name: str,
        arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Execute a tool and return result (non-streaming)
        
        Args:
            agent_id: Agent identifier
            tool_name: Name of tool to execute
            arguments: Tool arguments
            
        Returns:
            Tool execution result with optional context_patch
        """
        server = self.servers.get(agent_id)
        if not server:
            raise MCPError(
                MCPErrorCode.NOT_FOUND,
                f"No MCP server for agent: {agent_id}"
            )
        
        try:
            # Execute tool
            result = await server.call_tool(tool_name, arguments)
            
            # Return result with context_patch for agent to apply
            return result
            
        except MCPError:
            raise
        except Exception as e:
            logger.error(f"Error calling {tool_name}: {e}", exc_info=True)
            raise MCPError(
                MCPErrorCode.INTERNAL,
                f"Tool execution failed: {str(e)}"
            )
    
    async def call_stream(
        self,
        agent_id: str,
        tool_name: str,
        arguments: Dict[str, Any]
    ) -> AsyncIterator[Dict[str, Any]]:
        """
        Execute a tool with streaming response
        
        Args:
            agent_id: Agent identifier
            tool_name: Name of tool to execute
            arguments: Tool arguments
            
        Yields:
            Stream events from tool execution
        """
        server = self.servers.get(agent_id)
        if not server:
            raise MCPError(
                MCPErrorCode.NOT_FOUND,
                f"No MCP server for agent: {agent_id}"
            )
        
        if not hasattr(server, 'call_tool_stream'):
            # Fallback to non-streaming
            logger.warning(f"Server {agent_id} doesn't support streaming, using non-streaming call")
            result = await self.call(agent_id, tool_name, arguments)
            yield {'type': 'result', 'data': result}
            return
        
        try:
            # Stream execution
            session_id = arguments.get('session_id')
            
            async for event in server.call_tool_stream(tool_name, arguments, session_id):
                # Forward events to agent
                # Agent will handle context patches
                yield event
                
        except MCPError:
            raise
        except Exception as e:
            logger.error(f"Stream error for {tool_name}: {e}", exc_info=True)
            yield {
                'type': 'error',
                'error': str(e)
            }
    
    async def shutdown(self):
        """Shutdown all MCP servers gracefully"""
        logger.info("Shutting down MCP Manager")
        
        for agent_id, server in self.servers.items():
            try:
                if hasattr(server, 'disconnect'):
                    await server.disconnect()
                logger.info(f"Disconnected {agent_id} MCP server")
            except Exception as e:
                logger.error(f"Error disconnecting {agent_id}: {e}")
        
        self.servers.clear()
        self.spec_cache.clear()
        self._initialized = False
        
        # Clear global instance
        global _mcp_manager
        if _mcp_manager is self:
            _mcp_manager = None
    
    async def __aenter__(self):
        """Async context manager entry"""
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit"""
        await self.shutdown()