import unittest
from unittest.mock import patch

import db


class PaginationCursor:
    def __init__(self, total_items):
        self.total_items = total_items
        self.rows = []
        self.executed = []

    def execute(self, query, params=None):
        normalized = " ".join(query.split())
        self.executed.append((normalized, params))
        if normalized.startswith("SELECT COUNT(*) AS total_items"):
            self.rows = [{"total_items": self.total_items}]
        elif normalized.startswith("SELECT udhari_id, SUM(paid_amount)"):
            self.rows = [{"udhari_id": 1, "total_repaid": 30}]
        else:
            self.rows = [{"id": 1}]

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class PaginationConnection:
    def __init__(self, cursor):
        self.cursor_instance = cursor
        self.rollbacks = 0

    def cursor(self, **kwargs):
        if kwargs != {"dictionary": True}:
            raise AssertionError("Pagination queries require dictionary rows.")
        return self.cursor_instance

    def rollback(self):
        self.rollbacks += 1


class DatabasePaginationTests(unittest.TestCase):
    def test_expense_pages_count_and_fetch_only_the_requested_slice(self):
        cursor = PaginationCursor(total_items=45)
        with patch.object(
            db, "get_connection", return_value=PaginationConnection(cursor)
        ):
            result = db.get_personal_expense_page(7, "2026-12", 2, 20)

        page_query, parameters = cursor.executed[1]
        self.assertIn("LIMIT %s OFFSET %s", page_query)
        self.assertEqual(parameters, (7, "2026-12", 20, 20))
        self.assertEqual(result["total_items"], 45)
        self.assertEqual(result["total_pages"], 3)
        self.assertEqual(result["page"], 2)

    def test_udhari_entries_and_repayments_are_page_sliced_and_clamped(self):
        entries_cursor = PaginationCursor(total_items=41)
        with patch.object(
            db, "get_connection", return_value=PaginationConnection(entries_cursor)
        ):
            entries = db.get_udhari_entries_page(7, "OPEN", 99, 20)

        entries_query, entries_parameters = entries_cursor.executed[1]
        self.assertIn("LIMIT %s OFFSET %s", entries_query)
        self.assertEqual(entries_parameters, (7, "OPEN", 20, 40))
        repayment_query, repayment_parameters = entries_cursor.executed[2]
        self.assertIn("udhari_id IN (%s)", repayment_query)
        self.assertEqual(repayment_parameters, (7, 1))
        self.assertEqual(entries["page"], 3)
        self.assertEqual(entries["total_pages"], 3)

        settlements_cursor = PaginationCursor(total_items=42)
        with patch.object(
            db,
            "get_connection",
            return_value=PaginationConnection(settlements_cursor),
        ):
            repayments = db.get_udhari_settlements_page(7, 2, 20)

        repayments_query, repayments_parameters = settlements_cursor.executed[1]
        self.assertIn("LIMIT %s OFFSET %s", repayments_query)
        self.assertEqual(repayments_parameters, (7, 20, 20))
        self.assertEqual(repayments["total_items"], 42)
        self.assertEqual(repayments["page"], 2)


if __name__ == "__main__":
    unittest.main()
