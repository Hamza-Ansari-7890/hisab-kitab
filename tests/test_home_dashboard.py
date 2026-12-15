import unittest
from decimal import Decimal
from unittest.mock import patch

from flask_login import UserMixin

import app as app_module


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class TestUser(UserMixin):
    id = 7


class HomeDashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = app_module.create_app(TestConfig)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = "7"
            session["_fresh"] = True
            session["_csrf_token"] = "csrf-value"

    def test_home_is_private_and_shows_personal_finance_summaries(self):
        anonymous = self.app.test_client()
        response = anonymous.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        response.close()

        budget_summary = {
            "budget_amount": Decimal("1000.00"),
            "total_spent": Decimal("275.50"),
            "remaining_budget": Decimal("724.50"),
            "is_exceeded": False,
            "is_daily_limit_exceeded": False,
        }
        with patch.object(
            app_module, "get_user_by_id", return_value=TestUser()
        ), patch.object(
            app_module,
            "get_personal_expense_summary",
            return_value=budget_summary,
        ) as expenses, patch.object(
            app_module,
            "get_udhari_summary",
            return_value={
                "udhari_vasooli_total": Decimal("75.00"),
                "open_count": 1,
            },
        ) as udhari:
            response = self.client.get("/")

        page = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("₹75.00", page)
        self.assertIn("₹275.50", page)
        self.assertIn("₹1,000.00", page)
        self.assertIn('action="/expenses/add"', page)
        self.assertIn('action="/udhari/add"', page)
        self.assertIn('name="spent_on"', page)
        self.assertIn('name="borrower_name"', page)
        self.assertIn('name="payment_mode"', page)
        self.assertIn('name="upi_app"', page)
        self.assertIn('name="csrf_token"', page)
        self.assertIn("col-md-6", page)
        self.assertNotIn("Recent expenses", page)
        self.assertNotIn("Open Udhari", page)
        self.assertNotIn("School books", page)
        self.assertNotIn("New Group", page)
        self.assertNotIn("Unsettled", page)
        self.assertNotIn("/groups/", page)
        expenses.assert_called_once()
        udhari.assert_called_once_with(7)
        response.close()

    def test_group_routes_are_removed(self):
        response = self.client.get("/groups")
        self.assertEqual(response.status_code, 404)
        response.close()


if __name__ == "__main__":
    unittest.main()
