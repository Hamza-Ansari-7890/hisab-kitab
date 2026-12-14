import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from flask_login import UserMixin

import app as app_module
from routes import groups
from services.cache import (
    clear_all_cache,
    get_cache,
    invalidate_group_cache,
    invalidate_user_cache,
    set_cache,
)


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class TestUser(UserMixin):
    id = 7
    full_name = "Test User"


class GroupWriteCacheInvalidationTests(unittest.TestCase):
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

    def _prime_group_cache(self):
        for user_id in (7, 8):
            set_cache("homepage_summary:{}".format(user_id), {"groups": []})
            set_cache("udhari_summary:{}".format(user_id), {"open_count": 1})
            set_cache("vasooli_breakdown:{}".format(user_id), {"combined": 1})
            set_cache(
                "group_detail:8:{}".format(user_id),
                {"group": {"id": 8}},
            )

    def _post_and_assert_invalidation(self, path, form, database_function, result=None):
        self._prime_group_cache()
        with patch.object(app_module, "get_user_by_id", return_value=TestUser()):
            with patch.object(
                groups,
                "get_group_members",
                return_value=[
                    {"id": 7, "full_name": "Test User"},
                    {"id": 8, "full_name": "Amina"},
                ],
            ):
                with patch.object(
                    groups,
                    "get_group_for_member",
                    return_value={"id": 8, "name": "Weekend"},
                ):
                    with patch.object(groups, database_function, return_value=result):
                        with patch.object(
                            groups,
                            "_parse_split_form",
                            return_value=(
                                (
                                    "Dinner",
                                    Decimal("10.00"),
                                    [(7, Decimal("5.00")), (8, Decimal("5.00"))],
                                ),
                                [],
                            ),
                        ), patch.object(groups, "create_event_notifications"):
                            with self.client.session_transaction() as session:
                                if path == "/groups/create":
                                    session["group_create_tokens"] = ["form-token"]
                            response = self.client.post(
                                path,
                                data={"csrf_token": "csrf-value", **form},
                            )

        self.assertIn(response.status_code, (302, 303))
        for user_id in (7, 8):
            self.assertIsNone(
                get_cache("homepage_summary:{}".format(user_id)),
                "homepage cache for user {} survived {}".format(user_id, path),
            )
            self.assertIsNone(
                get_cache("udhari_summary:{}".format(user_id)),
                "Udhari summary for user {} survived {}".format(user_id, path),
            )
            self.assertIsNone(
                get_cache("vasooli_breakdown:{}".format(user_id)),
                "combined vasooli cache for user {} survived {}".format(user_id, path),
            )
            self.assertIsNone(
                get_cache("group_detail:8:{}".format(user_id)),
                "group detail cache for user {} survived {}".format(user_id, path),
            )
        response.close()

    def test_create_and_join_group_invalidate_member_caches(self):
        self._post_and_assert_invalidation(
            "/groups/create",
            {"name": "Weekend", "submission_token": "form-token"},
            "create_group",
            {
                "id": 8,
                "name": "Weekend",
                "invite_code": "HK-ABCDEFGH",
                "already_created": False,
            },
        )
        self._post_and_assert_invalidation(
            "/groups/join",
            {"invite_code": "HK-ABCDEFGH"},
            "join_group_by_code",
            {"id": 8, "name": "Weekend", "already_joined": False},
        )

    def test_split_create_edit_delete_settle_and_leave_invalidate_caches(self):
        cases = [
            (
                "/groups/8/splits/create",
                {"title": "Dinner", "amount": "10.00"},
                "create_group_split",
                12,
            ),
            (
                "/groups/8/splits/12/edit",
                {"title": "Dinner", "amount": "10.00"},
                "update_group_split",
                None,
            ),
            (
                "/groups/8/splits/12/delete",
                {},
                "delete_group_split",
                None,
            ),
            (
                "/groups/8/settle",
                {"payee_id": "8", "amount": "1.00"},
                "record_group_settlement",
                14,
            ),
            (
                "/groups/8/leave",
                {},
                "leave_group_if_settled",
                Decimal("0.00"),
            ),
        ]
        for path, form, database_function, result in cases:
            with self.subTest(path=path):
                self._post_and_assert_invalidation(
                    path, form, database_function, result
                )

    def test_group_join_and_split_create_emit_member_notifications(self):
        members = [
            {"id": 7, "full_name": "Test User"},
            {"id": 8, "full_name": "Amina"},
        ]
        with patch.object(app_module, "get_user_by_id", return_value=TestUser()):
            with patch.object(groups, "get_group_members", return_value=members):
                with patch.object(
                    groups,
                    "join_group_by_code",
                    return_value={
                        "id": 8,
                        "name": "Weekend",
                        "already_joined": False,
                    },
                ), patch.object(
                    groups, "create_event_notifications"
                ) as create_notifications:
                    response = self.client.post(
                        "/groups/join",
                        data={
                            "csrf_token": "csrf-value",
                            "invite_code": "HK-ABCDEFGH",
                        },
                    )
                    self.assertEqual(response.status_code, 302)
                    create_notifications.assert_called_once_with(
                        "MEMBER_JOINED",
                        [
                            {
                                "user_id": 8,
                                "context": {
                                    "member_name": "Test User",
                                    "group_name": "Weekend",
                                },
                            }
                        ],
                    )
                    response.close()

                with patch.object(
                    groups, "get_group_for_member", return_value={"id": 8, "name": "Weekend"}
                ), patch.object(
                    groups,
                    "_parse_split_form",
                    return_value=(
                        (
                            "Dinner",
                            Decimal("100.00"),
                            [(7, Decimal("50.00")), (8, Decimal("50.00"))],
                        ),
                        [],
                    ),
                ), patch.object(groups, "create_group_split"), patch.object(
                    groups, "get_group_members", return_value=members
                ), patch.object(
                    groups, "create_event_notifications"
                ) as create_notifications:
                    response = self.client.post(
                        "/groups/8/splits/create",
                        data={"csrf_token": "csrf-value"},
                    )
                    self.assertEqual(response.status_code, 302)
                    create_notifications.assert_called_once_with(
                        "SPLIT_CREATED",
                        [
                            {
                                "user_id": 8,
                                "context": {
                                    "actor_name": "Test User",
                                    "group_name": "Weekend",
                                    "split_title": "Dinner",
                                    "amount": Decimal("100.00"),
                                    "member_share": Decimal("50.00"),
                                },
                            }
                        ],
                    )
                    response.close()

    def test_homepage_summary_is_cached_until_user_invalidation(self):
        clear_all_cache()
        overview = {
            "groups": [],
            "total_pay": Decimal("0.00"),
            "total_receive": Decimal("0.00"),
        }
        with patch.object(app_module, "get_user_by_id", return_value=TestUser()):
            with patch.object(
                app_module, "get_user_group_overview", return_value=overview
            ) as load_overview:
                with patch.object(
                    app_module,
                    "get_udhari_dashboard",
                    return_value={
                        "breakdown": {
                            "combined_vasooli_total": Decimal("0.00"),
                            "group_vasooli_total": Decimal("0.00"),
                            "group_items": [],
                            "udhari_vasooli_total": Decimal("0.00"),
                            "udhari_items": [],
                        }
                    },
                ), patch.object(app_module, "ensure_monthly_vasooli_digest"):
                    self.client.get("/")
                    self.client.get("/")
                self.assertEqual(load_overview.call_count, 1)

                invalidate_user_cache(7)
                with patch.object(
                    app_module,
                    "get_udhari_dashboard",
                    return_value={
                        "breakdown": {
                            "combined_vasooli_total": Decimal("0.00"),
                            "group_vasooli_total": Decimal("0.00"),
                            "group_items": [],
                            "udhari_vasooli_total": Decimal("0.00"),
                            "udhari_items": [],
                        }
                    },
                ), patch.object(app_module, "ensure_monthly_vasooli_digest"):
                    self.client.get("/")
                self.assertEqual(load_overview.call_count, 2)

    def test_homepage_vasooli_card_uses_combined_groups_and_udhari_total(self):
        overview = {
            "groups": [],
            "total_pay": Decimal("0.00"),
            "total_receive": Decimal("40.00"),
        }
        dashboard = {
            "breakdown": {
                "group_vasooli_total": Decimal("40.00"),
                "group_items": [
                    {
                        "group_name": "Trip",
                        "borrower_name": "Bilal",
                        "amount": Decimal("40.00"),
                    }
                ],
                "udhari_vasooli_total": Decimal("70.00"),
                "udhari_items": [
                    {
                        "borrower_name": "Amina",
                        "description": "Books",
                        "given_on": date(2026, 12, 14),
                        "amount": Decimal("70.00"),
                    }
                ],
                "combined_vasooli_total": Decimal("110.00"),
            }
        }
        with patch.object(app_module, "get_user_by_id", return_value=TestUser()):
            with patch.object(
                app_module, "get_user_group_overview", return_value=overview
            ), patch.object(
                app_module, "get_udhari_dashboard", return_value=dashboard
            ), patch.object(
                app_module, "ensure_monthly_vasooli_digest"
            ):
                response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("₹110.00".encode(), response.data)
        self.assertIn(b"From Groups", response.data)
        self.assertIn(b"From Udhari", response.data)
        self.assertIn(b"Bilal owes", response.data)
        self.assertIn(b"Amina", response.data)
        response.close()

    def test_group_detail_is_cached_and_refetched_after_group_invalidation(self):
        page_data = {
            "group": {"id": 8, "name": "Weekend"},
            "members": [],
            "splits": [],
            "settlements": [],
        }
        with patch.object(app_module, "get_user_by_id", return_value=TestUser()):
            with patch.object(
                groups, "get_group_for_member", return_value={"id": 8}
            ):
                with patch.object(
                    groups, "get_group_page_data", return_value=page_data
                ) as load_page:
                    with patch.object(
                        groups, "build_group_page_settlement_summary", return_value={}
                    ):
                        with patch.object(groups, "render_template", return_value="ok"):
                            self.client.get("/groups/8")
                            self.client.get("/groups/8")
                            self.assertEqual(load_page.call_count, 1)

                            invalidate_group_cache(8)
                            self.client.get("/groups/8")
                            self.assertEqual(load_page.call_count, 2)


if __name__ == "__main__":
    unittest.main()
