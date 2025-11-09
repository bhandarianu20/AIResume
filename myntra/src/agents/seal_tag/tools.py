"""
Seal Tag / Tag Loop tools (self-contained) aligned with SOP.
"""

import random
import logging
from typing import Dict, Optional
from datetime import datetime, timedelta
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class SealTagTask:
    task_id: str
    order_id: str
    issue_type: str = "seal_tag_missing"
    creation_time: datetime = None
    resolution_time: Optional[datetime] = None
    resolution_status: Optional[str] = None
    authenticity_verified: bool = True
    escalation_level: int = 0
    notes: str = ""

    def __post_init__(self):
        if self.creation_time is None:
            rnd = random.Random(hash(f"{self.task_id}_{self.order_id}"))
            hours_ago = rnd.randint(1, 72)
            self.creation_time = datetime.now() - timedelta(hours=hours_ago)
            if "authenticity" in self.notes.lower() or "genuine" in self.notes.lower():
                self.escalation_level = 2
            elif "seal" in self.issue_type:
                self.escalation_level = 1

    def get_hours_since_creation(self) -> float:
        return (datetime.now() - self.creation_time).total_seconds() / 3600

    def get_resolution_status_consistent(self) -> Dict:
        hours_elapsed = self.get_hours_since_creation()
        result: Dict[str, any] = {
            "task_id": self.task_id,
            "order_id": self.order_id,
            "hours_elapsed": hours_elapsed,
            "escalation_level": self.escalation_level,
            "authenticity_verified": self.authenticity_verified,
        }
        resolution_time = 12 if self.escalation_level >= 2 else 24
        if hours_elapsed < resolution_time:
            result["status"] = "pending"
            remaining = resolution_time - int(hours_elapsed)
            result["message"] = (
                f"🔴 PRIORITY: Your authenticity concern is being handled with highest priority. Resolution within {remaining} hours."
                if self.escalation_level >= 2
                else f"Your seal tag issue is under priority review. Resolution expected within {remaining} hours."
            )
            result["resolution_available"] = False
        else:
            if self.resolution_status is None:
                self.resolution_status = "approved"
                self.resolution_time = datetime.now()
            result["status"] = self.resolution_status
            result["resolution_available"] = True
            result["message"] = (
                "APPROVED: Your seal tag concern has been validated.\n\nAuthenticity Guarantee: Product verified as 100% GENUINE\nNext Steps: Pickup will be arranged within 24-48 hours\nResolution: You can choose between replacement or full refund\n\nWe apologize for the missing seal tag and appreciate your vigilance about product authenticity."
            )
        return result


class SealTagDataStore:
    # Per-session stores to avoid cross-session leakage
    _tasks_by_session: Dict[str, Dict[str, SealTagTask]] = {}
    _auth_by_session: Dict[str, Dict[str, Dict]] = {}

    @classmethod
    def get_or_create_task(cls, order_id: str, issue_type: str = "seal_tag_missing") -> Optional[SealTagTask]:
        from agents.shared.session import get_session_key
        sess = get_session_key() or "global"
        store = cls._tasks_by_session.setdefault(sess, {})
        key = f"{order_id}_{issue_type}"
        if key not in store:
            rnd = random.Random(hash(key))
            if rnd.random() < 0.5:
                task_id = f"ST{rnd.randint(100000, 999999)}"
                store[key] = SealTagTask(task_id=task_id, order_id=order_id, issue_type=issue_type)
            else:
                return None
        return store[key]

    @classmethod
    def create_new_task(cls, order_id: str, issue_type: str, notes: str) -> SealTagTask:
        from agents.shared.session import get_session_key
        sess = get_session_key() or "global"
        store = cls._tasks_by_session.setdefault(sess, {})
        key = f"{order_id}_{issue_type}"
        from random import SystemRandom
        task_id = f"ST{SystemRandom().randint(100000, 999999)}"
        task = SealTagTask(task_id=task_id, order_id=order_id, issue_type=issue_type, creation_time=datetime.now(), notes=notes)
        store[key] = task
        return task

    @classmethod
    def verify_authenticity(cls, order_id: str) -> Dict:
        from agents.shared.session import get_session_key
        sess = get_session_key() or "global"
        store = cls._auth_by_session.setdefault(sess, {})
        if order_id not in store:
            from random import SystemRandom
            store[order_id] = {
                "verified": True,
                "verification_time": datetime.now(),
                "verification_id": f"AUTH{SystemRandom().randint(100000, 999999)}",
                "brand_verified": True,
                "seller_verified": True,
                "quality_checked": True,
            }
        return store[order_id]

    @classmethod
    def check_product_integrity(cls, order_id: str) -> Dict:
        rnd = random.Random(hash(f"integrity_{order_id}"))
        has_seal_tag = rnd.random() > 0.3
        has_brand_tag = rnd.random() > 0.1
        packaging_intact = rnd.random() > 0.2
        issues = []
        if not has_seal_tag:
            issues.append("Seal tag missing")
        if not has_brand_tag:
            issues.append("Brand tag missing")
        if not packaging_intact:
            issues.append("Packaging damaged")
        result = {
            "order_id": order_id,
            "has_seal_tag": has_seal_tag,
            "has_brand_tag": has_brand_tag,
            "packaging_intact": packaging_intact,
            "integrity_score": len([x for x in [has_seal_tag, has_brand_tag, packaging_intact] if x]) / 3 * 100,
            "issues": issues,
        }
        # no global random state reset needed
        return result


