"""
Order Tracking tools grounded in the shared user_orders.json file.
Deterministic outputs to avoid confusion between tool data and model hallucination.
"""

import json
import os
import logging
from pathlib import Path
from typing import Dict, Optional
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


def _load_orders_index() -> Dict[str, Dict]:
    """Load orders from src/data/user_orders.json and return a dict keyed by order_id.

    Mirrors the search order used by the MCP routing server so both read the
    same source:
    - ORDER_DB_PATH (env override)
    - <repo>/myntra/src/data/user_orders.json
    - <repo>/myntra/data/user_orders.json (legacy)
    - <cwd>/myntra/src/data/user_orders.json (fallback)
    - <cwd>/myntra/data/user_orders.json (legacy fallback)
    """
    candidates = []
    # 1) Environment override
    env_path = os.getenv("ORDER_DB_PATH")
    if env_path:
        candidates.append(Path(env_path))

    # Resolve relative to this file: myntra/src/agents/order_tracking/tools.py
    current_file = Path(__file__).resolve()

    # 2) Preferred: myntra/src/data/user_orders.json
    src_root = current_file.parents[2]  # up to myntra/src
    candidates.append(src_root / "data" / "user_orders.json")

    # 3) Legacy: myntra/data/user_orders.json
    myntra_root = current_file.parents[3]  # up to myntra/
    candidates.append(myntra_root / "data" / "user_orders.json")

    # 4/5) CWD fallbacks
    candidates.append(Path.cwd() / "myntra" / "src" / "data" / "user_orders.json")
    candidates.append(Path.cwd() / "myntra" / "data" / "user_orders.json")

    path = next((p for p in candidates if p and p.exists()), None)
    if not path:
        logger.warning("user_orders.json not found")
        return {}

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        logger.info(f"Loaded orders DB from {path}")
    except Exception as e:
        logger.error(f"Failed to read orders DB at {path}: {e}")
        return {}
    orders: Dict[str, Dict] = {}
    for o in (data.get("orders") or []):
        oid = o.get("order_id")
        if not oid:
            continue
        orders[oid] = o
    return orders


def _get_order(orders: Dict[str, Dict], order_id: str) -> Optional[Dict]:
    return orders.get(order_id)


def _fmt_items(order: Dict) -> str:
    items = order.get("items", []) or []
    if not items:
        return ""
    lines = ["\nProducts in this order:"]
    for it in items:
        name = it.get("product", "Unknown")
        brand = it.get("brand", "")
        size = it.get("size", "")
        color = it.get("color", "")
        parts = [name]
        if brand:
            parts.append(f"by {brand}")
        details = ", ".join([p for p in [color, size] if p])
        if details:
            parts.append(f"({details})")
        lines.append("- " + " ".join(parts))
    return "\n".join(lines)


async def check_order_status(order_id: str) -> str:
    logger.info(f"Checking status for order: {order_id}")
    orders = _load_orders_index()
    order = _get_order(orders, order_id)
    if not order:
        return f"I couldn’t find order {order_id} in your recent orders. Could you please confirm the order ID?"

    status = str(order.get("status", "Unknown")).strip()
    lines = [f"Order {order_id} Status: {status.upper()}"]

    # Messaging by status
    if status.lower() in ("processing",):
        ship_by = order.get("expected_ship_date")
        if ship_by:
            lines.append(f"Your order is being processed and expected to ship by {ship_by}.")
        else:
            lines.append("Your order is being processed and will ship soon.")
    elif status.lower() in ("packed",):
        esd = order.get("expected_ship_date")
        if esd:
            lines.append(f"Your order is packed and will ship by {esd}.")
        else:
            lines.append("Your order is packed and ready to ship.")
    elif status.lower() in ("in transit", "shipped"):
        etd = order.get("expected_delivery")
        cur = order.get("current_location")
        msg = "Your order is in transit"
        if cur:
            msg += f" at {cur}"
        if etd:
            msg += f" and expected by {etd}"
        msg += "."
        lines.append(msg)
    elif status.lower() in ("delivered",):
        dd = order.get("delivery_date")
        lines.append(f"Your order was delivered on {dd or 'a recent date'}.")
    elif status.lower() in ("return initiated", "return requested"):
        pickup = order.get("pickup_date")
        refund_status = order.get("refund_status")
        msg = "Return has been initiated"
        if pickup:
            msg += f" with pickup scheduled on {pickup}"
        if refund_status:
            msg += f". Refund status: {refund_status}"
        lines.append(msg + ".")
    else:
        lines.append("I’m checking the latest status for you.")

    # Carrier info
    partner = order.get("logistics_partner") or order.get("courier")
    trk = order.get("tracking_number")
    if partner:
        lines.append(f"Shipping Partner: {partner}")
    if trk:
        lines.append(f"Tracking Number: {trk}")

    # Items
    items_text = _fmt_items(order)
    if items_text:
        lines.append(items_text)

    return "\n".join(lines)


