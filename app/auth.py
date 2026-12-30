"""Admin page authentication.

Ecwid opens the settings page with an encrypted payload. The server decrypts it
once, checks the store, and hands the page a short-lived signed session token
that every /api request must carry.

Related: main.py (router wiring), services/ecwid.py (decryption), static/iframe/js/app.js.
"""

import base64
import hashlib
import hmac
import json
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.config import get_settings
from app.database import execute_query, fetch_one, set_setting
from app.services.ecwid import decrypt_payload
from app.services.encryption import encrypt
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger("auth")

SESSION_TTL_SECONDS = 3600

_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class SessionRequest(BaseModel):
    payload: str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _sign(body: str, client_secret: str) -> str:
    # separate key, so a session signature is never valid as any other Ecwid signature
    key = hmac.new(client_secret.encode("utf-8"), b"kwtsms-ecwid session v1", hashlib.sha256).digest()
    return _b64(hmac.new(key, body.encode("utf-8"), hashlib.sha256).digest())


def make_session_token(store_id: str, client_secret: str, now: float | None = None) -> str:
    """Return "<claims>.<signature>" for one store, valid for SESSION_TTL_SECONDS."""
    now = time.time() if now is None else now
    body = _b64(json.dumps({"store_id": store_id, "exp": int(now) + SESSION_TTL_SECONDS}).encode("utf-8"))
    return f"{body}.{_sign(body, client_secret)}"


def read_session_token(token: str, client_secret: str) -> str | None:
    """Return the store id of a genuine, unexpired token, otherwise None."""
    body, _, signature = token.partition(".")
    if not hmac.compare_digest(_sign(body, client_secret).encode("utf-8"), signature.encode("utf-8")):
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if claims["exp"] <= time.time():
            return None
        return str(claims["store_id"])
    except (ValueError, KeyError, TypeError):
        return None


def _local_development_request(request: Request) -> bool:
    """True only when DEV_NO_AUTH is on and the request never left this machine."""
    settings = get_settings()
    if not settings.dev_no_auth or settings.app_env == "production":
        return False
    server = request.scope.get("server") or ("", 0)
    # a tunnel or reverse proxy also connects from 127.0.0.1: it shows in Host or the forwarding headers
    forwarded = any(h in request.headers for h in ("forwarded", "x-forwarded-for", "x-forwarded-host"))
    return (
        settings.app_host in _LOCAL_HOSTS
        and server[0] in _LOCAL_HOSTS
        and request.client is not None
        and request.client.host in _LOCAL_HOSTS
        and request.url.hostname in _LOCAL_HOSTS
        and not forwarded
    )


def _check_store(store_id: str) -> None:
    """One installation serves one store: reject every other store id."""
    if store_id != get_settings().ecwid_store_id.strip():
        raise HTTPException(status_code=403, detail="Forbidden")


async def require_session(request: Request) -> None:
    """Router-level dependency protecting every /api route."""
    if _local_development_request(request):
        return
    secret = get_settings().ecwid_client_secret
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    store_id = read_session_token(token, secret) if secret and scheme == "Bearer" else None
    if store_id is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    _check_store(store_id)


async def _payload_expired(payload: str) -> bool:
    """Ecwid puts no timestamp in the payload, so age is counted from its first use here."""
    max_age = get_settings().ecwid_payload_max_age
    if max_age <= 0:
        return False
    # hash the ciphertext bytes without the 16-byte IV, so neither re-encoding nor another IV resets the age
    raw = base64.urlsafe_b64decode(payload.replace("+", "-").replace("/", "_") + "=" * (-len(payload) % 4))
    digest = hashlib.sha256(raw[16:]).hexdigest()
    now = int(time.time())
    await execute_query("INSERT OR IGNORE INTO payload_seen (digest, first_seen) VALUES (?, ?)", (digest, now))
    row = await fetch_one("SELECT first_seen FROM payload_seen WHERE digest = ?", (digest,))
    return now - row["first_seen"] > max_age


@router.post("/session")
async def create_session(body: SessionRequest) -> dict:
    """Exchange the Ecwid iframe payload for a session token."""
    settings = get_settings()
    unauthorized = HTTPException(status_code=401, detail="Unauthorized")
    if not settings.ecwid_client_secret:
        await logger.warning("Session refused: ECWID_CLIENT_SECRET not configured")
        raise unauthorized
    try:
        data = decrypt_payload(body.payload, settings.ecwid_client_secret)
        store_id = str(int(data["store_id"]))
        access_token = data["access_token"]
        if not isinstance(access_token, str) or not access_token:
            raise ValueError("no access token")
    except (ValueError, KeyError, TypeError):
        await logger.warning("Session refused: invalid payload")
        raise unauthorized

    if not settings.ecwid_store_id.strip():
        await logger.warning("Session refused: ECWID_STORE_ID not configured")
    _check_store(store_id)
    if await _payload_expired(body.payload):
        await logger.warning("Session refused: payload too old")
        raise unauthorized

    await set_setting("ecwid_store_id", store_id)
    await set_setting("ecwid_access_token", encrypt(access_token))

    return {
        "token": make_session_token(store_id, settings.ecwid_client_secret),
        "lang": str(data.get("lang", "en")),
    }
