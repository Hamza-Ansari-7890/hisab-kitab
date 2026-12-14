import click
import secrets

from flask import (
    Flask,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import LoginManager, current_user, login_required

from config import Config
from db import (
    get_user_by_id,
    get_user_group_overview,
    init_db_app,
    initialize_database,
)
from routes.auth import auth_bp
from routes.expenses import expenses_bp
from routes.groups import groups_bp
from routes.notifications import notifications_bp
from routes.udhari import udhari_bp
from services.currency import format_inr
from services.cache import get_cache, get_cache_version, set_cache
from services.meme_notifications import (
    ensure_monthly_vasooli_digest,
    get_notification_summary,
)
from services.personal_budget import month_for_date, today_in_india
from services.udhari import get_udhari_dashboard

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

    @app.context_processor
    def inject_notification_badge():
        if not current_user.is_authenticated:
            return {"notification_unread_count": 0}
        summary = get_notification_summary(current_user.id)
        return {"notification_unread_count": summary["unread_count"]}

    @app.after_request
    def add_security_headers(response):
        if request.path == "/static/manifest.json" and response.status_code == 200:
            response.headers["Content-Type"] = "application/manifest+json"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.get("/")
    @login_required
    def home():
        cache_key = "homepage_summary:{}".format(current_user.id)
        vasooli_cache_key = "vasooli_breakdown:{}".format(current_user.id)
        vasooli_cache_version = get_cache_version(vasooli_cache_key)
        group_overview = get_cache(cache_key)
        if group_overview is None:
            cache_version = get_cache_version(cache_key)
            group_overview = get_user_group_overview(current_user.id)
            set_cache(
                cache_key,
                group_overview,
                ttl=app.config["CACHE_TTL_SECONDS"],
                expected_version=cache_version,
            )
        udhari_dashboard = get_udhari_dashboard(
            current_user.id,
            group_overview=group_overview,
            expected_breakdown_version=vasooli_cache_version,
        )
        ensure_monthly_vasooli_digest(
            current_user.id,
            month_for_date(today_in_india()),
            udhari_dashboard["breakdown"]["combined_vasooli_total"],
        )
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
            vasooli_breakdown=udhari_dashboard["breakdown"],
            created_group=created_group,
            group_submission_token=submission_token,
        )

    @app.get("/welcome")
    def welcome():
        if current_user.is_authenticated:
            return redirect(url_for("home"))
        return redirect(url_for("auth.login"))

    @app.get("/offline")
    def offline():
        return render_template("offline.html")

    @app.get("/sw.js")
    def service_worker():
        response = send_from_directory(app.static_folder, "sw.js")
        response.headers["Content-Type"] = "application/javascript; charset=utf-8"
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    app.register_blueprint(auth_bp)
    app.register_blueprint(groups_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(udhari_bp)
    app.register_blueprint(notifications_bp)

    @app.cli.command("init-db")
    def init_db_command():
        """Create the application tables from schema.sql."""
        initialize_database()
        click.echo("Database tables initialized.")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"])
