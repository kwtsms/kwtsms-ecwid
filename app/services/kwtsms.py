"""kwtSMS API client for send, balance, senderid, coverage, validate."""

import asyncio
import time

import httpx

from app import __version__  # version for the User-Agent
from app.config import (
    KWTSMS_MIN_SEND_INTERVAL,
    KWTSMS_RATE_LIMIT_SECONDS,
    get_settings,
)
from app.database import get_sync_data, set_sync_data
from app.utils.logger import get_logger
from app.utils.message import clean_message
from app.utils.phone import mask_phone, normalize_phone, verify_local

logger = get_logger("kwtsms")

# sent on every API call so kwtSMS can count accounts per integration
# (name and version only, no personal data)
USER_AGENT = f"kwtsms-ecwid/{__version__}"

# Module-level per-phone rate limit tracker shared across all client instances
_phone_send_times: dict[str, float] = {}


# Shown when a send request went out and no usable answer came back
NO_ANSWER = (
    "No answer from kwtSMS. The message may have been sent: "
    "check the kwtSMS archive before sending again."
)


def _number(value) -> float:
    """float() that never raises: a sent message stays sent even with an odd field in the answer."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


class KwtSMSError(Exception):
    """Custom exception for kwtSMS API errors.

    unknown=True means the request may have reached kwtSMS, so it must not be repeated blindly.
    """

    def __init__(self, message: str, code: str = "", details: dict | None = None, unknown: bool = False):
        self.message = message
        self.code = code
        self.details = details or {}
        self.unknown = unknown
        super().__init__(self.message)


async def login_refused() -> bool:
    """True when kwtSMS refused the saved login at its last answer."""
    sync = await get_sync_data("login_refused")
    return bool(sync and sync["data"])


class KwtSMSClient:
    """Client for the kwtSMS REST API.

    Uses exactly 5 endpoints: balance, senderid, coverage, send, validate.
    """

    def __init__(self, username: str, password: str, saved: bool = True):
        # saved=False: a login that is only being tried, its result says nothing about the saved one
        self._saved = saved
        self._username = username
        self._password = password
        settings = get_settings()
        self._client = httpx.AsyncClient(
            base_url=settings.kwtsms_api_base_url,
            timeout=30.0,
            # User-Agent identifies the integration
            headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT},
        )
        self._last_request_time: float = 0.0

    async def close(self):
        await self._client.aclose()

    async def _note_login(self, body) -> None:
        """Remember whether kwtSMS refuses the saved login. Never raises: a sent message stays sent."""
        if not self._saved or not isinstance(body, dict):
            return
        refused = body.get("code") == "ERR003"
        if not refused and body.get("result") != "OK":
            return
        try:
            if refused != await login_refused():
                await set_sync_data("login_refused", refused)
        except Exception as e:
            await logger.error(f"Failed to save the login state: {type(e).__name__}")

    async def _request(self, endpoint: str, payload: dict) -> dict:
        """Send a POST request to the kwtSMS API with rate limiting."""
        # Client-side pacing: max 2 requests/second, well under the API limit of 10/second.
        # comment corrected, the API limit is 10 req/s (was described as 2).
        now = time.monotonic()
        elapsed = now - self._last_request_time
        if elapsed < KWTSMS_RATE_LIMIT_SECONDS:
            await asyncio.sleep(KWTSMS_RATE_LIMIT_SECONDS - elapsed)

        # Add credentials (never logged)
        payload["username"] = self._username
        payload["password"] = self._password

        # Log without credentials
        safe_keys = [k for k in payload if k not in ("username", "password")]
        await logger.debug(f"kwtSMS request: /{endpoint}/", {"endpoint": endpoint, "payload_keys": safe_keys})

        try:
            response = await self._client.post(f"/{endpoint}/", json=payload)
            self._last_request_time = time.monotonic()
            response.raise_for_status()
            data = response.json()
            await self._note_login(data)
            await logger.debug(f"kwtSMS response: /{endpoint}/ status={response.status_code}")
            return data
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # no connection was made, so nothing left this server
            await logger.error(f"kwtSMS not reachable: /{endpoint}/")
            raise KwtSMSError("Could not reach kwtSMS", code="NOT_SENT")
        except httpx.TimeoutException:
            await logger.error(f"kwtSMS timeout: /{endpoint}/")
            raise KwtSMSError("Request timed out", code="TIMEOUT", unknown=True)
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            # kwtSMS sends its ERRxxx codes with a 4xx status and a JSON body
            try:
                body = e.response.json()
            except ValueError:
                body = None
            if (400 <= status < 500 and isinstance(body, dict) and body.get("result") == "ERROR"
                    and str(body.get("code", "")).startswith("ERR")):
                await logger.error(f"kwtSMS refused: /{endpoint}/ code={body['code']}")
                await self._note_login(body)
                raise KwtSMSError(str(body.get("description") or body["code"]), code=body["code"])
            await logger.error(f"kwtSMS HTTP error: /{endpoint}/ status={status}")
            # a 4xx is a refusal; 408 and anything else leaves the outcome open
            refused = 400 <= status < 500 and status != 408
            raise KwtSMSError(f"HTTP error {status}", code=str(status), unknown=not refused)
        except Exception as e:
            await logger.error(f"kwtSMS error: /{endpoint}/ {type(e).__name__}")
            raise KwtSMSError("Connection lost or unreadable answer", code="NO_ANSWER", unknown=True)

    async def login(self) -> dict:
        """Verify credentials by calling /balance/. Returns success status and balance.

        API returns: {"result":"OK","available":150,"purchased":1000}
        """
        try:
            data = await self._request("balance", {})
            # API returns "available" for current balance (not "balance")
            if data.get("result") == "OK" and "available" in data:
                # float() not int() so decimal credits are kept
                return {"success": True, "balance": float(data["available"])}
            # Fallback: some accounts may use a different key
            if "available" in data:
                return {"success": True, "balance": float(data["available"])}
            code = str(data.get("code", ""))
            if code in ("ERR003", "ERR004", "ERR005"):
                return {
                    "success": False,
                    "code": "invalid_credentials",
                    "message": "Invalid credentials. Please check your username and password.",
                }
            return {"success": False, "code": "no_connection", "message": "Unexpected response format"}
        except KwtSMSError as e:
            # Map authentication failures to a generic message to prevent enumeration
            if e.code in ("403", "ERR003", "ERR004", "ERR005"):
                return {
                    "success": False,
                    "code": "invalid_credentials",
                    "message": "Invalid credentials. Please check your username and password.",
                }
            return {
                "success": False,
                "code": "no_connection",
                "message": "Unable to connect to gateway. Please try again.",
            }

    async def get_balance(self) -> float:
        """Fetch current SMS credit balance.

        API returns: {"result":"OK","available":150,"purchased":1000}
        """
        data = await self._request("balance", {})
        # API uses "available" for current usable balance
        # float() not int() so decimal credits are kept
        balance = float(data.get("available", data.get("balance", 0)))
        await set_sync_data("balance", balance)
        return balance

    async def get_senderids(self) -> list[str]:
        """Fetch available Sender IDs for the account.

        API returns: {"result":"OK","senderid":["KWT-SMS","MYAPP"]}
        """
        data = await self._request("senderid", {})
        senderids = []
        if isinstance(data, list):
            # Raw list of sender IDs
            senderids = [str(s.get("name", s)) if isinstance(s, dict) else str(s) for s in data]
        elif isinstance(data, dict):
            # Primary key is "senderid" (singular) per API docs
            raw = data.get("senderid", data.get("senderids", data.get("data", [])))
            if isinstance(raw, list):
                senderids = [str(s.get("name", s)) if isinstance(s, dict) else str(s) for s in raw]
        await set_sync_data("senderids", senderids)
        return senderids

    async def get_coverage(self) -> list[dict]:
        """Fetch supported countries and pricing.

        API returns: {"result":"OK","prefixes":["965","966","971",...]}
        """
        # Map common GCC country prefixes to names
        _PREFIX_NAMES = {
            "965": "Kuwait", "966": "Saudi Arabia", "971": "UAE",
            "973": "Bahrain", "974": "Qatar", "968": "Oman",
        }
        data = await self._request("coverage", {})
        coverage = []
        if isinstance(data, list):
            coverage = data
        elif isinstance(data, dict) and "prefixes" in data:
            raw = data["prefixes"]
            if isinstance(raw, list):
                coverage = [{"prefix": p, "name": _PREFIX_NAMES.get(p, p)} for p in raw]
        elif isinstance(data, dict) and "coverage" in data:
            coverage = data["coverage"]
        elif isinstance(data, dict) and "data" in data:
            coverage = data["data"] if isinstance(data["data"], list) else []
        await set_sync_data("coverage", coverage)
        return coverage

    async def validate_numbers(self, numbers: list[str]) -> dict:
        """Validate phone numbers via /validate/ endpoint."""
        # API field is "mobile" (not "numbers")
        data = await self._request("validate", {"mobile": ",".join(numbers)})
        return data

    async def send(self, recipient: str, message: str, sender_id: str, test: bool = True) -> dict:
        """Send a single SMS through the full pipeline.

        Steps: normalize phone, verify locally, clean message, check rate limit,
        send via API, log result.
        """
        # 1. Normalize phone
        try:
            normalized = normalize_phone(recipient)
        except ValueError as e:
            await logger.warning(f"Phone normalization failed: {e}", {"recipient": mask_phone(recipient)})
            return {"success": False, "error": str(e), "error_code": "bad_phone"}

        # 2. Verify locally
        is_valid, error_msg = verify_local(normalized)
        if not is_valid:
            await logger.warning(f"Phone validation failed: {error_msg}", {"phone": mask_phone(normalized)})
            return {"success": False, "error": error_msg, "error_code": "bad_phone"}

        # 3. Clean message
        cleaned = clean_message(message)
        if not cleaned:
            return {"success": False, "error": "Message is empty after cleaning", "error_code": "empty_message"}

        # 4. Check per-phone rate limit (module-level dict, survives across client instances)
        now = time.monotonic()
        last_send = _phone_send_times.get(normalized, 0)
        if now - last_send < KWTSMS_MIN_SEND_INTERVAL:
            remaining = KWTSMS_MIN_SEND_INTERVAL - (now - last_send)
            await logger.warning(
                f"Rate limited: {mask_phone(normalized)} sent too recently, wait {remaining:.0f}s"
            )
            return {
                "success": False,
                "error": f"Rate limited. Wait {remaining:.0f} seconds.",
                "error_code": "rate_limited",
            }

        # 5. Build payload and send
        payload = {
            "sender": sender_id,
            "mobile": normalized,   # API field is "mobile" not "numbers"
            "message": cleaned,
            "test": 1 if test else 0,
        }

        unknown = {"success": False, "unknown": True, "error": NO_ANSWER, "error_code": "no_answer", "test": test}
        try:
            data = await self._request("send", payload)
        except KwtSMSError as e:
            if e.unknown:
                _phone_send_times[normalized] = time.monotonic()
                return {**unknown, "code": e.code}
            reason = "not_sent" if e.code == "NOT_SENT" else "rejected"
            return {"success": False, "error": e.message, "code": e.code, "error_code": reason}

        outcome = data.get("result") if isinstance(data, dict) else None
        if outcome == "ERROR":
            code = str(data.get("code", ""))
            return {
                "success": False,
                "error": str(data.get("description") or code or "Send failed"),
                "code": code,
                "error_code": "rejected",
            }
        if outcome != "OK":
            _phone_send_times[normalized] = time.monotonic()
            return unknown

        # 6. Update module-level per-phone tracker
        _phone_send_times[normalized] = time.monotonic()

        # 7. Extract response fields
        result = {
            "success": True,
            "msg_id": data.get("msg-id", data.get("msg_id", "")),
            # float() not int() so decimal credits are kept
            "points_charged": _number(data.get("points-charged", data.get("points_charged", 0))),
            "balance_after": _number(data.get("balance-after", data.get("balance_after", 0))),
            "phone": normalized,
            "test": test,
        }

        # 8. Cache updated balance. The message is out: nothing here may turn that into a failure.
        try:
            if result["balance_after"]:
                await set_sync_data("balance", result["balance_after"])
            await logger.info(
                f"SMS {'test ' if test else ''}sent to {mask_phone(normalized)}",
                {"msg_id": result["msg_id"], "points": result["points_charged"]},
            )
        except Exception:
            pass

        return result

