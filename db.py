import secrets
import threading
from pathlib import Path
from decimal import Decimal

import mysql.connector
from mysql.connector.pooling import MySQLConnectionPool
from flask import current_app, g
from flask_login import UserMixin


class User(UserMixin):
    def __init__(self, row):
        self.id = row["id"]
        self.full_name = row["full_name"]
        self.username = row["username"]
        self.email = row["email"]
        self.phone = row["phone"]
        self.password_hash = row["password_hash"]


def _connection_options(include_database=True):
    options = {
        "host": current_app.config["MYSQL_HOST"],
        "port": current_app.config["MYSQL_PORT"],
        "user": current_app.config["MYSQL_USER"],
        "password": current_app.config["MYSQL_PASSWORD"],
        "database": current_app.config["MYSQL_DATABASE"] if include_database else None,
        "autocommit": False,
        "connection_timeout": current_app.config.get("MYSQL_CONNECT_TIMEOUT", 10),
        "ssl_disabled": False,
    }
    ssl_ca = current_app.config.get("MYSQL_SSL_CA")
    if ssl_ca:
        options["ssl_ca"] = ssl_ca
        verify_certificate = current_app.config.get("MYSQL_SSL_VERIFY_CERT", True)
        options["ssl_verify_cert"] = verify_certificate
        options["ssl_verify_identity"] = verify_certificate
    return options


def init_db_app(app):
    pool_size = int(app.config.get("MYSQL_POOL_SIZE", 5))
    if not 1 <= pool_size <= 32:
        raise RuntimeError("MYSQL_POOL_SIZE must be between 1 and 32.")
    app.extensions["mysql_pool_lock"] = threading.Lock()
    app.extensions["mysql_pool_semaphore"] = threading.BoundedSemaphore(
        pool_size
    )

    @app.teardown_appcontext
    def close_db_connection(_=None):
        connection = g.pop("mysql_connection", None)
        if connection is not None:
            try:
                connection.rollback()
            finally:
                try:
                    connection.close()
                finally:
                    app.extensions["mysql_pool_semaphore"].release()


def get_db():
    if "mysql_connection" in g:
        return g.mysql_connection

    semaphore = current_app.extensions["mysql_pool_semaphore"]
    if not semaphore.acquire(
        timeout=current_app.config.get("MYSQL_CONNECT_TIMEOUT", 10)
    ):
        raise TimeoutError("Timed out waiting for an available MySQL connection.")

    try:
        pool = current_app.extensions.get("mysql_pool")
        if pool is None:
            with current_app.extensions["mysql_pool_lock"]:
                pool = current_app.extensions.get("mysql_pool")
                if pool is None:
                    pool_options = _connection_options()
                    pool_options.update(
                        pool_name="hisab_{}".format(secrets.token_hex(4)),
                        pool_size=current_app.config.get("MYSQL_POOL_SIZE", 5),
                        pool_reset_session=True,
                    )
                    pool = MySQLConnectionPool(**pool_options)
                    current_app.extensions["mysql_pool"] = pool
        g.mysql_connection = pool.get_connection()
        return g.mysql_connection
    except Exception:
        semaphore.release()
        raise


def get_connection(include_database=True):
    if include_database:
        return get_db()
    return mysql.connector.connect(**_connection_options(include_database=False))


def get_user_by_id(user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT id, full_name, username, email, phone, password_hash
               FROM users WHERE id = %s""",
            (user_id,),
        )
        row = cursor.fetchone()
        return User(row) if row else None
    finally:
        cursor.close()
        connection.rollback()


def get_user_by_identifier(identifier):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT id, full_name, username, email, phone, password_hash
               FROM users WHERE username = %s OR email = %s LIMIT 1""",
            (identifier, identifier),
        )
        row = cursor.fetchone()
        return User(row) if row else None
    finally:
        cursor.close()
        connection.rollback()


