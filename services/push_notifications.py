import json
import uuid

import db
from flask import current_app
from pywebpush import WebPushException, webpush
from requests.exceptions import RequestException

from services.cache import invalidate_user_cache
from services.currency import format_inr
from services.personal_budget import month_for_date, today_in_india
from services.udhari import get_udhari_summary


PUSH_ICON = "/static/icons/icon-192x192.png"
EVENT_COPY = {
    "UDHARI_ADDED": (
        "Paisa gaya, entry aayi",
        "{borrower_name} ko {amount} udhar diya. Dosti apni jagah, hisaab apni jagah!",
    ),
    "UDHARI_SETTLEMENT": (
        "Vasooli radar update",
        "{context_name} mein {amount} ka repayment record hua. Hisaab ab fresh hai!",
    ),
    "BUDGET_EXCEEDED": (
        "Budget guard ne pakda",
        "{month} ka {guard_name} {overage} se paar hota. Kharcha block, budget safe!",
    ),
    "MONTHLY_VASOOLI": (
        "Mahine ki vasooli report",
        "Open udhari mein {vasooli_amount} pending hai. Vasooli reminder ka waqt!",
    ),
}


def _format_context(context):
    values = dict(context)
    for key in ("amount", "overage", "vasooli_amount"):
        if key in values:
            values[key] = format_inr(values[key])
    return values


def _event_url(event_type):
    if event_type in ("UDHARI_ADDED", "UDHARI_SETTLEMENT", "MONTHLY_VASOOLI"):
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
        "url": _event_url(event_type),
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
        amount = get_udhari_summary(user_id)["udhari_vasooli_total"]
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
