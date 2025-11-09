"""
MCP Streamable HTTP Transport Client
Implements the 2025-03-26 MCP specification for Streamable HTTP
"""

import httpx
import json
import asyncio
import logging
from typing import AsyncIterator, Dict, Any, Optional, List
import uuid
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

from ..errors import MCPError, MCPErrorCode, CONNECTION_TIMEOUT, DEFAULT_TOOL_TIMEOUT
from ..schema import MCPMessage, StreamEvent

logger = logging.getLogger(__name__)


class MCPServerStreamableHTTP:
    """
    MCP Server client using Streamable HTTP transport (2025-03-26 spec)
    
    Key features:
    - Single unified endpoint (/mcp/v1/messages)
    - Session management via Mcp-Session-Id header
    - Content negotiation for streaming (SSE) vs non-streaming (JSON)
    - Automatic retry with exponential backoff
    - Connection pooling for performance
    """
    
    def __init__(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        session_timeout: int = 900,
        retry_attempts: int = 3,
        retry_delay: int = 1000
    ):
        self.url = url.rstrip('/')
        self.base_headers = headers or {}
        self.session_id: Optional[str] = None
        self.session_timeout = session_timeout
        self.retry_attempts = retry_attempts
        self.retry_delay = retry_delay
        
        # HTTP client with connection pooling for performance
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=CONNECTION_TIMEOUT,
                read=DEFAULT_TOOL_TIMEOUT,
                write=10.0,
                pool=5.0
            ),
            limits=httpx.Limits(
                max_keepalive_connections=5,
                max_connections=10
            ),
            http2=True  # Enable HTTP/2 for better performance
        )
        
        self._connected = False
        self._server_info = {}
    
    async def connect(self) -> None:
        """
        Initialize connection and obtain session ID
        
        Implements the MCP handshake:
        1. Send initialize request
        2. Receive session ID in response header
        3. Store session ID for all future requests
        """
        if self._connected:
            return
        
        logger.info(f"Connecting to MCP server at {self.url}")
        
        for attempt in range(self.retry_attempts):
            try:
                response = await self.client.post(
                    f"{self.url}/mcp/v1/messages",
                    json={
                        "jsonrpc": "2.0",
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "clientInfo": {
                                "name": "Myntra LiveKit Agent",
                                "version": "1.0.0"
                            }
                        },
                        "id": str(uuid.uuid4())
                    },
                    headers=self.base_headers
                )
                
                response.raise_for_status()
                
                # Extract session ID from response header
                self.session_id = response.headers.get('Mcp-Session-Id')
                if self.session_id:
                    logger.info(f"Obtained session ID: {self.session_id[:8]}...")
                    # Add to default headers for all future requests
                    self.base_headers['Mcp-Session-Id'] = self.session_id
                
                # Parse response
                data = response.json()
                if 'result' in data:
                    self._server_info = data['result']
                    server_name = self._server_info.get('serverInfo', {}).get('name', 'MCP Server')
                    logger.info(f"Connected to {server_name}")
                    logger.debug(f"Protocol version: {self._server_info.get('protocolVersion', 'unknown')}")
                
                self._connected = True
                return
                
            except httpx.HTTPStatusError as e:
                logger.warning(f"HTTP error on attempt {attempt + 1}: {e}")
                if e.response.status_code == 401:
                    raise MCPError(MCPErrorCode.UNAUTHORIZED, "Authentication failed")
                
            except (httpx.HTTPError, json.JSONDecodeError) as e:
                logger.warning(f"Connection attempt {attempt + 1} failed: {e}")
                
            if attempt < self.retry_attempts - 1:
                delay = self.retry_delay * (2 ** attempt) / 1000
                logger.info(f"Retrying in {delay}s...")
                await asyncio.sleep(delay)
            else:
                raise MCPError(
                    MCPErrorCode.UNAVAILABLE,
                    f"Failed to connect to MCP server after {self.retry_attempts} attempts"
                )
    
    async def list_tools(self) -> List[Dict[str, Any]]:
        """
        List available tools from the MCP server
        
        Returns:
            List of tool specifications with name, description, and inputSchema
        """
        if not self._connected:
            await self.connect()
        
        msg_id = str(uuid.uuid4())
        
        try:
            response = await self.client.post(
                f"{self.url}/mcp/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "method": "tools/list",
                    "params": {},
                    "id": msg_id
                },
                headers=self.base_headers,
                timeout=10.0  # Quick timeout for list operation
            )
            
            response.raise_for_status()
            data = response.json()
            
            if 'error' in data:
                raise MCPError(
                    MCPErrorCode.INTERNAL,
                    f"MCP error: {data['error'].get('message', 'Unknown error')}"
                )
            
            tools = data.get('result', {}).get('tools', [])
            logger.info(f"Retrieved {len(tools)} tools from MCP server")
            
            return tools
            
        except httpx.TimeoutException:
            raise MCPError(MCPErrorCode.TIMEOUT, "Timeout listing tools")
        except httpx.HTTPError as e:
            raise MCPError(MCPErrorCode.UNAVAILABLE, f"HTTP error: {e}")
    
    async def call_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Call a tool without streaming (standard JSON response)
        
        Args:
            tool_name: Name of the tool to execute
            arguments: Tool arguments
            
        Returns:
            Tool execution result
        """
        if not self._connected:
            await self.connect()
        
        msg_id = str(uuid.uuid4())
        
        try:
            response = await self.client.post(
                f"{self.url}/mcp/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {
                        "name": tool_name,
                        "arguments": arguments
                    },
                    "id": msg_id
                },
                headers=self.base_headers,
                timeout=DEFAULT_TOOL_TIMEOUT
            )
            
            response.raise_for_status()
            data = response.json()
            
            if 'error' in data:
                error_info = data['error']
                code = MCPErrorCode.INTERNAL
                if error_info.get('code') == -32602:
                    code = MCPErrorCode.INVALID_ARGS
                raise MCPError(code, error_info.get('message', 'Tool execution failed'))
            
            return data.get('result', {})
            
        except httpx.TimeoutException:
            raise MCPError(MCPErrorCode.TIMEOUT, f"Tool {tool_name} execution timeout")
        except httpx.HTTPError as e:
            raise MCPError(MCPErrorCode.UNAVAILABLE, f"HTTP error calling tool: {e}")
    
    async def call_tool_stream(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: Optional[str] = None
    ) -> AsyncIterator[Dict[str, Any]]:
        """
        Call a tool with streaming response using Server-Sent Events
        
        This is the key difference in Streamable HTTP:
        - Same endpoint as non-streaming
        - Content negotiation via Accept header
        - Server decides whether to stream based on tool capabilities
        
        Args:
            tool_name: Name of the tool to execute
            arguments: Tool arguments
            session_id: Optional session ID override
            
        Yields:
            Stream events (progress, info, result, etc.)
        """
        if not self._connected:
            await self.connect()
        
        # Add session_id to arguments if provided
        if session_id:
            arguments['session_id'] = session_id
        
        # Request with Accept header for streaming
        headers = {
            **self.base_headers,
            'Accept': 'text/event-stream'  # This triggers streaming response
        }
        
        msg_id = str(uuid.uuid4())
        logger.info(f"Streaming execution of {tool_name} (request: {msg_id[:8]}...)")
        
        try:
            # Use streaming request
            async with self.client.stream(
                'POST',
                f"{self.url}/mcp/v1/messages",
                json={
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {
                        "name": tool_name,
                        "arguments": arguments
                    },
                    "id": msg_id
                },
                headers=headers,
                timeout=httpx.Timeout(connect=10.0, read=120.0)  # Longer timeout for streaming
            ) as response:
                response.raise_for_status()
                
                # Parse SSE stream
                async for line in response.aiter_lines():
                    line = line.strip()
                    
                    if not line:
                        continue
                    
                    # Parse SSE format
                    if line.startswith('data: '):
                        try:
                            data = json.loads(line[6:])
                            # Add request ID if not present
                            if 'request_id' not in data:
                                data['request_id'] = msg_id
                            yield data
                        except json.JSONDecodeError as e:
                            logger.warning(f"Failed to parse SSE data: {e}")
                            
                    elif line.startswith('event: '):
                        event_type = line[7:].strip()
                        if event_type == 'done':
                            logger.debug(f"Stream completed for {tool_name}")
                            break
                        elif event_type == 'error':
                            logger.error(f"Stream error for {tool_name}")
                            break
                            
        except httpx.TimeoutException:
            logger.error(f"Stream timeout for {tool_name}")
            yield {
                'type': 'error',
                'error': 'Stream timeout',
                'request_id': msg_id
            }
        except Exception as e:
            logger.error(f"Stream error for {tool_name}: {e}")
            yield {
                'type': 'error',
                'error': str(e),
                'request_id': msg_id
            }
    
    async def disconnect(self):
        """Disconnect from MCP server and cleanup"""
        if self._connected:
            logger.info("Disconnecting from MCP server")
            self._connected = False
            self.session_id = None
            if 'Mcp-Session-Id' in self.base_headers:
                del self.base_headers['Mcp-Session-Id']
            
        await self.client.aclose()
    
    async def __aenter__(self):
        """Async context manager entry"""
        await self.connect()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit"""
        await self.disconnect()