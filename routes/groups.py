import re
import secrets
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required

from db import (
    LastGroupMemberError,
    UnsettledGroupBalanceError,
    create_group,
    create_group_split,
    delete_group_split,
    get_group_for_member,
    get_group_page_data,
    get_group_members,
    leave_group_if_settled,
    join_group_by_code,
    record_group_settlement,
    update_group_split,
)
from services.currency import format_inr
from services.cache import (
    get_cache,
    get_cache_version,
    invalidate_group_cache,
    invalidate_user_cache,
    set_cache,
)
from services.settlements import build_group_page_settlement_summary
from services.push_notifications import push_event_notifications

groups_bp = Blueprint("groups", __name__, url_prefix="/groups")
INVITE_CODE_PATTERN = re.compile(r"^HK-[A-Z2-9]{8}$")
MAX_SPLIT_AMOUNT = Decimal("99999999.99")


def _invalidate_group_and_members(group_id, *additional_user_ids):
    invalidate_group_cache(group_id)
    for user_id in additional_user_ids:
        invalidate_user_cache(user_id)
    members = get_group_members(group_id)
    member_ids = {member["id"] for member in members}
    for user_id in member_ids:
        invalidate_user_cache(user_id)
    return members


@groups_bp.post("/create")
@login_required
def create():
    name = request.form.get("name", "").strip()
    submission_token = request.form.get("submission_token", "")
    valid_tokens = session.get("group_create_tokens", [])
    if not isinstance(valid_tokens, list) or not any(
        isinstance(token, str) and secrets.compare_digest(token, submission_token)
        for token in valid_tokens
    ):
        flash("This group form has expired. Please open it again and retry.", "warning")
        return redirect(url_for("home"))

    session["group_create_tokens"] = [
        token for token in valid_tokens if token != submission_token
    ]
    if not name or len(name) > 120:
        flash("Enter a group name of 1–120 characters.", "danger")
        return redirect(url_for("home"))

    created_group = create_group(name, current_user.id, submission_token)
    if created_group["already_created"]:
        flash("This group was already created. No duplicate was added.", "info")
        return redirect(
            url_for("groups.group_detail", group_id=created_group["id"])
        )
    _invalidate_group_and_members(created_group["id"], current_user.id)
    session["created_group"] = {
        "id": created_group["id"],
        "name": name,
        "invite_code": created_group["invite_code"],
    }
    flash("Your group has been created. Invite others with its code.", "success")
    return redirect(url_for("home"))


@groups_bp.post("/join")
@login_required
def join():
    invite_code = request.form.get("invite_code", "").strip().upper()
    if not INVITE_CODE_PATTERN.fullmatch(invite_code):
        flash("Enter a valid group invite code.", "danger")
        return redirect(url_for("home"))

    group = join_group_by_code(invite_code, current_user.id)
    if group is None:
        flash("We couldn’t find a group with that invite code.", "danger")
        return redirect(url_for("home"))
    if group["already_joined"]:
        flash("You’re already a member of {}.".format(group["name"]), "info")
        return redirect(url_for("home"))

    members = _invalidate_group_and_members(group["id"], current_user.id)
    push_event_notifications(
        "MEMBER_JOINED",
        [
            {
                "user_id": member["id"],
                "context": {
                    "member_name": current_user.full_name,
                    "group_name": group["name"],
                    "group_id": group["id"],
                },
            }
            for member in members
            if member["id"] != current_user.id
        ],
    )
    flash("You joined {}. It’s now in Your Groups.".format(group["name"]), "success")
    return redirect(url_for("home"))


@groups_bp.get("/<int:group_id>")
@login_required
def group_detail(group_id):
    cache_key = "group_detail:{}:{}".format(group_id, current_user.id)
    page_data = get_cache(cache_key)
    if page_data is not None:
        if get_group_for_member(group_id, current_user.id) is None:
            page_data = None
    else:
        cache_version = get_cache_version(cache_key)
        page_data = get_group_page_data(group_id, current_user.id)
        if page_data is not None:
            set_cache(
                cache_key,
                page_data,
                ttl=current_app.config["CACHE_TTL_SECONDS"],
                expected_version=cache_version,
            )
    if page_data is None:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    return render_template(
        "group.html",
        group=page_data["group"],
        members=page_data["members"],
        splits=page_data["splits"],
        settlement_summary=build_group_page_settlement_summary(
            page_data, current_user.id
        ),
    )


