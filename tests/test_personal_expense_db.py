import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import db
from services.personal_budget import BudgetGuardError, today_in_india


class ExpenseCursor:
    def __init__(self, budget, total_spent, today_spent, existing_month=None):
        self.budget = budget
        self.total_spent = total_spent
        self.today_spent = today_spent
        self.existing_month = existing_month
        self.executed = []
        self.rows = []
        self.lastrowid = 41
        self.pagination_index_exists = True

    def execute(self, query, params=None):
        normalized = " ".join(query.split())
        self.executed.append((normalized, params))
        if normalized.startswith("SELECT id FROM users"):
            self.rows = [(7,)]
        elif normalized.startswith("SELECT budget_amount FROM monthly_budgets"):
            self.rows = [(self.budget,)] if self.budget is not None else []
        elif normalized.startswith("SELECT COALESCE(SUM(amount)"):
            self.rows = [(self.total_spent, self.today_spent)]
        elif normalized.startswith("SELECT id FROM monthly_budgets"):
            self.rows = [(9,)] if self.existing_month else []
        elif normalized.startswith("SELECT month_year FROM personal_expenses"):
            self.rows = [(self.existing_month,)] if self.existing_month else []
        elif normalized.startswith("SELECT COUNT(*) FROM information_schema.statistics"):
            self.rows = [(int(self.pagination_index_exists),)]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


class ExpenseConnection:
    def __init__(self, cursor):
        self.cursor_instance = cursor
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    def cursor(self, dictionary=False, **kwargs):
        return self.cursor_instance

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closes += 1


class PersonalExpenseDatabaseTests(unittest.TestCase):
    def _connection(self, budget, total, today, existing_month=None):
        cursor = ExpenseCursor(budget, total, today, existing_month)
        connection = ExpenseConnection(cursor)
        return cursor, connection

    def test_expense_insert_is_blocked_inside_locked_database_transaction(self):
        cursor, connection = self._connection(
            Decimal("100.00"), Decimal("95.00"), Decimal("0.00")
        )
        with patch.object(db, "get_connection", return_value=connection):
            with self.assertRaises(BudgetGuardError) as raised:
                db.create_personal_expense(
                    7,
                    Decimal("6.00"),
                    "Food & Dining",
                    "Lunch",
                    date(2026, 12, 9),
                )

        self.assertEqual(raised.exception.kind, "monthly")
        self.assertEqual(raised.exception.overage, Decimal("1.00"))
        self.assertEqual(connection.commits, 0)
        self.assertTrue(any("FOR UPDATE" in sql for sql, _ in cursor.executed))
        self.assertFalse(any(sql.startswith("INSERT INTO personal_expenses") for sql, _ in cursor.executed))

    def test_allowed_expense_is_inserted_with_database_derived_month(self):
        today = today_in_india()
        month_year = today.strftime("%Y-%m")
        cursor, connection = self._connection(
            Decimal("999999.00"), Decimal("0.00"), Decimal("0.00")
        )
        with patch.object(db, "get_connection", return_value=connection):
            expense_id = db.create_personal_expense(
                7,
                Decimal("5.50"),
                "Groceries",
                "Fruit",
                today,
            )

        insert = next(
            (sql, params)
            for sql, params in cursor.executed
            if sql.startswith("INSERT INTO personal_expenses")
        )
        self.assertEqual(expense_id, 41)
        self.assertEqual(
            insert[1],
            (7, Decimal("5.50"), "Groceries", "Fruit", today, month_year),
        )
        self.assertEqual(connection.commits, 1)

    def test_budget_write_and_expense_delete_are_user_scoped(self):
        cursor, connection = self._connection(
            None, Decimal("0.00"), Decimal("0.00"), existing_month="2026-12"
        )
        with patch.object(db, "get_connection", return_value=connection):
            db.set_monthly_budget(7, "2026-12", Decimal("250.00"))
        budget_update = next(
            (sql, params)
            for sql, params in cursor.executed
            if sql.startswith("UPDATE monthly_budgets")
        )
        self.assertEqual(budget_update[1], (Decimal("250.00"), 9, 7))
        self.assertEqual(connection.commits, 1)

        cursor, connection = self._connection(
            None, Decimal("0.00"), Decimal("0.00"), existing_month="2026-12"
        )
        with patch.object(db, "get_connection", return_value=connection):
            deleted_month = db.delete_personal_expense(7, 41)
        delete = next(
            (sql, params)
            for sql, params in cursor.executed
            if sql.startswith("DELETE FROM personal_expenses")
        )
        self.assertEqual(delete[1], (41, 7))
        self.assertEqual(deleted_month, "2026-12")
        self.assertEqual(connection.commits, 1)

    def test_existing_init_db_flow_runs_idempotent_expense_table_statements(self):
        cursor, connection = self._connection(None, Decimal("0.00"), Decimal("0.00"))
        with patch.object(db, "get_connection", return_value=connection):
            db.initialize_database()

        schema_statements = [sql for sql, _ in cursor.executed]
        self.assertTrue(
            any(
                sql.startswith("CREATE TABLE IF NOT EXISTS monthly_budgets")
                for sql in schema_statements
            )
        )
        self.assertTrue(
            any(
                sql.startswith("CREATE TABLE IF NOT EXISTS personal_expenses")
                for sql in schema_statements
            )
        )
        self.assertTrue(
            any(
                sql.startswith("CREATE TABLE IF NOT EXISTS udhari_entries")
                for sql in schema_statements
            )
        )
        self.assertTrue(
            any(
                sql.startswith("CREATE TABLE IF NOT EXISTS udhari_settlements")
                for sql in schema_statements
            )
        )
        self.assertTrue(
            any(
                sql.startswith("CREATE TABLE IF NOT EXISTS push_subscriptions")
                for sql in schema_statements
            )
        )
        self.assertTrue(
            any(
                sql.startswith("CREATE TABLE IF NOT EXISTS push_monthly_digests")
                for sql in schema_statements
            )
        )
        self.assertIn("DROP TABLE IF EXISTS notifications", schema_statements)
        self.assertTrue(
            any(
                "information_schema.statistics" in sql
                for sql in schema_statements
            )
        )
        drop_tables = (
            "settlements",
            "split_shares",
            "group_splits",
            "group_members",
            "expense_groups",
            "groups_table",
        )
        drop_statements = []
        for table_name in drop_tables:
            statement = "DROP TABLE IF EXISTS {}".format(table_name)
            self.assertIn(
                statement,
                schema_statements,
            )
            drop_statements.append(schema_statements.index(statement))
        self.assertEqual(drop_statements, sorted(drop_statements))
        self.assertEqual(connection.commits, 1)
        self.assertEqual(connection.closes, 1)

    def test_init_db_adds_missing_repayment_history_index(self):
        cursor, connection = self._connection(None, Decimal("0.00"), Decimal("0.00"))
        cursor.pagination_index_exists = False
        with patch.object(db, "get_connection", return_value=connection):
            db.initialize_database()

        self.assertTrue(
            any(
                sql.startswith(
                    "ALTER TABLE `udhari_settlements` ADD INDEX "
                    "`idx_udhari_settlements_lender_history`"
                )
                for sql, _ in cursor.executed
            )
        )


if __name__ == "__main__":
    unittest.main()
