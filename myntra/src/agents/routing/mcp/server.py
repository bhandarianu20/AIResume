#!/usr/bin/env python3
"""
Routing Agent MCP Server
Implements Streamable HTTP transport (2025-03-26 spec)

This server exposes all routing agent tools via MCP protocol,
supporting both streaming and non-streaming responses.
The server is STATELESS - all state is managed by the agent.
"""

import os
import sys
import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Optional, Dict, Any, List, AsyncIterator
from datetime import datetime

# Add parent directories to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))

# Load environment variables
from dotenv import load_dotenv
env_path = Path(__file__).parent.parent.parent.parent.parent / '.env'
if env_path.exists():
    load_dotenv(env_path)

from fastapi import FastAPI, Request, Response, Header, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

# Import existing business logic from mcp folder
from agents.routing.mcp.tools import (
    extract_order_ids,
    fetch_recent_orders,
    extract_order_information
)

# Import MCP components
from mcp.errors import (
    MCPError, MCPErrorCode,
    MAX_ORDERS_PER_FETCH, MAX_SUMMARY_LENGTH,
    validate_string_length, validate_payload_size
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Create FastAPI app
app = FastAPI(
    title="Routing Agent MCP Server",
    description="MCP server for Myntra routing agent tools",
    version="1.0.0"
)

# Add CORS middleware for browser-based clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure appropriately for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id", "Mcp-Request-Id"]
)

# Server is stateless - no session storage
# Context patches are returned for the agent to apply

# Server capabilities
SERVER_INFO = {
    "name": "Routing Agent MCP Server",
    "version": "1.0.0",
    "vendor": "Myntra Support System"
}

CAPABILITIES = {
    "tools": {
        "supported": True,
        "streaming": True
    },
    "resources": False,  # Not implemented yet
    "prompts": False,    # Not implemented yet
    "sessions": True
}

# Tool definitions
ROUTING_TOOLS = [
    {
        "name": "current_agent",
        "description": "Get the current agent's identity and capabilities",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Session identifier for context management"
                }
            },
            "required": ["session_id"],
            "additionalProperties": False
        }
    },
    {
        "name": "extract_orders",
        "description": "Extract order IDs from user message and update context",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Session identifier"
                },
                "user_message": {
                    "type": "string",
                    "description": "User's message containing potential order references",
                    "maxLength": 10000
                }
            },
            "required": ["session_id", "user_message"],
            "additionalProperties": False
        }
    },
    {
        "name": "prefetch_orders",
        "description": "Load recent customer orders and build a compact summary for reasoning",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Session identifier"
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of orders to fetch",
                    "default": 10,
                    "minimum": 1,
                    "maximum": MAX_ORDERS_PER_FETCH
                }
            },
            "required": ["session_id"],
            "additionalProperties": False
        }
    },
    
]


@app.on_event("startup")
async def startup():
    """Initialize server on startup"""
    logger.info("=" * 60)
    logger.info("Routing MCP Server Starting")
    logger.info(f"Protocol Version: 2025-03-26 (Streamable HTTP)")
    logger.info(f"Server: {SERVER_INFO['name']} v{SERVER_INFO['version']}")
    logger.info(f"Tools Available: {len(ROUTING_TOOLS)}")
    logger.info("Note: route_to_agent is handled by LiveKit agent, not MCP")
    for tool in ROUTING_TOOLS:
        logger.info(f"  - {tool['name']}: {tool['description'][:50]}...")
    logger.info("=" * 60)


@app.on_event("shutdown")
async def shutdown():
    """Cleanup on shutdown"""
    logger.info("Routing MCP Server shutting down")


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "server": SERVER_INFO,
        "protocol_version": "2025-03-26",
        "tools_count": len(ROUTING_TOOLS)
    }


