import re
import threading

import db
from flask import current_app

from services.cache import (
    DEFAULT_TTL_SECONDS,
    get_cache,
    get_cache_version,
    invalidate_user_cache,
    set_cache,
)
from services.currency import format_inr

_ROTATION_LOCK = threading.Lock()
_ROTATION_INDEXES = {}

EVENT_TEMPLATES = {
    "SPLIT_CREATED": {
        "CLEAN": [
            (
                "Fresh hisaab",
                "New split",
                "{actor_name} ne {group_name} mein '{split_title}' ka {amount} split add kiya. Tumhara share {member_share} hai.",
            ),
            (
                "Ledger update",
                "A new group split",
                "'{split_title}' ka {amount} hisaab {group_name} mein jud gaya; tumhara hissa {member_share} hai.",
            ),
        ],
        "CHEEKY": [
            (
                "Share ka scene",
                "Your group share is ready",
                "Hisaab se bachna mushkil: {actor_name} ne {group_name} mein '{split_title}' ka {amount} split daala; tumhare naam {member_share}.",
            ),
            (
                "Paisa alert",
                "A split just landed",
                "'{split_title}' ka {amount} split aa gaya. {actor_name} ne entry kar di; tumhara share {member_share} hai.",
            ),
        ],
    },
    "SPLIT_EDITED": {
        "CLEAN": [
            ("Hisaab update", "Split updated", "'{split_title}' in {group_name} was updated to {amount}."),
            ("Ledger refresh", "Group split changed", "{actor_name} updated '{split_title}' in {group_name}; the new total is {amount}."),
        ],
        "CHEEKY": [
            ("Plot update", "The split got a rewrite", "'{split_title}' ka hisaab {group_name} mein badal gaya. Naya total: {amount}."),
            ("Balance remix", "Updated group math", "{actor_name} ne '{split_title}' ka scene update kiya; ab total {amount} hai."),
        ],
    },
    "SPLIT_DELETED": {
        "CLEAN": [
            ("Ledger update", "Split removed", "'{split_title}' ({amount}) was removed from {group_name}."),
            ("Hisaab saaf", "A split was deleted", "{group_name} se '{split_title}' ka {amount} split hata diya gaya."),
        ],
        "CHEEKY": [
            ("Entry gone", "Split removed from the ledger", "'{split_title}' ka {amount} wala hisaab {group_name} se hata diya. Ledger ne saans li."),
            ("Ledger reset", "One less split to track", "{actor_name} ne '{split_title}' ko {group_name} se hata diya; {amount} ka entry ab nahi hai."),
        ],
    },
    "MEMBER_JOINED": {
        "CLEAN": [
            ("Group update", "A new member joined", "{member_name} ne {group_name} join kiya. Ab sab milkar hisaab rakhenge."),
            ("New entry", "Welcome to the group", "{member_name} ab {group_name} ka hissa hai. Ledger ready hai."),
        ],
        "CHEEKY": [
            ("Fresh entry", "The group got bigger", "{member_name} ki {group_name} mein entry ho gayi. Ab hisaab ki team aur strong."),
            ("Group scene", "One more for the ledger", "{member_name} join kar chuke hain {group_name}; chai ka plan aur split dono ready rakho."),
        ],
    },
    "SETTLEMENT_MADE": {
        "CLEAN": [
            ("Settlement update", "Group payment recorded", "{amount} payment recorded in {context_name}; the vasooli balance is updated."),
            ("Balance update", "A payment is in", "{amount} ka payment {context_name} mein record hua. Hisaab refresh hai."),
        ],
        "CHEEKY": [
            ("Payment spotted", "The balance moved", "{amount} payment landed in {context_name}. Vasooli radar ko update mil gaya."),
            ("Ledger win", "A payment made it through", "{context_name} mein {amount} ka payment aa gaya. Ledger ko good news mil gayi."),
        ],
    },
    "UDHARI_ADDED": {
        "CLEAN": [
            ("Udhari noted", "Money given is on record", "{borrower_name} ko {amount} diye; ab entry aur date dono safe hain."),
            ("Personal ledger", "A new Udhari entry", "{borrower_name} ke liye {amount} ka udhari record ho gaya."),
        ],
        "CHEEKY": [
            ("Paisa gaya", "A new Udhari entry", "{borrower_name} ko {amount} diye. Ab reminder ka kaam ledger karega."),
            ("Udhari alert", "Keep this one on your radar", "{amount} {borrower_name} ko gaye; dosti apni jagah, hisaab apni jagah."),
        ],
    },
    "BUDGET_EXCEEDED": {
        "CLEAN": [
            ("Budget guard", "Expense not added", "The {guard_name} for {month} would be exceeded by {overage}; the expense was blocked."),
            ("Budget check", "Limit protected", "{month} mein {guard_name} {overage} se paar hota. Budget auto-increase nahi hua."),
        ],
        "CHEEKY": [
            ("Budget radar", "The guard caught it", "{month} ka {guard_name} {overage} se paar jaata, boss. Expense rok diya; limit safe hai."),
            ("Rupee check", "Limit stays put", "{month} mein {guard_name} par {overage} ka extra load hota. Khata ne spend rok diya."),
        ],
    },
    "MONTHLY_VASOOLI": {
        "CLEAN": [
            ("Monthly vasooli", "Your collection check-in", "Naye mahine ka hisaab: groups aur udhari mila kar {vasooli_amount} pending hai."),
            ("Monthly recap", "Pending collections", "Is mahine groups aur udhari se {vasooli_amount} lena baaki hai."),
        ],
        "CHEEKY": [
            ("Monthly paisa ping", "Your vasooli radar is on", "Naya mahina, purana hisaab: groups aur udhari mein {vasooli_amount} pending hai. Follow-up ka waqt."),
            ("Collection check", "A quick balance nudge", "Abhi bhi {vasooli_amount} aana baaki hai. Ek polite reminder bhejna banta hai."),
        ],
    },
}