async def verify_authenticity(order_id: str) -> str:
    logger.info(f"Verifying authenticity for order: {order_id}")
    auth = SealTagDataStore.verify_authenticity(order_id)
    return (
        f"AUTHENTICITY VERIFICATION COMPLETE\n\nOrder ID: {order_id}\nVerification ID: {auth['verification_id']}\nStatus: 100% AUTHENTIC\n\n"
        "Verification Details:\n- Brand Authorization: VERIFIED\n- Seller Credentials: VERIFIED  \n- Quality Standards: PASSED\n- Source: Direct from Brand/Authorized Distributor\n\n"
        "Myntra Guarantee:\n- All products sold on Myntra are 100% genuine\n- We work directly with brands and authorized sellers\n- Every product goes through quality checks before shipping\n- We have a zero-tolerance policy for counterfeit items\n\n"
        "Your product is GUARANTEED AUTHENTIC. The missing seal tag does not affect product genuineness."
    )


async def check_task_status(order_id: str, issue_category: str = "seal_tag") -> str:
    logger.info(f"Checking task status for order {order_id}, category: {issue_category}")
    task = SealTagDataStore.get_or_create_task(order_id, f"{issue_category}_missing")
    if task is None:
        return (
            f"No existing task found for order {order_id} with seal tag issue. Given the importance of seal tags for product integrity, I recommend creating a priority task immediately."
        )
    status = task.get_resolution_status_consistent()
    return f"Task {task.task_id} Status:\n{status['message']}"


async def get_task_creation_time(order_id: str, issue_category: str = "seal_tag") -> str:
    logger.info(f"Getting task creation time for order {order_id}")
    task = SealTagDataStore.get_or_create_task(order_id, f"{issue_category}_missing")
    if task is None:
        return f"No seal tag task found for order {order_id}"
    hours_elapsed = task.get_hours_since_creation()
    creation_str = task.creation_time.strftime("%Y-%m-%d %H:%M")
    priority_str = " [CRITICAL PRIORITY]" if task.escalation_level >= 2 else " [HIGH PRIORITY]" if task.escalation_level >= 1 else ""
    return f"Task {task.task_id} created on {creation_str} ({int(hours_elapsed)} hours ago){priority_str}"


async def check_imvt_resolution(task_id: str) -> str:
    logger.info(f"Checking IMVT resolution for task {task_id}")
    from agents.shared.session import get_session_key
    sess = get_session_key() or "global"
    store = SealTagDataStore._tasks_by_session.get(sess, {})
    for task in store.values():
        if task.task_id == task_id:
            status = task.get_resolution_status_consistent()
            if not status["resolution_available"]:
                return f"IMVT resolution pending for task {task_id}. Expected within {24 - int(status['hours_elapsed'])} hours."
            return (
                """
Task ID: {task_id}
Status: APPROVED
Authenticity: VERIFIED - 100% Genuine Product

Resolution Options:
1. Full Refund - Processed within 7-10 days
2. Replacement - Expedited shipping within 24 hours
3. Partial Refund (20%) + Keep the product

Pickup will be arranged within 24-48 hours if you choose refund/replacement.
Please select your preferred resolution option.
"""
            )
    return f"Task {task_id} not found in the system."


async def check_product_integrity(order_id: str) -> str:
    logger.info(f"Checking product integrity for order {order_id}")
    integrity = SealTagDataStore.check_product_integrity(order_id)
    status_tag = "OK" if integrity["integrity_score"] >= 80 else "WARNING" if integrity["integrity_score"] >= 60 else "ISSUE"
    result = (
        f"Product Integrity Check - Order {order_id} [{status_tag}]\n\n"
        f"Integrity Score: {integrity['integrity_score']:.0f}%\n\n"
        f"Inspection Results:\n- Seal Tag: {'Present' if integrity['has_seal_tag'] else 'Missing'}\n"
        f"- Brand Tag: {'Present' if integrity['has_brand_tag'] else 'Missing'}  \n"
        f"- Packaging: {'Intact' if integrity['packaging_intact'] else 'Damaged'}\n"
    )
    if integrity["issues"]:
        result += "\nIdentified Issues:\n" + "\n".join([f"• {i}" for i in integrity["issues"]]) + "\n\nRecommendation: Create a priority task for immediate resolution."
    else:
        result += "\nNo integrity issues found."
    return result


