import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from flask_login import UserMixin

import app as app_module
from db import UdhariPaymentError
from routes import udhari as udhari_routes
from services.cache import clear_all_cache


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class TestUser(UserMixin):
    id = 7


def _dashboard():
    return {
        "summary": {
            "total_given": Decimal("100.00"),
            "total_repaid": Decimal("25.00"),
            "udhari_vasooli_total": Decimal("75.00"),
            "open_count": 1,
            "closed_count": 0,
        },
        "entries": [
            {
                "id": 31,
                "borrower_name": "Amina",
                "borrower_phone": "9876543210",
                "amount": Decimal("100.00"),
                "total_given": Decimal("100.00"),
                "total_repaid": Decimal("25.00"),
                "remaining_amount": Decimal("75.00"),
                "payment_mode": "CASH",
                "payment_label": "Cash",
                "upi_app": None,
                "description": "School books",
                "given_on": date(2026, 12, 1),
                "status": "OPEN",
                "closed_at": None,
                "settlements": [
                    {
                        "id": 41,
                        "paid_amount": Decimal("25.00"),
                        "payment_mode": "UPI",
                        "payment_label": "Google Pay",
                        "note": "First part",
                        "settled_on": date(2026, 12, 10),
                    }
                ],
            }
        ],
        "entries_pagination": {
            "page": 1,
            "per_page": 20,
            "total_items": 1,
            "total_pages": 1,
            "has_previous": False,
            "has_next": False,
            "previous_page": 0,
            "next_page": 2,
        },
        "settlements": [
            {
                "id": 41,
                "borrower_name": "Amina",
                "paid_amount": Decimal("25.00"),
                "payment_mode": "UPI",
                "payment_label": "Google Pay",
                "note": "First part",
                "settled_on": date(2026, 12, 10),
            }
        ],
        "repayment_pagination": {
            "page": 1,
            "per_page": 20,
            "total_items": 1,
            "total_pages": 1,
            "has_previous": False,
            "has_next": False,
            "previous_page": 0,
            "next_page": 2,
        },
    }


class UdhariRouteTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()
        self.app = app_module.create_app(TestConfig)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = "7"
            session["_fresh"] = True
            session["_csrf_token"] = "csrf-value"

    def _logged_in(self):
        return patch.object(app_module, "get_user_by_id", return_value=TestUser())

    def test_tracker_is_authenticated_and_renders_history(self):
        client = self.app.test_client()
        response = client.get("/udhari")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        response.close()

        with self._logged_in():
            with patch.object(
                udhari_routes, "get_udhari_dashboard", return_value=_dashboard()
            ):
                response = self.client.get("/udhari?status=OPEN")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Udhari &amp; Paisa Vasooli", response.data)
        self.assertIn(b"School books", response.data)
        self.assertIn(b"Google Pay", response.data)
        self.assertIn(b"75.00", response.data)
        self.assertIn(b"Add new Udhari on the overview", response.data)
        self.assertNotIn(b'action="/udhari/add"', response.data)
        response.close()

    def test_tracker_passes_both_requested_pages_to_dashboard(self):
        dashboard = _dashboard()
        dashboard["entries_pagination"].update(
            page=2, total_items=25, total_pages=2, has_previous=True
        )
        dashboard["repayment_pagination"].update(
            page=3, total_items=45, total_pages=3, has_previous=True
        )
        with self._logged_in():
            with patch.object(
                udhari_routes,
                "get_udhari_dashboard",
                return_value=dashboard,
            ) as load:
                response = self.client.get(
                    "/udhari?status=CLOSED&page=2&settlements_page=3"
                )
        self.assertEqual(response.status_code, 200)
        load.assert_called_once_with(
            7,
            status="CLOSED",
            page=2,
            per_page=20,
            settlements_page=3,
            settlements_per_page=20,
        )
        self.assertIn(b"Page 2 of 2", response.data)
        self.assertIn(b"Page 3 of 3", response.data)
        response.close()

    def test_add_and_partial_settlement_invalidate_user_cache(self):
        with self._logged_in():
            with patch.object(
                udhari_routes, "create_udhari_entry", return_value=31
            ) as add_entry, patch.object(
                udhari_routes, "invalidate_udhari_cache"
            ) as invalidate, patch.object(
                udhari_routes, "push_event_notifications"
            ) as notify:
                response = self.client.post(
                    "/udhari/add",
                    data={
                        "csrf_token": "csrf-value",
                        "borrower_name": " Amina ",
                        "borrower_phone": "",
                        "amount": "250.00",
                        "given_on": "2026-12-14",
                        "payment_mode": "UPI",
                        "upi_app": "Other UPI",
                        "custom_upi_app": "My Bank",
                        "description": "  Books  ",
                        "return_to": "home",
                    },
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"], "/")
                add_entry.assert_called_once_with(
                    7,
                    "Amina",
                    None,
                    Decimal("250.00"),
                    "UPI",
                    "My Bank",
                    "Books",
                    date(2026, 12, 14),
                )
                invalidate.assert_called_once_with(7)
                self.assertEqual(notify.call_args.args[0], "UDHARI_ADDED")
                response.close()

            with patch.object(
                udhari_routes,
                "record_udhari_settlement",
                return_value={
                    "remaining_amount": Decimal("50.00"),
                    "closed": False,
                    "borrower_name": "Amina",
                },
            ) as settle_entry, patch.object(
                udhari_routes, "invalidate_udhari_cache"
            ) as invalidate, patch.object(
                udhari_routes,
                "push_event_notifications",
            ) as notify, patch.object(
                udhari_routes,
                "get_udhari_dashboard",
                return_value=_dashboard(),
            ):
                response = self.client.post(
                    "/udhari/31/settle",
                    data={
                        "csrf_token": "csrf-value",
                        "paid_amount": "25.00",
                        "settled_on": "2026-12-14",
                        "payment_mode": "CASH",
                        "upi_app": "",
                        "note": "Part payment",
                    },
                )
                self.assertEqual(response.status_code, 302)
                settle_entry.assert_called_once_with(
                    7,
                    31,
                    Decimal("25.00"),
                    "CASH",
                    None,
                    "Part payment",
                    date(2026, 12, 14),
                )
                invalidate.assert_called_once_with(7)
                self.assertEqual(
                    notify.call_args.args[0],
                    "UDHARI_SETTLEMENT",
                )
                response.close()

    def test_overpayment_and_invalid_upi_are_rejected_without_writes(self):
        with self._logged_in():
            with patch.object(
                udhari_routes, "create_udhari_entry"
            ) as add_entry:
                response = self.client.post(
                    "/udhari/add",
                    data={
                        "csrf_token": "csrf-value",
                        "borrower_name": "Amina",
                        "amount": "20.00",
                        "given_on": "2026-12-14",
                        "payment_mode": "UPI",
                        "upi_app": "",
                    },
                )
                self.assertEqual(response.status_code, 302)
                add_entry.assert_not_called()
                response.close()

            with patch.object(
                udhari_routes,
                "record_udhari_settlement",
                side_effect=UdhariPaymentError(Decimal("10.00")),
            ) as settle_entry, patch.object(
                udhari_routes, "invalidate_udhari_cache"
            ) as invalidate, patch.object(
                udhari_routes,
                "get_udhari_dashboard",
                return_value=_dashboard(),
            ):
                response = self.client.post(
                    "/udhari/31/settle",
                    data={
                        "csrf_token": "csrf-value",
                        "paid_amount": "11.00",
                        "settled_on": "2026-12-14",
                        "payment_mode": "CASH",
                    },
                    follow_redirects=True,
                )
                settle_entry.assert_called_once()
                invalidate.assert_not_called()
                self.assertIn(b"10.00", response.data)
                response.close()

    def test_close_rejects_an_outstanding_balance_and_keeps_cache(self):
        with self._logged_in():
            with patch.object(
                udhari_routes,
                "close_udhari_entry",
                side_effect=UdhariPaymentError(Decimal("45.00")),
            ) as close_entry, patch.object(
                udhari_routes, "invalidate_udhari_cache"
            ) as invalidate, patch.object(
                udhari_routes,
                "get_udhari_dashboard",
                return_value=_dashboard(),
            ):
                response = self.client.post(
                    "/udhari/31/close",
                    data={"csrf_token": "csrf-value"},
                    follow_redirects=True,
                )
                close_entry.assert_called_once_with(7, 31)
                invalidate.assert_not_called()
                self.assertIn(b"45.00", response.data)
                response.close()


if __name__ == "__main__":
    unittest.main()
