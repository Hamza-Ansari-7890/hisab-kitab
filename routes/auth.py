import re
import secrets
import unicodedata

import mysql.connector
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    create_user,
    find_duplicate_user,
    get_user_by_identifier,
    username_exists,
)

auth_bp = Blueprint("auth", __name__)
EMAIL_PATTERN = re.compile(r"^[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?(?:\.[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?)+$", re.IGNORECASE)
PHONE_PATTERN = re.compile(r"^\+?[0-9](?:[0-9 ().-]*[0-9])?$")
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,60}$")


def _csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@auth_bp.before_app_request
def protect_post_requests():
    if request.method == "POST":
        if request.endpoint == "push.monthly_vasooli":
            return None
        supplied = request.form.get("csrf_token", "")
        supplied = supplied or request.headers.get("X-CSRF-Token", "")
        expected = session.get("_csrf_token", "")
        if not expected or not secrets.compare_digest(supplied, expected):
            flash("Your session expired. Please try again.", "warning")
            if request.endpoint == "auth.register":
                return redirect(url_for("auth.register"))
            return redirect(url_for("auth.login"))


@auth_bp.app_context_processor
def inject_csrf_token():
    return {"csrf_token": _csrf_token}


def _username_base(full_name):
    normalized = unicodedata.normalize("NFKD", full_name)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", ".", ascii_name).strip(".")
    return (slug or "member")[:50]


def _available_username(full_name):
    base = _username_base(full_name)
    candidate = base
    suffix = 1
    while username_exists(candidate):
        suffix += 1
        candidate = "{}{}".format(base[: 60 - len(str(suffix))], suffix)
    return candidate


def _registration_errors(form):
    errors = {}
    full_name = form.get("full_name", "").strip()
    email = form.get("email", "").strip().lower()
    phone = form.get("phone", "").strip()
    username = form.get("username", "").strip().lower()
    password = form.get("password", "")

    if not full_name:
        errors["full_name"] = "Enter your full name."
    elif len(full_name) > 120:
        errors["full_name"] = "Your name must be 120 characters or fewer."
    elif len(full_name) < 2 or not any(character.isalpha() for character in full_name):
        errors["full_name"] = "Enter a name with at least two characters and a letter."
    if not EMAIL_PATTERN.fullmatch(email) or len(email) > 150:
        errors["email"] = "Enter a valid email address."
    if (
        not PHONE_PATTERN.fullmatch(phone)
        or not 7 <= sum(character.isdigit() for character in phone) <= 15
    ):
        errors["phone"] = "Enter a valid phone number (7–15 digits)."
    if username and not USERNAME_PATTERN.fullmatch(username):
        errors["username"] = "Use 3–60 letters, numbers, dots, dashes, or underscores."
    if len(password) < 8:
        errors["password"] = "Use at least 8 characters for your password."
    elif len(password) > 120:
        errors["password"] = "Use no more than 120 characters for your password."
    elif not any(character.islower() for character in password) or not any(
        character.isupper() for character in password
    ) or not any(character.isdigit() for character in password):
        errors["password"] = "Include an uppercase letter, a lowercase letter, and a number."

    return errors


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    form = request.form if request.method == "POST" else {}
    errors = {}
    if request.method == "POST":
        errors = _registration_errors(form)
        if not errors:
            full_name = form.get("full_name", "").strip()
            email = form.get("email", "").strip().lower()
            phone = form.get("phone", "").strip()
            username = form.get("username", "").strip().lower()
            duplicates = find_duplicate_user(email, phone, username or None)
            for existing in duplicates:
                if existing["email"].lower() == email:
                    errors["email"] = "An account already uses this email."
                if existing["phone"] == phone:
                    errors["phone"] = "An account already uses this phone number."
                if username and existing["username"].lower() == username:
                    errors["username"] = "That username is already taken."

            if not errors:
                chosen_username = username or _available_username(full_name)
                try:
                    user_id = create_user(
                        full_name,
                        chosen_username,
                        email,
                        phone,
                        generate_password_hash(form.get("password", "")),
                    )
                except mysql.connector.IntegrityError:
                    errors["form"] = (
                        "Those account details were just registered. Check your email, "
                        "phone, and username, then try again."
                    )
                else:
                    user = get_user_by_identifier(chosen_username)
                    if user is None or user.id != user_id:
                        raise RuntimeError("The newly created user could not be loaded.")
                    login_user(user)
                    session.pop("_csrf_token", None)
                    flash(
                        "Your ledger is ready. Welcome to Hisab Kitab, {}!".format(full_name),
                        "success",
                    )
                    return redirect(url_for("home"))

        if errors:
            flash("Please review the highlighted details and try again.", "danger")

    return render_template("register.html", form=form, errors=errors)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    identifier = ""
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip().lower()
        password = request.form.get("password", "")
        user = get_user_by_identifier(identifier) if identifier and password else None
        if user and check_password_hash(user.password_hash, password):
            login_user(user, remember=request.form.get("remember") == "on")
            session.pop("_csrf_token", None)
            flash("Welcome back, {}.".format(user.full_name.split()[0]), "success")
            return redirect(url_for("home"))

        flash("That sign-in combination didn’t match. Please try again.", "danger")

    return render_template("login.html", identifier=identifier)


@auth_bp.post("/logout")
def logout():
    if current_user.is_authenticated:
        logout_user()
        session.clear()
        flash("You’ve been signed out. See you again soon!", "success")
    return redirect(url_for("auth.login"))