@app.post("/mcp/v1/messages")
async def mcp_endpoint(
    request: Request,
    mcp_session_id: Optional[str] = Header(None, alias="Mcp-Session-Id"),
    mcp_request_id: Optional[str] = Header(None, alias="Mcp-Request-Id"),
    x_api_key: Optional[str] = Header(None, alias="X-Api-Key")
):
    """
    Main MCP endpoint implementing Streamable HTTP transport
    
    This single endpoint handles all MCP methods:
    - initialize: Establish session
    - tools/list: List available tools
    - tools/call: Execute a tool (streaming or non-streaming)
    
    Content negotiation:
    - Accept: application/json → Standard JSON response
    - Accept: text/event-stream → SSE streaming response
    """
    # Validate API key if configured
    expected_key = os.getenv("MCP_API_KEY")
    if expected_key and x_api_key != expected_key:
        return Response(
            content=json.dumps({
                "jsonrpc": "2.0",
                "error": {"code": -32001, "message": "Unauthorized"},
                "id": None
            }),
            status_code=401,
            media_type="application/json"
        )
    
    try:
        # Parse request
        message = await request.json()
        method = message.get("method")
        params = message.get("params", {})
        msg_id = message.get("id", str(uuid.uuid4()))
        
        # Use provided request ID or generate one
        request_id = mcp_request_id or msg_id
        
        logger.info(f"MCP Request: method={method}, session={mcp_session_id}, request={request_id[:8]}...")
        
        # Generate session ID if not provided
        if not mcp_session_id:
            mcp_session_id = str(uuid.uuid4())
            logger.info(f"Generated new session: {mcp_session_id[:8]}...")
        
        # Route to appropriate handler
        if method == "initialize":
            return handle_initialize(msg_id, mcp_session_id)
            
        elif method == "tools/list":
            return handle_list_tools(msg_id, mcp_session_id)
            
        elif method == "tools/call":
            # Check if client wants streaming
            accept_header = request.headers.get("Accept", "application/json")
            
            if "text/event-stream" in accept_header:
                # Streaming response
                logger.info(f"Streaming execution of {params.get('name')}")
                return StreamingResponse(
                    handle_tool_stream(params, mcp_session_id, msg_id),
                    media_type="text/event-stream",
                    headers={
                        "Mcp-Session-Id": mcp_session_id,
                        "Mcp-Request-Id": request_id,
                        "Cache-Control": "no-cache",
                        "X-Accel-Buffering": "no"  # Disable nginx buffering
                    }
                )
            else:
                # Non-streaming response
                logger.info(f"Non-streaming execution of {params.get('name')}")
                result = await handle_tool_call(params, mcp_session_id)
                return Response(
                    content=json.dumps({
                        "jsonrpc": "2.0",
                        "result": result,
                        "id": msg_id
                    }),
                    media_type="application/json",
                    headers={
                        "Mcp-Session-Id": mcp_session_id,
                        "Mcp-Request-Id": request_id
                    }
                )
        
        else:
            # Unknown method
            return Response(
                content=json.dumps({
                    "jsonrpc": "2.0",
                    "error": {
                        "code": -32601,
                        "message": f"Method not found: {method}"
                    },
                    "id": msg_id
                }),
                status_code=404,
                media_type="application/json"
            )
            
    except json.JSONDecodeError as e:
        logger.error(f"Invalid JSON: {e}")
        return Response(
            content=json.dumps({
                "jsonrpc": "2.0",
                "error": {
                    "code": -32700,
                    "message": "Parse error: Invalid JSON"
                },
                "id": None
            }),
            status_code=400,
            media_type="application/json"
        )
    except MCPError as e:
        logger.error(f"MCP error: {e}")
        return Response(
            content=json.dumps({
                "jsonrpc": "2.0",
                "error": e.to_jsonrpc_error(),
                "id": msg_id if 'msg_id' in locals() else None
            }),
            status_code=400,
            media_type="application/json"
        )
    except Exception as e:
        logger.error(f"Server error: {e}", exc_info=True)
        return Response(
            content=json.dumps({
                "jsonrpc": "2.0",
                "error": {
                    "code": -32603,
                    "message": f"Internal error: {str(e)}"
                },
                "id": msg_id if 'msg_id' in locals() else None
            }),
            status_code=500,
            media_type="application/json"
        )


def handle_initialize(msg_id: str, session_id: str) -> Response:
    """Handle initialization request"""
    # Server is stateless - just return capabilities
    return Response(
        content=json.dumps({
            "jsonrpc": "2.0",
            "result": {
                "protocolVersion": "2025-03-26",
                "serverInfo": SERVER_INFO,
                "capabilities": CAPABILITIES
            },
            "id": msg_id
        }),
        media_type="application/json",
        headers={"Mcp-Session-Id": session_id}
    )


def handle_list_tools(msg_id: str, session_id: str) -> Response:
    """Handle tools/list request"""
    return Response(
        content=json.dumps({
            "jsonrpc": "2.0",
            "result": {
                "tools": ROUTING_TOOLS
            },
            "id": msg_id
        }),
        media_type="application/json",
        headers={"Mcp-Session-Id": session_id}
    )


