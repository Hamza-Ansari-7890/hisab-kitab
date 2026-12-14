import unittest
from decimal import Decimal
from unittest.mock import patch

from flask import Flask

from services.cache import clear_all_cache, get_cache, set_cache
from services.meme_notifications import (
    create_event_notifications,
    ensure_monthly_vasooli_digest,
    get_notification_center,
)


class MemeNotificationTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()
        self.app = Flask(__name__)
        self.app.config["CACHE_TTL_SECONDS"] = 45

    def test_event_copy_uses_saved_tone_amounts_and_invalidates_user_data(self):
        set_cache("homepage_summary:7", {"groups": []})
        set_cache("notification_summary:7", {"unread_count": 0})

        with patch(
            "services.meme_notifications.db.get_notification_tones",
            return_value={7: "CLEAN", 8: "CHEEKY"},
        ), patch(
            "services.meme_notifications.db.create_notification_batch",
            return_value=2,
        ) as insert:
            created = create_event_notifications(
                "SPLIT_CREATED",
                [
                    {
                        "user_id": 7,
                        "context": {
                            "actor_name": "Asha",
                            "group_name": "Trip",
                            "split_title": "Dinner",
                            "amount": Decimal("125.50"),
                            "member_share": Decimal("62.75"),
                        },
                    },
                    {
                        "user_id": 8,
                        "context": {
                            "actor_name": "Asha",
                            "group_name": "Trip",
                            "split_title": "Dinner",
                            "amount": Decimal("125.50"),
                            "member_share": Decimal("62.75"),
                        },
                    },
                ],
            )

        rows = insert.call_args.args[0]
        self.assertEqual(created, 2)
        self.assertEqual([row["tone"] for row in rows], ["CLEAN", "CHEEKY"])
        self.assertIn("₹125.50", rows[0]["message"])
        self.assertIn("₹62.75", rows[0]["message"])
        self.assertNotEqual(rows[0]["message"], rows[1]["message"])
        self.assertIsNone(get_cache("homepage_summary:7"))
        self.assertIsNone(get_cache("notification_summary:7"))

    def test_monthly_digest_is_once_per_user_period(self):
        with self.app.app_context():
            with patch(
                "services.meme_notifications.db.get_notification_tones",
                return_value={7: "CLEAN"},
            ), patch(
                "services.meme_notifications.db.create_monthly_vasooli_notification",
                return_value=True,
            ) as insert:
                self.assertTrue(
                    ensure_monthly_vasooli_digest(
                        7, "2026-12", Decimal("350.00")
                    )
                )
                self.assertFalse(
                    ensure_monthly_vasooli_digest(
                        7, "2026-12", Decimal("350.00")
                    )
                )

        self.assertEqual(insert.call_count, 1)
        payload = insert.call_args.args[0]
        self.assertEqual(payload["period_key"], "2026-12")
        self.assertIn("₹350.00", payload["message"])

    def test_event_templates_render_all_supported_contexts_and_rotate(self):
        contexts = {
            "SPLIT_EDITED": {
                "actor_name": "Asha",
                "group_name": "Trip",
                "split_title": "Dinner",
                "amount": Decimal("125.50"),
            },
            "SPLIT_DELETED": {
                "actor_name": "Asha",
                "group_name": "Trip",
                "split_title": "Dinner",
                "amount": Decimal("125.50"),
            },
            "MEMBER_JOINED": {"member_name": "Asha", "group_name": "Trip"},
            "SETTLEMENT_MADE": {
                "context_name": "Trip",
                "amount": Decimal("50.00"),
            },
            "UDHARI_ADDED": {
                "borrower_name": "Asha",
                "amount": Decimal("50.00"),
            },
            "BUDGET_EXCEEDED": {
                "guard_name": "monthly budget",
                "month": "2026-12",
                "overage": Decimal("5.00"),
            },
        }
        with patch(
            "services.meme_notifications.db.get_notification_tones",
            return_value={7: "CLEAN"},
        ), patch(
            "services.meme_notifications.db.create_notification_batch",
            return_value=1,
        ) as insert:
            for event_type, context in contexts.items():
                self.assertEqual(
                    create_event_notifications(
                        event_type, [{"user_id": 7, "context": context}]
                    ),
                    1,
                )
            create_event_notifications(
                "SPLIT_EDITED",
                [{"user_id": 7, "context": contexts["SPLIT_EDITED"]}],
            )

        rows = [call.args[0][0] for call in insert.call_args_list]
        self.assertEqual(
            [row["event_type"] for row in rows],
            list(contexts) + ["SPLIT_EDITED"],
        )
        self.assertTrue(all(row["message"] for row in rows))
        self.assertNotEqual(rows[0]["message"], rows[-1]["message"])

    def test_notification_feed_and_unread_summary_are_cached(self):
        with self.app.app_context():
            notification = {
                "id": 5,
                "title": "New split",
                "message": "A share was added.",
                "is_read": 0,
            }
            data = {
                "summary": {"unread_count": 1, "tone": "CHEEKY"},
                "notifications": [notification],
            }
            with patch(
                "services.meme_notifications.db.get_notification_center_data",
                return_value=data,
            ) as load:
                first = get_notification_center(7, "all")
                second = get_notification_center(7, "all")

        self.assertEqual(first, second)
        self.assertEqual(load.call_count, 1)
        self.assertEqual(first["summary"]["unread_count"], 1)


if __name__ == "__main__":
    unittest.main()
