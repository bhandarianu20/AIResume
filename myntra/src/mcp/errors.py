"""
MCP Error Taxonomy and Limits
Standardized error codes and payload size limits for MCP operations
"""

from enum import Enum
from typing import Optional, Dict, Any
import json


class MCPErrorCode(Enum):
    """Standardized error codes for MCP operations"""
    INVALID_ARGS = "invalid_args"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"
    RATE_LIMITED = "rate_limited"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    UNAUTHORIZED = "unauthorized"
    NOT_FOUND = "not_found"


class MCPError(Exception):
    """Standard MCP error with code and message"""
    
    def __init__(self, code: MCPErrorCode, message: str, details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(f"{code.value}: {message}")
    
    def to_jsonrpc_error(self) -> Dict[str, Any]:
        """Convert to JSON-RPC error format"""
        error_codes = {
            MCPErrorCode.INVALID_ARGS: -32602,
            MCPErrorCode.NOT_FOUND: -32601,
            MCPErrorCode.UNAUTHORIZED: -32001,
            MCPErrorCode.INTERNAL: -32603,
            MCPErrorCode.TIMEOUT: -32000,
            MCPErrorCode.UNAVAILABLE: -32002,
            MCPErrorCode.RATE_LIMITED: -32003,
            MCPErrorCode.PAYLOAD_TOO_LARGE: -32004,
        }
        
        return {
            "code": error_codes.get(self.code, -32603),
            "message": self.message,
            "data": {
                "error_code": self.code.value,
                "details": self.details
            }
        }


# Payload limits for performance and safety
MAX_ORDERS_PER_FETCH = 50
MAX_SUMMARY_LENGTH = 5000
MAX_CONTEXT_PATCH_SIZE = 10000  # bytes
MAX_MESSAGE_LENGTH = 10000
MAX_TOOL_NAME_LENGTH = 100
MAX_SESSION_ID_LENGTH = 128

# Timeout limits
DEFAULT_TOOL_TIMEOUT = 30  # seconds
STREAM_TIMEOUT = 120  # seconds
CONNECTION_TIMEOUT = 10  # seconds

# Rate limits
MAX_REQUESTS_PER_MINUTE = 100
MAX_CONCURRENT_TOOLS = 5


def validate_payload_size(data: Any, max_size: int = MAX_CONTEXT_PATCH_SIZE) -> None:
    """
    Validate that payload doesn't exceed size limit
    
    Args:
        data: Data to validate
        max_size: Maximum allowed size in bytes
        
    Raises:
        MCPError: If payload exceeds size limit
    """
    serialized = json.dumps(data) if not isinstance(data, str) else data
    size = len(serialized.encode('utf-8'))
    
    if size > max_size:
        raise MCPError(
            MCPErrorCode.PAYLOAD_TOO_LARGE,
            f"Payload size {size} bytes exceeds maximum {max_size} bytes",
            {"size": size, "max_size": max_size}
        )


def validate_string_length(value: str, field_name: str, max_length: int) -> None:
    """
    Validate string field length
    
    Args:
        value: String value to validate
        field_name: Name of the field for error message
        max_length: Maximum allowed length
        
    Raises:
        MCPError: If string exceeds length limit
    """
    if len(value) > max_length:
        raise MCPError(
            MCPErrorCode.INVALID_ARGS,
            f"{field_name} length {len(value)} exceeds maximum {max_length}",
            {"field": field_name, "length": len(value), "max_length": max_length}
        )