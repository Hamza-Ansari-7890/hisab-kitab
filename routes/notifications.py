from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from db import (
    mark_all_notifications_read,
    mark_notification_read,
    set_notification_tone,
)
from services.cache import invalidate_user_cache
from services.meme_notifications import get_notification_center

notifications_bp = Blueprint("notifications", __name__, url_prefix="/notifications")

FILTERS = {
    "all": "All",
    "unread": "Unread",
    "monthly": "Monthly Vasooli",
}


@notifications_bp.get("")
@login_required
def index():
    filter_name = request.args.get("filter", "all").strip().lower()
    if filter_name not in FILTERS:
        filter_name = "all"
    center = get_notification_center(current_user.id, filter_name)
    return render_template(
        "notifications.html",
        notifications=center["notifications"],
        unread_count=center["summary"]["unread_count"],
        tone=center["summary"]["tone"],
        active_filter=filter_name,
        filters=FILTERS,
    )


@notifications_bp.post("/<int:notification_id>/read")
@login_required
def mark_read(notification_id):
    filter_name = request.form.get("filter", "all").strip().lower()
    if filter_name not in FILTERS:
        filter_name = "all"

    if mark_notification_read(current_user.id, notification_id):
        invalidate_user_cache(current_user.id)
        flash("Notification marked as read.", "success")
    else:
        flash("That notification is unavailable or already read.", "info")
    return redirect(url_for("notifications.index", filter=filter_name))


@notifications_bp.post("/read-all")
@login_required
def mark_all_read():
    updated_count = mark_all_notifications_read(current_user.id)
    if updated_count:
        invalidate_user_cache(current_user.id)
        flash("All notifications marked as read.", "success")
    else:
        flash("You have no unread notifications.", "info")
    return redirect(url_for("notifications.index"))


@notifications_bp.post("/tone")
@login_required
def save_tone():
    tone = request.form.get("tone", "").strip().upper()
    if tone not in ("CLEAN", "CHEEKY"):
        flash("Choose Clean or Cheeky tone.", "danger")
        return redirect(url_for("notifications.index"))

    set_notification_tone(current_user.id, tone)
    invalidate_user_cache(current_user.id)
    flash(
        "Your notification vibe is now {}.".format(
            "Clean / Veg" if tone == "CLEAN" else "Spicy / Cheeky"
        ),
        "success",
    )
    return redirect(url_for("notifications.index"))
