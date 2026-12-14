import base64
import hashlib
import ipaddress
import re
import secrets
from urllib.parse import urlsplit

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from db import (
    delete_push_subscription,
    upsert_push_subscription,
)
from services.cache import invalidate_user_cache
from services.push_notifications import dispatch_monthly_vasooli_pushes


push_bp = Blueprint("push", __name__, url_prefix="/api/push")
PUSH_HOST_SUFFIXES = (
    "googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)
BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


def _validate_endpoint(endpoint):
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > 8192:
        raise ValueError("The push endpoint is missing or invalid.")

    try:
        parsed = urlsplit(endpoint)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        raise ValueError("The push endpoint URL is invalid.")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        is_ip_address = False
    else:
        is_ip_address = True

    allowed_host = any(
        hostname == suffix or hostname.endswith("." + suffix)
        for suffix in PUSH_HOST_SUFFIXES
    )
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or (port not in (None, 443))
        or is_ip_address
        or not allowed_host
    ):
        raise ValueError("The push endpoint must belong to a supported push service.")
    return endpoint


def _validate_key(value, expected_size):
    if not isinstance(value, str) or not BASE64URL_PATTERN.fullmatch(value):
        return False
    padded = value + "=" * (-len(value) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return False
    return len(decoded) == expected_size


@push_bp.post("/subscribe")
@login_required
def subscribe():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a valid JSON subscription."), 400

    try:
        endpoint = _validate_endpoint(payload.get("endpoint"))
    except ValueError as error:
        return jsonify(error=str(error)), 400

    keys = payload.get("keys")
    if not isinstance(keys, dict):
        return jsonify(error="The browser subscription keys are missing."), 400
    p256dh_key = keys.get("p256dh")
    auth_key = keys.get("auth")
    if not _validate_key(p256dh_key, 65) or not _validate_key(auth_key, 16):
        return jsonify(error="The browser subscription keys are invalid."), 400

    endpoint_hash = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    user_agent = request.headers.get("User-Agent", "").strip()[:255] or None
    upsert_push_subscription(
        current_user.id,
        endpoint,
        endpoint_hash,
        p256dh_key,
        auth_key,
        user_agent,
    )
    invalidate_user_cache(current_user.id)
    return jsonify(ok=True), 201


@push_bp.post("/unsubscribe")
@login_required
def unsubscribe():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send the browser endpoint as JSON."), 400
    try:
        endpoint = _validate_endpoint(payload.get("endpoint"))
    except ValueError as error:
        return jsonify(error=str(error)), 400

    endpoint_hash = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    deleted = delete_push_subscription(current_user.id, endpoint_hash)
    if deleted:
        invalidate_user_cache(current_user.id)
    return jsonify(ok=True, removed=deleted)


@push_bp.post("/monthly-vasooli")
def monthly_vasooli():
    configured_secret = current_app.config.get("CRON_SECRET", "")
    supplied_secret = request.headers.get("X-Cron-Key", "")
    if not configured_secret:
        return jsonify(error="Monthly push dispatch is not configured."), 503
    if not supplied_secret or not secrets.compare_digest(
        supplied_secret, configured_secret
    ):
        return jsonify(error="Unauthorized."), 401
    return jsonify(dispatch_monthly_vasooli_pushes())
