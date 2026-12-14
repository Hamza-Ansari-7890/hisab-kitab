import unittest
from decimal import Decimal
from unittest.mock import patch

from flask_login import UserMixin

import app as app_module
from routes import expenses as expenses_routes
from services.cache import clear_all_cache
from services.personal_budget import (
    BudgetGuardError,
    month_for_date,
    today_in_india,
)


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class TestUser(UserMixin):
    id = 7


class PersonalExpenseRouteTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()
        self.app = app_module.create_app(TestConfig)
        badge_patcher = patch.object(
            app_module,
            "get_notification_summary",
            return_value={"unread_count": 0, "tone": "CHEEKY"},
        )
        badge_patcher.start()
        self.addCleanup(badge_patcher.stop)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = "7"
            session["_fresh"] = True
            session["_csrf_token"] = "csrf-value"

    def _logged_in(self):
        return patch.object(app_module, "get_user_by_id", return_value=TestUser())

    def test_expense_routes_require_authentication(self):
        client = self.app.test_client()
        response = client.get("/expenses")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        response.close()

    def test_dashboard_and_successful_mutations_use_month_cache_invalidation(self):
        month_year = month_for_date(today_in_india())
        dashboard_data = {"budget_amount": None, "expenses": []}

        with self._logged_in():
            with patch(
                "services.personal_budget.db.get_personal_expense_data",
                return_value=dashboard_data,
            ) as load_dashboard:
                first = self.client.get("/expenses?month={}".format(month_year))
                second = self.client.get("/expenses?month={}".format(month_year))
                self.assertEqual(first.status_code, 200)
                self.assertIn(b"Personal expenses", first.data)
                self.assertEqual(load_dashboard.call_count, 1)
                first.close()
                second.close()

            with patch.object(
                expenses_routes, "set_monthly_budget"
            ) as save_budget, patch.object(
                expenses_routes, "invalidate_personal_expense_cache"
            ) as invalidate:
                response = self.client.post(
                    "/expenses/budget",
                    data={
                        "csrf_token": "csrf-value",
                        "month_year": month_year,
                        "budget_amount": "500.00",
                    },
                )
                self.assertEqual(response.status_code, 302)
                save_budget.assert_called_once_with(
                    7, month_year, Decimal("500.00")
                )
                invalidate.assert_called_once_with(7, month_year)
                response.close()

            with patch.object(
                expenses_routes, "create_personal_expense", return_value=31
            ) as add_expense, patch.object(
                expenses_routes, "invalidate_personal_expense_cache"
            ) as invalidate:
                response = self.client.post(
                    "/expenses/add",
                    data={
                        "csrf_token": "csrf-value",
                        "month_year": month_year,
                        "amount": "25.50",
                        "category": "Food & Dining",
                        "note": "Lunch",
                        "spent_on": today_in_india().isoformat(),
                    },
                )
                self.assertEqual(response.status_code, 302)
                add_expense.assert_called_once_with(
                    7,
                    Decimal("25.50"),
                    "Food & Dining",
                    "Lunch",
                    today_in_india(),
                )
                invalidate.assert_called_once_with(7, month_year)
                response.close()

            with patch.object(
                expenses_routes,
                "delete_personal_expense",
                return_value=month_year,
            ) as delete_expense, patch.object(
                expenses_routes, "invalidate_personal_expense_cache"
            ) as invalidate:
                response = self.client.post(
                    "/expenses/31/delete",
                    data={
                        "csrf_token": "csrf-value",
                        "month_year": month_year,
                    },
                )
                self.assertEqual(response.status_code, 302)
                delete_expense.assert_called_once_with(7, 31)
                invalidate.assert_called_once_with(7, month_year)
                response.close()

    def test_budget_guard_shows_flash_and_forced_modal_without_inserting(self):
        month_year = month_for_date(today_in_india())
        guard = BudgetGuardError("monthly", Decimal("12.34"), Decimal("100.00"))
        with self._logged_in():
            with patch.object(
                expenses_routes, "create_personal_expense", side_effect=guard
            ) as add_expense, patch.object(
                expenses_routes, "invalidate_personal_expense_cache"
            ) as invalidate, patch.object(
                expenses_routes, "create_event_notifications"
            ):
                with patch(
                    "services.personal_budget.db.get_personal_expense_data",
                    return_value={
                        "budget_amount": Decimal("100.00"),
                        "expenses": [],
                    },
                ):
                    response = self.client.post(
                        "/expenses/add",
                        data={
                            "csrf_token": "csrf-value",
                            "month_year": month_year,
                            "amount": "12.34",
                            "category": "Food & Dining",
                            "note": "Lunch",
                            "spent_on": today_in_india().isoformat(),
                        },
                        follow_redirects=True,
                    )

                add_expense.assert_called_once()
                invalidate.assert_called_once_with(7, month_year)
                self.assertIn(
                    "exceed your monthly budget by {}12.34".format("₹").encode(),
                    response.data,
                )
                self.assertIn(b'id="budgetExceededModal"', response.data)
                self.assertIn(b'data-auto-show="true"', response.data)
                response.close()

    def test_invalid_category_is_rejected_without_database_write(self):
        with self._logged_in():
            with patch.object(expenses_routes, "create_personal_expense") as add_expense:
                response = self.client.post(
                    "/expenses/add",
                    data={
                        "csrf_token": "csrf-value",
                        "month_year": month_for_date(today_in_india()),
                        "amount": "5.00",
                        "category": "Unknown",
                        "note": "",
                        "spent_on": today_in_india().isoformat(),
                    },
                    follow_redirects=False,
                )
                self.assertEqual(response.status_code, 302)
                add_expense.assert_not_called()
                response.close()

    def test_dashboard_renders_category_notes_and_expense_log(self):
        today = today_in_india()
        month_year = month_for_date(today)
        dashboard = {
            "summary": {
                "month_year": month_year,
                "budget_amount": Decimal("100.00"),
                "total_spent": Decimal("25.50"),
                "remaining_budget": Decimal("74.50"),
                "overage": Decimal("0.00"),
                "is_exceeded": False,
                "today_spent": Decimal("25.50"),
                "remaining_days": 10,
                "daily_allowance": Decimal("10.00"),
                "is_daily_limit_exceeded": True,
                "total_expenses": 1,
                "categories": [
                    {
                        "category": "Food & Dining",
                        "total_amount": Decimal("25.50"),
                        "percentage": Decimal("100.0"),
                    }
                ],
            },
            "expenses": [
                {
                    "id": 31,
                    "amount": Decimal("25.50"),
                    "category": "Food & Dining",
                    "note": "Lunch near work",
                    "spent_on": today,
                }
            ],
        }
        with self._logged_in():
            with patch.object(
                expenses_routes,
                "get_personal_expense_dashboard",
                return_value=dashboard,
            ):
                response = self.client.get("/expenses?month={}".format(month_year))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Where I have spent", response.data)
        self.assertIn(b"Lunch near work", response.data)
        self.assertIn(b"25.50", response.data)
        self.assertIn(b"Delete this personal expense?", response.data)
        response.close()


if __name__ == "__main__":
    unittest.main()
