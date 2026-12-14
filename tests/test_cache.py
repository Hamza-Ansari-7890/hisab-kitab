import unittest
from unittest.mock import patch

from services.cache import (
    clear_all_cache,
    get_cache,
    get_cache_version,
    invalidate_group_cache,
    invalidate_udhari_cache,
    invalidate_personal_expense_cache,
    invalidate_user_cache,
    set_cache,
)


class CacheTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()

    def test_cache_returns_independent_values_and_expires_after_ttl(self):
        value = {"groups": [{"id": 3}]}
        with patch("services.cache.time.monotonic", return_value=10):
            set_cache("homepage_summary:7", value, ttl=4)
        value["groups"][0]["id"] = 99

        with patch("services.cache.time.monotonic", return_value=13):
            cached = get_cache("homepage_summary:7")
        self.assertEqual(cached["groups"][0]["id"], 3)

        with patch("services.cache.time.monotonic", return_value=14):
            self.assertIsNone(get_cache("homepage_summary:7"))

    def test_group_and_user_invalidation_remove_related_entries(self):
        set_cache("group_detail:8:7", {"group": 8})
        set_cache("group_detail:9:7", {"group": 9})
        set_cache("group_detail:8:10", {"group": 8})
        set_cache("homepage_summary:7", {"groups": []})
        set_cache("homepage_summary:10", {"groups": []})
        set_cache("notification_summary:7", {"unread_count": 1})
        set_cache("notification_feed:7:all", [{"id": 3}])
        set_cache("notification_summary:10", {"unread_count": 2})

        invalidate_group_cache(8)
        self.assertIsNone(get_cache("group_detail:8:7"))
        self.assertIsNone(get_cache("group_detail:8:10"))
        self.assertIsNotNone(get_cache("group_detail:9:7"))
        self.assertIsNotNone(get_cache("homepage_summary:7"))

        invalidate_user_cache(7)
        self.assertIsNone(get_cache("homepage_summary:7"))
        self.assertIsNone(get_cache("notification_summary:7"))
        self.assertIsNone(get_cache("notification_feed:7:all"))
        self.assertIsNone(get_cache("group_detail:9:7"))
        self.assertIsNotNone(get_cache("homepage_summary:10"))
        self.assertIsNotNone(get_cache("notification_summary:10"))

    def test_invalidation_prevents_inflight_stale_read_from_being_cached(self):
        key = "group_detail:8:7"
        version_before_read = get_cache_version(key)

        invalidate_group_cache(8)

        self.assertFalse(
            set_cache(
                key,
                {"group": "stale"},
                expected_version=version_before_read,
            )
        )
        self.assertIsNone(get_cache(key))

    def test_personal_expense_invalidation_can_target_a_month_or_all_months(self):
        december = "personal_expense_summary:7:2026-12"
        december_log = "personal_expense_log:7:2026-12"
        january = "personal_expense_summary:7:2027-01"
        other_user = "personal_expense_summary:8:2026-12"
        for key in (december, december_log, january, other_user):
            set_cache(key, {"key": key})
        january_version = get_cache_version(january)

        invalidate_personal_expense_cache(7, "2026-12")
        self.assertIsNone(get_cache(december))
        self.assertIsNone(get_cache(december_log))
        self.assertIsNotNone(get_cache(january))
        self.assertIsNotNone(get_cache(other_user))
        self.assertEqual(get_cache_version(january), january_version)

        invalidate_personal_expense_cache(7)
        self.assertIsNone(get_cache(january))
        self.assertIsNotNone(get_cache(other_user))

    def test_udhari_invalidation_clears_user_dashboard_and_homepage_keys(self):
        user_keys = (
            "homepage_summary:7",
            "udhari_summary:7",
            "udhari_log:7",
            "vasooli_breakdown:7",
        )
        for key in user_keys:
            set_cache(key, {"user": 7})
        set_cache("udhari_summary:8", {"user": 8})

        invalidate_udhari_cache(7)

        for key in user_keys:
            self.assertIsNone(get_cache(key))
        self.assertIsNotNone(get_cache("udhari_summary:8"))

    def test_nonpositive_ttl_is_rejected(self):
        with self.assertRaises(ValueError):
            set_cache("homepage_summary:7", {}, ttl=0)

    def test_group_write_invalidation_clears_all_member_summaries(self):
        from routes import groups

        set_cache("homepage_summary:7", {"groups": []})
        set_cache("homepage_summary:10", {"groups": []})
        set_cache("homepage_summary:11", {"groups": []})
        set_cache("group_detail:8:7", {"group": 8})
        set_cache("group_detail:8:10", {"group": 8})

        with patch.object(
            groups, "get_group_members", return_value=[{"id": 7}, {"id": 10}]
        ):
            groups._invalidate_group_and_members(8, 11)

        for user_id in (7, 10, 11):
            self.assertIsNone(get_cache("homepage_summary:{}".format(user_id)))
        self.assertIsNone(get_cache("group_detail:8:7"))
        self.assertIsNone(get_cache("group_detail:8:10"))


if __name__ == "__main__":
    unittest.main()
