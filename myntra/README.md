# Myntra Multi‑Agent Support System with MCP

## Overview

AI‑powered, voice‑first customer support with multiple specialist agents orchestrated by a Routing agent. Built on LiveKit 1.2.3 (voice, session), Azure (STT/TTS/LLM), and integrated with MCP (Model Context Protocol) for dynamic tool discovery. The system uses Streamable HTTP transport following the 2025-03-26 MCP specification.

- Dynamic tool discovery via MCP servers
- Agent registry and routing hints in `myntra/config/agents.yaml`
- MCP server configuration in `myntra/config/mcp.yaml`
- LLM‑driven routing using YAML hints
- Each agent defines a Jinja prompt with dynamically discovered tools

## Architecture

```
[Web Client] <--WebSocket--> [Bridge Server] <--WebRTC--> [LiveKit]
                                                    |
                                               [Supervisor]
                                                    |
                                            [Routing Agent]
                                                    |
                                             [MCP Manager]
                                                    |
                                            [MCP Server(s)]
                                                    |
                      +--------------------------+--------------------------+
                      |                          |                          |
               [Order Tracking]           [Price Tag]                 [Seal Tag]
                                                                     (Tag Loop)
                                                \
                                                 [Human Escalation]
```

## MCP Integration

The system uses MCP (Model Context Protocol) for tool management:

- **MCP Manager** (`src/mcp/manager.py`): Central orchestrator for MCP servers
- **Streamable HTTP Transport** (`src/mcp/transports/streamable_http.py`): Implements 2025-03-26 spec with SSE streaming
- **MCP Servers**: FastAPI servers exposing tools via MCP protocol
  - Currently active: Routing MCP Server on port 8791
  - Planned: Order Tracking, Price Tag, Seal Tag servers

## Agents

- **Routing**: Greets, understands intent, discovers tools from MCP server, prefetches orders, and routes
- **Order Tracking**: Delivery status and timelines (EPD/ESD/CPD/APD), attempts, escalation
- **Price Tag**: Missing/damaged price tag flow, task lifecycle, return guidance
- **Seal Tag (Tag Loop)**: Authenticity concerns, product integrity checks, priority remediation
- **Human**: Senior specialist tools (refund/replacement/compensation/escalation)

## Key Features

- **MCP-Driven Tools**: Tools are discovered dynamically from MCP servers at runtime
- **Stateless MCP Servers**: Servers return context patches for agents to apply
- **Session Management**: Via Mcp-Session-Id headers in Streamable HTTP
- **Content Negotiation**: SSE for streaming, JSON for non-streaming responses
- **Config‑driven**: Agents, routing hints, and runtime defaults in YAML
- **LLM Routing**: Routing lists specialists with hints; calls `route_to_agent(issue_type=<id>)`
- **Templates**: One Jinja prompt per agent with dynamic tool injection
- **Context Preservation**: `CustomerContext` holds orders, history, and transfer guard state
- **Guardrails**: Anti‑bounce specialist cooldowns + serialized handoffs
- **Backchannel**: Hinglish/English backchannel detection with TTS‑aware confirmation
- **Concurrency‑Safe**: Per‑session ContextVar for tool state

## Installation

### Prerequisites

1. Python 3.9+
2. Azure:
   - Speech Services (STT/TTS)
   - Azure OpenAI (LLM)
3. LiveKit server
4. MCP server(s) running

### Setup

1. Install dependencies:
```bash
pip install -r requirements.txt
```

2. Configure env in `.env`:
```env
# Azure Speech Services
AZURE_SPEECH_KEY=your-speech-key
AZURE_SPEECH_REGION=your-region

# Azure OpenAI
AZURE_OPENAI_ENDPOINT=https://your-resource.openai.azure.com/
AZURE_OPENAI_KEY=your-key
AZURE_OPENAI_DEPLOYMENT=gpt-4o

# LiveKit
LIVEKIT_URL=ws://localhost:7880
LIVEKIT_API_KEY=your-key
LIVEKIT_API_SECRET=your-secret

# MCP Configuration
MCP_ENABLED=true
MCP_API_KEY=optional-api-key
MCP_ROUTING_HOST=127.0.0.1
MCP_ROUTING_PORT=8791

# OpenAI Realtime (optional; enables end-to-end ASR+LLM+TTS)
# Toggle here (no YAML needed):
USE_OPENAI_REALTIME=true
RT_OPENAI_API_KEY=sk-...
# Optional overrides
# RT_OPENAI_REALTIME_MODEL=gpt-realtime
# RT_OPENAI_VOICE=alloy
# Force STT transcript language to avoid auto-switch (e.g., Urdu)
# ISO 639-1 code like 'hi', 'en', 'bn'
# RT_INPUT_TRANSCRIPTION_LANGUAGE=hi

# Optional order DB override
# ORDER_DB_PATH=/absolute/path/to/user_orders.json
```

3. Start MCP Server:
```bash
# From myntra/src/agents/routing/mcp/
python server.py
```

4. Run the main system:
```bash
# From repo root
./docker/deploy-docker.sh up

# Open client
open http://localhost:8080/myntra/index.html
```

## MCP Standard Format

All MCP tools follow the official specification (2025-06-18) and must return results in the following JSON structure:

