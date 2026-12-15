import mysql.connector
from flask import Blueprint, current_app, jsonify, request

from db import get_db


health_bp = Blueprint("health", __name__)


@health_bp.route("/healthz", methods=["GET", "HEAD"])
def healthz():
    if request.args.get("db") == "1":
        try:
            with get_db().cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except (mysql.connector.Error, TimeoutError):
            current_app.logger.exception("Database probe failed on /healthz.")
            return jsonify(status="degraded"), 503

    return jsonify(status="ok"), 200
