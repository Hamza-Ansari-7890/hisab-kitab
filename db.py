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


class UnsettledGroupBalanceError(ValueError):
    def __init__(self, net_balance):
        self.net_balance = Decimal(net_balance)
        self.amount = abs(self.net_balance)
        super().__init__("The member has an unsettled group balance.")


class LastGroupMemberError(ValueError):
    pass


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


def find_duplicate_user(email, phone, username=None):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT email, phone, username FROM users
               WHERE email = %s OR phone = %s OR username = %s""",
            (email, phone, username or ""),
        )
        return cursor.fetchall()
    finally:
        cursor.close()
        connection.rollback()


def username_exists(username):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM users WHERE username = %s LIMIT 1", (username,))
        return cursor.fetchone() is not None
    finally:
        cursor.close()
        connection.rollback()


def create_user(full_name, username, email, phone, password_hash):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """INSERT INTO users (full_name, username, email, phone, password_hash)
               VALUES (%s, %s, %s, %s, %s)""",
            (full_name, username, email, phone, password_hash),
        )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def create_group(name, creator_id, submission_token):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for attempt in range(5):
        invite_code = "HK-" + "".join(secrets.choice(alphabet) for _ in range(8))
        connection = get_connection()
        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(
                """SELECT id, name, invite_code FROM expense_groups
                   WHERE created_by = %s AND submission_token = %s""",
                (creator_id, submission_token),
            )
            existing_group = cursor.fetchone()
            if existing_group is not None:
                existing_group["already_created"] = True
                return existing_group

            cursor.execute(
                """INSERT INTO expense_groups
                   (name, invite_code, created_by, submission_token)
                   VALUES (%s, %s, %s, %s)""",
                (name, invite_code, creator_id, submission_token),
            )
            group_id = cursor.lastrowid
            cursor.execute(
                "INSERT INTO group_members (group_id, user_id) VALUES (%s, %s)",
                (group_id, creator_id),
            )
            connection.commit()
            return {
                "id": group_id,
                "name": name,
                "invite_code": invite_code,
                "already_created": False,
            }
        except mysql.connector.IntegrityError as error:
            connection.rollback()
            cursor.execute(
                """SELECT id, name, invite_code FROM expense_groups
                   WHERE created_by = %s AND submission_token = %s""",
                (creator_id, submission_token),
            )
            existing_group = cursor.fetchone()
            if existing_group is not None:
                existing_group["already_created"] = True
                return existing_group
            if error.errno != 1062 or attempt == 4:
                raise
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
            connection.rollback()

    raise RuntimeError("Could not generate a unique group invite code.")


def join_group_by_code(invite_code, user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, name FROM expense_groups WHERE invite_code = %s FOR UPDATE",
            (invite_code,),
        )
        group = cursor.fetchone()
        if group is None:
            connection.rollback()
            return None

        cursor.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
            (group["id"], user_id),
        )
        if cursor.fetchone():
            connection.commit()
            group["already_joined"] = True
            return group

        cursor.execute(
            "INSERT INTO group_members (group_id, user_id) VALUES (%s, %s)",
            (group["id"], user_id),
        )
        connection.commit()
        group["already_joined"] = False
        return group
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def get_user_group_overview(user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT g.id, g.name, g.invite_code, g.created_by, g.created_at,
                      COUNT(DISTINCT all_members.user_id) AS member_count,
                      COUNT(DISTINCT splits.id) AS split_count
               FROM group_members AS mine
               JOIN expense_groups AS g ON g.id = mine.group_id
               JOIN group_members AS all_members ON all_members.group_id = g.id
               LEFT JOIN group_splits AS splits ON splits.group_id = g.id
               WHERE mine.user_id = %s
               GROUP BY g.id, g.name, g.invite_code, g.created_by, g.created_at
               ORDER BY g.created_at DESC, g.id DESC""",
            (user_id,),
        )
        groups = cursor.fetchall()

        cursor.execute(
            """SELECT ledger.group_id, ledger.user_id, ledger.amount
               FROM (
                   SELECT group_id, created_by AS user_id, total_amount AS amount
                   FROM group_splits
                   UNION ALL
                   SELECT splits.group_id, shares.user_id, -shares.share_amount AS amount
                   FROM split_shares AS shares
                   JOIN group_splits AS splits ON splits.id = shares.split_id
                   UNION ALL
                   SELECT group_id, payer_id AS user_id, amount
                   FROM settlements
                   UNION ALL
                   SELECT group_id, payee_id AS user_id, -amount
                   FROM settlements
               ) AS ledger
               JOIN group_members AS mine
                 ON mine.group_id = ledger.group_id AND mine.user_id = %s""",
            (user_id,),
        )

        balances_by_group = {}
        total_pay = Decimal("0.00")
        total_receive = Decimal("0.00")
        for row in cursor.fetchall():
            group_id = row["group_id"]
            member_id = row["user_id"]
            member_balances = balances_by_group.setdefault(group_id, {})
            member_balances[member_id] = member_balances.get(
                member_id, Decimal("0.00")
            ) + Decimal(row["amount"])

        for group in groups:
            group_id = group["id"]
            member_balances = balances_by_group.get(group_id, {})
            group["user_net_balance"] = member_balances.get(user_id, Decimal("0.00"))
            group["unsettled_member_count"] = sum(
                balance != 0 for balance in member_balances.values()
            )
            group["is_unsettled"] = group["unsettled_member_count"] > 0
            group["ledger_status"] = (
                "unsettled" if group["is_unsettled"] else "settled"
            )
            group["is_new_group"] = (
                group["member_count"] == 1 or group["split_count"] == 0
            )
            if group["user_net_balance"] < 0:
                total_pay += abs(group["user_net_balance"])
            elif group["user_net_balance"] > 0:
                total_receive += group["user_net_balance"]

        return {
            "groups": groups,
            "total_pay": total_pay,
            "total_receive": total_receive,
        }
    finally:
        cursor.close()
        connection.rollback()


