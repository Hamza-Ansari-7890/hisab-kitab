import unittest
from unittest.mock import patch

import db


class NotificationCursor:
    def __init__(self):
        self.executed = []
        self.rows = []
        self.rowcount = 1
        self.executemany_rows = None

    def execute(self, query, params=None):
        self.executed.append((" ".join(query.split()), params))
        if "AS unread_count" in query:
            self.rows = [{"unread_count": 2, "tone": "CLEAN"}]
        elif query.lstrip().startswith("SELECT user_id, tone"):
            self.rows = [{"user_id": 7, "tone": "CLEAN"}]
        elif query.lstrip().startswith("SELECT id, event_type"):
            self.rows = [{"id": 13, "user_id": 7, "is_read": 0}]
        else:
            self.rows = []

    def executemany(self, query, values):
        self.executemany_rows = (" ".join(query.split()), list(values))

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class NotificationConnection:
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


class NotificationDatabaseTests(unittest.TestCase):
    def _connection(self):
        cursor = NotificationCursor()
        connection = NotificationConnection(cursor)
        return cursor, connection

    def test_tone_lookup_and_center_reads_are_user_scoped(self):
        cursor, connection = self._connection()
        with patch.object(db, "get_connection", return_value=connection):
            tones = db.get_notification_tones([7, 7, 8])
            center = db.get_notification_center_data(7, "unread")

        self.assertEqual(tones, {7: "CLEAN"})
        self.assertEqual(center["summary"]["unread_count"], 2)
        self.assertEqual(center["notifications"][0]["user_id"], 7)
        self.assertEqual(cursor.executed[0][1], (7, 8))
        feed_sql, feed_params = cursor.executed[-1]
        self.assertIn("WHERE user_id = %s AND is_read = 0", feed_sql)
        self.assertEqual(feed_params, (7,))

    def test_batch_and_monthly_digest_use_bound_values_and_unique_period(self):
        cursor, connection = self._connection()
        rows = [
            {
                "user_id": 7,
                "event_type": "UDHARI_ADDED",
                "meme_tag": "Paisa alert",
                "tone": "CLEAN",
                "title": "New entry",
                "message": "₹50.00 recorded.",
                "period_key": None,
            }
        ]
        with patch.object(db, "get_connection", return_value=connection):
            self.assertEqual(db.create_notification_batch(rows), 1)

        query, values = cursor.executemany_rows
        self.assertIn("VALUES (%s, %s, %s, %s, %s, %s, %s)", query)
        self.assertEqual(
            values,
            [(
                7,
                "UDHARI_ADDED",
                "Paisa alert",
                "CLEAN",
                "New entry",
                "₹50.00 recorded.",
                None,
            )],
        )
        self.assertEqual(connection.commits, 1)

        cursor, connection = self._connection()
        notification = {
            "user_id": 7,
            "meme_tag": "Monthly recap",
            "tone": "CLEAN",
            "title": "Pending collections",
            "message": "₹350.00 pending.",
            "period_key": "2026-12",
        }
        with patch.object(db, "get_connection", return_value=connection):
            created = db.create_monthly_vasooli_notification(notification)

        sql, params = cursor.executed[0]
        self.assertTrue(created)
        self.assertIn("ON DUPLICATE KEY UPDATE id = id", sql)
        self.assertEqual(params, (7, "Monthly recap", "CLEAN", "Pending collections", "₹350.00 pending.", "2026-12"))
        cursor.rowcount = 0
        with patch.object(db, "get_connection", return_value=connection):
            self.assertFalse(db.create_monthly_vasooli_notification(notification))

    def test_mark_read_is_scoped_to_owner_and_preferences_validate_tone(self):
        cursor, connection = self._connection()
        with patch.object(db, "get_connection", return_value=connection):
            self.assertTrue(db.mark_notification_read(7, 13))
            self.assertEqual(db.mark_all_notifications_read(7), 1)
            with self.assertRaises(ValueError):
                db.set_notification_tone(7, "LOUD")

        self.assertEqual(cursor.executed[0][1], (13, 7))
        self.assertIn("WHERE id = %s AND user_id = %s AND is_read = 0", cursor.executed[0][0])
        self.assertEqual(cursor.executed[1][1], (7,))
        self.assertIn("WHERE user_id = %s AND is_read = 0", cursor.executed[1][0])
        self.assertEqual(connection.commits, 2)


if __name__ == "__main__":
    unittest.main()