async def handle_tool_stream(
    params: Dict[str, Any],
    session_id: str,
    msg_id: str
) -> AsyncIterator[str]:
    """
    Handle streaming tool execution
    
    Yields Server-Sent Events (SSE) with progress updates
    """
    tool_name = params.get("name")
    arguments = params.get("arguments", {})
    
    # Start event with request ID for correlation
    yield f"data: {json.dumps({'type': 'start', 'tool': tool_name, 'request_id': msg_id, 'timestamp': datetime.now().isoformat()})}\n\n"
    
    try:
        # Route to appropriate tool handler
        if tool_name == "prefetch_orders":
            async for event in stream_prefetch_orders(arguments, session_id):
                event['request_id'] = msg_id  # Add request ID to all events
                yield f"data: {json.dumps(event)}\n\n"
                
        elif tool_name == "extract_orders":
            async for event in stream_extract_orders(arguments, session_id):
                event['request_id'] = msg_id
                yield f"data: {json.dumps(event)}\n\n"
        
                
        elif tool_name == "current_agent":
            # Non-streaming tool, return result directly
            result = get_current_agent_info(arguments, session_id)
            yield f"data: {json.dumps({'type': 'result', 'data': result, 'request_id': msg_id})}\n\n"
            
        else:
            yield f"data: {json.dumps({'type': 'error', 'error': f'Unknown tool: {tool_name}', 'request_id': msg_id})}\n\n"
            
    except asyncio.CancelledError:
        logger.info(f"Stream cancelled for {tool_name}")
        yield f"data: {json.dumps({'type': 'cancelled', 'tool': tool_name, 'request_id': msg_id})}\n\n"
        raise
    except ConnectionError:
        logger.info(f"Client disconnected during {tool_name}")
        # Don't yield anything, connection is gone
        return
    except Exception as e:
        logger.error(f"Stream error for {tool_name}: {e}", exc_info=True)
        yield f"data: {json.dumps({'type': 'error', 'error': str(e), 'request_id': msg_id})}\n\n"
    
    # Done event
    yield f"event: done\ndata: {json.dumps({'type': 'done', 'request_id': msg_id})}\n\n"


async def stream_prefetch_orders(
    arguments: Dict[str, Any],
    session_id: str
) -> AsyncIterator[Dict[str, Any]]:
    """
    Stream progress for order fetching
    
    Demonstrates progressive loading with detailed progress events
    """
    limit = arguments.get("limit", 10)
    
    # Validate limit
    if limit > MAX_ORDERS_PER_FETCH:
        limit = MAX_ORDERS_PER_FETCH
        yield {
            "type": "warning",
            "message": f"Limit capped to {MAX_ORDERS_PER_FETCH}"
        }
    
    # Progress: Initialization
    yield {
        "type": "progress",
        "step": "init",
        "progress": 0.1,
        "message": "Initializing order fetch"
    }
    await asyncio.sleep(0.05)  # Small delay for smooth streaming
    
    # Progress: Fetching
    yield {
        "type": "progress",
        "step": "fetch",
        "progress": 0.3,
        "message": "Fetching customer orders from database"
    }
    
    # Actually fetch orders
    try:
        orders_data = await fetch_recent_orders(limit=limit)
        orders = orders_data.get("orders", {})
        details = orders_data.get("details", "")
        summary = orders_data.get("summary", "")
    except Exception as e:
        logger.error(f"Failed to fetch orders: {e}")
        orders = {}
        details = "Failed to fetch orders"
        summary = ""
    
    yield {
        "type": "progress",
        "step": "process",
        "progress": 0.5,
        "message": f"Processing {len(orders)} orders"
    }
    
    # Process orders for progress display
    processed = 0
    for order_id in list(orders.keys())[:limit]:
        processed += 1
        progress = 0.5 + (0.4 * (processed / min(len(orders), limit)))
        
        # Progress update
        yield {
            "type": "progress",
            "step": f"order_{processed}",
            "progress": progress,
            "message": f"Processing order {order_id}"
        }
        
        # Small delay to show progress
        await asyncio.sleep(0.02)
    
    # Prepare compact summary for model grounding; keep full details in context only
    
    # Enforce reasonable summary length
    if summary and len(summary) > MAX_SUMMARY_LENGTH:
        summary = summary[: MAX_SUMMARY_LENGTH - 3] + "..."

    # MCP Standard: Return content array with compact summary (not full details)
    yield {
        "type": "result",
        "data": {
            "content": [
                {
                    "type": "text",
                    "text": summary  # Compact summary for LLM grounding
                }
            ],
            "isError": False,
            # Optional: Include context patch for agent state management
            "context_patch": {
                "set": {
                    "all_orders": orders,
                    "orders_details": details,   # Store full details for internal use
                    "orders_summary": summary,   # Store compact summary for prompts
                    "orders_fetched_at": datetime.now().isoformat()
                }
            }
        }
    }