def get_user_groups(user_id):
    return get_user_group_overview(user_id)["groups"]


def get_group_for_member(group_id, user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT g.id, g.name, g.invite_code, g.created_by, g.created_at,
                      creator.full_name AS creator_name
               FROM expense_groups AS g
               JOIN users AS creator ON creator.id = g.created_by
               JOIN group_members AS membership ON membership.group_id = g.id
               WHERE g.id = %s AND membership.user_id = %s""",
            (group_id, user_id),
        )
        return cursor.fetchone()
    finally:
        cursor.close()
        connection.rollback()


def get_group_members(group_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT u.id, u.full_name, u.username, gm.joined_at
               FROM group_members AS gm
               JOIN users AS u ON u.id = gm.user_id
               WHERE gm.group_id = %s
               ORDER BY gm.joined_at, u.full_name""",
            (group_id,),
        )
        return cursor.fetchall()
    finally:
        cursor.close()
        connection.rollback()


def get_group_feed(group_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT s.id, s.title, s.total_amount, s.split_type, s.created_at,
                      s.created_by, creator.full_name AS creator_name
               FROM group_splits AS s
               JOIN users AS creator ON creator.id = s.created_by
               WHERE s.group_id = %s
               ORDER BY s.created_at DESC, s.id DESC""",
            (group_id,),
        )
        splits = cursor.fetchall()
        if not splits:
            return []

        split_ids = [split["id"] for split in splits]
        placeholders = ", ".join(["%s"] * len(split_ids))
        cursor.execute(
            """SELECT shares.split_id, shares.user_id, shares.share_amount,
                      member.full_name
               FROM split_shares AS shares
               JOIN users AS member ON member.id = shares.user_id
               WHERE shares.split_id IN ({}) ORDER BY member.full_name""".format(placeholders),
            tuple(split_ids),
        )
        shares_by_split = {}
        for share in cursor.fetchall():
            shares_by_split.setdefault(share["split_id"], []).append(share)
        for split in splits:
            split["shares"] = shares_by_split.get(split["id"], [])
        return splits
    finally:
        cursor.close()
        connection.rollback()


def get_group_page_data(group_id, requesting_user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT g.id AS group_id, g.name, g.invite_code, g.created_by,
                      g.created_at, creator.full_name AS creator_name,
                      member.id AS member_id, member.full_name AS member_name,
                      member.username AS member_username, membership.joined_at
               FROM expense_groups AS g
               JOIN users AS creator ON creator.id = g.created_by
               JOIN group_members AS requester
                 ON requester.group_id = g.id AND requester.user_id = %s
               LEFT JOIN group_members AS membership ON membership.group_id = g.id
               LEFT JOIN users AS member ON member.id = membership.user_id
               WHERE g.id = %s
               ORDER BY membership.joined_at, member.full_name""",
            (requesting_user_id, group_id),
        )
        group_rows = cursor.fetchall()
        if not group_rows:
            return None

        first_row = group_rows[0]
        group = {
            "id": first_row["group_id"],
            "name": first_row["name"],
            "invite_code": first_row["invite_code"],
            "created_by": first_row["created_by"],
            "created_at": first_row["created_at"],
            "creator_name": first_row["creator_name"],
        }
        members = [
            {
                "id": row["member_id"],
                "full_name": row["member_name"],
                "username": row["member_username"],
                "joined_at": row["joined_at"],
            }
            for row in group_rows
            if row["member_id"] is not None
        ]

        cursor.execute(
            """SELECT split.id, split.title, split.total_amount, split.split_type,
                      split.created_at, split.created_by,
                      creator.full_name AS creator_name,
                      share.user_id AS share_user_id,
                      share.share_amount,
                      share_user.full_name AS share_user_name
               FROM group_splits AS split
               JOIN users AS creator ON creator.id = split.created_by
               LEFT JOIN split_shares AS share ON share.split_id = split.id
               LEFT JOIN users AS share_user ON share_user.id = share.user_id
               WHERE split.group_id = %s
               ORDER BY split.created_at DESC, split.id DESC, share_user.full_name""",
            (group_id,),
        )
        splits_by_id = {}
        for row in cursor.fetchall():
            split = splits_by_id.get(row["id"])
            if split is None:
                split = {
                    "id": row["id"],
                    "title": row["title"],
                    "total_amount": row["total_amount"],
                    "split_type": row["split_type"],
                    "created_at": row["created_at"],
                    "created_by": row["created_by"],
                    "creator_name": row["creator_name"],
                    "shares": [],
                }
                splits_by_id[row["id"]] = split
            if row["share_user_id"] is not None:
                split["shares"].append(
                    {
                        "user_id": row["share_user_id"],
                        "share_amount": row["share_amount"],
                        "full_name": row["share_user_name"],
                    }
                )
        splits = list(splits_by_id.values())

        cursor.execute(
            """SELECT settlement.id, settlement.payer_id, settlement.payee_id,
                      settlement.amount, settlement.note, settlement.settled_at,
                      payer.full_name AS payer_name, payee.full_name AS payee_name
               FROM settlements AS settlement
               JOIN users AS payer ON payer.id = settlement.payer_id
               JOIN users AS payee ON payee.id = settlement.payee_id
               WHERE settlement.group_id = %s
               ORDER BY settlement.settled_at DESC, settlement.id DESC""",
            (group_id,),
        )
        settlements = cursor.fetchall()
        return {
            "group": group,
            "members": members,
            "splits": splits,
            "settlements": settlements,
        }
    finally:
        cursor.close()
        connection.rollback()


