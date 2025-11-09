"""
Human (Senior Specialist) tools (self-contained).
"""

import random
import logging
from typing import Dict, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class HumanAgentPowers:
    @staticmethod
    def generate_case_id() -> str:
        from random import SystemRandom
        return f"CASE-{datetime.now().strftime('%Y%m%d')}-{SystemRandom().randint(10000, 99999)}"

    @staticmethod
    def calculate_compensation(order_value: float = None, issue_severity: str = "medium") -> Dict:
        if order_value is None:
            order_value = random.Random().uniform(500, 5000)
        rates = {"low": 0.1, "medium": 0.2, "high": 0.3, "critical": 0.5}
        rate = rates.get(issue_severity, 0.2)
        amount = order_value * rate
        amount = round(amount / 50) * 50
        amount = max(amount, 200)
        return {
            "order_value": order_value,
            "severity": issue_severity,
            "compensation_amount": amount,
            "compensation_type": "voucher" if amount < 1000 else "refund_credit",
        }


async def approve_refund(order_id: str, amount: Optional[float] = None, reason: str = "Customer satisfaction") -> str:
    logger.info(f"Approving refund for order {order_id}: {amount if amount else 'full'}")
    case_id = HumanAgentPowers.generate_case_id()
    if amount:
        refund_amount = amount
        refund_type = "PARTIAL"
    else:
        from random import SystemRandom
        refund_amount = SystemRandom().uniform(500, 5000)
        refund_type = "FULL"
    return (
        f"REFUND APPROVED BY SENIOR SPECIALIST\n\n"
        f"Case ID: {case_id}\nOrder ID: {order_id}\nRefund Type: {refund_type} REFUND\nAmount: ₹{refund_amount:.2f}\nReason: {reason}\n\n"
        "Processing Details:\n• Approval Authority: Senior Specialist Override\n• Processing Time: 2-3 business days (expedited)\n• Refund Method: Original payment source\n• Notification: SMS & Email confirmation sent\n\n"
        "Additional Benefits:\n• No return required - Keep the product\n• 20% discount coupon for next purchase\n• Priority customer status upgraded\n\n"
        "This refund has been approved under special authority due to the inconvenience caused.\nWe sincerely apologize for the experience you've had."
    )


async def approve_replacement(order_id: str, expedited: bool = True, product_upgrade: bool = False) -> str:
    logger.info(f"Approving replacement for order {order_id}: expedited={expedited}")
    case_id = HumanAgentPowers.generate_case_id()
    delivery_time = "24 hours" if expedited else "2-3 days"
    result = (
        f"REPLACEMENT APPROVED WITH PRIORITY\n\nCase ID: {case_id}\nOrder ID: {order_id}\n"
        f"Type: {'EXPEDITED' if expedited else 'STANDARD'} REPLACEMENT\nDelivery: Within {delivery_time}\n\n"
        f"Special Arrangements:\n• Shipping: {'Same-day dispatch via BlueDart Express' if expedited else 'Priority shipping'}\n"
        "• Quality Check: Pre-verified by senior QC team\n• Packaging: Premium packaging with all tags verified"
    )
    if product_upgrade:
        result += "\n• UPGRADE APPROVED: Next tier product at no extra cost\n• Additional accessories included as apology"
    result += (
        f"\n\nReturn Process:\n• No need to return defective product immediately\n"
        f"• Pickup arranged after replacement delivery\n• Extended 15-day return window\n\n"
        f"Track your replacement: myntra.com/track/{case_id}\nDirect support line: 1800-XXX-PRIORITY"
    )
    return result


async def provide_compensation(order_id: str, compensation_type: str = "auto", issue_severity: str = "medium") -> str:
    logger.info(f"Providing compensation for order {order_id}: {compensation_type}")
    comp = HumanAgentPowers.calculate_compensation(issue_severity=issue_severity)
    if compensation_type == "voucher" or (compensation_type == "auto" and comp["compensation_amount"] < 1000):
        from random import SystemRandom
        return (
            f"COMPENSATION VOUCHER ISSUED\n\nOrder ID: {order_id}\nVoucher Amount: ₹{comp['compensation_amount']:.0f}\n"
            f"Voucher Code: MYN{SystemRandom().randint(100000, 999999)}\nValidity: 6 months\n\n"
            "How to Use:\n• Automatically applied to your account\n• No minimum purchase required\n• Can be combined with other offers\n• Valid on all products including sale items\n\n"
            "Additional Perks:\n• Free shipping on next 3 orders\n• Early access to upcoming sales\n• Myntra Insider points doubled for next purchase"
        )
    if compensation_type == "discount" or compensation_type == "auto":
        discount_percent = min(50, int(comp["compensation_amount"] / 100))
        from random import SystemRandom
        return (
            f"SPECIAL DISCOUNT AUTHORIZED\n\nOrder ID: {order_id}\nDiscount: {discount_percent}% OFF\n"
            f"Discount Code: SORRY{SystemRandom().randint(1000, 9999)}\nValid for: Next 5 purchases\n\n"
            "Special Benefits:\n• Stackable with sale prices\n• No maximum discount limit\n• Valid on premium brands\n• Extended return window (60 days)\n\n"
            "VIP Privileges Added:\n• Priority customer support\n• Free alterations on all orders\n• Exclusive preview of new collections"
        )
        from random import SystemRandom
        return (
            f"MYNTRA CREDIT ADDED\n\nOrder ID: {order_id}\nCredit Amount: ₹{comp['compensation_amount']:.0f}\n"
            f"Credit ID: CR{SystemRandom().randint(100000, 999999)}\n\n"
        "Credit Benefits:\n• Instantly added to wallet\n• No expiry date\n• Higher value than vouchers\n• Can be withdrawn to bank (T&C apply)\n\n"
        "Account Upgraded:\n• Myntra VIP status for 1 year\n• Free premium delivery on all orders\n• Dedicated relationship manager assigned"
    )