def _parse_split_form(group_id):
    title = request.form.get("title", "").strip()
    errors = []
    if not title or len(title) > 180:
        errors.append("Enter a purpose of 1–180 characters.")

    try:
        total_amount = Decimal(request.form.get("amount", "").strip())
        if not total_amount.is_finite() or total_amount <= 0 or total_amount > MAX_SPLIT_AMOUNT:
            raise InvalidOperation
        rounded_amount = total_amount.quantize(Decimal("0.01"))
        if rounded_amount <= 0 or rounded_amount != total_amount:
            raise InvalidOperation
        total_amount = rounded_amount
    except (InvalidOperation, ValueError):
        total_amount = None
        errors.append("Enter a positive amount up to 99,999,999.99 with at most two decimal places.")

    raw_member_ids = request.form.getlist("member_ids")
    try:
        selected_ids = [int(value) for value in raw_member_ids]
    except ValueError:
        selected_ids = []
        errors.append("Select valid group members to share this split with.")
    if not selected_ids:
        errors.append("Select at least one group member to share this split with.")
    elif len(selected_ids) != len(set(selected_ids)):
        errors.append("A group member can only be selected once.")

    valid_member_ids = {member["id"] for member in get_group_members(group_id)}
    if selected_ids and not set(selected_ids).issubset(valid_member_ids):
        errors.append("Choose only members of this group.")

    if errors:
        return None, errors

    selected_ids.sort()
    total_cents = int(total_amount * 100)
    base_share, extra_cents = divmod(total_cents, len(selected_ids))
    shares = [
        (
            user_id,
            Decimal(base_share + (1 if index < extra_cents else 0)) / 100,
        )
        for index, user_id in enumerate(selected_ids)
    ]
    return (title, total_amount, shares), []


@groups_bp.post("/<int:group_id>/splits/create")
@login_required
def create_split(group_id):
    group = get_group_for_member(group_id, current_user.id)
    if group is None:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    split_data, errors = _parse_split_form(group_id)
    if errors:
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("groups.group_detail", group_id=group_id))

    title, total_amount, shares = split_data

    try:
        create_group_split(
            group_id,
            current_user.id,
            title,
            total_amount,
            shares,
        )
    except PermissionError:
        flash("Only group members can create a split.", "danger")
        return redirect(url_for("home"))
    except ValueError as error:
        flash(str(error), "danger")
        return redirect(url_for("groups.group_detail", group_id=group_id))

    members = _invalidate_group_and_members(group_id)
    member_names = {member["id"]: member["full_name"] for member in members}
    push_event_notifications(
        "SPLIT_CREATED",
        [
            {
                "user_id": user_id,
                "context": {
                    "actor_name": current_user.full_name,
                    "group_name": group["name"],
                    "group_id": group_id,
                    "split_title": title,
                    "amount": total_amount,
                    "member_share": share_amount,
                },
            }
            for user_id, share_amount in shares
            if user_id != current_user.id and user_id in member_names
        ],
    )
    flash("Your split was added to the group ledger.", "success")
    return redirect(url_for("groups.group_detail", group_id=group_id))


@groups_bp.post("/<int:group_id>/splits/<int:split_id>/edit")
@login_required
def edit_split(group_id, split_id):
    group = get_group_for_member(group_id, current_user.id)
    if group is None:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    split_data, errors = _parse_split_form(group_id)
    if errors:
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("groups.group_detail", group_id=group_id))

    title, total_amount, shares = split_data
    try:
        update_group_split(
            group_id,
            split_id,
            current_user.id,
            title,
            total_amount,
            shares,
        )
    except PermissionError:
        flash("Only the person who created this split can edit it.", "danger")
    except LookupError:
        flash("That split is no longer available.", "warning")
    except ValueError as error:
        flash(str(error), "danger")
    else:
        members = _invalidate_group_and_members(group_id)
        push_event_notifications(
            "SPLIT_EDITED",
            [
                {
                    "user_id": member["id"],
                    "context": {
                        "actor_name": current_user.full_name,
                        "group_name": group["name"],
                        "group_id": group_id,
                        "split_title": title,
                        "amount": total_amount,
                    },
                }
                for member in members
                if member["id"] != current_user.id
            ],
        )
        flash("Split updated. Group balances have been recalculated.", "success")
    return redirect(url_for("groups.group_detail", group_id=group_id))