def get_group_settlement_data(group_id, requesting_user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
            (group_id, requesting_user_id),
        )
        if cursor.fetchone() is None:
            connection.rollback()
            return None

        cursor.execute(
            """SELECT participants.user_id AS id, u.full_name,
                      active_member.user_id IS NOT NULL AS is_member
               FROM (
                   SELECT user_id FROM group_members WHERE group_id = %s
                   UNION
                   SELECT created_by AS user_id FROM group_splits WHERE group_id = %s
                   UNION
                   SELECT shares.user_id FROM split_shares AS shares
                   JOIN group_splits AS splits ON splits.id = shares.split_id
                   WHERE splits.group_id = %s
                   UNION
                   SELECT payer_id AS user_id FROM settlements WHERE group_id = %s
                   UNION
                   SELECT payee_id AS user_id FROM settlements WHERE group_id = %s
               ) AS participants
               JOIN users AS u ON u.id = participants.user_id
               LEFT JOIN group_members AS active_member
                 ON active_member.group_id = %s
                AND active_member.user_id = participants.user_id
               ORDER BY u.full_name, u.id""",
            (group_id, group_id, group_id, group_id, group_id, group_id),
        )
        members = cursor.fetchall()

        cursor.execute(
            """SELECT movement.user_id, SUM(movement.amount) AS total_paid
               FROM (
                   SELECT created_by AS user_id, total_amount AS amount
                   FROM group_splits WHERE group_id = %s
                   UNION ALL
                   SELECT payer_id AS user_id, amount
                   FROM settlements WHERE group_id = %s
               ) AS movement
               GROUP BY movement.user_id""",
            (group_id, group_id),
        )
        paid = {row["user_id"]: row["total_paid"] for row in cursor.fetchall()}

        cursor.execute(
            """SELECT movement.user_id, SUM(movement.amount) AS total_share
               FROM (
                   SELECT shares.user_id, shares.share_amount AS amount
                   FROM split_shares AS shares
                   JOIN group_splits AS splits ON splits.id = shares.split_id
                   WHERE splits.group_id = %s
                   UNION ALL
                   SELECT payee_id AS user_id, amount
                   FROM settlements WHERE group_id = %s
               ) AS movement
               GROUP BY movement.user_id""",
            (group_id, group_id),
        )
        owed = {row["user_id"]: row["total_share"] for row in cursor.fetchall()}

        cursor.execute(
            """SELECT COUNT(*) AS split_count,
                      COALESCE(SUM(total_amount), 0.00) AS total_spend
               FROM group_splits WHERE group_id = %s""",
            (group_id,),
        )
        activity = cursor.fetchone()

        cursor.execute(
            """SELECT settlement.id, settlement.payer_id, settlement.payee_id,
                      settlement.amount, settlement.note, settlement.settled_at,
                      payer.full_name AS payer_name, payee.full_name AS payee_name
               FROM settlements AS settlement
               JOIN users AS payer ON payer.id = settlement.payer_id
               JOIN users AS payee ON payee.id = settlement.payee_id
               WHERE settlement.group_id = %s
               ORDER BY settlement.settled_at DESC, settlement.id DESC
               LIMIT 10""",
            (group_id,),
        )
        recent_settlements = cursor.fetchall()
        return {
            "members": members,
            "paid": paid,
            "owed": owed,
            "total_splits": activity["split_count"],
            "total_spend": activity["total_spend"],
            "recent_settlements": recent_settlements,
        }
    finally:
        cursor.close()
        connection.rollback()


