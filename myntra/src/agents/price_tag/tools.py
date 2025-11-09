"""
Price Tag tools (self-contained) aligned with SOP.
"""

import random
import logging
from typing import Dict, Optional
from datetime import datetime, timedelta
from dataclasses import dataclass
from random import SystemRandom

logger = logging.getLogger(__name__)


@dataclass
class PriceTagTask:
    task_id: str
    order_id: str
    issue_type: str = "price_tag_missing"
    creation_time: datetime = None
    resolution_time: Optional[datetime] = None
    resolution_status: Optional[str] = None
    imvt_checked: bool = False
    notes: str = ""

    def __post_init__(self):
        if self.creation_time is None:
            rnd = random.Random(hash(f"{self.task_id}_{self.order_id}"))
            hours_ago = rnd.randint(1, 72)
            self.creation_time = datetime.now() - timedelta(hours=hours_ago)

    def get_hours_since_creation(self) -> float:
        return (datetime.now() - self.creation_time).total_seconds() / 3600

    def get_resolution_status_consistent(self) -> Dict:
        hours_elapsed = self.get_hours_since_creation()
        result = {
            "task_id": self.task_id,
            "order_id": self.order_id,
            "hours_elapsed": hours_elapsed,
        }
        if hours_elapsed < 24:
            result["status"] = "pending"
            result["message"] = (
                f"Your price tag issue is under review. It's been {int(hours_elapsed)} hours since submission. Please allow up to 24 hours for resolution."
            )
            result["resolution_available"] = False
        elif hours_elapsed < 48:
            if self.resolution_status is None:
                rnd = random.Random(hash(self.task_id))
                self.resolution_status = rnd.choices(["approved", "declined"], weights=[0.7, 0.3])[0]
                self.resolution_time = datetime.now()
            result["status"] = self.resolution_status
            result["resolution_available"] = True
            result["message"] = (
                "Your price tag issue has been approved. We'll arrange for a pickup within 48-72 hours for quality verification."
                if self.resolution_status == "approved"
                else "Your price tag claim has been reviewed and requires additional information. Would you like to speak with a specialist?"
            )
        else:
            if self.resolution_status is None:
                self.resolution_status = "approved"
                self.resolution_time = datetime.now()
            result["status"] = self.resolution_status
            result["resolution_available"] = True
            result["message"] = f"Your price tag issue has been resolved. Status: {self.resolution_status.upper()}"
        return result


class PriceTagDataStore:
    # Tasks keyed per session to avoid cross-session leakage
    _tasks_by_session: Dict[str, Dict[str, PriceTagTask]] = {}

    @classmethod
    def get_or_create_task(cls, order_id: str, issue_type: str = "price_tag_missing") -> Optional[PriceTagTask]:
        from agents.shared.session import get_session_key
        sess = get_session_key() or "global"
        store = cls._tasks_by_session.setdefault(sess, {})
        key = f"{order_id}_{issue_type}"
        if key not in store:
            rnd = random.Random(hash(key))
            if rnd.random() < 0.6:
                task_id = f"T{rnd.randint(100000, 999999)}"
                store[key] = PriceTagTask(task_id=task_id, order_id=order_id, issue_type=issue_type)
            else:
                return None
        return store[key]

    @classmethod
    def create_new_task(cls, order_id: str, issue_type: str, notes: str) -> PriceTagTask:
        from agents.shared.session import get_session_key
        sess = get_session_key() or "global"
        store = cls._tasks_by_session.setdefault(sess, {})
        key = f"{order_id}_{issue_type}"
        sysrnd = SystemRandom()
        task_id = f"T{sysrnd.randint(100000, 999999)}"
        task = PriceTagTask(task_id=task_id, order_id=order_id, issue_type=issue_type, creation_time=datetime.now(), notes=notes)
        store[key] = task
        return task

    @classmethod
    def check_product_returnability(cls, order_id: str) -> Dict:
        rnd = random.Random(hash(f"return_{order_id}"))
        is_returnable = rnd.random() < 0.8
        reasons = [
            "Product is from a non-returnable category (intimate wear)",
            "Return window has expired (>30 days)",
            "Product was purchased with exchange-only coupon",
            "Product is a customized/personalized item",
        ]
        result: Dict[str, any] = {"returnable": is_returnable, "order_id": order_id}
        if not is_returnable:
            result["reason"] = random.choice(reasons)
        else:
            result["return_window_days"] = random.Random().randint(10, 30)
            result["message"] = f"Product is returnable. You have {result['return_window_days']} days remaining in the return window."
        return result


async def check_task_status(order_id: str, issue_category: str = "price_tag") -> str:
    logger.info(f"Checking task status for order {order_id}, category: {issue_category}")
    task = PriceTagDataStore.get_or_create_task(order_id, f"{issue_category}_missing")
    if task is None:
        return (
            f"No existing task found for order {order_id} with {issue_category} issue. You can create a new task or initiate a return."
        )
    status = task.get_resolution_status_consistent()
    return f"Task {task.task_id} exists for order {order_id}.\n{status['message']}"