async def escalate_to_management(order_id: str, issue_summary: str) -> str:
    logger.info(f"Escalating to management: {order_id}")
    from random import SystemRandom
    escalation_id = f"MGT-{SystemRandom().randint(100000, 999999)}"
    return (
        f"MANAGEMENT ESCALATION INITIATED\n\nEscalation ID: {escalation_id}\nOrder ID: {order_id}\n"
        "Level: C-Suite / Director Level\nPriority: HIGHEST - Board Review if needed\n\n"
        "Immediate Actions:\n- Case assigned to Vice President - Customer Experience\n- Brand head notified for quality review\n- Legal team informed (if applicable)\n- PR team on standby\n\n"
        "Within 1 Hour:\n• Director-level executive will personally call you\n• Full investigation team deployed\n• Preliminary resolution offered\n\n"
        "Within 4 Hours:\n• Complete root cause analysis\n• Compensation package prepared\n• Long-term resolution implemented\n• Personal apology from senior management\n\n"
        "Within 24 Hours:\n• Written response from CEO office\n• Systematic changes implemented to prevent recurrence\n• Follow-up by executive team\n\n"
        "Direct Executive Hotline: 1800-CEO-DESK\nEmail: executive.escalations@myntra.com\n\nYour experience matters to us at the highest level. We are committed to not just resolving this issue but ensuring it never happens again."
    )


async def create_special_resolution(order_id: str, customer_request: str) -> str:
    logger.info(f"Creating special resolution for order {order_id}")
    from random import SystemRandom
    resolution_id = f"SPECIAL-{SystemRandom().randint(100000, 999999)}"
    return (
        f"⭐ SPECIAL RESOLUTION PACKAGE CREATED\n\nResolution ID: {resolution_id}\nOrder ID: {order_id}\nRequest: {customer_request}\n\n"
        "Approved Special Arrangements:\n- Full refund without return requirement\n- Replacement product of your choice (any brand)\n- ₹2000 compensation voucher\n- 1-year Myntra Premium membership (₹999 value)\n- Personal shopper service for next purchase\n- Direct line to senior management\n\n"
        "Custom Solutions Available:\n• Exchange with any product regardless of price difference\n• Bundle deals at 50% off\n• Access to exclusive collections\n• Custom alterations and modifications\n\nYour dedicated specialist: {resolution_id}@myntra.com\nAvailable 24/7 for any assistance."
    )


async def issue_formal_apology(order_id: str, customer_name: str = "Valued Customer") -> str:
    logger.info(f"Issuing formal apology for order {order_id}")
    return (
        f"FORMAL APOLOGY FROM MYNTRA LEADERSHIP\n\nDear {customer_name},\n\n"
        f"On behalf of the entire Myntra team and senior management, I want to personally apologize for the experience you've had with order {order_id}.\n\n"
        "This is not the standard of service we strive for, and we take full responsibility for the inconvenience caused to you. Your experience has been escalated to our board level for review, and we are implementing immediate changes to prevent such issues in the future.\n\n"
        "As a gesture of our sincere apology, we have:\n• Processed a full refund regardless of product condition\n• Added ₹3000 credit to your account\n• Upgraded you to lifetime VIP status\n• Assigned a personal relationship manager\n\n"
        "We value your trust in Myntra and are committed to rebuilding it. I personally guarantee that your future experiences with us will reflect the premium service you deserve.\n\n"
        "If you need anything at all, please don't hesitate to reach out to me directly.\n\nSincerely,\n\n[Senior Vice President]\nCustomer Experience & Operations\nMyntra\n\nDirect: executive.office@myntra.com\nPersonal commitment to your satisfaction"
    )


__all__ = [
    "approve_refund",
    "approve_replacement",
    "provide_compensation",
    "escalate_to_management",
    "create_special_resolution",
    "issue_formal_apology",
]
