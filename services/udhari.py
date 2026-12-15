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


def _summary(row):
    return {
        "total_given": _money(row["total_given"]),
        "total_repaid": _money(row["total_repaid"]),
        "udhari_vasooli_total": _money(row["udhari_vasooli_total"]),
        "open_count": int(row["open_count"]),
        "closed_count": int(row["closed_count"]),
    }


def _page_navigation(page_data):
    return {
        "page": page_data["page"],
        "per_page": page_data["per_page"],
        "total_items": page_data["total_items"],
        "total_pages": page_data["total_pages"],
        "has_previous": page_data["page"] > 1,
        "has_next": page_data["page"] < page_data["total_pages"],
        "previous_page": page_data["page"] - 1,
        "next_page": page_data["page"] + 1,
    }


def _enrich_entries(rows):
    entries = []
    for row in rows:
        entry = dict(row)
        amount = _money(entry["amount"])
        entry["amount"] = amount
        entry["total_given"] = amount
        entry["total_repaid"] = _money(entry["total_repaid"])
        entry["remaining_amount"] = max(
            ZERO, amount - entry["total_repaid"]
        )
        entry["payment_label"] = (
            entry["upi_app"] if entry["payment_mode"] == "UPI" else "Cash"
        )
        entries.append(entry)
    return entries


def _enrich_settlements(rows):
    settlements = []
    for row in rows:
        repayment = dict(row)
        repayment["paid_amount"] = _money(repayment["paid_amount"])
        repayment["payment_label"] = (
            repayment["upi_app"]
            if repayment["payment_mode"] == "UPI"
            else "Cash"
        )
        settlements.append(repayment)
    return settlements


def _ttl():
    return current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS)


def get_udhari_summary(user_id):
    key = "udhari_summary:{}".format(user_id)
    summary = get_cache(key)
    if summary is not None:
        return summary

    version = get_cache_version(key)
    summary = _summary(db.get_udhari_summary_data(user_id))
    set_cache(key, summary, ttl=_ttl(), expected_version=version)
    return summary


def get_udhari_entries_page(user_id, status, page=1, per_page=20):
    if status not in ("OPEN", "CLOSED"):
        raise ValueError("Choose OPEN or CLOSED Udhari entries.")
    key = "udhari_entries:{}:{}:{}:{}".format(
        user_id, status, page, per_page
    )
    page_data = get_cache(key)
    if page_data is not None:
        return page_data

    version = get_cache_version(key)
    page_data = db.get_udhari_entries_page(
        user_id, status, page, per_page
    )
    result = {
        "entries": _enrich_entries(page_data["entries"]),
        "entries_pagination": _page_navigation(page_data),
    }
    if page_data["page"] == page:
        set_cache(key, result, ttl=_ttl(), expected_version=version)
    return result


def get_udhari_settlements_page(user_id, page=1, per_page=20):
    key = "udhari_settlements:{}:{}:{}".format(
        user_id, page, per_page
    )
    page_data = get_cache(key)
    if page_data is not None:
        return page_data

    version = get_cache_version(key)
    page_data = db.get_udhari_settlements_page(user_id, page, per_page)
    result = {
        "settlements": _enrich_settlements(page_data["settlements"]),
        "repayment_pagination": _page_navigation(page_data),
    }
    if page_data["page"] == page:
        set_cache(key, result, ttl=_ttl(), expected_version=version)
    return result


def get_udhari_dashboard(
    user_id,
    status="OPEN",
    page=1,
    per_page=20,
    settlements_page=1,
    settlements_per_page=20,
):
    return {
        "summary": get_udhari_summary(user_id),
        **get_udhari_entries_page(user_id, status, page, per_page),
        **get_udhari_settlements_page(
            user_id, settlements_page, settlements_per_page
        ),
    }
