import base64
import hashlib
import unittest
from unittest.mock import patch

from flask_login import UserMixin

import app as app_module
from routes import push as push_routes


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45
    VAPID_PUBLIC_KEY = "public-key"
    VAPID_PRIVATE_KEY = "private-key"
    CRON_SECRET = "test-cron-secret"


class TestUser(UserMixin):
    id = 7


class PushRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = app_module.create_app(TestConfig)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = "7"
            session["_fresh"] = True
            session["_csrf_token"] = "csrf-value"

    def _logged_in(self):
        return patch.object(
            app_module, "get_user_by_id", return_value=TestUser()
        )

    @staticmethod
    def _subscription():
        return {
            "endpoint": "https://fcm.googleapis.com/fcm/send/subscription-token",
            "keys": {
                "p256dh": base64.urlsafe_b64encode(bytes(65))
                .decode("ascii")
                .rstrip("="),
                "auth": base64.urlsafe_b64encode(bytes(16))
                .decode("ascii")
                .rstrip("="),
            },
        }

    def test_subscribe_hashes_endpoint_persists_keys_and_invalidates_user(self):
        payload = self._subscription()
        with patch.object(
            push_routes, "upsert_push_subscription"
        ) as upsert, patch.object(
            push_routes, "invalidate_user_cache"
        ) as invalidate, self._logged_in():
            response = self.client.post(
                "/api/push/subscribe",
                json=payload,
                headers={"X-CSRF-Token": "csrf-value", "User-Agent": "Test Browser"},
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(upsert.call_args.args[:4], (
            7,
            payload["endpoint"],
            hashlib.sha256(payload["endpoint"].encode("utf-8")).hexdigest(),
            payload["keys"]["p256dh"],
        ))
        self.assertEqual(upsert.call_args.args[4:], (payload["keys"]["auth"], "Test Browser"))
        invalidate.assert_called_once_with(7)
        response.close()

    def test_subscription_rejects_unknown_origins_and_missing_csrf(self):
        payload = self._subscription()
        payload["endpoint"] = "https://127.0.0.1/private"
        with patch.object(push_routes, "upsert_push_subscription") as upsert:
            with self._logged_in():
                response = self.client.post(
                    "/api/push/subscribe",
                    json=payload,
                    headers={"X-CSRF-Token": "csrf-value"},
                )
                self.assertEqual(response.status_code, 400)
                response.close()

                response = self.client.post(
                    "/api/push/subscribe",
                    json=self._subscription(),
                )
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login", response.headers["Location"])
                response.close()
        upsert.assert_not_called()

    def test_unsubscribe_is_user_scoped_and_invalidates_cache(self):
        payload = self._subscription()
        with patch.object(
            push_routes, "delete_push_subscription", return_value=True
        ) as remove, patch.object(
            push_routes, "invalidate_user_cache"
        ) as invalidate, self._logged_in():
            response = self.client.post(
                "/api/push/unsubscribe",
                json={"endpoint": payload["endpoint"]},
                headers={"X-CSRF-Token": "csrf-value"},
            )

        self.assertEqual(response.status_code, 200)
        remove.assert_called_once_with(
            7,
            hashlib.sha256(payload["endpoint"].encode("utf-8")).hexdigest(),
        )
        invalidate.assert_called_once_with(7)
        response.close()

    def test_monthly_dispatch_requires_cron_header_and_bypasses_session_csrf(self):
        with patch.object(
            push_routes,
            "dispatch_monthly_vasooli_pushes",
            return_value={"month": "2026-12", "sent": 1},
        ) as dispatch:
            response = self.client.post(
                "/api/push/monthly-vasooli",
                headers={"X-Cron-Key": "wrong-secret"},
            )
            self.assertEqual(response.status_code, 401)
            response.close()

            response = self.client.post(
                "/api/push/monthly-vasooli",
                headers={"X-Cron-Key": "test-cron-secret"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"month": "2026-12", "sent": 1})
        dispatch.assert_called_once_with()
        response.close()

    def test_authenticated_navigation_exposes_only_public_vapid_key(self):
        budget_summary = {
            "budget_amount": 1000,
            "total_spent": 100,
            "remaining_budget": 900,
            "is_exceeded": False,
            "is_daily_limit_exceeded": False,
        }
        with patch.object(
            app_module,
            "get_personal_expense_summary",
            return_value=budget_summary,
        ), patch.object(
            app_module,
            "get_udhari_summary",
            return_value={
                "udhari_vasooli_total": 0,
                "open_count": 0,
            },
        ), self._logged_in():
            response = self.client.get("/")

        page = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-vapid-public-key="public-key"', page)
        self.assertNotIn("private-key", page)
        self.assertIn('id="devicePushToggle"', page)
        self.assertIn("Udhari / Paisa Vasooli", page)
        self.assertIn("Add an expense", page)
        self.assertIn("Add Udhari", page)
        self.assertNotIn("New Group", page)
        self.assertNotIn("notification-nav-link", page)
        response.close()


if __name__ == "__main__":
    unittest.main()
