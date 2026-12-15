import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from flask import Flask

from services.cache import clear_all_cache, invalidate_udhari_cache
from services.udhari import get_udhari_dashboard


class UdhariServiceTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()
        self.app = Flask(__name__)
        self.app.config["CACHE_TTL_SECONDS"] = 45

    def test_dashboard_summarizes_repayments_and_open_vasooli(self):
        summary_data = {
            "total_given": Decimal("120.00"),
            "total_repaid": Decimal("50.00"),
            "udhari_vasooli_total": Decimal("70.00"),
            "open_count": 1,
            "closed_count": 1,
        }
        entries_data = {
            "entries": [
                {
                "id": 3,
                "borrower_name": "Amina",
                "borrower_phone": None,
                "amount": Decimal("100.00"),
                "payment_mode": "CASH",
                "upi_app": None,
                "description": "School books",
                "given_on": date(2026, 12, 1),
                "status": "OPEN",
                "total_repaid": Decimal("30.00"),
                },
                {
                "id": 4,
                "borrower_name": "Ravi",
                "borrower_phone": None,
                "amount": Decimal("20.00"),
                "payment_mode": "UPI",
                "upi_app": "PhonePe",
                "description": None,
                "given_on": date(2026, 11, 1),
                "status": "CLOSED",
                "total_repaid": Decimal("20.00"),
                },
            ],
            "total_items": 2,
            "page": 1,
            "per_page": 20,
            "total_pages": 1,
        }
        settlement_data = {
            "settlements": [
                {
                    "id": 7,
                    "udhari_id": 3,
                    "borrower_name": "Amina",
                    "paid_amount": Decimal("30.00"),
                    "payment_mode": "UPI",
                    "upi_app": "Google Pay",
                    "note": "First part",
                    "settled_on": date(2026, 12, 10),
                },
                {
                    "id": 8,
                    "udhari_id": 4,
                    "borrower_name": "Ravi",
                    "paid_amount": Decimal("20.00"),
                    "payment_mode": "CASH",
                    "upi_app": None,
                    "note": None,
                    "settled_on": date(2026, 11, 4),
                },
            ],
            "total_items": 2,
            "page": 1,
            "per_page": 20,
            "total_pages": 1,
        }
        with self.app.app_context():
            with patch(
                "services.udhari.db.get_udhari_summary_data",
                return_value=summary_data,
            ) as load_summary, patch(
                "services.udhari.db.get_udhari_entries_page",
                return_value=entries_data,
            ) as load_entries, patch(
                "services.udhari.db.get_udhari_settlements_page",
                return_value=settlement_data,
            ) as load_settlements:
                dashboard = get_udhari_dashboard(7)
                cached = get_udhari_dashboard(7)

        self.assertEqual(load_summary.call_count, 1)
        self.assertEqual(load_entries.call_count, 1)
        self.assertEqual(load_settlements.call_count, 1)
        self.assertEqual(dashboard, cached)
        self.assertEqual(dashboard["summary"]["total_given"], Decimal("120.00"))
        self.assertEqual(dashboard["summary"]["total_repaid"], Decimal("50.00"))
        self.assertEqual(
            dashboard["summary"]["udhari_vasooli_total"], Decimal("70.00")
        )
        self.assertEqual(
            dashboard["settlements"][0]["payment_label"],
            "Google Pay",
        )

    def test_user_invalidation_forces_fresh_udhari_data(self):
        with self.app.app_context():
            with patch(
                "services.udhari.db.get_udhari_summary_data",
                return_value={
                    "total_given": 0,
                    "total_repaid": 0,
                    "udhari_vasooli_total": 0,
                    "open_count": 0,
                    "closed_count": 0,
                },
            ) as load, patch(
                "services.udhari.db.get_udhari_entries_page",
                return_value={
                    "entries": [],
                    "total_items": 0,
                    "page": 1,
                    "per_page": 20,
                    "total_pages": 1,
                },
            ), patch(
                "services.udhari.db.get_udhari_settlements_page",
                return_value={
                    "settlements": [],
                    "total_items": 0,
                    "page": 1,
                    "per_page": 20,
                    "total_pages": 1,
                },
            ):
                get_udhari_dashboard(7)
                get_udhari_dashboard(7)
                self.assertEqual(load.call_count, 1)

                invalidate_udhari_cache(7)
                get_udhari_dashboard(7)
                self.assertEqual(load.call_count, 2)


if __name__ == "__main__":
    unittest.main()
