from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from db import (
    UdhariPaymentError,
    close_udhari_entry,
    create_udhari_entry,
    record_udhari_settlement,
)
from services.cache import invalidate_udhari_cache
from services.currency import format_inr
from services.push_notifications import push_event_notifications
from services.personal_budget import today_in_india
from services.udhari import get_udhari_dashboard

udhari_bp = Blueprint("udhari", __name__, url_prefix="/udhari")

MAX_AMOUNT = Decimal("99999999.99")
UDHARI_PER_PAGE = 20
REPAYMENTS_PER_PAGE = 20
MAX_PAGE_NUMBER = 2147483647
PAYMENT_MODES = {"CASH", "UPI"}
UPI_APPS = {"Google Pay", "PhonePe", "Paytm", "BHIM", "Other UPI"}


def _parse_amount(raw_value, label):
    try:
        amount = Decimal(raw_value.strip())
        if (
            not amount.is_finite()
            or amount <= 0
            or amount > MAX_AMOUNT
            or amount.quantize(Decimal("0.01")) != amount
        ):
            raise InvalidOperation
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, AttributeError):
        raise ValueError(
            "{} must be positive, no greater than 99,999,999.99, "
            "and have at most two decimal places.".format(label)
        )


def _parse_date(raw_value, label):
    try:
        parsed = datetime.strptime(raw_value.strip(), "%Y-%m-%d").date()
    except (AttributeError, ValueError):
        raise ValueError("Choose a valid {} date.".format(label))
    if parsed.isoformat() != raw_value.strip():
        raise ValueError("Choose a valid {} date.".format(label))
    return parsed


def _payment_details(form):
    mode = form.get("payment_mode", "").strip().upper()
    if mode not in PAYMENT_MODES:
        raise ValueError("Choose Cash or UPI as the payment mode.")
    if mode == "CASH":
        return mode, None

    app = form.get("upi_app", "").strip()
    if app not in UPI_APPS:
        raise ValueError("Choose a valid UPI app.")
    if app == "Other UPI":
        custom_app = form.get("custom_upi_app", "").strip()
        if custom_app:
            if len(custom_app) > 40:
                raise ValueError("Custom UPI app names must be 40 characters or fewer.")
            app = custom_app
    return mode, app


def _redirect_to_tracker(status="OPEN"):
    if request.form.get("return_to") == "home":
        return redirect(url_for("home"))
    if status not in ("OPEN", "CLOSED"):
        status = "OPEN"
    return redirect(url_for("udhari.index", status=status))


def _parse_page(raw_page, label):
    try:
        page = int(raw_page)
    except (TypeError, ValueError):
        page = None
    if page is None or not 1 <= page <= MAX_PAGE_NUMBER:
        flash("Choose a valid {} page.".format(label), "warning")
        return 1
    return page


@udhari_bp.get("")
@login_required
def index():
    status = request.args.get("status", "OPEN").strip().upper()
    if status not in ("OPEN", "CLOSED"):
        status = "OPEN"
    page = _parse_page(request.args.get("page", "1"), "Udhari")
    settlements_page = _parse_page(
        request.args.get("settlements_page", "1"), "repayment history"
    )
    dashboard = get_udhari_dashboard(
        current_user.id,
        status=status,
        page=page,
        per_page=UDHARI_PER_PAGE,
        settlements_page=settlements_page,
        settlements_per_page=REPAYMENTS_PER_PAGE,
    )
    entries_pagination = dashboard["entries_pagination"]
    repayment_pagination = dashboard["repayment_pagination"]
    if (
        entries_pagination["page"] != page
        or repayment_pagination["page"] != settlements_page
    ):
        return redirect(
            url_for(
                "udhari.index",
                status=status,
                page=entries_pagination["page"],
                settlements_page=repayment_pagination["page"],
            )
        )
    return render_template(
        "udhari.html",
        entries=dashboard["entries"],
        entries_pagination=entries_pagination,
        repayments=dashboard["settlements"],
        repayment_pagination=repayment_pagination,
        status=status,
        summary=dashboard["summary"],
        today=today_in_india(),
    )


