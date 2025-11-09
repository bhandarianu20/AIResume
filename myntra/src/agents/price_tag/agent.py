import logging
from typing import Optional, Tuple

from livekit.agents import function_tool, RunContext, ChatContext

from data.context import CustomerContext
from agents.shared.session import set_session_key, touch_session
from core.agent_base import AgentBase
from core.agent_registry import get_registry

from agents.price_tag.tools import (
    check_price_task_status,
    get_price_task_time,
    check_price_imvt,
    check_product_returnability,
    create_price_task,
    update_price_task,
    guide_price_return,
)


logger = logging.getLogger(__name__)


class PriceTagAgent(AgentBase):
    """Specialist for price tag issues."""

    def __init__(self, context: CustomerContext = None, *, chat_ctx: Optional[ChatContext] = None):
        super().__init__(context, chat_ctx=chat_ctx)

    def _get_instructions(self) -> str:
        return self.render('price_tag', 'prompt.j2', {})

    async def on_enter(self):
        """Called when agent takes control."""
        await self.notify_enter("priceTag", "Price Tag Specialist")

        if self.context.needs_introduction:
            logger.info("PriceTagAgent on_enter called - needs introduction")
            self.context.needs_introduction = False

            intro = (
                "I understand you have a price tag issue. Let me first confirm which order we're discussing, and then "
                "I'll help you with a replacement or return."
            )
            self.reply(intro)

    @function_tool
    async def current_agent(self) -> str:
        """Get the current agent's identity"""
        return "Price Tag Specialist - I handle price tag issues and compensation"

    @function_tool
    async def check_task(self, order_id: str) -> str:
        """Check if task exists for price tag issue"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_price_task_status(order_id, "price_tag")

    @function_tool
    async def check_task_time(self, order_id: str) -> str:
        """Check when task was created"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await get_price_task_time(order_id, "price_tag")

    @function_tool
    async def check_resolution(self, task_id: str) -> str:
        """Check IMVT resolution status"""
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_price_imvt(task_id)

    @function_tool
    async def check_returnable(self, order_id: str) -> str:
        """Check if product is returnable"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await check_product_returnability(order_id)

    @function_tool
    async def create_new_task(self, order_id: str, notes: str) -> str:
        """Create task for price tag issue"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await create_price_task(order_id, "price_tag_missing", notes)

    @function_tool
    async def update_task(self, task_id: str, notes: str) -> str:
        """Update task with additional notes"""
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await update_price_task(task_id, notes)

    @function_tool
    async def guide_return(self, order_id: str) -> str:
        """Guide customer through return process"""
        self.context.add_order_id(order_id)
        if not self.context.session_key and self.context.room and getattr(self.context.room, 'name', None):
            self.context.session_key = self.context.room.name
        if self.context.session_key:
            set_session_key(self.context.session_key)
            touch_session(self.context.session_key)
        return await guide_price_return(order_id, "price_tag_missing")

    @function_tool
    async def escalate_to_human(self, context: RunContext, reason: str):
        """Escalate to human agent"""
        logger.info(f"Escalating price tag issue: {reason}")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.escalation_reason = f"Price tag issue: {reason}"
        customer_context.needs_introduction = True

        from agents.human.agent import HumanAgent
        human = HumanAgent(customer_context, chat_ctx=self.chat_ctx)
        return (human, f"I understand your concern about {reason}. Let me connect you with our senior specialist.")

    @function_tool
    async def transfer_to_order_tracking(self, context: RunContext):
        """Transfer to order tracking specialist when customer needs delivery or tracking help"""
        logger.info("Transferring from Price Tag to Order Tracking specialist")

        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.needs_introduction = True

        from agents.order_tracking.agent import OrderTrackingAgent
        specialist = OrderTrackingAgent(customer_context, chat_ctx=self.chat_ctx)
        return (specialist, "I'll transfer you to our order tracking specialist who can help with delivery and tracking.")

    @function_tool
    async def transfer_to_seal_tag(self, context: RunContext):
        """Transfer to seal tag specialist ONLY when customer explicitly mentions seal tag or authenticity issues"""
        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)
        customer_context.needs_introduction = True

        # Anti-bounce guard
        cooldown = int(get_registry().get_runtime_value("specialist_cooldown_sec", 45) or 45)
        blocked, msg = customer_context.should_block_transfer(
            "seal_tag", min_cooldown_sec=cooldown
        )
        if blocked:
            logger.info("Transfer blocked by anti-bounce guard (to seal_tag)")
            return (self, msg)

        from agents.seal_tag.agent import TagLoopAgent
        specialist = TagLoopAgent(customer_context, chat_ctx=self.chat_ctx)
        return (specialist, "I'll transfer you to our seal tag specialist for authenticity concerns.")

    @function_tool
    async def transfer_back_to_routing(self, context: RunContext):
        """Transfer back to routing"""
        customer_context = context.userdata if context.userdata else self.context
        self.context.copy_to(customer_context)

        from agents.routing.agent import RoutingAgent
        routing = RoutingAgent(customer_context, chat_ctx=self.chat_ctx)
        return (routing, "Is there anything else I can help you with?")


__all__ = ["PriceTagAgent"]
