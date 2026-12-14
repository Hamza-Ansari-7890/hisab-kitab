import unittest
from datetime import datetime
from unittest.mock import patch

from flask_login import UserMixin

import app as app_module
from routes import notifications as notification_routes
from services.cache import clear_all_cache


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class TestUser(UserMixin):
    id = 7


class NotificationRouteTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()
        self.app = app_module.create_app(TestConfig)
        badge_patcher = patch.object(
            app_module,
            "get_notification_summary",
            return_value={"unread_count": 1, "tone": "CHEEKY"},
        )
        badge_patcher.start()
        self.addCleanup(badge_patcher.stop)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["_user_id"] = "7"
            session["_fresh"] = True
            session["_csrf_token"] = "csrf-value"

    def _logged_in(self):
        return patch.object(
            app_module, "get_user_by_id", return_value=TestUser()
        )

    def test_center_is_authenticated_and_shows_notifications(self):
        with patch.object(
            notification_routes,
            "get_notification_center",
            return_value={
                "summary": {"unread_count": 1, "tone": "CHEEKY"},
                "notifications": [
                    {
                        "id": 13,
                        "event_type": "SPLIT_CREATED",
                        "meme_tag": "Paisa alert",
                        "tone": "CHEEKY",
                        "title": "A split just landed",
                        "message": "Dinner share: ₹50.00",
                        "is_read": 0,
                        "created_at": datetime(2026, 12, 14, 12, 0),
                    }
                ],
            },
        ) as center:
            with self._logged_in():
                response = self.client.get("/notifications?filter=unread")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Dinner share", response.data)
        self.assertIn(b"Mark All as Read", response.data)
        center.assert_called_once_with(7, "unread")
        response.close()

    def test_mark_single_and_all_read_are_user_scoped_and_invalidate_cache(self):
        with patch.object(
            notification_routes, "mark_notification_read", return_value=True
        ) as mark_one, patch.object(
            notification_routes, "mark_all_notifications_read", return_value=2
        ) as mark_all, patch.object(
            notification_routes, "invalidate_user_cache"
        ) as invalidate:
            with self._logged_in():
                response = self.client.post(
                    "/notifications/13/read",
                    data={"csrf_token": "csrf-value", "filter": "monthly"},
                )
                self.assertEqual(response.status_code, 302)
                self.assertIn("filter=monthly", response.headers["Location"])
                response.close()

                response = self.client.post(
                    "/notifications/read-all",
                    data={"csrf_token": "csrf-value"},
                )
                self.assertEqual(response.status_code, 302)
                response.close()

        mark_one.assert_called_once_with(7, 13)
        mark_all.assert_called_once_with(7)
        self.assertEqual(invalidate.call_count, 2)
        invalidate.assert_called_with(7)

    def test_tone_switch_validates_and_invalidates_user_cache(self):
        with patch.object(
            notification_routes, "set_notification_tone"
        ) as save_tone, patch.object(
            notification_routes, "invalidate_user_cache"
        ) as invalidate:
            with self._logged_in():
                response = self.client.post(
                    "/notifications/tone",
                    data={"csrf_token": "csrf-value", "tone": "clean"},
                )
                self.assertEqual(response.status_code, 302)
                response.close()
                save_tone.assert_called_once_with(7, "CLEAN")
                invalidate.assert_called_once_with(7)

                save_tone.reset_mock()
                response = self.client.post(
                    "/notifications/tone",
                    data={"csrf_token": "csrf-value", "tone": "LOUD"},
                )
                self.assertEqual(response.status_code, 302)
                response.close()
                save_tone.assert_not_called()
                self.assertEqual(invalidate.call_count, 1)


if __name__ == "__main__":
    unittest.main()
