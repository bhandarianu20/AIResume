"""
Routing Agent tools - extracted order utilities
These tools are used by both the MCP server and fallback static tools
"""

import os
import json
import logging
from pathlib import Path
from typing import Any, Dict, List
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

logger = logging.getLogger(__name__)


def extract_order_ids(message: str) -> List[str]:
    """Extract order IDs from a message using various patterns"""
    import re
    patterns = [
        r"\b\d{5,10}\b",
        r"\b[A-Z]{2,3}\d{5,8}\b",
        r"\border[\s#:]*(\w+)\b",
        r"#\w+",
    ]
    order_ids: List[str] = []
    for pattern in patterns:
        order_ids.extend(re.findall(pattern, message, re.IGNORECASE))
    cleaned: List[str] = []
    for oid in order_ids:
        oid = oid.replace('#', '').replace('order', '').replace('Order', '').replace(':', '').strip()
        if oid and len(oid) >= 5:
            cleaned.append(oid)
    # Return unique ids
    seen = set()
    uniq: List[str] = []
    for oid in cleaned:
        if oid not in seen:
            seen.add(oid)
            uniq.append(oid)
    return uniq


async def extract_order_information(user_message: str) -> str:
    """Extract order information from user message"""
    logger.info("Extracting order information from message")
    order_ids = extract_order_ids(user_message)
    return (
        f"Found order ID(s): {', '.join(order_ids)}" if order_ids else "No order IDs found in the message. Will need to ask customer for order details."
    )


def _build_full_orders_details(orders: Dict[str, Any], limit: int = 10) -> str:
    """Build full order details for LLM context with explicit labels.

    Important: Always label and list all known dates so the model doesn't infer
    delivery from the order date. Include (when present):
      - Ordered (order_date)
      - Expected Ship (expected_ship_date)
      - Expected Delivery (expected_delivery)
      - Delivered (delivery_date)
      - Pickup (pickup_date)
    """
    if not orders:
        return "No orders found for this customer."
    
    lines = ["CUSTOMER'S ORDER DETAILS:"]
    count = 0
    
    for order_id, order in orders.items():
        if count >= limit:
            lines.append(f"\n... and {len(orders) - count} more orders")
            break
            
        lines.append(f"\nOrder ID: {order_id}")
        lines.append(f"  Status: {order.get('status', 'Unknown')}")
        lines.append(f"  Ordered: {order.get('order_date', 'Unknown')}")
        eship = order.get('expected_ship_date') or order.get('expected_ship')
        if eship:
            lines.append(f"  Expected Ship: {eship}")
        edel = order.get('expected_delivery')
        if edel:
            lines.append(f"  Expected Delivery: {edel}")
        ddate = order.get('delivery_date')
        if ddate:
            lines.append(f"  Delivered: {ddate}")
        pdate = order.get('pickup_date')
        if pdate:
            lines.append(f"  Pickup: {pdate}")
        lines.append(f"  Total Amount: ₹{order.get('total_amount', 0):,.2f}")
            
        # List all items with full details
        items = order.get("items", [])
        if items:
            lines.append("  Items:")
            for idx, item in enumerate(items, 1):
                lines.append(f"    {idx}. {item.get('product', 'Unknown Product')}")
                lines.append(f"       Brand: {item.get('brand', 'Unknown')}")
                lines.append(f"       Color: {item.get('color', 'N/A')}")
                lines.append(f"       Size: {item.get('size', 'N/A')}")
                lines.append(f"       Quantity: {item.get('quantity', 1)}")
                lines.append(f"       Price: ₹{item.get('price', 0):,.2f}")
        
        count += 1
    
    return "\n".join(lines)


