import json
import uuid

import db
from flask import current_app
from pywebpush import WebPushException, webpush
from requests.exceptions import RequestException

from services.cache import (
    DEFAULT_TTL_SECONDS,
    get_cache,
    get_cache_version,
    invalidate_user_cache,
    set_cache,
)
from services.currency import format_inr
from services.personal_budget import month_for_date, today_in_india
from services.udhari import get_udhari_dashboard


PUSH_ICON = "/static/icons/icon-192x192.png"
EVENT_COPY = {
    "SPLIT_CREATED": (
        "Paisa alert!",
        "{actor_name} ne {group_name} mein '{split_title}' ka {amount} split daala. Tumhara share {member_share} hai.",
    ),
    "SPLIT_EDITED": (
        "Hisaab ka plot twist",
        "'{split_title}' ka {group_name} wala hisaab update hua. Naya total {amount} hai.",
    ),
    "SPLIT_DELETED": (
        "Ledger mein safai",
        "'{split_title}' ka {amount} wala split {group_name} se hata diya gaya.",
    ),
    "MEMBER_JOINED": (
        "Nayi entry, naya hisaab",
        "{member_name} ne {group_name} mein entry maar li. Ab split squad aur badi!",
    ),
    "SETTLEMENT_MADE": (
        "Vasooli radar update",
        "{context_name} mein {amount} ka payment record hua. Hisaab ab fresh hai.",
    ),
    "UDHARI_ADDED": (
        "Paisa gaya, entry aayi",
        "{borrower_name} ko {amount} udhar diya. Dosti apni jagah, hisaab apni jagah!",
    ),
    "BUDGET_EXCEEDED": (
        "Budget guard ne pakda",
        "{month} ka {guard_name} {overage} se paar hota. Kharcha block, budget safe!",
    ),
    "MONTHLY_VASOOLI": (
        "Mahine ki vasooli report",
        "Groups aur udhari mila kar {vasooli_amount} pending hai. Polite reminder bhejne ka waqt!",
    ),
}


def _format_context(context):
    values = dict(context)
    for key in ("amount", "member_share", "overage", "vasooli_amount"):
        if key in values:
            values[key] = format_inr(values[key])
    return values


def _event_url(event_type, context):
    group_id = context.get("group_id")
    if event_type.startswith(("SPLIT_", "MEMBER_JOINED", "SETTLEMENT_MADE")) and group_id:
        try:
            return "/groups/{}".format(int(group_id))
        except (TypeError, ValueError):
            current_app.logger.warning("Ignoring invalid group id in push event.")
    if event_type in ("UDHARI_ADDED", "SETTLEMENT_MADE"):
        return "/udhari"
    if event_type == "BUDGET_EXCEEDED":
        return "/expenses"
    return "/"


def _notification_payload(event_type, context):
    if event_type not in EVENT_COPY:
        raise ValueError("Unsupported push notification event.")
    title, body_template = EVENT_COPY[event_type]
    return {
        "title": title,
        "body": body_template.format(**_format_context(context)),
        "url": _event_url(event_type, context),
        "tag": "hisab-kitab-{}-{}".format(event_type.lower(), uuid.uuid4().hex),
        "icon": PUSH_ICON,
        "badge": PUSH_ICON,
    }


def _send_subscriptions(subscriptions, payloads_by_user):
    if not subscriptions:
        return {"sent": 0, "expired": 0, "failed": 0}

    public_key = current_app.config.get("VAPID_PUBLIC_KEY", "").strip()
    private_key = current_app.config.get("VAPID_PRIVATE_KEY", "").strip()
    subject = current_app.config.get("VAPID_SUBJECT", "").strip()
    if not public_key or not private_key or not subject:
        raise RuntimeError(
            "VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, and VAPID_SUBJECT are required to send device pushes."
        )

    results = {"sent": 0, "expired": 0, "failed": 0}
    for subscription in subscriptions:
        payload = payloads_by_user[subscription["user_id"]]
        info = {
            "endpoint": subscription["endpoint"],
            "keys": {
                "p256dh": subscription["p256dh_key"],
                "auth": subscription["auth_key"],
            },
        }
        try:
            webpush(
                subscription_info=info,
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=private_key,
                vapid_claims={"sub": subject},
                ttl=3600,
                timeout=10,
            )
        except WebPushException as error:
            response = getattr(error, "response", None)
            status_code = getattr(response, "status_code", None)
            if status_code in (404, 410):
                db.delete_push_subscription(
                    subscription["user_id"], subscription["endpoint_hash"]
                )
                invalidate_user_cache(subscription["user_id"])
                results["expired"] += 1
            else:
                current_app.logger.warning(
                    "Web Push delivery failed for user %s (status %s).",
                    subscription["user_id"],
                    status_code or "unavailable",
                )
                results["failed"] += 1
        except RequestException as error:
            current_app.logger.warning(
                "Web Push transport failed for user %s (%s).",
                subscription["user_id"],
                type(error).__name__,
            )
            results["failed"] += 1
        else:
            results["sent"] += 1
    return results


def send_push_to_users(user_ids, payload):
    user_ids = list(dict.fromkeys(user_ids))
    subscriptions = db.get_push_subscriptions_for_users(user_ids)
    return _send_subscriptions(
        subscriptions,
        {user_id: payload for user_id in user_ids},
    )


def push_event_notifications(event_type, recipient_contexts):
    recipients = {}
    for item in recipient_contexts:
        recipients[item["user_id"]] = item.get("context", {})
    if not recipients:
        return {"sent": 0, "expired": 0, "failed": 0}

    payloads_by_user = {}
    for user_id, context in recipients.items():
        payloads_by_user[user_id] = _notification_payload(event_type, context)
    subscriptions = db.get_push_subscriptions_for_users(list(recipients))
    return _send_subscriptions(subscriptions, payloads_by_user)


def _get_group_overview(user_id):
    cache_key = "homepage_summary:{}".format(user_id)
    overview = get_cache(cache_key)
    if overview is not None:
        return overview

    cache_version = get_cache_version(cache_key)
    overview = db.get_user_group_overview(user_id)
    set_cache(
        cache_key,
        overview,
        ttl=current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS),
        expected_version=cache_version,
    )
    return overview


def dispatch_monthly_vasooli_pushes():
    month_year = month_for_date(today_in_india())
    totals = {
        "month": month_year,
        "users_checked": 0,
        "users_claimed": 0,
        "sent": 0,
        "expired": 0,
        "failed": 0,
    }
    for user_id in db.get_push_subscriber_user_ids():
        totals["users_checked"] += 1
        overview = _get_group_overview(user_id)
        dashboard = get_udhari_dashboard(user_id, group_overview=overview)
        amount = dashboard["breakdown"]["combined_vasooli_total"]
        if amount <= 0:
            continue
        if not db.claim_push_monthly_digest(user_id, month_year, amount):
            continue

        totals["users_claimed"] += 1
        payload = _notification_payload(
            "MONTHLY_VASOOLI",
            {"vasooli_amount": amount, "month": month_year},
        )
        delivery = send_push_to_users([user_id], payload)
        succeeded = delivery["failed"] == 0
        db.finish_push_monthly_digest(user_id, month_year, succeeded)
        for key in ("sent", "expired", "failed"):
            totals[key] += delivery[key]
    return totals
