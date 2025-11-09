import logging
from datetime import datetime
from typing import Optional, Tuple

from livekit.agents import function_tool, RunContext, ChatContext

from data.context import CustomerContext
from agents.shared.session import set_session_key, touch_session
from core.agent_base import AgentBase
from core.agent_registry import get_registry

from agents.order_tracking.tools import (
    check_order_status,
    get_epd_status,
    get_esd_status,
    get_cpd_status,
    get_apd_status,
    check_delivery_attempts,
)


logger = logging.getLogger(__name__)


class OrderTrackingAgent(AgentBase):
    """Specialist for order tracking and delivery issues."""

    def __init__(self, context: CustomerContext = None, *, chat_ctx: Optional[ChatContext] = None):
        super().__init__(context, chat_ctx=chat_ctx)

    def _get_instructions(self) -> str:
        current_date = datetime.now().strftime("%B %d, %Y")
        # Surface compact order context prefetched by the router (if available)
        order_context = getattr(self.context, 'orders_summary', None) or ""
        return self.render('order_tracking', 'prompt.j2', {
            'current_date': current_date,
            'order_context': order_context,
        })

    async def on_enter(self):
        """Called when agent takes control."""
        await self.notify_enter("tracking", "Order Tracking Specialist")

        if self.context.needs_introduction:
            logger.info("OrderTrackingAgent on_enter called - needs introduction")
            self.context.needs_introduction = False

            intro = (
                "Thanks for reaching out! I'm from the delivery team. Let me first confirm which order you're asking about, "
                "and then I'll check the exact status for you."
            )
            self.reply(intro)

    @function_tool
    async def current_agent(self) -> str:
        """Get the current agent's identity"""
        return "Order Tracking Specialist - I help you track your orders and delivery status"

    @function_tool
    async def check_status(self, order_id: str) -> str:
        """Check order status with consistent data"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_order_status(order_id)

    @function_tool
    async def check_epd(self, order_id: str) -> str:
        """Check Estimated Packaging Date"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await get_epd_status(order_id)

    @function_tool
    async def check_esd(self, order_id: str) -> str:
        """Check Estimated Shipping Date"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await get_esd_status(order_id)

    @function_tool
    async def check_cpd(self, order_id: str) -> str:
        """Check Customer Promised Date"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await get_cpd_status(order_id)

    @function_tool
    async def check_apd(self, order_id: str) -> str:
        """Check Actual Promised Date for shipped orders"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await get_apd_status(order_id)

    @function_tool
    async def check_attempts(self, order_id: str) -> str:
        """Check delivery attempts"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_delivery_attempts(order_id)

    # (No internal ID mapping; tools expect the canonical order_id from the summary.)

    @function_tool
    async def escalate_to_human(self, context: RunContext, reason: str):
        """Escalate to human agent"""
        logger.info(f"Escalating to human: {reason}")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.escalation_reason = reason
        customer_context.conversation_history.append(f"Escalated: {reason}")
        customer_context.needs_introduction = True

        from agents.human.agent import HumanAgent
        human = HumanAgent(customer_context, chat_ctx=self.chat_ctx)
        return (human, "I understand this needs special attention. Connecting you with our senior specialist.")

    @function_tool
    async def transfer_to_price_tag(self, context: RunContext):
        """Transfer to price tag specialist ONLY when customer explicitly mentions price tag issues"""
        logger.info("Transferring to price tag specialist")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.needs_introduction = True

        # Anti-bounce guard
        cooldown = int(get_registry().get_runtime_value("specialist_cooldown_sec", 45) or 45)
        blocked, msg = customer_context.should_block_transfer(
            "price_tag", min_cooldown_sec=cooldown
        )
        if blocked:
            logger.info("Transfer blocked by anti-bounce guard (to price_tag)")
            return (self, msg)

        from agents.price_tag.agent import PriceTagAgent
        specialist = PriceTagAgent(customer_context, chat_ctx=self.chat_ctx)
        return (specialist, "I'll transfer you to our price tag specialist for this issue.")

    @function_tool
    async def transfer_to_seal_tag(self, context: RunContext):
        """Transfer to seal tag specialist ONLY when customer explicitly mentions seal tag or authenticity issues"""
        async with self.context.handoff_lock:
            logger.info("[HANDOFF] Acquired lock for transfer to seal tag specialist")

            customer_context = context.userdata if context.userdata else self.context
            self.context.copy_to(customer_context)
            customer_context.needs_introduction = True

            # Anti-bounce guard
            cooldown = int(get_registry().get_runtime_value("specialist_cooldown_sec", 45) or 45)
            blocked, msg = customer_context.should_block_transfer(
                "seal_tag", min_cooldown_sec=cooldown
            )
            if blocked:
                logger.info("[HANDOFF] Transfer blocked by anti-bounce guard (to seal_tag)")
                return (self, msg)

            # Track handoff
            customer_context.record_agent_change("seal_tag")

            from agents.seal_tag.agent import TagLoopAgent
            specialist = TagLoopAgent(customer_context, chat_ctx=self.chat_ctx)
            logger.info("[HANDOFF] Transfer complete to seal tag specialist")
            return (specialist, "Let me connect you with our seal tag specialist for authenticity verification.")

    @function_tool
    async def transfer_back_to_routing(self, context: RunContext):
        """Transfer back to routing for different issue"""
        logger.info("Transferring back to routing")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.conversation_history.append("Completed order tracking assistance")

        from agents.routing.agent import RoutingAgent
        routing = RoutingAgent(customer_context, chat_ctx=self.chat_ctx)
        return (routing, "Is there anything else I can help you with today?")


__all__ = ["OrderTrackingAgent"]
