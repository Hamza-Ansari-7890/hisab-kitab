import click
import secrets

from flask import Flask, redirect, render_template, session, url_for
from flask_login import LoginManager, current_user, login_required

from config import Config
from db import (
    get_user_by_id,
    get_user_group_overview,
    init_db_app,
    initialize_database,
)
from routes.auth import auth_bp
from routes.groups import groups_bp
from services.currency import format_inr

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "info"


@login_manager.user_loader
def load_user(user_id):
    try:
        return get_user_by_id(int(user_id))
    except (TypeError, ValueError):
        return None


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY must be configured in the environment.")
    init_db_app(app)
    app.jinja_env.filters["inr"] = format_inr
    login_manager.init_app(app)

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.get("/")
    @login_required
    def home():
        group_overview = get_user_group_overview(current_user.id)
        created_group = session.pop("created_group", None)
        submission_token = None
        if created_group is None:
            submission_token = secrets.token_urlsafe(32)
            tokens = session.get("group_create_tokens", [])
            if not isinstance(tokens, list):
                tokens = []
            tokens.append(submission_token)
            session["group_create_tokens"] = tokens[-5:]
        return render_template(
            "home.html",
            groups=group_overview["groups"],
            group_totals=group_overview,
            created_group=created_group,
            group_submission_token=submission_token,
        )

    @app.get("/welcome")
    def welcome():
        if current_user.is_authenticated:
            return redirect(url_for("home"))
        return redirect(url_for("auth.login"))

    app.register_blueprint(auth_bp)
    app.register_blueprint(groups_bp)

    @app.cli.command("init-db")
    def init_db_command():
        """Create the application tables from schema.sql."""
        initialize_database()
        click.echo("Database tables initialized.")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"])