async def get_task_creation_time(order_id: str, issue_category: str = "price_tag") -> str:
    logger.info(f"Getting task creation time for order {order_id}")
    task = PriceTagDataStore.get_or_create_task(order_id, f"{issue_category}_missing")
    if task is None:
        return f"No task found for order {order_id}"
    hours_elapsed = task.get_hours_since_creation()
    creation_str = task.creation_time.strftime("%Y-%m-%d %H:%M")
    return f"Task {task.task_id} was created on {creation_str} ({int(hours_elapsed)} hours ago)"


async def check_imvt_resolution(task_id: str) -> str:
    logger.info(f"Checking IMVT resolution for task {task_id}")
    from agents.shared.session import get_session_key
    sess = get_session_key() or "global"
    store = PriceTagDataStore._tasks_by_session.get(sess, {})
    for task in store.values():
        if task.task_id == task_id:
            status = task.get_resolution_status_consistent()
            if not status["resolution_available"]:
                return f"IMVT resolution pending for task {task_id}. Expected within {24 - int(status['hours_elapsed'])} hours."
            if status["status"] == "approved":
                return (
                    f"IMVT APPROVED: Task {task_id} has been approved for resolution. Pickup will be arranged within 48-72 hours."
                )
            return (
                f"IMVT Review Complete: Task {task_id} requires additional verification. Please provide photos of the product and packaging."
            )
    return f"Task {task_id} not found in the system."


async def check_product_returnability(order_id: str) -> str:
    logger.info(f"Checking returnability for order {order_id}")
    result = PriceTagDataStore.check_product_returnability(order_id)
    if result["returnable"]:
        return f"Products in order {order_id} are RETURNABLE.\n{result['message']}"
    return (
        f"Products in order {order_id} are NOT RETURNABLE.\nReason: {result['reason']}\nHowever, we can create a special task for the missing price tag issue."
    )


async def create_task(order_id: str, issue_type: str, notes: str) -> str:
    logger.info(f"Creating task for order {order_id}: {issue_type}")
    existing = PriceTagDataStore.get_or_create_task(order_id, issue_type)
    if existing:
        return (
            f"Task {existing.task_id} already exists for this issue. Current status: {existing.get_resolution_status_consistent()['message']}"
        )
    task = PriceTagDataStore.create_new_task(order_id, issue_type, notes)
    return (
        f"Task {task.task_id} created successfully for order {order_id}.\nIssue: {issue_type}\nNotes: {notes}\n\nYour issue will be reviewed within 24 hours. You'll receive an SMS/email update once resolved."
    )


async def update_task_notes(task_id: str, additional_notes: str) -> str:
    logger.info(f"Updating notes for task {task_id}")
    from agents.shared.session import get_session_key
    sess = get_session_key() or "global"
    store = PriceTagDataStore._tasks_by_session.get(sess, {})
    for task in store.values():
        if task.task_id == task_id:
            task.notes += f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M')}] {additional_notes}"
            return f"Task {task_id} updated with additional notes: {additional_notes}"
    return f"Task {task_id} not found."


async def guide_return_creation(order_id: str, issue_reason: str = "price_tag_missing") -> str:
    logger.info(f"Guiding return creation for order {order_id}")
    returnability = PriceTagDataStore.check_product_returnability(order_id)
    if not returnability["returnable"]:
        return (
            f"Cannot create return for order {order_id}.\nReason: {returnability['reason']}\n\nAlternative Solution:\nI'll create a special quality task instead. This will be reviewed by our team within 24 hours."
        )
    return (
        f"Steps to create a return for order {order_id}:\n\n"
        "1. Open the Myntra App\n"
        "2. Go to Profile → Orders\n"
        f"3. Find order {order_id} and tap on it\n"
        "4. Click 'Return' button\n"
        "5. Select your product\n"
        "6. Choose primary reason: \"Quality Issue\"\n"
        "7. Choose secondary reason: \"Defective Product\"\n"
        "8. In 'Additional Comments', select \"Price tag Missing\"\n"
        "9. Upload a photo of the product without the price tag\n"
        "10. Submit your return request\n\n"
        "Your return will be approved instantly for missing price tag issues.\n"
        "Pickup will be arranged within 48-72 hours.\n"
        "Refund will be processed within 7-10 days after pickup.\n\n"
        "Need help? I can create a task directly if you're unable to use the app."
    )


# Exposed names used by main agent
async def check_price_task_status(order_id: str, issue_category: str = "price_tag") -> str:
    return await check_task_status(order_id, issue_category)


async def get_price_task_time(order_id: str, issue_category: str = "price_tag") -> str:
    return await get_task_creation_time(order_id, issue_category)


async def check_price_imvt(task_id: str) -> str:
    return await check_imvt_resolution(task_id)


async def create_price_task(order_id: str, issue_type: str, notes: str) -> str:
    return await create_task(order_id, issue_type, notes)


async def update_price_task(task_id: str, notes: str) -> str:
    return await update_task_notes(task_id, notes)


async def guide_price_return(order_id: str, issue_reason: str = "price_tag_missing") -> str:
    return await guide_return_creation(order_id, issue_reason)


__all__ = [
    "PriceTagDataStore",
    "check_price_task_status",
    "get_price_task_time",
    "check_price_imvt",
    "check_product_returnability",
    "create_price_task",
    "update_price_task",
    "guide_price_return",
]



def clear_session_state(session_key: str) -> None:
    """Remove all price-tag state for a given session."""
    try:
        PriceTagDataStore._tasks_by_session.pop(session_key, None)
    except Exception:
        pass