AMOUNT_FIELDS = {
    "amount",
    "member_share",
    "total_amount",
    "overage",
    "vasooli_amount",
}
MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _next_template(event_type, tone):
    templates = EVENT_TEMPLATES[event_type][tone]
    key = (event_type, tone)
    with _ROTATION_LOCK:
        index = _ROTATION_INDEXES.get(key, 0)
        _ROTATION_INDEXES[key] = (index + 1) % len(templates)
    return templates[index]


def _notification_content(event_type, tone, context):
    meme_tag, title_template, message_template = _next_template(event_type, tone)
    values = dict(context)
    for field in AMOUNT_FIELDS.intersection(values):
        values[field] = format_inr(values[field])
    return {
        "meme_tag": meme_tag[:120],
        "tone": tone,
        "title": title_template.format(**values)[:160],
        "message": message_template.format(**values)[:400],
    }


def create_event_notifications(event_type, recipient_contexts):
    if event_type not in EVENT_TEMPLATES:
        raise ValueError("Unsupported meme notification event.")

    recipients = {}
    for item in recipient_contexts:
        recipients[item["user_id"]] = item.get("context", {})
    if not recipients:
        return 0

    tones = db.get_notification_tones(list(recipients))
    rows = []
    for user_id, context in recipients.items():
        tone = tones.get(user_id, "CHEEKY")
        if tone not in ("CLEAN", "CHEEKY"):
            tone = "CHEEKY"
        content = _notification_content(event_type, tone, context)
        rows.append(
            {
                "user_id": user_id,
                "event_type": event_type,
                "meme_tag": content["meme_tag"],
                "tone": content["tone"],
                "title": content["title"],
                "message": content["message"],
                "period_key": None,
            }
        )

    inserted = db.create_notification_batch(rows)
    if inserted:
        for user_id in recipients:
            invalidate_user_cache(user_id)
    return inserted


def ensure_monthly_vasooli_digest(user_id, period_key, vasooli_amount):
    if not isinstance(period_key, str) or not MONTH_PATTERN.fullmatch(period_key):
        raise ValueError("Monthly vasooli period must use YYYY-MM format.")

    cache_key = "monthly_vasooli_digest_checked:{}:{}".format(
        user_id, period_key
    )
    if get_cache(cache_key):
        return False
    cache_version = get_cache_version(cache_key)

    tones = db.get_notification_tones([user_id])
    tone = tones.get(user_id, "CHEEKY")
    if tone not in ("CLEAN", "CHEEKY"):
        tone = "CHEEKY"
    content = _notification_content(
        "MONTHLY_VASOOLI",
        tone,
        {"vasooli_amount": vasooli_amount, "month": period_key},
    )
    created = db.create_monthly_vasooli_notification(
        {
            "user_id": user_id,
            "meme_tag": content["meme_tag"],
            "tone": content["tone"],
            "title": content["title"],
            "message": content["message"],
            "period_key": period_key,
        }
    )
    if created:
        invalidate_user_cache(user_id)
    set_cache(
        cache_key,
        True,
        ttl=60 * 60 * 24 * 40,
        expected_version=cache_version,
    )
    return created


def get_notification_center(user_id, filter_name="all"):
    if filter_name not in ("all", "unread", "monthly"):
        raise ValueError("Choose a valid notification filter.")

    summary_key = "notification_summary:{}".format(user_id)
    feed_key = "notification_feed:{}:{}".format(user_id, filter_name)
    summary = get_cache(summary_key)
    notifications = get_cache(feed_key)
    if summary is not None and notifications is not None:
        return {"summary": summary, "notifications": notifications}

    summary_version = get_cache_version(summary_key)
    feed_version = get_cache_version(feed_key)
    data = db.get_notification_center_data(user_id, filter_name)
    summary = {
        "unread_count": int(data["summary"]["unread_count"]),
        "tone": data["summary"]["tone"],
    }
    notifications = data["notifications"]
    ttl = current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS)
    set_cache(
        summary_key,
        summary,
        ttl=ttl,
        expected_version=summary_version,
    )
    set_cache(feed_key, notifications, ttl=ttl, expected_version=feed_version)
    return {"summary": summary, "notifications": notifications}


def get_notification_summary(user_id):
    summary_key = "notification_summary:{}".format(user_id)
    summary = get_cache(summary_key)
    if summary is not None:
        return summary

    cache_version = get_cache_version(summary_key)
    data = db.get_notification_summary_data(user_id)
    summary = {
        "unread_count": int(data["unread_count"]),
        "tone": data["tone"],
    }
    set_cache(
        summary_key,
        summary,
        ttl=current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS),
        expected_version=cache_version,
    )
    return summary
