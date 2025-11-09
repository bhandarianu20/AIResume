import logging
from typing import Optional

from livekit.agents import function_tool, RunContext, ChatContext

from data.context import CustomerContext
from agents.shared.session import set_session_key, touch_session
from core.agent_base import AgentBase
from core.agent_registry import get_registry

from agents.seal_tag.tools import (
    verify_authenticity,
    check_seal_task_status,
    get_seal_task_time,
    check_seal_imvt,
    check_product_integrity,
    create_seal_task,
    guide_seal_return,
    escalate_authenticity_concern,
)


logger = logging.getLogger(__name__)


class TagLoopAgent(AgentBase):
    """Specialist for seal tag and authenticity issues."""

    def __init__(self, context: CustomerContext = None, *, chat_ctx: Optional[ChatContext] = None):
        super().__init__(context, chat_ctx=chat_ctx)

    def _get_instructions(self) -> str:
        return self.render('seal_tag', 'prompt.j2', {})

    async def on_enter(self):
        """Called when agent takes control."""
        await self.notify_enter("sealTag", "Seal Tag Specialist")

        if self.context.needs_introduction:
            logger.info("TagLoopAgent on_enter called - needs introduction")
            self.context.needs_introduction = False

            intro = (
                "I understand your concern about product authenticity. Let me first confirm which order you're referring to, "
                "and then I'll verify its authenticity immediately."
            )
            self.reply(intro)

    @function_tool
    async def current_agent(self) -> str:
        """Get the current agent's identity"""
        return "Seal Tag and Authenticity Specialist - I ensure product authenticity and integrity"

    @function_tool
    async def verify_product_authenticity(self, order_id: str) -> str:
        """Verify product authenticity"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await verify_authenticity(order_id)

    @function_tool
    async def check_task(self, order_id: str) -> str:
        """Check seal tag task status"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_seal_task_status(order_id, "seal_tag")

    @function_tool
    async def check_task_time(self, order_id: str) -> str:
        """Check when seal tag task was created"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await get_seal_task_time(order_id, "seal_tag")

    @function_tool
    async def check_resolution(self, task_id: str) -> str:
        """Check IMVT resolution for seal tag"""
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_seal_imvt(task_id)

    @function_tool
    async def check_integrity(self, order_id: str) -> str:
        """Check overall product integrity"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_product_integrity(order_id)

    @function_tool
    async def create_new_task(self, order_id: str, notes: str) -> str:
        """Create priority task for seal tag issue"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await create_seal_task(order_id, "seal_tag_missing", notes)

    @function_tool
    async def guide_return(self, order_id: str) -> str:
        """Guide through priority return for seal tag"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await guide_seal_return(order_id, "seal_tag_missing")

    @function_tool
    async def escalate_concern(self, order_id: str, details: str) -> str:
        """Escalate authenticity concern to highest level"""
        self.context.add_order_id(order_id)
        return await escalate_authenticity_concern(order_id, details)

    @function_tool
    async def escalate_to_human(self, context: RunContext, reason: str):
        """Escalate to human for authenticity concerns"""
        logger.info(f"Escalating authenticity concern: {reason}")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.escalation_reason = f"Authenticity concern: {reason}"
        customer_context.needs_introduction = True

        from agents.human.agent import HumanAgent
        human = HumanAgent(customer_context, chat_ctx=self.chat_ctx)
        return (human, "Your authenticity concern is our top priority. Connecting you with our senior specialist immediately.")

    @function_tool
    async def transfer_to_order_tracking(self, context: RunContext):
        """Transfer to order tracking specialist when customer needs delivery or tracking help"""
        logger.info("Transferring from Seal Tag to Order Tracking specialist")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.needs_introduction = True

        from agents.order_tracking.agent import OrderTrackingAgent
        specialist = OrderTrackingAgent(customer_context, chat_ctx=self.chat_ctx)
        return (specialist, "I'll transfer you to our order tracking specialist for delivery assistance.")

    @function_tool
    async def transfer_to_price_tag(self, context: RunContext):
        """Transfer to price tag specialist ONLY when customer explicitly mentions price tag issues"""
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
        return (specialist, "I'll transfer you to our price tag specialist for that issue.")

    @function_tool
    async def transfer_back_to_routing(self, context: RunContext):
        """Transfer back to routing"""
        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)

        from agents.routing.agent import RoutingAgent
        routing = RoutingAgent(customer_context, chat_ctx=self.chat_ctx)
        return (routing, "Is there anything else I can help you with today?")


__all__ = ["TagLoopAgent"]