```json
{
  "content": [
    {
      "type": "text",
      "text": "Your tool's output text here"
    }
  ],
  "isError": false
}
```

### Required Fields

- **`content`** (required): Array of content items
  - Each item must have:
    - `type`: Content type (e.g., "text", "image", "audio")
    - `text`: The actual content (for text type)
  
- **`isError`** (required): Boolean indicating if the tool execution failed
  - `false` for successful execution
  - `true` for errors

### Optional Fields

- **`structuredContent`**: Machine-readable structured data (optional)
- **`context_patch`**: State updates for the agent (optional, internal use)

### Integration with LiveKit Agents

The LiveKit agent automatically:
1. Extracts the text from the `content` array
2. Passes it directly to the LLM
3. Applies any `context_patch` updates (if present)

### Best Practices

1. **Return Full Details**: Include complete information (order IDs, dates, amounts, items)
2. **Be Descriptive**: The text should contain all context the LLM needs
3. **No Parsing Required**: The text should be ready for LLM consumption
4. **Follow the Standard**: Always use the `content` array format

References:
- [MCP Specification](https://modelcontextprotocol.io/specification/2025-06-18)
- Protocol uses JSON-RPC 2.0 as the underlying message standard

## MCP Server

The routing MCP server exposes tools via Streamable HTTP:

### Starting the Server
```bash
cd myntra/src/agents/routing/mcp
python server.py
```

### Available Tools
- `current_agent`: Get current agent identity
- `extract_orders`: Extract order IDs from user messages
- `prefetch_orders`: Load recent customer orders
- `route_to_agent`: Determine routing to specialists

### Health Check
```bash
curl http://localhost:8791/health
```

## Usage

1. Start MCP server(s) and services
2. Open the client and click Connect
3. Start Call to begin interaction

### Switch between Realtime and Classic STT/LLM/TTS
- Toggle in `.env` only (no YAML):
  - `USE_OPENAI_REALTIME=true` → OpenAI Realtime (ASR+LLM+TTS) using `RT_OPENAI_API_KEY`.
  - `USE_OPENAI_REALTIME=false` → Classic Azure stack (AZURE_* vars required).
  - To force transcript script/language, set `RT_INPUT_TRANSCRIPTION_LANGUAGE=hi` (prevents Urdu autoswitch).
4. Routing agent discovers tools from MCP server
5. Speak naturally; routing will handle transfers

### Direct WebRTC (optional)

- Alternative client connects directly to LiveKit
- Access at: `http://localhost:8080/myntra/index_webrtc.html`
- Token server at: `http://127.0.0.1:8787/token`

## Project Structure

```
myntra/
├─ client/
│  ├─ index.html                    # WebSocket bridge client
│  └─ index_webrtc.html            # Direct WebRTC client
├─ config/
│  ├─ agents.yaml                  # Agent registry configuration
│  └─ mcp.yaml                     # MCP server configuration
├─ src/
│  ├─ myntra_multi_agent_fixed.py # Supervisor with MCP integration
│  ├─ mcp/                         # MCP implementation
│  │  ├─ manager.py                # MCP manager (tool discovery)
│  │  ├─ schema.py                 # MCP data structures
│  │  ├─ errors.py                 # Error handling
│  │  └─ transports/
│  │     └─ streamable_http.py    # Streamable HTTP transport
│  ├─ core/
│  │  ├─ agent_registry.py        # Agent registry loader
│  │  └─ template_loader.py       # Jinja rendering
│  ├─ data/
│  │  ├─ context.py                # CustomerContext
│  │  └─ user_orders.json         # Sample orders
│  └─ agents/
│     ├─ routing/
│     │  ├─ agent.py               # Unified RoutingAgent with MCP
│     │  ├─ templates/prompt.j2    # Routing prompt
│     │  └─ mcp/
│     │     ├─ server.py           # MCP server (FastAPI)
│     │     └─ tools.py            # Tool implementations
│     ├─ order_tracking/
│     ├─ price_tag/
│     ├─ seal_tag/
│     └─ human/
```

## How It Works

1. **Tool Discovery**: Routing agent discovers tools from MCP server at startup
2. **Dynamic Tools**: MCP manager creates context-aware FunctionTools
3. **Context Patches**: MCP servers return patches that agents apply to context
4. **Prefetch**: First tool call loads orders and updates context
5. **LLM Routing**: Agent evaluates intent and calls appropriate tools
6. **Handoffs**: Seamless context transfer between specialists

## Development

### Adding New MCP Tools

1. Update tool definitions in `mcp/server.py`
2. Implement handlers in server streaming functions
3. Tools are automatically discovered by agents

### Adding New Agents

1. Create agent structure in `agents/<name>/`
2. Register in `config/agents.yaml`
3. Optionally create MCP server for agent-specific tools

### MCP Configuration

Edit `myntra/config/mcp.yaml`:
- Configure server endpoints
- Enable/disable servers
- Set timeouts and retry policies

## Troubleshooting

- **MCP Connection**: Check server is running on configured port
- **Tool Discovery**: Verify MCP manager initialization in logs
- **Context Updates**: Look for "Set context.*" debug messages
- **Streaming**: Check Accept header for SSE support

## Logs

- `logs/myntra_multi_agent.log` – Main system with MCP integration
- MCP server logs appear in terminal where server runs
- Look for "Successfully registered X MCP tools" on startup
