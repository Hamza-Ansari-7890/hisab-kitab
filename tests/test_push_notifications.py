import json
import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask
from pywebpush import WebPushException
from requests.exceptions import Timeout

from services.push_notifications import (
    _notification_payload,
    dispatch_monthly_vasooli_pushes,
    push_event_notifications,
    send_push_to_users,
)


class PushNotificationServiceTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(
            VAPID_PUBLIC_KEY="public-key",
            VAPID_PRIVATE_KEY="private-key",
            VAPID_SUBJECT="mailto:admin@example.com",
            CACHE_TTL_SECONDS=45,
        )

    @staticmethod
    def _subscription(user_id, endpoint):
        return {
            "user_id": user_id,
            "endpoint": endpoint,
            "endpoint_hash": "hash-{}".format(user_id),
            "p256dh_key": "p256dh",
            "auth_key": "auth",
        }

    def test_event_dispatch_batches_lookup_and_sends_personalized_cheeky_payloads(self):
        subscriptions = [
            self._subscription(7, "https://fcm.googleapis.com/device/7"),
            self._subscription(8, "https://fcm.googleapis.com/device/8"),
        ]
        contexts = [
            {
                "user_id": user_id,
                "context": {
                    "actor_name": "Asha",
                    "group_name": "Trip",
                    "group_id": 41,
                    "split_title": "Dinner",
                    "amount": Decimal("125.50"),
                    "member_share": share,
                },
            }
            for user_id, share in ((7, Decimal("62.75")), (8, Decimal("62.75")))
        ]
        with self.app.app_context():
            with patch(
                "services.push_notifications.db.get_push_subscriptions_for_users",
                return_value=subscriptions,
            ) as load, patch(
                "services.push_notifications.webpush"
            ) as deliver:
                results = push_event_notifications("SPLIT_CREATED", contexts)

        self.assertEqual(results, {"sent": 2, "expired": 0, "failed": 0})
        load.assert_called_once_with([7, 8])
        payloads = [json.loads(call.kwargs["data"]) for call in deliver.call_args_list]
        self.assertTrue(all(payload["title"] == "Paisa alert!" for payload in payloads))
        self.assertTrue(all("₹125.50" in payload["body"] for payload in payloads))
        self.assertTrue(all(payload["url"] == "/groups/41" for payload in payloads))
        self.assertTrue(all(payload["icon"].startswith("/static/icons/") for payload in payloads))

    def test_expired_endpoint_is_deleted_and_user_cache_invalidated(self):
        subscription = self._subscription(
            7, "https://fcm.googleapis.com/device/expired"
        )
        expired = WebPushException(
            "gone", response=SimpleNamespace(status_code=410)
        )
        with self.app.app_context():
            with patch(
                "services.push_notifications.db.get_push_subscriptions_for_users",
                return_value=[subscription],
            ), patch(
                "services.push_notifications.webpush",
                side_effect=expired,
            ), patch(
                "services.push_notifications.db.delete_push_subscription",
                return_value=True,
            ) as delete, patch(
                "services.push_notifications.invalidate_user_cache"
            ) as invalidate:
                results = send_push_to_users([7], {"title": "test"})

        self.assertEqual(results, {"sent": 0, "expired": 1, "failed": 0})
        delete.assert_called_once_with(7, "hash-7")
        invalidate.assert_called_once_with(7)

    def test_transport_timeout_is_reported_without_removing_subscription(self):
        subscription = self._subscription(7, "https://fcm.googleapis.com/device/7")
        with self.app.app_context():
            with patch(
                "services.push_notifications.db.get_push_subscriptions_for_users",
                return_value=[subscription],
            ), patch(
                "services.push_notifications.webpush",
                side_effect=Timeout(),
            ), patch(
                "services.push_notifications.db.delete_push_subscription"
            ) as delete:
                results = send_push_to_users([7], {"title": "test"})

        self.assertEqual(results, {"sent": 0, "expired": 0, "failed": 1})
        delete.assert_not_called()

    def test_each_event_builds_a_cheeky_payload_with_inr_and_safe_local_url(self):
        cases = [
            ("SPLIT_CREATED", {
                "actor_name": "Asha", "group_name": "Trip", "group_id": 41,
                "split_title": "Dinner", "amount": Decimal("125.50"),
                "member_share": Decimal("62.75"),
            }, "/groups/41"),
            ("SPLIT_EDITED", {
                "group_name": "Trip", "group_id": 41, "split_title": "Dinner",
                "amount": Decimal("125.50"),
            }, "/groups/41"),
            ("SPLIT_DELETED", {
                "group_name": "Trip", "group_id": 41, "split_title": "Dinner",
                "amount": Decimal("125.50"),
            }, "/groups/41"),
            ("MEMBER_JOINED", {
                "member_name": "Asha", "group_name": "Trip", "group_id": 41,
            }, "/groups/41"),
            ("SETTLEMENT_MADE", {
                "context_name": "Trip", "group_id": 41,
                "amount": Decimal("50.00"),
            }, "/groups/41"),
            ("UDHARI_ADDED", {
                "borrower_name": "Asha", "amount": Decimal("50.00"),
            }, "/udhari"),
            ("BUDGET_EXCEEDED", {
                "month": "2026-12", "guard_name": "monthly budget",
                "overage": Decimal("5.00"),
            }, "/expenses"),
            ("MONTHLY_VASOOLI", {
                "vasooli_amount": Decimal("350.00"), "month": "2026-12",
            }, "/"),
        ]
        with self.app.app_context():
            payloads = [
                _notification_payload(event_type, context)
                for event_type, context, _ in cases
            ]

        for payload, (event_type, _context, expected_url) in zip(payloads, cases):
            with self.subTest(event_type=event_type):
                self.assertEqual(payload["url"], expected_url)
                self.assertTrue(payload["title"])
                self.assertTrue(payload["body"])
                self.assertEqual(payload["icon"], "/static/icons/icon-192x192.png")
                self.assertEqual(payload["badge"], "/static/icons/icon-192x192.png")
        self.assertIn("₹125.50", payloads[0]["body"])
        self.assertIn("₹62.75", payloads[0]["body"])
        self.assertIn("₹5.00", payloads[6]["body"])

    def test_monthly_dispatch_claims_once_and_records_success(self):
        breakdown = {"combined_vasooli_total": Decimal("350.00")}
        with self.app.app_context():
            with patch(
                "services.push_notifications.month_for_date",
                return_value="2026-12",
            ), patch(
                "services.push_notifications.today_in_india",
                return_value=date(2026, 12, 15),
            ), patch(
                "services.push_notifications.db.get_push_subscriber_user_ids",
                return_value=[7],
            ), patch(
                "services.push_notifications._get_group_overview",
                return_value={"groups": []},
            ), patch(
                "services.push_notifications.get_udhari_dashboard",
                return_value={"breakdown": breakdown},
            ), patch(
                "services.push_notifications.db.claim_push_monthly_digest",
                return_value=True,
            ) as claim, patch(
                "services.push_notifications.send_push_to_users",
                return_value={"sent": 2, "expired": 0, "failed": 0},
            ) as send, patch(
                "services.push_notifications.db.finish_push_monthly_digest"
            ) as finish:
                result = dispatch_monthly_vasooli_pushes()

        self.assertEqual(
            result,
            {
                "month": "2026-12",
                "users_checked": 1,
                "users_claimed": 1,
                "sent": 2,
                "expired": 0,
                "failed": 0,
            },
        )
        claim.assert_called_once_with(7, "2026-12", Decimal("350.00"))
        send.assert_called_once()
        self.assertIn("₹350.00", send.call_args.args[1]["body"])
        finish.assert_called_once_with(7, "2026-12", True)


if __name__ == "__main__":
    unittest.main()