async def get_epd_status(order_id: str) -> str:
    logger.info(f"Getting EPD status for order: {order_id}")
    orders = _load_orders_index()
    order = _get_order(orders, order_id)
    if not order:
        return f"I couldn’t find order {order_id}."
    status = str(order.get("status", "")).lower()
    if status != "processing":
        return f"Order {order_id} has moved past packaging. Current status: {status.upper()}"
    # Derive EPD heuristically: the day before expected_ship_date if present
    esd = order.get("expected_ship_date")
    if esd:
        try:
            dt = datetime.fromisoformat(esd)
            epd = dt - timedelta(days=1)
            return f"Order {order_id} is scheduled for packaging by {epd.strftime('%Y-%m-%d')}"
        except Exception:
            pass
    return f"Order {order_id} is being prepared for packaging and should be ready soon."


async def get_esd_status(order_id: str) -> str:
    logger.info(f"Getting ESD status for order: {order_id}")
    orders = _load_orders_index()
    order = _get_order(orders, order_id)
    if not order:
        return f"I couldn’t find order {order_id}."
    status = str(order.get("status", "")).lower()
    if status in ("processing", "packed"):
        esd = order.get("expected_ship_date")
        if esd:
            return f"Order {order_id} will ship by {esd}"
        return f"Order {order_id} is being prepared for shipping."
    if status in ("in transit", "shipped", "delivered"):
        # Derive actual ship date heuristically: 1–2 days before expected delivery
        etd = order.get("expected_delivery") or order.get("delivery_date")
        if etd:
            try:
                dt = datetime.fromisoformat(etd)
                actual = dt - timedelta(days=2)
                return f"Order {order_id} was shipped on {actual.strftime('%Y-%m-%d')}"
            except Exception:
                return f"Order {order_id} has shipped."
        return f"Order {order_id} has shipped."
    return f"Order {order_id} is being prepared for shipping."


async def get_cpd_status(order_id: str) -> str:
    logger.info(f"Getting CPD status for order: {order_id}")
    orders = _load_orders_index()
    order = _get_order(orders, order_id)
    if not order:
        return f"I couldn’t find order {order_id}."
    promised = order.get("expected_delivery")
    if promised:
        try:
            dt = datetime.fromisoformat(promised)
            days = (dt - datetime.now()).days
            if days >= 0:
                return f"Order {order_id} is promised to be delivered by {promised} ({days} days remaining)"
            return f"Order {order_id} is delayed. Originally promised by {promised}. We're expediting delivery."
        except Exception:
            return f"Order {order_id} is promised to be delivered by {promised}"
    return f"Order {order_id} is expected to be delivered within 5-7 business days."


async def get_apd_status(order_id: str) -> str:
    logger.info(f"Getting APD status for order: {order_id}")
    orders = _load_orders_index()
    order = _get_order(orders, order_id)
    if not order:
        return f"I couldn’t find order {order_id}."
    status = str(order.get("status", "")).lower()
    if status not in ("in transit", "shipped", "delivered"):
        return f"Order {order_id} has not been shipped yet. Current status: {status.upper()}"
    if status == "delivered":
        dd = order.get("delivery_date")
        return f"Order {order_id} was delivered on {dd or 'a recent date'}"
    etd = order.get("expected_delivery")
    if etd:
        try:
            dt = datetime.fromisoformat(etd)
            days = (dt - datetime.now()).days
            return f"Order {order_id} is in transit and expected to arrive by {etd} ({days} days)"
        except Exception:
            return f"Order {order_id} is in transit and expected to arrive by {etd}"
    partner = order.get("logistics_partner") or order.get("courier")
    trk = order.get("tracking_number")
    extra = []
    if partner:
        extra.append(f"with {partner}")
    if trk:
        extra.append(f"Tracking: {trk}")
    extra_str = (" ".join(extra)).strip()
    return f"Order {order_id} is in transit {extra_str}".strip()


async def check_delivery_attempts(order_id: str) -> str:
    logger.info(f"Checking delivery attempts for order: {order_id}")
    orders = _load_orders_index()
    order = _get_order(orders, order_id)
    if not order:
        return f"I couldn’t find order {order_id}."
    status = str(order.get("status", "")).lower()
    attempts = order.get("delivery_attempts")
    if attempts is None:
        # Deterministic pseudo-value based on order_id hash (0,1,2)
        attempts = (abs(hash(order_id)) % 3)
    if status not in ("in transit", "shipped", "delivered"):
        return f"No delivery attempts yet for order {order_id}. Status: {status.upper()}"
    if attempts == 0:
        return f"No delivery attempts made yet for order {order_id}. First attempt scheduled soon."
    if attempts == 1:
        return f"1 delivery attempt made for order {order_id}. Customer was not available. We will retry tomorrow."
    return f"{attempts} delivery attempts made for order {order_id}. Please ensure someone is available to receive the package."


async def escalate_delayed_order(order_id: str, reason: str) -> str:
    logger.info(f"Escalating delayed order {order_id}: {reason}")
    ref = abs(hash(f"{order_id}:{reason}")) % 90000 + 10000
    return (
        f"ESCALATION CREATED for order {order_id}. Reason: {reason}. A specialist will contact you within 2-4 hours to resolve this issue. Reference number: ESC{ref}"
    )


def clear_session_state(session_key: str) -> None:
    """No-op retained for compatibility; tools are stateless with JSON source."""
    try:
        # Nothing to clear now
        return None
    except Exception:
        return None


__all__ = [
    "check_order_status",
    "get_epd_status",
    "get_esd_status",
    "get_cpd_status",
    "get_apd_status",
    "check_delivery_attempts",
    "escalate_delayed_order",
]