def get_personal_expense_summary_data(user_id, month_year, today):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT
                   (SELECT budget_amount FROM monthly_budgets
                    WHERE user_id = %s AND month_year = %s) AS budget_amount,
                   COALESCE(SUM(amount), 0.00) AS total_spent,
                   COALESCE(SUM(CASE WHEN spent_on = %s THEN amount ELSE 0.00 END), 0.00)
                       AS today_spent,
                   COUNT(*) AS total_expenses
               FROM personal_expenses
               WHERE user_id = %s AND month_year = %s""",
            (user_id, month_year, today, user_id, month_year),
        )
        summary = cursor.fetchone()
        cursor.execute(
            """SELECT category, SUM(amount) AS total_amount, COUNT(*) AS total_count
               FROM personal_expenses
               WHERE user_id = %s AND month_year = %s
               GROUP BY category
               ORDER BY total_amount DESC, category ASC""",
            (user_id, month_year),
        )
        summary["categories"] = cursor.fetchall()
        return summary
    finally:
        cursor.close()
        connection.rollback()


def get_personal_expense_page(user_id, month_year, page, per_page):
    if page < 1 or per_page < 1:
        raise ValueError("Page and page size must be positive integers.")

    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT COUNT(*) AS total_items
               FROM personal_expenses
               WHERE user_id = %s AND month_year = %s""",
            (user_id, month_year),
        )
        total_items = int(cursor.fetchone()["total_items"])
        total_pages = max(1, (total_items + per_page - 1) // per_page)
        page = min(page, total_pages)
        offset = (page - 1) * per_page
        cursor.execute(
            """SELECT id, amount, category, note, spent_on, month_year, created_at
               FROM personal_expenses
               WHERE user_id = %s AND month_year = %s
               ORDER BY spent_on DESC, created_at DESC, id DESC
               LIMIT %s OFFSET %s""",
            (user_id, month_year, per_page, offset),
        )
        return {
            "expenses": cursor.fetchall(),
            "total_items": total_items,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
        }
    finally:
        cursor.close()
        connection.rollback()


def set_monthly_budget(user_id, month_year, budget_amount):
    if budget_amount < 0 or budget_amount > Decimal("99999999.99"):
        raise ValueError("Budget must be between 0.00 and 99,999,999.99.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,))
        if cursor.fetchone() is None:
            raise LookupError("The user is unavailable.")

        cursor.execute(
            """SELECT id FROM monthly_budgets
               WHERE user_id = %s AND month_year = %s FOR UPDATE""",
            (user_id, month_year),
        )
        existing_budget = cursor.fetchone()
        if existing_budget:
            cursor.execute(
                """UPDATE monthly_budgets SET budget_amount = %s
                   WHERE id = %s AND user_id = %s""",
                (budget_amount, existing_budget[0], user_id),
            )
        else:
            cursor.execute(
                """INSERT INTO monthly_budgets (user_id, month_year, budget_amount)
                   VALUES (%s, %s, %s)""",
                (user_id, month_year, budget_amount),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def create_personal_expense(user_id, amount, category, note, spent_on):
    from services.personal_budget import check_expense_guard, today_in_india

    if amount <= 0 or amount > Decimal("99999999.99"):
        raise ValueError("Expense amount must be positive and within the supported limit.")
    if amount.quantize(Decimal("0.01")) != amount:
        raise ValueError("Expense amount can have at most two decimal places.")

    today = today_in_india()
    month_year = spent_on.strftime("%Y-%m")
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,))
        if cursor.fetchone() is None:
            raise LookupError("The user is unavailable.")

        cursor.execute(
            """SELECT budget_amount FROM monthly_budgets
               WHERE user_id = %s AND month_year = %s FOR UPDATE""",
            (user_id, month_year),
        )
        budget_row = cursor.fetchone()
        budget_amount = budget_row[0] if budget_row else None
        cursor.execute(
            """SELECT COALESCE(SUM(amount), 0.00),
                      COALESCE(SUM(CASE WHEN spent_on = %s THEN amount ELSE 0.00 END), 0.00)
               FROM personal_expenses
               WHERE user_id = %s AND month_year = %s""",
            (today, user_id, month_year),
        )
        total_spent, today_spent = cursor.fetchone()
        guard_error = check_expense_guard(
            budget_amount,
            total_spent,
            today_spent,
            amount,
            spent_on,
            month_year,
            today,
        )
        if guard_error is not None:
            raise guard_error

        cursor.execute(
            """INSERT INTO personal_expenses
               (user_id, amount, category, note, spent_on, month_year)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (user_id, amount, category, note, spent_on, month_year),
        )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def delete_personal_expense(user_id, expense_id):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,))
        if cursor.fetchone() is None:
            raise LookupError("The user is unavailable.")
        cursor.execute(
            """SELECT month_year FROM personal_expenses
               WHERE id = %s AND user_id = %s FOR UPDATE""",
            (expense_id, user_id),
        )
        expense = cursor.fetchone()
        if expense is None:
            connection.rollback()
            return None
        month_year = expense[0]
        cursor.execute(
            "DELETE FROM personal_expenses WHERE id = %s AND user_id = %s",
            (expense_id, user_id),
        )
        connection.commit()
        return month_year
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def get_udhari_summary_data(lender_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT
                   COALESCE(SUM(entry.amount), 0.00) AS total_given,
                   COALESCE(SUM(COALESCE(repayment.total_repaid, 0.00)), 0.00)
                       AS total_repaid,
                   COALESCE(SUM(
                       CASE WHEN entry.status = 'OPEN'
                            THEN GREATEST(
                                entry.amount - COALESCE(repayment.total_repaid, 0.00),
                                0.00
                            )
                            ELSE 0.00 END
                   ), 0.00) AS udhari_vasooli_total,
                   COALESCE(SUM(CASE WHEN entry.status = 'OPEN' THEN 1 ELSE 0 END), 0)
                       AS open_count,
                   COALESCE(SUM(CASE WHEN entry.status = 'CLOSED' THEN 1 ELSE 0 END), 0)
                       AS closed_count
               FROM udhari_entries AS entry
               LEFT JOIN (
                   SELECT udhari_id, SUM(paid_amount) AS total_repaid
                   FROM udhari_settlements
                   WHERE lender_id = %s
                   GROUP BY udhari_id
               ) AS repayment ON repayment.udhari_id = entry.id
               WHERE entry.lender_id = %s""",
            (lender_id, lender_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()
        connection.rollback()


def get_udhari_entries_page(lender_id, status, page, per_page):
    if status not in ("OPEN", "CLOSED") or page < 1 or per_page < 1:
        raise ValueError("Invalid Udhari page request.")

    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT COUNT(*) AS total_items
               FROM udhari_entries
               WHERE lender_id = %s AND status = %s""",
            (lender_id, status),
        )
        total_items = int(cursor.fetchone()["total_items"])
        total_pages = max(1, (total_items + per_page - 1) // per_page)
        page = min(page, total_pages)
        offset = (page - 1) * per_page
        cursor.execute(
            """SELECT entry.id, entry.lender_id, entry.borrower_name,
                      entry.borrower_phone, entry.amount, entry.payment_mode,
                      entry.upi_app, entry.description, entry.given_on,
                      entry.status, entry.closed_at, entry.created_at
               FROM udhari_entries AS entry
               WHERE entry.lender_id = %s AND entry.status = %s
               ORDER BY entry.given_on DESC, entry.created_at DESC, entry.id DESC
               LIMIT %s OFFSET %s""",
            (lender_id, status, per_page, offset),
        )
        entries = cursor.fetchall()
        if entries:
            entry_ids = [entry["id"] for entry in entries]
            placeholders = ", ".join(["%s"] * len(entry_ids))
            cursor.execute(
                """SELECT udhari_id, SUM(paid_amount) AS total_repaid
                   FROM udhari_settlements
                   WHERE lender_id = %s AND udhari_id IN ({})
                   GROUP BY udhari_id""".format(placeholders),
                (lender_id, *entry_ids),
            )
            repayments_by_entry = {
                row["udhari_id"]: row["total_repaid"]
                for row in cursor.fetchall()
            }
            for entry in entries:
                entry["total_repaid"] = repayments_by_entry.get(
                    entry["id"], Decimal("0.00")
                )
        return {
            "entries": entries,
            "total_items": total_items,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
        }
    finally:
        cursor.close()
        connection.rollback()


def get_udhari_settlements_page(lender_id, page, per_page):
    if page < 1 or per_page < 1:
        raise ValueError("Page and page size must be positive integers.")

    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT COUNT(*) AS total_items
               FROM udhari_settlements
               WHERE lender_id = %s""",
            (lender_id,),
        )
        total_items = int(cursor.fetchone()["total_items"])
        total_pages = max(1, (total_items + per_page - 1) // per_page)
        page = min(page, total_pages)
        offset = (page - 1) * per_page
        cursor.execute(
            """SELECT repayment.id, repayment.udhari_id,
                      entry.borrower_name, repayment.paid_amount,
                      repayment.payment_mode, repayment.upi_app,
                      repayment.note, repayment.settled_on, repayment.created_at
               FROM udhari_settlements AS repayment
               JOIN udhari_entries AS entry
                 ON entry.id = repayment.udhari_id
                AND entry.lender_id = repayment.lender_id
               WHERE repayment.lender_id = %s
               ORDER BY repayment.settled_on DESC,
                        repayment.created_at DESC, repayment.id DESC
               LIMIT %s OFFSET %s""",
            (lender_id, per_page, offset),
        )
        return {
            "settlements": cursor.fetchall(),
            "total_items": total_items,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
        }
    finally:
        cursor.close()
        connection.rollback()


def create_udhari_entry(
    lender_id,
    borrower_name,
    borrower_phone,
    amount,
    payment_mode,
    upi_app,
    description,
    given_on,
):
    if amount <= 0 or amount > Decimal("99999999.99"):
        raise ValueError("Amount must be positive and within the supported limit.")
    if amount.quantize(Decimal("0.01")) != amount:
        raise ValueError("Amount can have at most two decimal places.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """INSERT INTO udhari_entries
               (lender_id, borrower_name, borrower_phone, amount, payment_mode,
                upi_app, description, given_on)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                lender_id,
                borrower_name,
                borrower_phone,
                amount,
                payment_mode,
                upi_app,
                description,
                given_on,
            ),
        )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


class UdhariPaymentError(ValueError):
    def __init__(self, remaining_amount):
        self.remaining_amount = Decimal(remaining_amount).quantize(
            Decimal("0.01")
        )
        super().__init__("The repayment exceeds the remaining udhari balance.")


def record_udhari_settlement(
    lender_id,
    udhari_id,
    paid_amount,
    payment_mode,
    upi_app,
    note,
    settled_on,
):
    if paid_amount <= 0 or paid_amount > Decimal("99999999.99"):
        raise ValueError("Repayment must be positive and within the supported limit.")
    if paid_amount.quantize(Decimal("0.01")) != paid_amount:
        raise ValueError("Repayment can have at most two decimal places.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """SELECT id, amount, status, borrower_name FROM udhari_entries
               WHERE id = %s AND lender_id = %s FOR UPDATE""",
            (udhari_id, lender_id),
        )
        entry = cursor.fetchone()
        if entry is None:
            raise LookupError("That udhari request is unavailable.")
        if entry[2] != "OPEN":
            raise ValueError("This udhari request is already closed.")

        cursor.execute(
            """SELECT COALESCE(SUM(paid_amount), 0.00)
               FROM udhari_settlements
               WHERE udhari_id = %s AND lender_id = %s""",
            (udhari_id, lender_id),
        )
        total_repaid = Decimal(cursor.fetchone()[0])
        remaining_amount = max(
            Decimal("0.00"), Decimal(entry[1]) - total_repaid
        )
        if paid_amount > remaining_amount:
            raise UdhariPaymentError(remaining_amount)

        cursor.execute(
            """INSERT INTO udhari_settlements
               (udhari_id, lender_id, paid_amount, payment_mode, upi_app,
                note, settled_on)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (
                udhari_id,
                lender_id,
                paid_amount,
                payment_mode,
                upi_app,
                note,
                settled_on,
            ),
        )
        new_remaining = remaining_amount - paid_amount
        closed = new_remaining == 0
        if closed:
            cursor.execute(
                """UPDATE udhari_entries
                   SET status = 'CLOSED', closed_at = CURRENT_TIMESTAMP
                   WHERE id = %s AND lender_id = %s""",
                (udhari_id, lender_id),
            )
        connection.commit()
        return {
            "remaining_amount": new_remaining,
            "closed": closed,
            "borrower_name": entry[3],
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def close_udhari_entry(lender_id, udhari_id):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """SELECT amount, status FROM udhari_entries
               WHERE id = %s AND lender_id = %s FOR UPDATE""",
            (udhari_id, lender_id),
        )
        entry = cursor.fetchone()
        if entry is None:
            raise LookupError("That udhari request is unavailable.")
        if entry[1] == "CLOSED":
            connection.commit()
            return False

        cursor.execute(
            """SELECT COALESCE(SUM(paid_amount), 0.00)
               FROM udhari_settlements
               WHERE udhari_id = %s AND lender_id = %s""",
            (udhari_id, lender_id),
        )
        total_repaid = Decimal(cursor.fetchone()[0])
        remaining_amount = max(Decimal("0.00"), Decimal(entry[0]) - total_repaid)
        if remaining_amount > 0:
            raise UdhariPaymentError(remaining_amount)

        cursor.execute(
            """UPDATE udhari_entries
               SET status = 'CLOSED', closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP)
               WHERE id = %s AND lender_id = %s""",
            (udhari_id, lender_id),
        )
        connection.commit()
        return True
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def upsert_push_subscription(
    user_id, endpoint, endpoint_hash, p256dh_key, auth_key, user_agent
):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """INSERT INTO push_subscriptions
               (user_id, endpoint, endpoint_hash, p256dh_key, auth_key, user_agent)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE
                   user_id = VALUES(user_id),
                   endpoint = VALUES(endpoint),
                   p256dh_key = VALUES(p256dh_key),
                   auth_key = VALUES(auth_key),
                   user_agent = VALUES(user_agent),
                   updated_at = CURRENT_TIMESTAMP""",
            (
                user_id,
                endpoint,
                endpoint_hash,
                p256dh_key,
                auth_key,
                user_agent,
            ),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def delete_push_subscription(user_id, endpoint_hash):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """DELETE FROM push_subscriptions
               WHERE user_id = %s AND endpoint_hash = %s""",
            (user_id, endpoint_hash),
        )
        deleted = cursor.rowcount > 0
        connection.commit()
        return deleted
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def get_push_subscriptions_for_users(user_ids):
    unique_user_ids = list(dict.fromkeys(user_ids))
    if not unique_user_ids:
        return []

    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        subscriptions = []
        for offset in range(0, len(unique_user_ids), 500):
            batch = unique_user_ids[offset : offset + 500]
            placeholders = ", ".join(["%s"] * len(batch))
            cursor.execute(
                """SELECT user_id, endpoint, endpoint_hash, p256dh_key, auth_key
                   FROM push_subscriptions
                   WHERE user_id IN ({})""".format(placeholders),
                tuple(batch),
            )
            subscriptions.extend(cursor.fetchall())
        return subscriptions
    finally:
        cursor.close()
        connection.rollback()


def get_push_subscriber_user_ids():
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT DISTINCT user_id FROM push_subscriptions ORDER BY user_id"
        )
        return [row[0] for row in cursor.fetchall()]
    finally:
        cursor.close()
        connection.rollback()


