import logging
from typing import Optional

from livekit.agents import function_tool, RunContext, ChatContext

from data.context import CustomerContext
from agents.shared.session import set_session_key, touch_session
from core.agent_base import AgentBase

from agents.human.tools import (
    approve_refund,
    approve_replacement,
    provide_compensation,
    escalate_to_management,
    create_special_resolution,
    issue_formal_apology,
)


logger = logging.getLogger(__name__)


class HumanAgent(AgentBase):
    """Simulated senior specialist for escalated cases."""

    def __init__(self, context: CustomerContext = None, *, chat_ctx: Optional[ChatContext] = None):
        super().__init__(context, chat_ctx=chat_ctx)

    def _get_instructions(self) -> str:
        return self.render(
            'human',
            'prompt.j2',
            {
                'escalation_reason': self.context.escalation_reason,
                'recent_context': self.context.conversation_history[-5:] if self.context.conversation_history else None,
                'order_ids': self.context.order_ids if self.context.order_ids else None,
            },
        )

    async def on_enter(self):
        """Called when human agent takes control."""
        await self.notify_enter("human", "Senior Specialist")

        logger.info("HumanAgent on_enter called - handling escalation")
        self.context.needs_introduction = False

        intro = (
            "I'm a senior specialist. Let me first confirm your order details, and then I'll offer you some special options "
            "to resolve this immediately."
        )
        self.reply(intro)

    @function_tool
    async def current_agent(self) -> str:
        """Get the current agent's identity"""
        return "Senior Specialist - I'm a human agent with full authority to resolve your issue"

    @function_tool
    async def approve_full_refund(self, order_id: str) -> str:
        """Approve immediate full refund"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await approve_refund(order_id, None, "Customer satisfaction - escalated case")

    @function_tool
    async def approve_partial_refund(self, order_id: str, amount: float) -> str:
        """Approve partial refund"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await approve_refund(order_id, amount, "Partial compensation for inconvenience")

    @function_tool
    async def approve_expedited_replacement(self, order_id: str) -> str:
        """Approve expedited replacement"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await approve_replacement(order_id, expedited=True, product_upgrade=False)

    @function_tool
    async def approve_upgraded_replacement(self, order_id: str) -> str:
        """Approve replacement with product upgrade"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await approve_replacement(order_id, expedited=True, product_upgrade=True)

    @function_tool
    async def provide_voucher(self, order_id: str) -> str:
        """Provide compensation voucher"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await provide_compensation(order_id, "voucher", "high")

    @function_tool
    async def provide_discount(self, order_id: str) -> str:
        """Provide special discount"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await provide_compensation(order_id, "discount", "high")

    @function_tool
    async def provide_credit(self, order_id: str) -> str:
        """Provide Myntra credit"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await provide_compensation(order_id, "credit", "critical")

    @function_tool
    async def escalate_to_executive(self, order_id: str, summary: str) -> str:
        """Escalate to executive management"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await escalate_to_management(order_id, summary)

    @function_tool
    async def create_custom_resolution(self, order_id: str, request: str) -> str:
        """Create custom resolution package"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await create_special_resolution(order_id, request)

    @function_tool
    async def issue_apology(self, order_id: str, name: str = "Valued Customer") -> str:
        """Issue formal apology from management"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await issue_formal_apology(order_id, name)

    @function_tool
    async def transfer_back_to_routing(self, context: RunContext):
        """Transfer back to routing after resolution"""
        logger.info("Case resolved, transferring back")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.conversation_history.append("Case resolved by senior specialist")
        customer_context.escalation_reason = None

        from agents.routing.agent import RoutingAgent
        routing = RoutingAgent(customer_context, chat_ctx=self.chat_ctx)
        return (routing, "I've resolved your concern. Is there anything else I can help you with today?")


__all__ = ["HumanAgent"]
