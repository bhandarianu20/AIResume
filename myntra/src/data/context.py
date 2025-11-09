import logging
import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Dict, Tuple, List, Any

from livekit import rtc


logger = logging.getLogger(__name__)


# ---- Customer/session context ----
@dataclass
class CustomerContext:
    """Shared context passed between agents with order database and transfer state.

    This is business-agnostic and only contains generic fields. Orders are
    prefetched once per session and summarized for prompts.
    """

    order_ids: List[str] = field(default_factory=list)
    current_order_id: Optional[str] = None
    matched_order: Optional[Dict[str, Any]] = None
    all_orders: Dict[str, Any] = field(default_factory=dict)
    product_ids: List[str] = field(default_factory=list)
    product_descriptions: List[str] = field(default_factory=list)
    issue_type: Optional[str] = None
    conversation_history: List[str] = field(default_factory=list)
    current_agent: Optional[str] = None
    current_agent_name: Optional[str] = None
    room: Optional[rtc.Room] = None
    needs_introduction: bool = False
    escalation_reason: Optional[str] = None

    # Anti-bounce / transfer tracking
    last_agent: Optional[str] = None
    last_specialist: Optional[str] = None  # price_tag or seal_tag
    last_switch_time: Optional[datetime] = None
    last_handoff_time: Optional[datetime] = None
    last_transfer_time: Optional[float] = None  # Use monotonic time for transfers
    bounce_count: int = 0
    explicit_request: Optional[str] = None  # Track explicit requests for bypass

    # Compact orders summary for prompts (shared across agents)
    orders_summary: Optional[str] = None
    # Full orders details (for internal reasoning, not necessarily shown)
    orders_details: Optional[str] = None

    # Per-session handoff lock (prevents cross-session serialization)
    handoff_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)

    # Session key used to isolate tool data stores via ContextVar
    session_key: Optional[str] = None

    def add_order_id(self, order_id: str):
        """Add order ID to context and set current order."""
        if order_id and order_id not in self.order_ids:
            self.order_ids.append(order_id)
        self.current_order_id = order_id

        # Store if found in database
        if order_id in self.all_orders:
            self.matched_order = self.all_orders[order_id]
            logger.info(f"Found order {order_id} in database")

    def copy_to(self, target_context: 'CustomerContext') -> None:
        """Copy relevant context data to target context."""
        target_context.order_ids = self.order_ids.copy()
        target_context.current_order_id = self.current_order_id
        target_context.matched_order = self.matched_order
        target_context.all_orders = self.all_orders.copy()
        target_context.product_ids = self.product_ids.copy()
        target_context.product_descriptions = self.product_descriptions.copy()
        target_context.conversation_history = self.conversation_history.copy()
        target_context.escalation_reason = self.escalation_reason
        target_context.orders_summary = self.orders_summary
        target_context.orders_details = self.orders_details
        if self.room:
            target_context.room = self.room

    # ---- Anti-bounce helpers ----
    def record_agent_change(self, agent_type: str) -> None:
        """Record that we switched to a given agent type for bounce detection."""
        now = datetime.now()
        now_mono = time.monotonic()

        if agent_type in ("price_tag", "seal_tag"):
            # Update bounce counter when flipping between specialists within 60s
            if self.last_specialist and self.last_specialist != agent_type and self.last_switch_time:
                if (now - self.last_switch_time).total_seconds() <= 60:
                    self.bounce_count += 1
                else:
                    self.bounce_count = 1
            else:
                # Reset when staying within same specialist
                self.bounce_count = 0
            self.last_specialist = agent_type
        else:
            # Reset bounce when leaving specialist pair
            self.bounce_count = 0

        self.last_agent = agent_type
        self.last_switch_time = now
        self.last_handoff_time = now
        self.last_transfer_time = now_mono
        logger.info(f"[HANDOFF] Recorded agent change to {agent_type} at {now_mono:.3f}")

    def should_block_transfer(
        self,
        target_specialist: str,
        min_cooldown_sec: int = 45,
        max_bounce: int = 2,
        min_interval_sec: float = 2.0,
    ) -> Tuple[bool, str]:
        """Avoid ping-pong and multiple handoffs per turn. Returns (blocked, message)."""
        now = datetime.now()
        now_mono = time.monotonic()

        # Check for explicit "seal tag" bypass
        if self.explicit_request and target_specialist == "seal_tag":
            seal_patterns = ['सील टैग', 'seal tag', 'सील', 'seal', 'टैग', 'tag', 'authenticity', 'प्रामाणिकता']
            request_lower = self.explicit_request.lower()
            if any(pattern in request_lower for pattern in seal_patterns):
                logger.info(f"[ANTI-BOUNCE] Bypassing guard - explicit request: '{self.explicit_request}'")
                self.explicit_request = None
                return False, ""

        # Block repeated handoffs within the same instant LLM turn
        if self.last_transfer_time and (now_mono - self.last_transfer_time) < min_interval_sec:
            logger.info(
                f"[ANTI-BOUNCE] Blocking - too soon ({now_mono - self.last_transfer_time:.2f}s < {min_interval_sec}s)"
            )
            return True, ("One moment, I'm completing your current transfer.")

        # Prevent immediate flip-flop between price/seal specialists
        if (
            target_specialist in ("price_tag", "seal_tag")
            and self.last_specialist
            and self.last_specialist != target_specialist
            and self.last_switch_time
            and (now - self.last_switch_time).total_seconds() < min_cooldown_sec
        ):
            logger.info(f"[ANTI-BOUNCE] Blocking flip-flop - {self.last_specialist} -> {target_specialist}")
            return True, (
                "I heard both a seal tag (authenticity) and a price tag concern. "
                "To avoid bouncing you around, I can help with one right now — "
                "would you like me to handle the authenticity/seal tag part first, or the price tag/return part?"
            )

        # If multiple flips were already detected recently, hold position and clarify
        if self.bounce_count >= max_bounce and target_specialist in ("price_tag", "seal_tag"):
            logger.info(f"[ANTI-BOUNCE] Blocking - max bounces reached ({self.bounce_count} >= {max_bounce})")
            return True, (
                "It sounds like there are two related issues (seal tag and price tag). "
                "Which would you like me to resolve first: authenticity/seal tag or price tag/return?"
            )

        return False, ""


__all__ = [
    "CustomerContext",
]