def claim_push_monthly_digest(user_id, month_year, total_amount):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """INSERT IGNORE INTO push_monthly_digests
               (user_id, month_year, total_amount, status)
               VALUES (%s, %s, %s, 'PENDING')""",
            (user_id, month_year, total_amount),
        )
        if cursor.rowcount == 1:
            connection.commit()
            return True

        cursor.execute(
            """SELECT status,
                      started_at < DATE_SUB(CURRENT_TIMESTAMP, INTERVAL 10 MINUTE)
                          AS is_stale
               FROM push_monthly_digests
               WHERE user_id = %s AND month_year = %s
               FOR UPDATE""",
            (user_id, month_year),
        )
        digest = cursor.fetchone()
        if digest is None:
            connection.commit()
            return False
        if digest["status"] == "SENT":
            connection.commit()
            return False
        if digest["status"] != "FAILED" and not digest["is_stale"]:
            connection.commit()
            return False

        cursor.execute(
            """UPDATE push_monthly_digests
               SET total_amount = %s, status = 'PENDING',
                   started_at = CURRENT_TIMESTAMP, sent_at = NULL
               WHERE user_id = %s AND month_year = %s""",
            (total_amount, user_id, month_year),
        )
        claimed = cursor.rowcount == 1
        connection.commit()
        return claimed
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def finish_push_monthly_digest(user_id, month_year, succeeded):
    status = "SENT" if succeeded else "FAILED"
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """UPDATE push_monthly_digests
               SET status = %s,
                   sent_at = CASE WHEN %s = 'SENT' THEN CURRENT_TIMESTAMP ELSE NULL END
               WHERE user_id = %s AND month_year = %s""",
            (status, status, user_id, month_year),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def _ensure_pagination_indexes(cursor):
    indexes = (
        (
            "udhari_settlements",
            "idx_udhari_settlements_lender_history",
            "lender_id, settled_on, created_at, id",
        ),
    )
    for table_name, index_name, columns in indexes:
        cursor.execute(
            """SELECT COUNT(*) FROM information_schema.statistics
               WHERE table_schema = DATABASE()
                 AND table_name = %s AND index_name = %s""",
            (table_name, index_name),
        )
        index_count = cursor.fetchone()
        if index_count is None:
            raise RuntimeError(
                "Could not verify the {} pagination index.".format(index_name)
            )
        if int(index_count[0]) == 0:
            cursor.execute(
                "ALTER TABLE `{}` ADD INDEX `{}` ({})".format(
                    table_name, index_name, columns
                )
            )


def initialize_database():
    schema_path = Path(__file__).resolve().parent / "schema.sql"
    schema = schema_path.read_text(encoding="utf-8")
    connection = get_connection(include_database=False)
    try:
        cursor = connection.cursor()
        for statement in schema.split(";"):
            if statement.strip():
                cursor.execute(statement)
        _ensure_pagination_indexes(cursor)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()