async def create_task(order_id: str, issue_type: str, notes: str) -> str:
    logger.info(f"Creating seal tag task for order {order_id}: {issue_type}")
    existing = SealTagDataStore.get_or_create_task(order_id, issue_type)
    if existing:
        return (
            f"Task {existing.task_id} already exists for this issue. Current status: {existing.get_resolution_status_consistent()['message']}"
        )
    task = SealTagDataStore.create_new_task(order_id, issue_type, notes)
    if any(w in notes.lower() for w in ["authenticity", "fake", "genuine"]):
        task.escalation_level = 2
        resolution_time = "12 hours"
        priority = "CRITICAL PRIORITY"
    else:
        task.escalation_level = 1
        resolution_time = "24 hours"
        priority = "HIGH PRIORITY"
    return (
        f"✅ {priority} Task Created\n\nTask ID: {task.task_id}\nOrder ID: {order_id}\nIssue: {issue_type}\nPriority Level: {priority}\n\n"
        f"Your concern about the seal tag has been marked as {priority}.\nExpected resolution within {resolution_time}.\n\n🛡️ Please be assured that all Myntra products are 100% authentic.\nWe take seal tag issues very seriously as they relate to product integrity.\n\nYou will receive SMS/email updates on resolution progress."
    )


async def guide_return_creation(order_id: str, issue_reason: str = "seal_tag_missing") -> str:
    logger.info(f"Guiding return creation for seal tag issue - order {order_id}")
    return (
        f"Priority Return Process for Seal Tag Issue - Order {order_id}\n\n"
        "FAST-TRACK RETURN STEPS:\n\n"
        "1. Open Myntra App\n"
        "2. Profile → Orders → Select Order {order_id}\n"
        "3. Tap 'Return'\n"
        "4. Select affected product\n"
        "5. Primary Reason: \"Suspicion on Genuineness of Product\"\n"
        "6. Secondary Reason: \"Product seems fake\"\n"
        "7. Additional Comments: \"Seal tag Missing\"\n"
        "8. Upload photo showing missing seal tag area\n"
        "9. Submit return request\n\n"
        "INSTANT APPROVAL for seal tag issues\n"
        "PRIORITY PICKUP within 24 hours\n"
        "EXPEDITED REFUND within 3-5 days\n\n"
        "Alternative Options:\n• Call customer care: 1800-XXX-XXXX (Priority line for authenticity concerns)\n• I can create a CRITICAL task if you're unable to use the app\n\n"
        "Your concern about product integrity is our TOP PRIORITY."
    )


async def escalate_authenticity_concern(order_id: str, concern_details: str) -> str:
    logger.info(f"Escalating authenticity concern for order {order_id}")
    from random import SystemRandom
    escalation_id = f"ESC-AUTH-{SystemRandom().randint(100000, 999999)}"
    return (
        f"CRITICAL ESCALATION CREATED\n\nEscalation ID: {escalation_id}\nOrder ID: {order_id}\nType: Authenticity Concern - Seal Tag Missing\nPriority: CRITICAL - CEO Office Review\n\n"
        "Immediate Actions Taken:\n- Senior management notified\n- Quality team alerted\n- Brand partner informed\n- Priority investigation initiated\n\n"
        "Within Next 2 Hours:\n• Senior specialist will call you\n• Full order review will be conducted\n• Immediate resolution will be provided\n\n"
        "Within 24 Hours:\n• Complete investigation report\n• Full refund + compensation if any issue found\n• Direct brand verification certificate\n\nWe take authenticity extremely seriously. Your concern is being handled at the highest level.\nDirect escalation line: 1800-XXX-CRITICAL"
    )


# Exposed names used by main agent
async def check_seal_task_status(order_id: str, issue_category: str = "seal_tag") -> str:
    return await check_task_status(order_id, issue_category)


async def get_seal_task_time(order_id: str, issue_category: str = "seal_tag") -> str:
    return await get_task_creation_time(order_id, issue_category)


async def check_seal_imvt(task_id: str) -> str:
    return await check_imvt_resolution(task_id)


async def create_seal_task(order_id: str, issue_type: str, notes: str) -> str:
    return await create_task(order_id, issue_type, notes)


async def guide_seal_return(order_id: str, issue_reason: str = "seal_tag_missing") -> str:
    return await guide_return_creation(order_id, issue_reason)


__all__ = [
    "SealTagDataStore",
    "verify_authenticity",
    "check_seal_task_status",
    "get_seal_task_time",
    "check_seal_imvt",
    "check_product_integrity",
    "create_seal_task",
    "guide_seal_return",
    "escalate_authenticity_concern",
]



def clear_session_state(session_key: str) -> None:
    """Remove all seal-tag state for a given session."""
    try:
        SealTagDataStore._tasks_by_session.pop(session_key, None)
    except Exception:
        pass
    try:
        SealTagDataStore._auth_by_session.pop(session_key, None)
    except Exception:
        pass