@groups_bp.post("/<int:group_id>/splits/<int:split_id>/delete")
@login_required
def remove_split(group_id, split_id):
    group = get_group_for_member(group_id, current_user.id)
    if group is None:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    try:
        deleted_split = delete_group_split(group_id, split_id, current_user.id)
    except PermissionError:
        flash("Only the person who created this split can delete it.", "danger")
    except LookupError:
        flash("That split is no longer available.", "warning")
    else:
        members = _invalidate_group_and_members(group_id)
        if deleted_split is not None:
            push_event_notifications(
                "SPLIT_DELETED",
                [
                    {
                        "user_id": member["id"],
                        "context": {
                            "actor_name": current_user.full_name,
                            "group_name": group["name"],
                            "group_id": group_id,
                            "split_title": deleted_split["title"],
                            "amount": deleted_split["total_amount"],
                        },
                    }
                    for member in members
                    if member["id"] != current_user.id
                ],
            )
        flash("Split deleted. Group balances have been recalculated.", "success")
    return redirect(url_for("groups.group_detail", group_id=group_id))


@groups_bp.post("/<int:group_id>/settle")
@login_required
def settle_group(group_id):
    group = get_group_for_member(group_id, current_user.id)
    if group is None:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    errors = []
    try:
        payee_id = int(request.form.get("payee_id", ""))
    except ValueError:
        payee_id = None
        errors.append("Choose a valid creditor to pay.")

    try:
        amount = Decimal(request.form.get("amount", "").strip())
        if not amount.is_finite() or amount <= 0 or amount > MAX_SPLIT_AMOUNT:
            raise InvalidOperation
        rounded_amount = amount.quantize(Decimal("0.01"))
        if rounded_amount != amount:
            raise InvalidOperation
        amount = rounded_amount
    except (InvalidOperation, ValueError):
        amount = None
        errors.append("Enter a positive settlement amount with at most two decimal places.")

    note = request.form.get("note", "").strip() or None
    if note and len(note) > 180:
        errors.append("Settlement notes must be 180 characters or fewer.")
    if payee_id == current_user.id:
        errors.append("You cannot settle up with yourself.")

    if errors:
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("groups.group_detail", group_id=group_id, tab="settle-up"))

    try:
        record_group_settlement(
            group_id,
            current_user.id,
            payee_id,
            amount,
            note,
        )
    except PermissionError:
        flash("You must be a current group member to record a settlement.", "danger")
        return redirect(url_for("groups.group_detail", group_id=group_id, tab="settle-up"))
    except ValueError as error:
        flash(str(error), "danger")
        return redirect(url_for("groups.group_detail", group_id=group_id, tab="settle-up"))

    members = _invalidate_group_and_members(group_id)
    member_ids = {member["id"] for member in members}
    recipients = [
        {
            "user_id": user_id,
            "context": {
                "payer_name": current_user.full_name,
                "context_name": group["name"],
                "group_id": group_id,
                "amount": amount,
            },
        }
        for user_id in (current_user.id, payee_id)
        if user_id in member_ids
    ]
    push_event_notifications("SETTLEMENT_MADE", recipients)
    flash("Payment recorded. The group balances have been updated.", "success")
    return redirect(url_for("groups.group_detail", group_id=group_id, tab="settle-up"))


@groups_bp.post("/<int:group_id>/leave")
@login_required
def leave_group(group_id):
    if get_group_for_member(group_id, current_user.id) is None:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    try:
        leave_group_if_settled(group_id, current_user.id)
    except UnsettledGroupBalanceError as error:
        if error.net_balance < 0:
            message = (
                "Bhai saab, pehle hisaab clear kardo—aise bhaag ke kahan jaoge? "
                "Pehle {} settle karo, tabhi group chhodne milega!".format(
                    format_inr(error.amount)
                )
            )
        else:
            message = (
                "Bhai paise to lete jao! Jab tak aapka {} baki hai, tab tak group "
                "kaise chhodoge? Pehle vasooli/settle kar lo!".format(
                    format_inr(error.amount)
                )
            )
        flash(message, "warning")
        return redirect(
            url_for("groups.group_detail", group_id=group_id, tab="settle-up")
        )
    except LastGroupMemberError:
        flash(
            "You’re the last member, so this group can’t be left. Keep it around for its ledger history.",
            "warning",
        )
        return redirect(url_for("groups.group_detail", group_id=group_id))
    except PermissionError:
        flash("That group is unavailable or you are not a member.", "warning")
        return redirect(url_for("home"))

    _invalidate_group_and_members(group_id, current_user.id)
    flash("You left the group. Your ledger history remains available to its members.", "success")
    return redirect(url_for("home"))