def create_group_split(group_id, creator_id, title, total_amount, shares):
    share_user_ids = [user_id for user_id, _ in shares]
    if not share_user_ids or len(share_user_ids) != len(set(share_user_ids)):
        raise ValueError("A split needs one or more distinct group members.")
    if sum((amount for _, amount in shares), Decimal("0.00")) != total_amount:
        raise ValueError("Split shares must add up to the total amount.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT id FROM expense_groups WHERE id = %s FOR UPDATE",
            (group_id,),
        )
        if cursor.fetchone() is None:
            raise PermissionError("The group no longer exists.")

        cursor.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
            (group_id, creator_id),
        )
        if cursor.fetchone() is None:
            raise PermissionError("Only group members can create a split.")

        placeholders = ", ".join(["%s"] * len(share_user_ids))
        cursor.execute(
            """SELECT user_id FROM group_members
               WHERE group_id = %s AND user_id IN ({})""".format(placeholders),
            (group_id, *share_user_ids),
        )
        valid_user_ids = {row[0] for row in cursor.fetchall()}
        if valid_user_ids != set(share_user_ids):
            raise ValueError("Choose only members of this group.")

        cursor.execute(
            """INSERT INTO group_splits (group_id, created_by, title, total_amount)
               VALUES (%s, %s, %s, %s)""",
            (group_id, creator_id, title, total_amount),
        )
        split_id = cursor.lastrowid
        cursor.executemany(
            """INSERT INTO split_shares (split_id, user_id, share_amount)
               VALUES (%s, %s, %s)""",
            [(split_id, user_id, amount) for user_id, amount in shares],
        )
        connection.commit()
        return split_id
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def update_group_split(group_id, split_id, creator_id, title, total_amount, shares):
    share_user_ids = [user_id for user_id, _ in shares]
    if not share_user_ids or len(share_user_ids) != len(set(share_user_ids)):
        raise ValueError("A split needs one or more distinct group members.")
    if sum((amount for _, amount in shares), Decimal("0.00")) != total_amount:
        raise ValueError("Split shares must add up to the total amount.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT id FROM expense_groups WHERE id = %s FOR UPDATE",
            (group_id,),
        )
        if cursor.fetchone() is None:
            raise PermissionError("The group is unavailable.")

        cursor.execute(
            """SELECT created_by FROM group_splits
               WHERE id = %s AND group_id = %s FOR UPDATE""",
            (split_id, group_id),
        )
        split = cursor.fetchone()
        if split is None:
            raise LookupError("The split is unavailable.")
        if split[0] != creator_id:
            raise PermissionError("Only the split creator can edit it.")

        cursor.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
            (group_id, creator_id),
        )
        if cursor.fetchone() is None:
            raise PermissionError("Only current group members can edit splits.")

        placeholders = ", ".join(["%s"] * len(share_user_ids))
        cursor.execute(
            """SELECT user_id FROM group_members
               WHERE group_id = %s AND user_id IN ({})""".format(placeholders),
            (group_id, *share_user_ids),
        )
        valid_user_ids = {row[0] for row in cursor.fetchall()}
        if valid_user_ids != set(share_user_ids):
            raise ValueError("Choose only current members of this group.")

        cursor.execute(
            """UPDATE group_splits SET title = %s, total_amount = %s
               WHERE id = %s AND group_id = %s AND created_by = %s""",
            (title, total_amount, split_id, group_id, creator_id),
        )
        cursor.execute("DELETE FROM split_shares WHERE split_id = %s", (split_id,))
        cursor.executemany(
            """INSERT INTO split_shares (split_id, user_id, share_amount)
               VALUES (%s, %s, %s)""",
            [(split_id, user_id, amount) for user_id, amount in shares],
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def delete_group_split(group_id, split_id, creator_id):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT id FROM expense_groups WHERE id = %s FOR UPDATE",
            (group_id,),
        )
        if cursor.fetchone() is None:
            raise PermissionError("The group is unavailable.")

        cursor.execute(
            """SELECT created_by FROM group_splits
               WHERE id = %s AND group_id = %s FOR UPDATE""",
            (split_id, group_id),
        )
        split = cursor.fetchone()
        if split is None:
            raise LookupError("The split is unavailable.")
        if split[0] != creator_id:
            raise PermissionError("Only the split creator can delete it.")

        cursor.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
            (group_id, creator_id),
        )
        if cursor.fetchone() is None:
            raise PermissionError("Only current group members can delete splits.")

        cursor.execute(
            "DELETE FROM group_splits WHERE id = %s AND group_id = %s",
            (split_id, group_id),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def record_group_settlement(group_id, payer_id, payee_id, amount, note):
    if payer_id == payee_id:
        raise ValueError("You cannot settle up with yourself.")
    if amount <= 0 or amount > Decimal("99999999.99"):
        raise ValueError("Settlement amount must be positive and within the supported limit.")
    if amount.quantize(Decimal("0.01")) != amount:
        raise ValueError("Settlement amount can have at most two decimal places.")
    if note is not None and len(note) > 180:
        raise ValueError("Settlement notes must be 180 characters or fewer.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT id FROM expense_groups WHERE id = %s FOR UPDATE",
            (group_id,),
        )
        if cursor.fetchone() is None:
            raise PermissionError("The group is unavailable.")

        cursor.execute(
            """SELECT 1 FROM group_members
               WHERE group_id = %s AND user_id = %s FOR UPDATE""",
            (group_id, payer_id),
        )
        if cursor.fetchone() is None:
            raise PermissionError("The payer must be a current group member.")

        cursor.execute(
            """SELECT ledger.user_id, SUM(ledger.change_amount) AS net_balance
               FROM (
                   SELECT created_by AS user_id, total_amount AS change_amount
                   FROM group_splits WHERE group_id = %s
                   UNION ALL
                   SELECT shares.user_id, -shares.share_amount AS change_amount
                   FROM split_shares AS shares
                   JOIN group_splits AS splits ON splits.id = shares.split_id
                   WHERE splits.group_id = %s
                   UNION ALL
                   SELECT payer_id AS user_id, amount AS change_amount
                   FROM settlements WHERE group_id = %s
                   UNION ALL
                   SELECT payee_id AS user_id, -amount AS change_amount
                   FROM settlements WHERE group_id = %s
               ) AS ledger
               GROUP BY ledger.user_id""",
            (group_id, group_id, group_id, group_id),
        )
        balances = {row[0]: row[1] for row in cursor.fetchall()}

        from services.settlement_math import simplify_balances

        allowed_amount = next(
            (
                transfer["amount"]
                for transfer in simplify_balances(balances)
                if transfer["payer_id"] == payer_id and transfer["payee_id"] == payee_id
            ),
            Decimal("0.00"),
        )
        if amount > allowed_amount:
            raise ValueError("The amount exceeds the current suggested settlement for this person.")

        cursor.execute(
            """INSERT INTO settlements (group_id, payer_id, payee_id, amount, note)
               VALUES (%s, %s, %s, %s, %s)""",
            (group_id, payer_id, payee_id, amount, note),
        )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def leave_group_if_settled(group_id, user_id):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT id FROM expense_groups WHERE id = %s FOR UPDATE",
            (group_id,),
        )
        if cursor.fetchone() is None:
            raise PermissionError("The group is unavailable.")

        cursor.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s FOR UPDATE",
            (group_id, user_id),
        )
        if cursor.fetchone() is None:
            raise PermissionError("You are not a member of this group.")

        cursor.execute(
            """SELECT COALESCE(SUM(movement.amount), 0.00)
               FROM (
                   SELECT total_amount AS amount
                   FROM group_splits WHERE group_id = %s AND created_by = %s
                   UNION ALL
                   SELECT -shares.share_amount AS amount
                   FROM split_shares AS shares
                   JOIN group_splits AS splits ON splits.id = shares.split_id
                   WHERE splits.group_id = %s AND shares.user_id = %s
                   UNION ALL
                   SELECT amount FROM settlements
                   WHERE group_id = %s AND payer_id = %s
                   UNION ALL
                   SELECT -amount FROM settlements
                   WHERE group_id = %s AND payee_id = %s
               ) AS movement""",
            (
                group_id,
                user_id,
                group_id,
                user_id,
                group_id,
                user_id,
                group_id,
                user_id,
            ),
        )
        net_balance = cursor.fetchone()[0]
        if net_balance != 0:
            raise UnsettledGroupBalanceError(net_balance)

        cursor.execute(
            "SELECT COUNT(*) FROM group_members WHERE group_id = %s",
            (group_id,),
        )
        if cursor.fetchone()[0] <= 1:
            raise LastGroupMemberError("The last group member cannot leave.")

        cursor.execute(
            "DELETE FROM group_members WHERE group_id = %s AND user_id = %s",
            (group_id, user_id),
        )
        connection.commit()
        return net_balance
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.rollback()


