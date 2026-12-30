"""Ecwid webhook event handler."""

import asyncio
import json
import time
from typing import Callable

from fastapi import APIRouter, Request, Response

from app.config import get_settings
from app.database import execute_query, get_db, get_setting
from app.models import EcwidWebhookPayload
from app.services.ecwid import EcwidClient, verify_webhook_signature
from app.services.sms import process_order_created, process_order_updated
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger("webhook")

# How long a taken event id is remembered. Ecwid repeats an event for 24 hours.
_EVENT_MEMORY = "-30 days"
_MAX_EVENT_AGE = 48 * 3600


async def _claim_event(event_id: str) -> bool:
    """True only for the first delivery of an event id."""
    async with get_db() as db:
        await db.execute("DELETE FROM webhook_events WHERE seen_at < datetime('now', ?)", (_EVENT_MEMORY,))
        cursor = await db.execute("INSERT OR IGNORE INTO webhook_events (event_id) VALUES (?)", (event_id,))
        await db.commit()
        return cursor.rowcount == 1


def _task_done_callback(task: asyncio.Task) -> None:
    """Log exceptions from background tasks so they are not silently swallowed."""
    if not task.cancelled() and task.exception() is not None:
        asyncio.get_event_loop().create_task(
            logger.error(f"Webhook background task failed: {task.exception()}")
        )


async def _handle_app_uninstalled(payload: EcwidWebhookPayload) -> None:
    """Clear all stored credentials, logs, and disable plugin on app uninstall."""
    try:
        credential_keys = ("kwtsms_username", "kwtsms_password", "ecwid_access_token", "kwtsms_sender_id")
        for key in credential_keys:
            await execute_query("DELETE FROM settings WHERE key = ?", (key,))
        await execute_query("UPDATE settings SET value = '0' WHERE key = 'plugin_enabled'")
        # Delete SMS and debug logs per privacy policy commitment
        await execute_query("DELETE FROM sms_log")
        await execute_query("DELETE FROM debug_log")
        await logger.info(f"App uninstalled from store {payload.storeId}: credentials and logs cleared")
    except Exception as e:
        await logger.error(f"Failed to clean up after uninstall: {e}")


async def _process_order_event(payload: EcwidWebhookPayload) -> None:
    """Process an order webhook event asynchronously."""
    try:
        # Check plugin is enabled before doing any work
        plugin_enabled = await get_setting("plugin_enabled")
        if plugin_enabled != "1":
            await logger.info("Plugin disabled, skipping webhook processing")
            return

        # Get stored Ecwid credentials
        access_token = await get_setting("ecwid_access_token")
        if not access_token:
            await logger.warning("No Ecwid access token configured, skipping webhook")
            return

        from app.services.encryption import decrypt

        try:
            token = decrypt(access_token)
        except ValueError:
            await logger.error("Failed to decrypt Ecwid access token")
            return

        # Fetch order details from Ecwid
        ecwid = EcwidClient(payload.storeId, token)
        try:
            order_raw = await ecwid.get_order(payload.entityId)
            order = ecwid.extract_order_data(order_raw)
            codes = [order.get("payment_status", ""), *(str(v) for v in (payload.data or {}).values())]
            if any(c.startswith("CUSTOM_") for c in codes):
                order["status_names"] = await ecwid.custom_status_names()
        except Exception as e:
            await logger.error(f"Failed to fetch order {payload.entityId}: {e}")
            return
        finally:
            await ecwid.close()

        # Get store name
        store_name = await get_setting("store_name") or ""

        # Process based on event type
        if payload.eventType == "order.created":
            await process_order_created(order, store_name)
        elif payload.eventType == "order.updated":
            await process_order_updated(order, payload.data, store_name)
        else:
            await logger.info(f"Unhandled event type: {payload.eventType}")

    except Exception as e:
        await logger.error(f"Webhook processing error: {e}", {"event_id": payload.eventId})


@router.post("/ecwid")
async def handle_ecwid_webhook(request: Request) -> Response:
    """Receive Ecwid webhook events. Returns 200 immediately, processes asynchronously."""
    body = await request.body()

    # Verify signature; reject if client_secret is not configured (no bypass allowed)
    settings = get_settings()
    signature = request.headers.get("X-Ecwid-Webhook-Signature", "")
    if not settings.ecwid_client_secret:
        await logger.warning("Webhook rejected: ECWID_CLIENT_SECRET not configured")
        return Response(status_code=401, content='{"error": "Invalid signature"}')

    # The signed values are inside the body, so read them before anything else is trusted
    try:
        data = json.loads(body)
        signed = (data["eventCreated"], data["eventId"])
    except (ValueError, KeyError, TypeError):
        signed = None
    if signed is None or not verify_webhook_signature(*signed, signature, settings.ecwid_client_secret):
        await logger.warning("Invalid webhook signature")
        return Response(status_code=401, content='{"error": "Invalid signature"}')

    # Parse payload
    try:
        payload = EcwidWebhookPayload(**data)
    except Exception:
        await logger.error("Failed to parse webhook payload")
        return Response(status_code=400, content='{"error": "Invalid payload"}')

    # One store per installation: acknowledge and drop events of any other store
    if str(payload.storeId) != settings.ecwid_store_id.strip():
        await logger.warning(f"Webhook ignored: store {payload.storeId} is not the configured store")
        return Response(status_code=200, content='{"status": "ignored"}')

    # Event ids are forgotten after 30 days, so an old signed event must not come back. Ecwid retries for 24 hours.
    if payload.eventCreated < time.time() - _MAX_EVENT_AGE:
        await logger.warning(f"Webhook ignored: event {payload.eventId} is older than 48 hours")
        return Response(status_code=200, content='{"status": "ignored"}')

    # Deduplicate. The claim is one atomic insert, so parallel deliveries cannot both pass.
    if not await _claim_event(payload.eventId):
        await logger.info(f"Duplicate event {payload.eventId}, skipping")
        return Response(status_code=200, content='{"status": "ok"}')

    await logger.info(
        f"Received webhook: {payload.eventType} entity={payload.entityId} store={payload.storeId}"
    )

    # Process asynchronously after returning 200; callback logs any unhandled exceptions
    if payload.eventType == "application.uninstalled":
        task = asyncio.create_task(_handle_app_uninstalled(payload))
    else:
        task = asyncio.create_task(_process_order_event(payload))
    task.add_done_callback(_task_done_callback)

    return Response(status_code=200, content='{"status": "ok"}')
