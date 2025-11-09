from __future__ import annotations

import logging
from typing import Optional, Dict, Any

from livekit.agents import Agent, ChatContext

from data.context import CustomerContext
from agents.shared.session import set_session_key, touch_session
from agents.shared.notify import send_agent_change_notification
from core.template_loader import render_agent_template


logger = logging.getLogger(__name__)


class AgentBase(Agent):
    """Common base for all specialists and router.

    Provides:
    - Standard constructor with `CustomerContext`
    - Template rendering helper
    - Session key helper (per-session tool scoping)
    - UI notification helper on enter
    - Quick reply helper
    """

    def __init__(self, context: CustomerContext | None = None, *, chat_ctx: Optional[ChatContext] = None):
        self.context = context or CustomerContext()
        instructions = self._get_instructions()
        super().__init__(instructions=instructions, chat_ctx=chat_ctx)

    def _get_instructions(self) -> str:  # to be implemented by subclasses
        raise NotImplementedError

    # ---- Helpers ----
    def ensure_session_key(self) -> Optional[str]:
        """Ensure session key is set and touch liveness; return key or None."""
        if not getattr(self.context, "session_key", None) and getattr(self.context, "room", None) and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
            return self.context.session_key
        return None

    async def notify_enter(self, ui_type: str, agent_name: str) -> None:
        await send_agent_change_notification(self.context, ui_type, agent_name)

    def render(self, agent_id: str, template_name: str, data: Dict[str, Any]) -> str:
        rendered = render_agent_template(agent_id, template_name, data)
        if not rendered:
            raise RuntimeError(f"Missing or invalid template: agents/{agent_id}/templates/{template_name}")
        return rendered

    def reply(self, text: str) -> None:
        self.session.generate_reply(instructions=text)


__all__ = ["AgentBase"]

