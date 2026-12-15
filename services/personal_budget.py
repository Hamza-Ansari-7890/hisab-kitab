import calendar
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

import db
from flask import current_app

from services.cache import (
    DEFAULT_TTL_SECONDS,
    get_cache,
    get_cache_version,
    set_cache,
)

CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("99999999.99")
INDIA_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
PERSONAL_EXPENSE_CATEGORIES = (
    "Food & Dining",
    "Travel & Commute",
    "Groceries",
    "Bills & Utilities",
    "Shopping",
    "Routine & Misc",
)


class BudgetGuardError(ValueError):
    def __init__(self, kind, overage, limit):
        self.kind = kind
        self.overage = Decimal(overage).quantize(CENT)
        self.limit = Decimal(limit).quantize(CENT)
        super().__init__("The expense exceeds the current budget guard.")


def validate_month_year(month_year):
    if not isinstance(month_year, str) or not MONTH_PATTERN.fullmatch(month_year):
        raise ValueError("Choose a valid month in YYYY-MM format.")
    year, month = (int(part) for part in month_year.split("-"))
    try:
        return date(year, month, 1)
    except ValueError as error:
        raise ValueError("Choose a valid month in YYYY-MM format.") from error


def month_for_date(value):
    return value.strftime("%Y-%m")


def today_in_india():
    return datetime.now(INDIA_TIMEZONE).date()


def _money(value):
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(CENT)


def _month_pace(month_year, budget_amount, total_spent, today_spent, today):
    month_start = validate_month_year(month_year)
    days_in_month = calendar.monthrange(month_start.year, month_start.month)[1]
    current_month = today.replace(day=1)

    if month_start == current_month:
        remaining_days = days_in_month - today.day + 1
        available_at_day_start = budget_amount - total_spent + today_spent
    elif month_start > current_month:
        remaining_days = days_in_month
        available_at_day_start = budget_amount - total_spent
    else:
        remaining_days = 0
        available_at_day_start = Decimal("0.00")

    daily_allowance = None
    if budget_amount is not None and remaining_days:
        daily_allowance = max(
            Decimal("0.00"),
            available_at_day_start / Decimal(remaining_days),
        ).quantize(CENT, rounding=ROUND_DOWN)
    return remaining_days, daily_allowance


def _build_summary(budget_amount, summary_data, month_year, today):
    budget_amount = (
        _money(budget_amount) if budget_amount is not None else None
    )
    total_spent = _money(summary_data["total_spent"])
    today_spent = _money(summary_data["today_spent"])
    is_current_month = month_year == month_for_date(today)
    if not is_current_month:
        today_spent = Decimal("0.00")

    categories = {}
    for row in summary_data["categories"]:
        category = row["category"]
        total_amount = _money(row["total_amount"])
        percentage = (
            (total_amount * 100 / total_spent).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if total_spent
            else Decimal("0.0")
        )
        categories[category] = {
            "category": category,
            "total_amount": total_amount,
            "percentage": percentage,
            "total_count": int(row["total_count"]),
        }
    category_breakdown = sorted(
        categories.values(),
        key=lambda item: (-item["total_amount"], item["category"].casefold()),
    )

    if budget_amount is None:
        remaining_days = _month_pace(
            month_year, Decimal("0.00"), total_spent, today_spent, today
        )[0]
        daily_allowance = None
    else:
        remaining_days, daily_allowance = _month_pace(
            month_year, budget_amount, total_spent, today_spent, today
        )
    remaining_budget = (
        budget_amount - total_spent if budget_amount is not None else None
    )
    overage = (
        max(Decimal("0.00"), total_spent - budget_amount)
        if budget_amount is not None
        else Decimal("0.00")
    )
    return {
        "month_year": month_year,
        "budget_amount": budget_amount,
        "total_spent": total_spent,
        "remaining_budget": remaining_budget,
        "overage": overage,
        "is_exceeded": budget_amount is not None and total_spent > budget_amount,
        "today_spent": today_spent,
        "remaining_days": remaining_days,
        "daily_allowance": daily_allowance,
        "is_daily_limit_exceeded": (
            daily_allowance is not None and today_spent > daily_allowance
        ),
        "total_expenses": int(summary_data["total_expenses"]),
        "categories": category_breakdown,
    }


def get_personal_expense_summary(user_id, month_year, today=None):
    validate_month_year(month_year)
    today = today or today_in_india()
    summary_key = "personal_expense_summary:{}:{}".format(user_id, month_year)
    summary = get_cache(summary_key)
    if summary is not None:
        return summary

    version = get_cache_version(summary_key)
    summary_data = db.get_personal_expense_summary_data(
        user_id, month_year, today
    )
    summary = _build_summary(
        summary_data["budget_amount"], summary_data, month_year, today
    )
    ttl = current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS)
    set_cache(
        summary_key,
        summary,
        ttl=ttl,
        expected_version=version,
    )
    return summary


def _expense_page_key(user_id, month_year, page, per_page):
    return "personal_expense_page:{}:{}:{}:{}".format(
        user_id, month_year, page, per_page
    )


def _add_page_navigation(page_data):
    page_data["has_previous"] = page_data["page"] > 1
    page_data["has_next"] = page_data["page"] < page_data["total_pages"]
    page_data["previous_page"] = page_data["page"] - 1
    page_data["next_page"] = page_data["page"] + 1
    return page_data


def get_personal_expense_page(user_id, month_year, page=1, per_page=20):
    validate_month_year(month_year)
    key = _expense_page_key(user_id, month_year, page, per_page)
    page_data = get_cache(key)
    if page_data is not None:
        return page_data

    version = get_cache_version(key)
    page_data = _add_page_navigation(
        db.get_personal_expense_page(user_id, month_year, page, per_page)
    )
    ttl = current_app.config.get("CACHE_TTL_SECONDS", DEFAULT_TTL_SECONDS)
    if page_data["page"] == page:
        set_cache(key, page_data, ttl=ttl, expected_version=version)
    return page_data


def get_personal_expense_dashboard(
    user_id, month_year, today=None, page=1, per_page=20
):
    return {
        "summary": get_personal_expense_summary(user_id, month_year, today=today),
        **get_personal_expense_page(user_id, month_year, page, per_page),
    }


def check_expense_guard(
    budget_amount,
    total_spent,
    today_spent,
    amount,
    spent_on,
    month_year,
    today,
):
    if budget_amount is None:
        return None

    budget_amount = _money(budget_amount)
    total_spent = _money(total_spent)
    today_spent = _money(today_spent)
    amount = _money(amount)
    proposed_total = total_spent + amount
    if proposed_total > budget_amount:
        return BudgetGuardError(
            "monthly",
            proposed_total - budget_amount,
            budget_amount,
        )

    if spent_on == today and month_year == month_for_date(today):
        _, daily_allowance = _month_pace(
            month_year,
            budget_amount,
            total_spent,
            today_spent,
            today,
        )
        proposed_today = today_spent + amount
        if daily_allowance is not None and proposed_today > daily_allowance:
            return BudgetGuardError(
                "daily",
                proposed_today - daily_allowance,
                daily_allowance,
            )
    return None
