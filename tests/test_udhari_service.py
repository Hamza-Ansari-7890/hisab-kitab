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

    def test_dashboard_summarizes_repayments_and_combines_vasooli_sources(self):
        records = [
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
                "settlements": [
                    {
                        "id": 7,
                        "paid_amount": Decimal("30.00"),
                        "payment_mode": "UPI",
                        "upi_app": "Google Pay",
                        "note": "First part",
                        "settled_on": date(2026, 12, 10),
                    }
                ],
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
                "settlements": [
                    {
                        "id": 8,
                        "paid_amount": Decimal("20.00"),
                        "payment_mode": "CASH",
                        "upi_app": None,
                        "note": None,
                        "settled_on": date(2026, 11, 4),
                    }
                ],
            },
        ]
        group_overview = {
            "group_vasooli_items": [
                {
                    "group_id": 9,
                    "group_name": "Trip",
                    "borrower_id": 12,
                    "borrower_name": "Irfan",
                    "amount": Decimal("40.00"),
                }
            ]
        }
        with self.app.app_context():
            with patch(
                "services.udhari.db.get_udhari_data", return_value=records
            ) as load:
                dashboard = get_udhari_dashboard(7, group_overview)
                cached = get_udhari_dashboard(7, group_overview)

        self.assertEqual(load.call_count, 1)
        self.assertEqual(dashboard, cached)
        self.assertEqual(dashboard["summary"]["total_given"], Decimal("120.00"))
        self.assertEqual(dashboard["summary"]["total_repaid"], Decimal("50.00"))
        self.assertEqual(
            dashboard["summary"]["udhari_vasooli_total"], Decimal("70.00")
        )
        self.assertEqual(
            dashboard["entries"][0]["settlements"][0]["payment_label"],
            "Google Pay",
        )
        breakdown = dashboard["breakdown"]
        self.assertEqual(breakdown["group_vasooli_total"], Decimal("40.00"))
        self.assertEqual(breakdown["udhari_vasooli_total"], Decimal("70.00"))
        self.assertEqual(breakdown["combined_vasooli_total"], Decimal("110.00"))
        self.assertEqual(len(breakdown["udhari_items"]), 1)

    def test_user_invalidation_forces_fresh_udhari_data(self):
        group_overview = {
            "group_vasooli_items": [],
        }
        with self.app.app_context():
            with patch(
                "services.udhari.db.get_udhari_data",
                return_value=[],
            ) as load:
                get_udhari_dashboard(7, group_overview)
                get_udhari_dashboard(7, group_overview)
                self.assertEqual(load.call_count, 1)

                invalidate_udhari_cache(7)
                get_udhari_dashboard(7, group_overview)
                self.assertEqual(load.call_count, 2)


if __name__ == "__main__":
    unittest.main()
