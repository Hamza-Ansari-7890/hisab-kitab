import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from flask import Flask

from services.cache import clear_all_cache, invalidate_personal_expense_cache
from services.personal_budget import (
    BudgetGuardError,
    check_expense_guard,
    get_personal_expense_dashboard,
    today_in_india,
    validate_month_year,
)


class PersonalBudgetTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()
        self.app = Flask(__name__)
        self.app.config["CACHE_TTL_SECONDS"] = 45

    def test_dashboard_summarizes_budget_spending_categories_and_daily_pace(self):
        today = date(2026, 12, 10)
        expense_rows = [
            {
                "id": 3,
                "amount": Decimal("100.00"),
                "category": "Food & Dining",
                "note": "Lunch",
                "spent_on": today,
            },
            {
                "id": 2,
                "amount": Decimal("50.00"),
                "category": "Food & Dining",
                "note": "Tea",
                "spent_on": date(2026, 12, 4),
            },
            {
                "id": 1,
                "amount": Decimal("50.00"),
                "category": "Groceries",
                "note": "Vegetables",
                "spent_on": date(2026, 12, 2),
            },
        ]
        with self.app.app_context():
            with patch(
                "services.personal_budget.db.get_personal_expense_data",
                return_value={
                    "budget_amount": Decimal("500.00"),
                    "expenses": expense_rows,
                },
            ):
                dashboard = get_personal_expense_dashboard(
                    7, "2026-12", today=today
                )

        summary = dashboard["summary"]
        self.assertEqual(summary["budget_amount"], Decimal("500.00"))
        self.assertEqual(summary["total_spent"], Decimal("200.00"))
        self.assertEqual(summary["remaining_budget"], Decimal("300.00"))
        self.assertEqual(summary["today_spent"], Decimal("100.00"))
        self.assertEqual(summary["remaining_days"], 22)
        self.assertEqual(summary["daily_allowance"], Decimal("18.18"))
        self.assertTrue(summary["is_daily_limit_exceeded"])
        self.assertFalse(summary["is_exceeded"])
        self.assertEqual(summary["categories"][0]["category"], "Food & Dining")
        self.assertEqual(summary["categories"][0]["percentage"], Decimal("75.0"))
        self.assertEqual(len(dashboard["expenses"]), 3)

    def test_cache_aside_reuses_month_data_until_its_cache_is_invalidated(self):
        stored_data = {
            "budget_amount": Decimal("100.00"),
            "expenses": [],
        }
        with self.app.app_context():
            with patch(
                "services.personal_budget.db.get_personal_expense_data",
                return_value=stored_data,
            ) as load_data:
                first = get_personal_expense_dashboard(
                    7, "2026-12", today=date(2026, 12, 10)
                )
                second = get_personal_expense_dashboard(
                    7, "2026-12", today=date(2026, 12, 10)
                )
                self.assertEqual(load_data.call_count, 1)
                self.assertEqual(first, second)

                get_personal_expense_dashboard(
                    7, "2027-01", today=date(2026, 12, 10)
                )
                self.assertEqual(load_data.call_count, 2)

                invalidate_personal_expense_cache(7, "2026-12")
                get_personal_expense_dashboard(
                    7, "2026-12", today=date(2026, 12, 10)
                )
                self.assertEqual(load_data.call_count, 3)

    def test_month_validation_rejects_noncanonical_values(self):
        self.assertEqual(validate_month_year("2026-12"), date(2026, 12, 1))
        for value in ("2026-1", "2026-13", "2026-00", "not-a-month"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_month_year(value)

    def test_india_date_is_used_across_utc_midnight_boundary(self):
        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                utc_time = datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc)
                return utc_time.astimezone(tz)

        with patch("services.personal_budget.datetime", FixedDateTime):
            self.assertEqual(today_in_india(), date(2027, 1, 1))

    def test_expense_guard_blocks_monthly_and_daily_overages_exactly(self):
        monthly_error = check_expense_guard(
            Decimal("200.00"),
            Decimal("195.00"),
            Decimal("0.00"),
            Decimal("6.00"),
            date(2026, 12, 9),
            "2026-12",
            date(2026, 12, 10),
        )
        self.assertIsInstance(monthly_error, BudgetGuardError)
        self.assertEqual(monthly_error.kind, "monthly")
        self.assertEqual(monthly_error.overage, Decimal("1.00"))

        daily_error = check_expense_guard(
            Decimal("500.00"),
            Decimal("200.00"),
            Decimal("100.00"),
            Decimal("1.00"),
            date(2026, 12, 10),
            "2026-12",
            date(2026, 12, 10),
        )
        self.assertIsInstance(daily_error, BudgetGuardError)
        self.assertEqual(daily_error.kind, "daily")
        self.assertEqual(daily_error.overage, Decimal("82.82"))

    def test_unconfigured_budget_does_not_block_expenses(self):
        self.assertIsNone(
            check_expense_guard(
                None,
                Decimal("1000.00"),
                Decimal("200.00"),
                Decimal("500.00"),
                date(2026, 12, 10),
                "2026-12",
                date(2026, 12, 10),
            )
        )


if __name__ == "__main__":
    unittest.main()
