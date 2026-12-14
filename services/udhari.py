from decimal import Decimal

import db
from flask import current_app

from services.cache import (
    DEFAULT_TTL_SECONDS,
    get_cache,
    get_cache_version,
    set_cache,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def _money(value):
    return Decimal(str(value or 0)).quantize(CENT)


def _enrich_entries(rows):
    entries = []
    for row in rows:
        entry = dict(row)
        amount = _money(entry["amount"])
        repayments = []
        total_repaid = ZERO
        for repayment_row in entry.get("settlements", []):
            repayment = dict(repayment_row)
            repayment["paid_amount"] = _money(repayment["paid_amount"])
            repayment["payment_label"] = (
                repayment["upi_app"]
                if repayment["payment_mode"] == "UPI"
                else "Cash"
            )
            total_repaid += repayment["paid_amount"]
            repayments.append(repayment)

        entry["amount"] = amount
        entry["total_given"] = amount
        entry["total_repaid"] = total_repaid
        entry["remaining_amount"] = max(ZERO, amount - total_repaid)
        entry["payment_label"] = (
            entry["upi_app"] if entry["payment_mode"] == "UPI" else "Cash"
        )
        entry["settlements"] = repayments
        entries.append(entry)
    return entries


def _summary(entries):
    return {
        "total_given": sum((entry["total_given"] for entry in entries), ZERO),
        "total_repaid": sum((entry["total_repaid"] for entry in entries), ZERO),
        "udhari_vasooli_total": sum(
            (
                entry["remaining_amount"]
                for entry in entries
                if entry["status"] == "OPEN" and entry["remaining_amount"] > 0
            ),
            ZERO,
        ),
        "open_count": sum(entry["status"] == "OPEN" for entry in entries),
        "closed_count": sum(entry["status"] == "CLOSED" for entry in entries),
    }


def _vasooli_breakdown(entries, group_overview):
    group_items = list(group_overview.get("group_vasooli_items", []))
    group_total = sum((_money(item["amount"]) for item in group_items), ZERO)
    udhari_items = [
        {
            "udhari_id": entry["id"],
            "borrower_name": entry["borrower_name"],
            "description": entry["description"],
            "given_on": entry["given_on"],
            "amount": entry["remaining_amount"],
        }
        for entry in entries
        if entry["status"] == "OPEN" and entry["remaining_amount"] > 0
    ]
    udhari_total = sum((item["amount"] for item in udhari_items), ZERO)
    return {
        "group_vasooli_total": group_total,
        "group_items": group_items,
        "udhari_vasooli_total": udhari_total,
        "udhari_items": udhari_items,
        "combined_vasooli_total": group_total + udhari_total,
    }


def get_udhari_dashboard(
    user_id,
    group_overview=None,
    expected_breakdown_version=None,
):
    user_key = str(user_id)
    summary_key = "udhari_summary:{}".format(user_key)
    log_key = "udhari_log:{}".format(user_key)
    breakdown_key = "vasooli_breakdown:{}".format(user_key)

    summary = get_cache(summary_key)
    entries = get_cache(log_key)
    breakdown = get_cache(breakdown_key)
    if summary is not None and entries is not None and breakdown is not None:
        return {
            "summary": summary,
            "entries": entries,
            "breakdown": breakdown,
        }

    versions = {
        key: get_cache_version(key)
        for key in (summary_key, log_key, breakdown_key)
    }
    if expected_breakdown_version is not None:
        versions[breakdown_key] = expected_breakdown_version
    if group_overview is None:
        homepage_key = "homepage_summary:{}".format(user_key)
        group_overview = get_cache(homepage_key)
        if group_overview is None:
            homepage_version = get_cache_version(homepage_key)
            group_overview = db.get_user_group_overview(user_id)
            set_cache(
                homepage_key,
                group_overview,
                ttl=current_app.config.get(
                    "CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS
                ),
                expected_version=homepage_version,
            )

    entries = _enrich_entries(db.get_udhari_data(user_id))
    summary = _summary(entries)
    breakdown = _vasooli_breakdown(entries, group_overview)
    ttl = current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS)
    set_cache(summary_key, summary, ttl=ttl, expected_version=versions[summary_key])
    set_cache(log_key, entries, ttl=ttl, expected_version=versions[log_key])
    set_cache(
        breakdown_key,
        breakdown,
        ttl=ttl,
        expected_version=versions[breakdown_key],
    )
    return {"summary": summary, "entries": entries, "breakdown": breakdown}
