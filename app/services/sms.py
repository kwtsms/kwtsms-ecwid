"""SMS processing orchestration: template rendering, normalization, sending."""

import json
import re

from app.database import fetch_one, get_db, get_setting
from app.services.encryption import decrypt
from app.services.kwtsms import NO_ANSWER, KwtSMSClient
from app.utils.logger import get_logger

logger = get_logger("sms")


async def _get_store_kwtsms_client() -> KwtSMSClient | None:
    """Create a KwtSMSClient from stored credentials. Returns None if not configured."""
    username_enc = await get_setting("kwtsms_username")
    password_enc = await get_setting("kwtsms_password")

    if not username_enc or not password_enc:
        return None

    try:
        username = decrypt(username_enc)
        password = decrypt(password_enc)
    except ValueError:
        await logger.error("Failed to decrypt kwtSMS credentials")
        return None

    return KwtSMSClient(username, password)


async def _get_integration_config(event_type: str) -> dict | None:
    """Load integration config for an event type from settings."""
    raw = await get_setting(f"integration_{event_type}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


async def _get_template(event_type: str, lang: str) -> str | None:
    """Load the active template body for an event type and language."""
    row = await fetch_one(
        "SELECT body FROM templates WHERE event_type = ? AND lang = ? AND is_active = 1",
        (event_type, lang),
    )
    return row["body"] if row else None


def clean_name(name) -> str:
    """Buyers type their own name: keep links and markup out of an SMS sent under the store's Sender ID."""
    name = re.sub(r"[<>/\\:.\x00-\x1f\x7f]+", " ", str(name or ""))
    return " ".join(name.split())[:30].strip()


# Ecwid sends status codes (AWAITING_PAYMENT); the customer reads these words
STATUS_NAMES = {
    "AWAITING_PAYMENT": ("awaiting payment", "بانتظار الدفع"),
    "PAID": ("paid", "مدفوع"),
    "CANCELLED": ("cancelled", "ملغي"),
    "REFUNDED": ("refunded", "تم رد المبلغ"),
    "PARTIALLY_REFUNDED": ("partially refunded", "تم رد جزء من المبلغ"),
    "INCOMPLETE": ("incomplete", "غير مكتمل"),
    "AWAITING_PROCESSING": ("awaiting processing", "بانتظار التجهيز"),
    "PROCESSING": ("being prepared", "قيد التجهيز"),
    "SHIPPED": ("shipped", "تم الشحن"),
    "OUT_FOR_DELIVERY": ("out for delivery", "خرج للتوصيل"),
    "READY_FOR_PICKUP": ("ready for pickup", "جاهز للاستلام"),
    "DELIVERED": ("delivered", "تم التوصيل"),
    "WILL_NOT_DELIVER": ("will not be delivered", "لن يتم التوصيل"),
    "RETURNED": ("returned", "تم الإرجاع"),
}


def status_name(code: str, lang: str, custom: dict | None = None) -> str:
    """Status in the words of the SMS language; the store's own name for a custom status."""
    own = (custom or {}).get(code)
    if own:
        return clean_name(own.get(lang) or own["name"])
    names = STATUS_NAMES.get(code)
    if names:
        return names[1 if lang == "ar" else 0]
    # an unknown code means nothing to a customer
    return ("محدثة" if lang == "ar" else "updated") if code else ""


def render_template(template_body: str, order: dict, store_name: str = "", lang: str = "en", status: str = "") -> str:
    """Replace placeholders in a template with order data.

    Supported placeholders: {order_id}, {customer_name}, {total},
    {status}, {tracking}, {store_name}, {currency}, {date}.

    status is the code that changed; without it the payment status is shown.
    """
    placeholders = {
        "{order_id}": str(order.get("order_number", order.get("orderNumber", ""))),
        "{customer_name}": clean_name(order.get("customer_name", order.get("shippingPerson", {}).get("name", "Customer"))),
        "{total}": str(order.get("total", "")),
        "{currency}": order.get("currency", ""),
        "{status}": status_name(status or order.get("payment_status", ""), lang, order.get("status_names")),
        "{tracking}": order.get("tracking_number", order.get("trackingNumber", "")),
        "{store_name}": store_name or order.get("store_name", ""),
        "{date}": order.get("createDate", order.get("date", "")),
    }

    result = template_body
    for key, value in placeholders.items():
        result = result.replace(key, str(value) if value else "")

    return result


def _no_answer() -> dict:
    return {"success": False, "unknown": True, "error": NO_ANSWER, "error_code": "no_answer"}


async def _open_log(event_type: str, recipient: str, message: str, template_key: str) -> int:
    """Insert the sms_log row before sending, as 'unknown': a crash or restart mid-send still leaves a trace."""
    async with get_db() as db:
        cursor = await db.execute(
            "INSERT INTO sms_log (event_type, recipient, message, template_key, status, api_response) "
            "VALUES (?, ?, ?, ?, 'unknown', ?)",
            (event_type, recipient, message, template_key, json.dumps(_no_answer())),
        )
        await db.commit()
        return cursor.lastrowid


async def _close_log(log_id: int, result: dict) -> None:
    """Write the outcome of a send into its sms_log row."""
    if result.get("unknown"):
        status = "unknown"
    elif not result.get("success"):
        status = "failed"
    else:
        status = "test" if result.get("test") else "sent"

    async with get_db() as db:
        await db.execute(
            "UPDATE sms_log SET status = ?, api_response = ?, msg_id = ?, points_charged = ?, balance_after = ? "
            "WHERE id = ?",
            (
                status,
                # no full number in the stored answer: the log API masks the recipient column
                json.dumps({k: v for k, v in result.items() if k != "phone"}),
                result.get("msg_id", ""),
                result.get("points_charged", 0),
                result.get("balance_after", 0),
                log_id,
            ),
        )
        await db.commit()


async def send_logged(
    client: KwtSMSClient,
    phone: str,
    message: str,
    sender_id: str,
    test: bool,
    event_type: str,
    template_key: str,
) -> dict:
    """The only way a message is sent: one log row, one call to client.send, never a repeat."""
    log_id = await _open_log(event_type, phone, message, template_key)
    try:
        result = await client.send(phone, message, sender_id, test=test)
    except Exception as e:
        result = _no_answer()
        await logger.error(f"Send failed: {type(e).__name__}")
    try:
        await _close_log(log_id, result)
    except Exception as e:
        # the row stays 'unknown'; the caller still gets the real outcome
        await logger.error(f"Could not update the SMS log: {type(e).__name__}")
    return result


async def send_notification(phone: str, message: str, event_type: str, template_key: str) -> dict:
    """Send a single SMS notification through the full pipeline."""
    client = await _get_store_kwtsms_client()
    if not client:
        await logger.error("kwtSMS client not configured, skipping send")
        return {"success": False, "error": "Gateway not configured"}

    sender_id = await get_setting("kwtsms_sender_id") or ""
    if not sender_id:
        await logger.error("No Sender ID configured, skipping send")
        return {"success": False, "error": "No Sender ID configured"}

    test_mode = (await get_setting("test_mode") or "1") == "1"

    try:
        return await send_logged(client, phone, message, sender_id, test_mode, event_type, template_key)
    finally:
        await client.close()


async def _send_event(order: dict, config: dict, rendered: str, event_type: str, lang: str) -> list[dict]:
    """Send one event's text to the recipients the merchant chose: customer, admin or both."""
    recipient_type = config.get("recipient", "both")
    results = []

    # Send to customer
    if recipient_type in ("customer", "both"):
        customer_phone = order.get("customer_phone", "")
        if customer_phone:
            result = await send_notification(customer_phone, rendered, event_type, f"{event_type}_{lang}")
            results.append(result)
        else:
            await logger.warning(f"No customer phone found for {event_type}")

    # Send to admin
    if recipient_type in ("admin", "both"):
        admin_phones_raw = await get_setting("admin_phones") or ""
        for phone in [p.strip() for p in admin_phones_raw.split(",") if p.strip()]:
            result = await send_notification(phone, rendered, event_type, f"{event_type}_{lang}")
            results.append(result)

    return results


async def process_order_created(order: dict, store_name: str = "") -> list[dict]:
    """Process an order.created event. Send SMS to customer and/or admin."""
    config = await _get_integration_config("order.created")
    if not config or not config.get("enabled", True):
        await logger.info("order.created is disabled, skipping")
        return []

    lang = await get_setting("default_language") or "en"
    template_body = await _get_template("order.created", lang)
    if not template_body:
        await logger.warning(f"No active template for order.created/{lang}")
        return []

    rendered = render_template(template_body, order, store_name, lang)
    return await _send_event(order, config, rendered, "order.created", lang)


async def process_order_updated(order: dict, event_data: dict | None = None, store_name: str = "") -> list[dict]:
    """Process an order.updated event. Detect payment or fulfillment changes."""
    results = []
    event_data = event_data or {}

    # Determine what changed
    new_payment = event_data.get("newPaymentStatus", "")
    old_payment = event_data.get("oldPaymentStatus", "")
    new_fulfillment = event_data.get("newFulfillmentStatus", "")
    old_fulfillment = event_data.get("oldFulfillmentStatus", "")

    lang = await get_setting("default_language") or "en"

    # Payment status changed
    if new_payment and new_payment != old_payment:
        config = await _get_integration_config("order.payment_updated")
        if config and config.get("enabled", True):
            template_body = await _get_template("order.payment_updated", lang)
            if template_body:
                order["payment_status"] = new_payment
                rendered = render_template(template_body, order, store_name, lang, new_payment)
                results += await _send_event(order, config, rendered, "order.payment_updated", lang)

    # Fulfillment status changed
    if new_fulfillment and new_fulfillment != old_fulfillment:
        config = await _get_integration_config("order.fulfillment_updated")
        if config and config.get("enabled", True):
            # Check if this specific status is enabled
            enabled_statuses = config.get("fulfillment_statuses", [])
            if not enabled_statuses or new_fulfillment in enabled_statuses:
                template_body = await _get_template("order.fulfillment_updated", lang)
                if template_body:
                    order["fulfillment_status"] = new_fulfillment
                    rendered = render_template(template_body, order, store_name, lang, new_fulfillment)
                    results += await _send_event(order, config, rendered, "order.fulfillment_updated", lang)

    return results