def _build_compact_orders_summary(orders: Dict[str, Any], limit: int = 10) -> str:
    """Build a compact summary with explicit labels to prevent confusion.

    Format per order:
      - [ID: <order_id>] Status: <status> | Ordered: <order_date> | Delivered: <delivery_date> | Expected Delivery: <expected_delivery> | Expected Ship: <expected_ship_date> | Items: <item1, item2>
    Only include the fields that exist for that order.

    IMPORTANT: For each order, include a canonical identifier [ID: <order_id>].
    When calling tools that require order_id, the LLM must use exactly the value inside [ID: ...].
    """
    if not orders:
        return ""
    lines: List[str] = [
        "CUSTOMER'S RECENT ORDERS:",
        "Use the exact value in [ID: ...] when calling any tool that requires order_id.",
    ]
    count = 0
    for order_id, order in orders.items():
        if count >= limit:
            break
        parts: List[str] = []
        status = order.get("status", "Unknown")
        parts.append(f"Status: {status}")
        ordered = order.get("order_date")
        if ordered:
            parts.append(f"Ordered: {ordered}")
        delivered = order.get("delivery_date")
        if delivered:
            parts.append(f"Delivered: {delivered}")
        expected_delivery = order.get("expected_delivery")
        if expected_delivery:
            parts.append(f"Expected Delivery: {expected_delivery}")
        expected_ship = order.get("expected_ship_date") or order.get("expected_ship")
        if expected_ship:
            parts.append(f"Expected Ship: {expected_ship}")
        pickup = order.get("pickup_date")
        if pickup:
            parts.append(f"Pickup: {pickup}")

        # Items summary (brief)
        items = order.get("items", []) or []
        item_bits: List[str] = []
        for item in items[:5]:
            name = item.get("product", "")
            color = item.get("color", "")
            bit = f"{name}{f' ({color})' if color else ''}"
            if bit.strip():
                item_bits.append(bit)
        if item_bits:
            parts.append(f"Items: {', '.join(item_bits)}")

        lines.append(f"- [ID: {order_id}] " + " | ".join(parts))
        count += 1
    return "\n".join(lines)


async def fetch_recent_orders(limit: int = 10) -> Dict[str, Any]:
    """
    Read recent orders JSON and return both orders and a compact summary.
    
    Return shape:
      { 'orders': <dict keyed by order_id>, 'summary': <short text> }
    """
    try:
        env_path = os.getenv("ORDER_DB_PATH")
        candidates = []
        if env_path:
            candidates.append(Path(env_path))
        
        # Find the data directory relative to this file
        # This file is at: myntra/src/agents/routing/mcp/tools.py
        # Data is at: myntra/src/data/user_orders.json
        current_file = Path(__file__).resolve()
        src_root = current_file.parents[3]  # Up to src/
        
        # Preferred location
        candidates.append(src_root / "data" / "user_orders.json")
        
        # Backward compatibility paths
        base = current_file.parents[4]  # Up to myntra/
        candidates.append(base / "data" / "user_orders.json")
        candidates.append(Path.cwd() / "myntra" / "data" / "user_orders.json")
        
        order_file = next((p for p in candidates if p and p.exists()), None)
        if not order_file:
            logger.warning("No order DB file found for recent orders")
            return {"orders": {}, "details": "", "summary": ""}
            
        with open(order_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            logger.info(f"Loaded {len(data)} orders from {order_file}")
            
        orders: Dict[str, Any] = {}
        for order in data.get("orders", []):
            order_id = order.get("order_id")
            if not order_id:
                continue
            items_summary = []
            colors_list = []
            brands_list = []
            total_items = 0
            for item in order.get("items", []):
                items_summary.append(f"{item.get('product', 'Unknown')} ({item.get('color', '')})")
                colors_list.append(item.get("color", ""))
                brands_list.append(item.get("brand", ""))
                total_items += item.get("quantity", 1)
            order_info = {
                "id": order_id,
                "order_date": order.get("order_date"),
                "status": order.get("status"),
                "total_amount": order.get("total_amount"),
                "items": order.get("items", []),
                "items_count": len(order.get("items", [])),
                "total_quantity": total_items,
                "product": ", ".join(items_summary),
                "brand": ", ".join(set(brands_list)),
                "color": ", ".join(set(colors_list)),
            }
            if order.get("delivery_date"):
                order_info["delivery_date"] = order.get("delivery_date")
            if order.get("expected_delivery"):
                order_info["expected_delivery"] = order.get("expected_delivery")
            if order.get("expected_ship_date"):
                order_info["expected_ship_date"] = order.get("expected_ship_date")
            if order.get("pickup_date"):
                order_info["pickup_date"] = order.get("pickup_date")
            if order.get("tracking_number"):
                order_info["tracking_number"] = order.get("tracking_number")
            if order.get("return_reason"):
                order_info["return_reason"] = order.get("return_reason")
            if order.get("refund_status"):
                order_info["refund_status"] = order.get("refund_status")
            orders[order_id] = order_info
            
        # Build full details and a compact summary
        details = _build_full_orders_details(orders, limit=limit)
        summary = _build_compact_orders_summary(orders, limit=limit)
        logger.info(f"Deepanshu's log: Order Details Length: {len(details)} chars")
        logger.info(f"Fetched {len(orders)} recent orders from {order_file}")
        return {"orders": orders, "details": details, "summary": summary}
    except Exception as e:
        logger.error(f"Failed to fetch recent orders: {e}")
        return {"orders": {}, "details": "", "summary": ""}