def initialize_database():
    schema_path = Path(__file__).resolve().parent / "schema.sql"
    schema = schema_path.read_text(encoding="utf-8")
    connection = get_connection(include_database=False)
    try:
        cursor = connection.cursor()
        for statement in schema.split(";"):
            if statement.strip():
                cursor.execute(statement)
        _ensure_schema_migrations(cursor)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()


def _ensure_schema_migrations(cursor):
    cursor.execute("SELECT DATABASE()")
    database_name = cursor.fetchone()[0]

    cursor.execute(
        """SELECT 1 FROM information_schema.columns
           WHERE table_schema = %s AND table_name = %s AND column_name = %s
           LIMIT 1""",
        (database_name, "expense_groups", "submission_token"),
    )
    if cursor.fetchone() is None:
        cursor.execute(
            "ALTER TABLE expense_groups ADD COLUMN submission_token CHAR(43) NULL"
        )

    indexes = (
        ("group_members", "idx_group_members_group_id", "group_id"),
        ("group_members", "idx_group_members_user_id", "user_id"),
        ("group_splits", "idx_group_splits_group_id", "group_id"),
        ("split_shares", "idx_split_shares_split_id", "split_id"),
        ("split_shares", "idx_split_shares_user_id", "user_id"),
        ("settlements", "idx_settlements_group_id", "group_id"),
        (
            "expense_groups",
            "uq_expense_groups_creator_token",
            "created_by, submission_token",
        ),
    )
    for table_name, index_name, columns in indexes:
        cursor.execute(
            """SELECT 1 FROM information_schema.statistics
               WHERE table_schema = %s AND table_name = %s AND index_name = %s
               LIMIT 1""",
            (database_name, table_name, index_name),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                "ALTER TABLE {} ADD {}INDEX {} ({})".format(
                    table_name,
                    "UNIQUE " if index_name.startswith("uq_") else "",
                    index_name,
                    columns,
                )
            )
