import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import db


class UdhariCursor:
    def __init__(self, entry=None, total_repaid=Decimal("0.00")):
        self.entry = entry
        self.total_repaid = total_repaid
        self.rows = []
        self.executed = []
        self.lastrowid = 83

    def execute(self, query, params=None):
        normalized = " ".join(query.split())
        self.executed.append((normalized, params))
        if normalized.startswith(
            "SELECT id, amount, status, borrower_name FROM udhari_entries"
        ):
            self.rows = [self.entry] if self.entry is not None else []
        elif normalized.startswith("SELECT amount, status FROM udhari_entries"):
            self.rows = [self.entry[:2]] if self.entry is not None else []
        elif normalized.startswith("SELECT COALESCE(SUM(paid_amount)"):
            self.rows = [(self.total_repaid,)]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


class UdhariConnection:
    def __init__(self, cursor):
        self.cursor_instance = cursor
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, **kwargs):
        return self.cursor_instance

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class UdhariDatabaseTests(unittest.TestCase):
    def _connection(self, entry, total_repaid=Decimal("0.00")):
        cursor = UdhariCursor(entry, total_repaid)
        connection = UdhariConnection(cursor)
        return cursor, connection

    def test_partial_and_full_repayments_are_scoped_and_auto_close(self):
        cursor, connection = self._connection(
            (83, Decimal("100.00"), "OPEN", "Amina"), Decimal("20.00")
        )
        with patch.object(db, "get_connection", return_value=connection):
            result = db.record_udhari_settlement(
                7,
                83,
                Decimal("30.00"),
                "UPI",
                "PhonePe",
                "Part payment",
                date(2026, 12, 14),
            )
        insert = next(
            (sql, params)
            for sql, params in cursor.executed
            if sql.startswith("INSERT INTO udhari_settlements")
        )
        self.assertEqual(insert[1], (83, 7, Decimal("30.00"), "UPI", "PhonePe", "Part payment", date(2026, 12, 14)))
        self.assertTrue(any("FOR UPDATE" in sql for sql, _ in cursor.executed))
        self.assertEqual(
            result,
            {
                "remaining_amount": Decimal("50.00"),
                "closed": False,
                "borrower_name": "Amina",
            },
        )
        self.assertEqual(connection.commits, 1)

        cursor, connection = self._connection(
            (83, Decimal("100.00"), "OPEN", "Amina"), Decimal("75.00")
        )
        with patch.object(db, "get_connection", return_value=connection):
            result = db.record_udhari_settlement(
                7,
                83,
                Decimal("25.00"),
                "CASH",
                None,
                None,
                date(2026, 12, 14),
            )
        self.assertTrue(result["closed"])
        self.assertEqual(result["borrower_name"], "Amina")
        self.assertEqual(result["remaining_amount"], Decimal("0.00"))
        self.assertTrue(
            any("SET status = 'CLOSED'" in sql for sql, _ in cursor.executed)
        )
        self.assertEqual(connection.commits, 1)

    def test_overpayment_and_unpaid_close_are_rejected_without_writes(self):
        cursor, connection = self._connection(
            (83, Decimal("100.00"), "OPEN", "Amina"), Decimal("10.00")
        )
        with patch.object(db, "get_connection", return_value=connection):
            with self.assertRaises(db.UdhariPaymentError) as raised:
                db.record_udhari_settlement(
                    7,
                    83,
                    Decimal("91.00"),
                    "CASH",
                    None,
                    None,
                    date(2026, 12, 14),
                )
        self.assertEqual(raised.exception.remaining_amount, Decimal("90.00"))
        self.assertFalse(any(sql.startswith("INSERT") for sql, _ in cursor.executed))
        self.assertEqual(connection.commits, 0)

        cursor, connection = self._connection(
            (Decimal("100.00"), "OPEN"), Decimal("45.00")
        )
        with patch.object(db, "get_connection", return_value=connection):
            with self.assertRaises(db.UdhariPaymentError):
                db.close_udhari_entry(7, 83)
        self.assertFalse(any(sql.startswith("UPDATE") for sql, _ in cursor.executed))
        self.assertEqual(connection.commits, 0)

    def test_new_entry_insert_uses_bound_values_and_lender_scope(self):
        cursor, connection = self._connection(None)
        with patch.object(db, "get_connection", return_value=connection):
            entry_id = db.create_udhari_entry(
                7,
                "Amina",
                None,
                Decimal("250.00"),
                "CASH",
                None,
                "Books",
                date(2026, 12, 14),
            )
        insert = next(
            (sql, params)
            for sql, params in cursor.executed
            if sql.startswith("INSERT INTO udhari_entries")
        )
        self.assertEqual(entry_id, 83)
        self.assertEqual(
            insert[1],
            (7, "Amina", None, Decimal("250.00"), "CASH", None, "Books", date(2026, 12, 14)),
        )
        self.assertIn("%s", insert[0])
        self.assertEqual(connection.commits, 1)


if __name__ == "__main__":
    unittest.main()
