"""
MCP Schema Definitions
Core data structures for Model Context Protocol
"""

from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List, Callable, Awaitable
from enum import Enum
import json


class MCPTransport(Enum):
    """Supported MCP transports"""
    STREAMABLE_HTTP = "streamable_http"
    STDIO = "stdio"
    WEBSOCKET = "websocket"  # Future


@dataclass
class ToolSpec:
    """
    Provider-agnostic tool specification
    This is what MCP servers return - just the specification
    """
    name: str
    description: str
    parameters: Dict[str, Any]  # JSON Schema
    
    def to_openai_format(self) -> Dict[str, Any]:
        """Convert to OpenAI function format"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters
            }
        }
    
    def to_anthropic_format(self) -> Dict[str, Any]:
        """Convert to Anthropic tool format"""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.parameters
        }
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization"""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.parameters
        }


@dataclass
class ContextPatch:
    """
    Context mutation specification
    Supports three operations: set, add, remove
    """
    set: Optional[Dict[str, Any]] = field(default_factory=dict)
    add: Optional[Dict[str, List[Any]]] = field(default_factory=dict)
    remove: Optional[List[str]] = field(default_factory=list)
    
    def apply_to(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Apply patch operations to context dictionary"""
        # Set operations (replace values)
        if self.set:
            for key, value in self.set.items():
                context[key] = value
        
        # Add operations (append to lists)
        if self.add:
            for key, items in self.add.items():
                if key not in context:
                    context[key] = []
                if isinstance(context[key], list):
                    context[key].extend(items)
        
        # Remove operations (delete keys)
        if self.remove:
            for key in self.remove:
                context.pop(key, None)
        
        return context
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ContextPatch':
        """Create from dictionary"""
        return cls(
            set=data.get('set', {}),
            add=data.get('add', {}),
            remove=data.get('remove', [])
        )
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization"""
        result = {}
        if self.set:
            result['set'] = self.set
        if self.add:
            result['add'] = self.add
        if self.remove:
            result['remove'] = self.remove
        return result


@dataclass
class StreamEvent:
    """Streaming event from MCP server"""
    type: str  # 'start', 'progress', 'info', 'result', 'error', 'done'
    data: Optional[Any] = None
    tool: Optional[str] = None
    progress: Optional[float] = None
    message: Optional[str] = None
    step: Optional[str] = None
    request_id: Optional[str] = None
    
    def to_sse(self) -> str:
        """Convert to SSE format for streaming"""
        event_dict = {
            'type': self.type,
            'request_id': self.request_id
        }
        
        if self.data is not None:
            event_dict['data'] = self.data
        if self.tool:
            event_dict['tool'] = self.tool
        if self.progress is not None:
            event_dict['progress'] = self.progress
        if self.message:
            event_dict['message'] = self.message
        if self.step:
            event_dict['step'] = self.step
            
        return f"data: {json.dumps(event_dict)}\n\n"
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'StreamEvent':
        """Create from dictionary"""
        return cls(
            type=data.get('type', 'info'),
            data=data.get('data'),
            tool=data.get('tool'),
            progress=data.get('progress'),
            message=data.get('message'),
            step=data.get('step'),
            request_id=data.get('request_id')
        )


@dataclass
class MCPMessage:
    """Standard MCP message format (JSON-RPC 2.0)"""
    jsonrpc: str = "2.0"
    method: Optional[str] = None
    params: Optional[Dict[str, Any]] = None
    result: Optional[Any] = None
    error: Optional[Dict[str, Any]] = None
    id: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization"""
        msg = {"jsonrpc": self.jsonrpc}
        
        if self.method:
            msg["method"] = self.method
        if self.params is not None:
            msg["params"] = self.params
        if self.result is not None:
            msg["result"] = self.result
        if self.error is not None:
            msg["error"] = self.error
        if self.id is not None:
            msg["id"] = self.id
            
        return msg
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'MCPMessage':
        """Create from dictionary"""
        return cls(
            jsonrpc=data.get("jsonrpc", "2.0"),
            method=data.get("method"),
            params=data.get("params"),
            result=data.get("result"),
            error=data.get("error"),
            id=data.get("id")
        )


@dataclass
class MCPServerConfig:
    """Configuration for an MCP server"""
    id: str
    agent_id: str
    transport: str  # MCPTransport value
    url: Optional[str] = None
    command: Optional[List[str]] = None
    headers: Optional[Dict[str, str]] = None
    session_timeout: int = 900
    retry_attempts: int = 3
    retry_delay: int = 1000
    enabled: bool = True
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'MCPServerConfig':
        """Create from dictionary"""
        return cls(
            id=data.get('id'),
            agent_id=data.get('agent_id'),
            transport=data.get('transport'),
            url=data.get('url'),
            command=data.get('command'),
            headers=data.get('headers'),
            session_timeout=data.get('session_timeout', 900),
            retry_attempts=data.get('retry_attempts', 3),
            retry_delay=data.get('retry_delay', 1000),
            enabled=data.get('enabled', True)
        )