async def stream_extract_orders(
    arguments: Dict[str, Any],
    session_id: str
) -> AsyncIterator[Dict[str, Any]]:
    """
    Stream progress for order extraction with pattern matching
    """
    user_message = arguments.get("user_message", "")
    
    # Validate message length
    try:
        validate_string_length(user_message, "user_message", 10000)
    except MCPError as e:
        yield {
            "type": "error",
            "error": str(e)
        }
        return
    
    # Pattern matching phases
    patterns = [
        ("MYN", "Checking for MYN-prefixed orders", r"MYN\d+"),
        ("ORD", "Checking for ORD-prefixed orders", r"ORD\d+"),
        ("#", "Checking for hash-tagged orders", r"#\d+"),
        ("numeric", "Checking for numeric order IDs", r"\b\d{8,}\b")
    ]
    
    found_orders = []
    
    for idx, (pattern_name, message, regex) in enumerate(patterns):
        progress = (idx + 1) / len(patterns) * 0.8
        
        yield {
            "type": "progress",
            "pattern": pattern_name,
            "progress": progress,
            "message": message
        }
        
        # Simulate pattern matching delay
        await asyncio.sleep(0.05)
        
        # Extract orders for this pattern
        import re
        matches = re.findall(regex, user_message, re.IGNORECASE)
        if matches:
            found_orders.extend(matches)
            yield {
                "type": "info",
                "message": f"Found {len(matches)} matches for pattern {pattern_name}",
                "matches": matches
            }
    
    # Deduplicate orders
    unique_orders = list(set(found_orders))
    
    # Get additional context
    try:
        context_info = await extract_order_information(user_message)
    except Exception as e:
        context_info = ""
        logger.error(f"Failed to extract context: {e}")
    
    # Server is stateless - just return results with context patch
    
    # MCP Standard: Return content array with text
    if unique_orders:
        text = f"Found order IDs: {', '.join(unique_orders)}"
        if context_info:
            text += f"\n{context_info}"
    else:
        text = "No order IDs found in the message"
    
    yield {
        "type": "result",
        "data": {
            "content": [
                {
                    "type": "text",
                    "text": text
                }
            ],
            "isError": False,
            # Optional: Include context patch for agent state management
            "context_patch": {
                "add": {
                    "order_ids": unique_orders
                }
            } if unique_orders else None
        }
    }





def get_current_agent_info(arguments: Dict[str, Any], session_id: str) -> Dict[str, Any]:
    """Get current agent information (non-streaming)"""
    capabilities = [
        "Order tracking and delivery inquiries",
        "Price tag and labeling issues", 
        "Product authenticity and seal concerns",
        "General customer support and escalations"
    ]
    
    text = "I'm the Routing Agent. I help direct you to the right specialist for:\n"
    text += "\n".join(f"- {cap}" for cap in capabilities)
    
    # MCP Standard: Return content array with text
    return {
        "content": [
            {
                "type": "text",
                "text": text
            }
        ],
        "isError": False
    }


async def handle_tool_call(
    params: Dict[str, Any],
    session_id: str
) -> Dict[str, Any]:
    """
    Handle non-streaming tool calls
    
    For tools that support streaming, this collects all events
    and returns the final result.
    """
    tool_name = params.get("name")
    arguments = params.get("arguments", {})
    
    logger.info(f"Executing {tool_name} for session {session_id}")
    
    # Route to appropriate handler
    if tool_name == "current_agent":
        return get_current_agent_info(arguments, session_id)
    
    # For streaming tools, collect final result
    elif tool_name == "prefetch_orders":
        async for event in stream_prefetch_orders(arguments, session_id):
            if event.get("type") == "result":
                return event["data"]
        return {"ok": False, "error": "No result from stream"}
    
    elif tool_name == "extract_orders":
        async for event in stream_extract_orders(arguments, session_id):
            if event.get("type") == "result":
                return event["data"]
        return {"ok": False, "error": "No result from stream"}

    elif tool_name == "match_orders_by_text":
        async for event in stream_match_orders(arguments, session_id):
            if event.get("type") == "result":
                return event["data"]
        return {"ok": False, "error": "No result from stream"}
    
    else:
        return {
            "ok": False,
            "error": f"Unknown tool: {tool_name}"
        }


if __name__ == "__main__":
    # Configuration from environment
    host = os.getenv("MCP_ROUTING_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_ROUTING_PORT", "8791"))
    reload = os.getenv("MCP_RELOAD", "false").lower() == "true"
    
    logger.info(f"Starting server on {host}:{port}")
    logger.info(f"Reload: {reload}")
    
    # Run server
    uvicorn.run(
        "src.agents.routing.mcp.server:app" if reload else app,
        host=host,
        port=port,
        reload=reload,
        log_level="info",
        access_log=True
    )
