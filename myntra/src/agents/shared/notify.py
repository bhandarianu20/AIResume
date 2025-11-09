import json
import logging
from typing import Optional

from data.context import CustomerContext
from core.agent_registry import get_registry

logger = logging.getLogger(__name__)


async def send_agent_change_notification(session_or_ctx, agent_type: str, agent_name: str):
    """
    Send agent change notification to the client UI using registry mappings.

    Accepts either a UI label (e.g., 'priceTag', 'tracking') or an internal id
    (e.g., 'price_tag', 'order_tracking') in `agent_type`.
    """
    registry = get_registry()

    # Resolve internal id and ui label via registry
    internal_id = None
    ui_label = None

    # If already an internal id
    if registry.get_by_id(agent_type):
        internal_id = agent_type
        ui_label = registry.get_by_id(agent_type).ui_type
    else:
        # Try UI label -> internal
        maybe_id = registry.map_ui_to_id(agent_type)
        if maybe_id and registry.get_by_id(maybe_id):
            internal_id = maybe_id
            ui_label = registry.get_by_id(maybe_id).ui_type
        else:
            # Fallback: pass-through
            internal_id = agent_type
            ui_label = agent_type

    room = None
    ctx_obj: Optional[CustomerContext] = None

    try:
        if hasattr(session_or_ctx, 'room'):
            # Likely a CustomerContext
            room = session_or_ctx.room
            if isinstance(session_or_ctx, CustomerContext):
                ctx_obj = session_or_ctx
        elif hasattr(session_or_ctx, 'userdata') and isinstance(getattr(session_or_ctx, 'userdata'), CustomerContext):
            ctx_obj = getattr(session_or_ctx, 'userdata')
            room = ctx_obj.room if ctx_obj else None

        if ctx_obj:
            ctx_obj.current_agent = internal_id
            ctx_obj.current_agent_name = agent_name
            try:
                ctx_obj.record_agent_change(internal_id)
            except Exception:
                pass

        if room:
            data = json.dumps({
                "type": "agent_changed",
                "agent_type": ui_label,
                "agent_name": agent_name,
            }).encode('utf-8')

            await room.local_participant.publish_data(payload=data, reliable=True)
            logger.info(f"Sent agent change: internal='{internal_id}' ui='{ui_label}' name='{agent_name}'")
        else:
            logger.warning("Cannot send agent change notification - no room access")
    except Exception as e:
        logger.warning(f"Failed to send agent change notification: {e}")


__all__ = ["send_agent_change_notification"]
