import unittest
from decimal import Decimal
from unittest.mock import patch

import db


class PushCursor:
    def __init__(self, rows=None, insert_rowcount=1):
        self.rows = rows or []
        self.insert_rowcount = insert_rowcount
        self.executed = []
        self.rowcount = insert_rowcount

    def execute(self, query, params=None):
        normalized = " ".join(query.split())
        self.executed.append((normalized, params))
        if normalized.startswith("INSERT IGNORE INTO push_monthly_digests"):
            self.rowcount = self.insert_rowcount
        elif normalized.startswith("SELECT status,"):
            self.rows = [{"status": "SENT", "is_stale": 0}]
            self.rowcount = 0
        elif normalized.startswith("SELECT DISTINCT user_id"):
            self.rows = [(7,), (8,)]
        elif normalized.startswith("SELECT user_id, endpoint"):
            self.rows = [
                {
                    "user_id": 7,
                    "endpoint": "https://fcm.googleapis.com/device/7",
                    "endpoint_hash": "hash-7",
                    "p256dh_key": "p256dh",
                    "auth_key": "auth",
                }
            ]
        elif normalized.startswith("DELETE FROM push_subscriptions"):
            self.rowcount = 1

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class PushConnection:
    def __init__(self, cursor):
        self.cursor_instance = cursor
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False, **kwargs):
        return self.cursor_instance

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class PushDatabaseTests(unittest.TestCase):
    def test_upsert_and_delete_are_bound_and_owner_scoped(self):
        cursor = PushCursor()
        connection = PushConnection(cursor)
        with patch.object(db, "get_connection", return_value=connection):
            db.upsert_push_subscription(
                7,
                "https://fcm.googleapis.com/device/7",
                "a" * 64,
                "p256dh",
                "auth",
                "Test browser",
            )
            self.assertTrue(db.delete_push_subscription(7, "a" * 64))

        self.assertIn("ON DUPLICATE KEY UPDATE", cursor.executed[0][0])
        self.assertEqual(cursor.executed[0][1][0], 7)
        self.assertEqual(cursor.executed[0][1][2], "a" * 64)
        self.assertEqual(cursor.executed[1][1], (7, "a" * 64))
        self.assertIn("WHERE user_id = %s AND endpoint_hash = %s", cursor.executed[1][0])

    def test_subscription_list_uses_bound_user_ids_and_empty_list_skips_db(self):
        cursor = PushCursor()
        connection = PushConnection(cursor)
        with patch.object(db, "get_connection", return_value=connection) as get_conn:
            rows = db.get_push_subscriptions_for_users([7, 7, 8])
            self.assertEqual(db.get_push_subscriptions_for_users([]), [])

        get_conn.assert_called_once_with()
        self.assertEqual(rows[0]["user_id"], 7)
        sql, params = cursor.executed[0]
        self.assertIn("WHERE user_id IN (%s, %s)", sql)
        self.assertEqual(params, (7, 8))

    def test_monthly_digest_claim_is_idempotent_and_finish_records_status(self):
        fresh_cursor = PushCursor(insert_rowcount=1)
        fresh_connection = PushConnection(fresh_cursor)
        with patch.object(db, "get_connection", return_value=fresh_connection):
            self.assertTrue(
                db.claim_push_monthly_digest(
                    7, "2026-12", Decimal("350.00")
                )
            )
        self.assertEqual(fresh_connection.commits, 1)
        self.assertEqual(len(fresh_cursor.executed), 1)

        existing_cursor = PushCursor(insert_rowcount=0)
        existing_connection = PushConnection(existing_cursor)
        with patch.object(db, "get_connection", return_value=existing_connection):
            self.assertFalse(
                db.claim_push_monthly_digest(
                    7, "2026-12", Decimal("350.00")
                )
            )
        self.assertIn("FOR UPDATE", existing_cursor.executed[1][0])

        cursor = PushCursor()
        connection = PushConnection(cursor)
        with patch.object(db, "get_connection", return_value=connection):
            db.finish_push_monthly_digest(7, "2026-12", True)
        self.assertEqual(cursor.executed[0][1], ("SENT", "SENT", 7, "2026-12"))
        self.assertEqual(connection.commits, 1)


if __name__ == "__main__":
    unittest.main()
