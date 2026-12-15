import click

from flask import (
    Flask,
    render_template,
    request,
    send_from_directory,
)
from flask_login import LoginManager, current_user, login_required

from config import Config
from db import get_user_by_id, init_db_app, initialize_database
from routes.auth import auth_bp
from routes.expenses import expenses_bp
from routes.health import health_bp
from routes.push import push_bp
from routes.udhari import udhari_bp
from services.currency import format_inr
from services.personal_budget import (
    PERSONAL_EXPENSE_CATEGORIES,
    get_personal_expense_summary,
    month_for_date,
    today_in_india,
)
from services.udhari import get_udhari_summary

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
        if request.path == "/static/manifest.json" and response.status_code == 200:
            response.headers["Content-Type"] = "application/manifest+json"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.get("/")
    @login_required
    def home():
        today = today_in_india()
        month_year = month_for_date(today)
        budget_summary = get_personal_expense_summary(
            current_user.id,
            month_year,
            today=today,
        )
        udhari_summary = get_udhari_summary(current_user.id)
        return render_template(
            "home.html",
            today=today,
            month_year=month_year,
            budget_summary=budget_summary,
            udhari_summary=udhari_summary,
            expense_categories=PERSONAL_EXPENSE_CATEGORIES,
        )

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
    app.register_blueprint(expenses_bp)
    app.register_blueprint(udhari_bp)
    app.register_blueprint(push_bp)
    app.register_blueprint(health_bp)

    @app.cli.command("init-db")
    def init_db_command():
        """Create the application tables from schema.sql."""
        initialize_database()
        click.echo("Database tables initialized.")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"])