@udhari_bp.post("/add")
@login_required
def add():
    try:
        borrower_name = request.form.get("borrower_name", "").strip()
        if not borrower_name or len(borrower_name) > 120:
            raise ValueError("Enter a person's name of 1–120 characters.")

        borrower_phone = request.form.get("borrower_phone", "").strip() or None
        if borrower_phone and len(borrower_phone) > 20:
            raise ValueError("Phone references must be 20 characters or fewer.")

        amount = _parse_amount(request.form.get("amount", ""), "Amount")
        given_on = _parse_date(request.form.get("given_on", ""), "given")
        payment_mode, upi_app = _payment_details(request.form)
        description = request.form.get("description", "").strip() or None
        if description and len(description) > 255:
            raise ValueError("Descriptions must be 255 characters or fewer.")

        create_udhari_entry(
            current_user.id,
            borrower_name,
            borrower_phone,
            amount,
            payment_mode,
            upi_app,
            description,
            given_on,
        )
    except ValueError as error:
        flash(str(error), "danger")
        return _redirect_to_tracker()

    invalidate_udhari_cache(current_user.id)
    push_event_notifications(
        "UDHARI_ADDED",
        [
            {
                "user_id": current_user.id,
                "context": {
                    "borrower_name": borrower_name,
                    "amount": amount,
                },
            }
        ],
    )
    flash("Udhari for {} was recorded.".format(borrower_name), "success")
    return _redirect_to_tracker()


@udhari_bp.post("/<int:udhari_id>/settle")
@login_required
def settle(udhari_id):
    try:
        paid_amount = _parse_amount(
            request.form.get("paid_amount", ""), "Repayment"
        )
        settled_on = _parse_date(request.form.get("settled_on", ""), "repayment")
        payment_mode, upi_app = _payment_details(request.form)
        note = request.form.get("note", "").strip() or None
        if note and len(note) > 200:
            raise ValueError("Repayment notes must be 200 characters or fewer.")
        result = record_udhari_settlement(
            current_user.id,
            udhari_id,
            paid_amount,
            payment_mode,
            upi_app,
            note,
            settled_on,
        )
    except UdhariPaymentError as error:
        flash(
            "Repayment exceeds the remaining amount of {}. No payment was recorded."
            .format(format_inr(error.remaining_amount)),
            "danger",
        )
        return _redirect_to_tracker()
    except LookupError:
        flash("That udhari request is unavailable.", "warning")
        return _redirect_to_tracker()
    except ValueError as error:
        flash(str(error), "danger")
        return _redirect_to_tracker()

    invalidate_udhari_cache(current_user.id)
    push_event_notifications(
        "UDHARI_SETTLEMENT",
        [
            {
                "user_id": current_user.id,
                "context": {
                    "context_name": "Udhari for {}".format(
                        result["borrower_name"]
                    ),
                    "amount": paid_amount,
                },
            }
        ],
    )
    if result["closed"]:
        flash("Repayment recorded. The udhari is now fully settled.", "success")
        return _redirect_to_tracker("CLOSED")
    flash(
        "Repayment of {} recorded. {} remains."
        .format(format_inr(paid_amount), format_inr(result["remaining_amount"])),
        "success",
    )
    return _redirect_to_tracker()


@udhari_bp.post("/<int:udhari_id>/close")
@login_required
def close(udhari_id):
    try:
        was_closed = close_udhari_entry(current_user.id, udhari_id)
    except UdhariPaymentError as error:
        flash(
            "This request can only be closed after full repayment; {} remains."
            .format(format_inr(error.remaining_amount)),
            "warning",
        )
        return _redirect_to_tracker()
    except LookupError:
        flash("That udhari request is unavailable.", "warning")
        return _redirect_to_tracker()

    if was_closed:
        invalidate_udhari_cache(current_user.id)
        flash("The fully repaid udhari request was closed.", "success")
    else:
        flash("This udhari request is already closed.", "info")
    return _redirect_to_tracker("CLOSED")
