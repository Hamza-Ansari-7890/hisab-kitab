from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from db import (
    create_personal_expense,
    delete_personal_expense,
    set_monthly_budget,
)
from services.cache import invalidate_personal_expense_cache
from services.currency import format_inr
from services.push_notifications import push_event_notifications
from services.personal_budget import (
    MAX_AMOUNT,
    PERSONAL_EXPENSE_CATEGORIES,
    BudgetGuardError,
    get_personal_expense_dashboard,
    month_for_date,
    today_in_india,
    validate_month_year,
)

expenses_bp = Blueprint("expenses", __name__, url_prefix="/expenses")
EXPENSES_PER_PAGE = 20
MAX_PAGE_NUMBER = 2147483647


def _redirect_to_month(month_year):
    if request.form.get("return_to") == "home":
        return redirect(url_for("home"))
    try:
        validate_month_year(month_year)
    except ValueError:
        month_year = month_for_date(today_in_india())
    return redirect(url_for("expenses.index", month=month_year))


def _parse_page(raw_page):
    try:
        page = int(raw_page)
    except (TypeError, ValueError):
        return None
    return page if 1 <= page <= MAX_PAGE_NUMBER else None


def _parse_amount(raw_value, allow_zero=False):
    try:
        amount = Decimal(raw_value.strip())
        if (
            not amount.is_finite()
            or amount < 0
            or (amount == 0 and not allow_zero)
            or amount > MAX_AMOUNT
        ):
            raise InvalidOperation
        rounded_amount = amount.quantize(Decimal("0.01"))
        if rounded_amount != amount:
            raise InvalidOperation
        return rounded_amount
    except (InvalidOperation, ValueError, AttributeError):
        raise ValueError(
            "Enter a valid amount up to 99,999,999.99 with at most two decimal places."
        )


def _parse_month_form():
    month_year = request.form.get("month_year", "")
    validate_month_year(month_year)
    return month_year


@expenses_bp.get("")
@login_required
def index():
    today = today_in_india()
    month_year = request.args.get("month", month_for_date(today))
    try:
        validate_month_year(month_year)
    except ValueError:
        flash("Choose a valid month in YYYY-MM format.", "warning")
        return _redirect_to_month(month_for_date(today))

    page = _parse_page(request.args.get("page", "1"))
    if page is None:
        flash("Choose a valid expense page.", "warning")
        return redirect(url_for("expenses.index", month=month_year))

    dashboard = get_personal_expense_dashboard(
        current_user.id,
        month_year,
        today=today,
        page=page,
        per_page=EXPENSES_PER_PAGE,
    )
    pagination = {
        key: dashboard[key]
        for key in (
            "page",
            "per_page",
            "total_items",
            "total_pages",
            "has_previous",
            "has_next",
            "previous_page",
            "next_page",
        )
    }
    if pagination["page"] != page:
        return redirect(
            url_for(
                "expenses.index",
                month=month_year,
                page=pagination["page"],
            )
        )
    return render_template(
        "expenses.html",
        month_year=month_year,
        summary=dashboard["summary"],
        expenses=dashboard["expenses"],
        pagination=pagination,
    )


@expenses_bp.post("/budget")
@login_required
def save_budget():
    try:
        month_year = _parse_month_form()
        budget_amount = _parse_amount(request.form.get("budget_amount", ""), allow_zero=True)
    except ValueError as error:
        flash(str(error), "danger")
        return _redirect_to_month(request.form.get("month_year", ""))

    try:
        set_monthly_budget(current_user.id, month_year, budget_amount)
    except LookupError:
        flash("Your account is unavailable. Please sign in again.", "danger")
        return redirect(url_for("auth.login"))

    invalidate_personal_expense_cache(current_user.id, month_year)
    flash(
        "Monthly budget set to {} for {}.".format(
            format_inr(budget_amount), month_year
        ),
        "success",
    )
    return _redirect_to_month(month_year)


@expenses_bp.post("/add")
@login_required
def add():
    month_year = request.form.get("month_year", "")
    try:
        amount = _parse_amount(request.form.get("amount", ""))
        category = request.form.get("category", "")
        if category not in PERSONAL_EXPENSE_CATEGORIES:
            raise ValueError("Choose a valid expense category.")

        note = request.form.get("note", "").strip() or None
        if note and len(note) > 220:
            raise ValueError("Expense notes must be 220 characters or fewer.")

        spent_on_text = request.form.get("spent_on", "").strip()
        spent_on = datetime.strptime(spent_on_text, "%Y-%m-%d").date()
        if spent_on.isoformat() != spent_on_text:
            raise ValueError("Choose a valid expense date.")
        month_year = month_for_date(spent_on)
    except (InvalidOperation, ValueError, TypeError) as error:
        flash(str(error) or "Enter valid expense details.", "danger")
        return _redirect_to_month(month_year)

    try:
        create_personal_expense(
            current_user.id,
            amount,
            category,
            note,
            spent_on,
        )
    except BudgetGuardError as error:
        invalidate_personal_expense_cache(current_user.id, month_year)
        push_event_notifications(
            "BUDGET_EXCEEDED",
            [
                {
                    "user_id": current_user.id,
                    "context": {
                        "month": month_year,
                        "overage": error.overage,
                        "guard_name": (
                            "daily limit" if error.kind == "daily" else "monthly budget"
                        ),
                    },
                }
            ],
        )
        if error.kind == "daily":
            message = (
                "Expense blocked: it would exceed today's safe daily limit by {}. "
                "Reduce the expense or explicitly update your monthly budget."
            ).format(format_inr(error.overage))
        else:
            message = (
                "Expense blocked: it would exceed your monthly budget by {}. "
                "Reduce the expense or explicitly update your monthly budget."
            ).format(format_inr(error.overage))
        flash(message, "budget-exceeded")
        return _redirect_to_month(month_year)
    except LookupError:
        flash("Your account is unavailable. Please sign in again.", "danger")
        return redirect(url_for("auth.login"))
    except ValueError as error:
        flash(str(error), "danger")
        return _redirect_to_month(month_year)

    invalidate_personal_expense_cache(current_user.id, month_year)
    flash("Personal expense added.", "success")
    return _redirect_to_month(month_year)


@expenses_bp.post("/<int:expense_id>/delete")
@login_required
def remove(expense_id):
    try:
        deleted_month = delete_personal_expense(current_user.id, expense_id)
    except LookupError:
        flash("Your account is unavailable. Please sign in again.", "danger")
        return redirect(url_for("auth.login"))

    if deleted_month is None:
        flash("That expense is no longer available.", "warning")
        return _redirect_to_month(request.form.get("month_year", ""))

    invalidate_personal_expense_cache(current_user.id, deleted_month)
    flash("Personal expense deleted.", "success")
    return _redirect_to_month(deleted_month)
