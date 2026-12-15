import secrets

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from db import get_user_by_identifier

auth_bp = Blueprint("auth", __name__)
from werkzeug.security import check_password_hash


def _csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@auth_bp.before_app_request
def protect_post_requests():
    if request.method == "POST" and request.endpoint is not None:
        if request.endpoint == "push.monthly_vasooli":
            return None
        supplied = request.form.get("csrf_token", "")
        supplied = supplied or request.headers.get("X-CSRF-Token", "")
        expected = session.get("_csrf_token", "")
        if not expected or not secrets.compare_digest(supplied, expected):
            flash("Your session expired. Please try again.", "warning")
            return redirect(url_for("auth.login"))


@auth_bp.app_context_processor
def inject_csrf_token():
    return {"csrf_token": _csrf_token}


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
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You’ve been signed out. See you again soon!", "success")
    return redirect(url_for("auth.login"))
