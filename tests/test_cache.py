import unittest
from unittest.mock import patch

from services.cache import (
    clear_all_cache,
    get_cache,
    get_cache_version,
    invalidate_udhari_cache,
    invalidate_personal_expense_cache,
    set_cache,
)


class CacheTests(unittest.TestCase):
    def setUp(self):
        clear_all_cache()

    def test_cache_returns_independent_values_and_expires_after_ttl(self):
        value = {"items": [{"id": 3}]}
        with patch("services.cache.time.monotonic", return_value=10):
            set_cache("udhari_summary:7", value, ttl=4)
        value["items"][0]["id"] = 99

        with patch("services.cache.time.monotonic", return_value=13):
            cached = get_cache("udhari_summary:7")
        self.assertEqual(cached["items"][0]["id"], 3)

        with patch("services.cache.time.monotonic", return_value=14):
            self.assertIsNone(get_cache("udhari_summary:7"))

    def test_invalidation_prevents_inflight_stale_read_from_being_cached(self):
        key = "udhari_summary:7"
        version_before_read = get_cache_version(key)

        invalidate_udhari_cache(7)

        self.assertFalse(
            set_cache(
                key,
                {"summary": "stale"},
                expected_version=version_before_read,
            )
        )
        self.assertIsNone(get_cache(key))

    def test_personal_expense_invalidation_can_target_a_month_or_all_months(self):
        december = "personal_expense_summary:7:2026-12"
        december_page = "personal_expense_page:7:2026-12:2:20"
        january = "personal_expense_summary:7:2027-01"
        other_user = "personal_expense_summary:8:2026-12"
        for key in (december, december_page, january, other_user):
            set_cache(key, {"key": key})
        january_version = get_cache_version(january)

        invalidate_personal_expense_cache(7, "2026-12")
        self.assertIsNone(get_cache(december))
        self.assertIsNone(get_cache(december_page))
        self.assertIsNotNone(get_cache(january))
        self.assertIsNotNone(get_cache(other_user))
        self.assertEqual(get_cache_version(january), january_version)

        invalidate_personal_expense_cache(7)
        self.assertIsNone(get_cache(january))
        self.assertIsNotNone(get_cache(other_user))

    def test_udhari_invalidation_clears_all_user_dashboard_keys(self):
        user_keys = (
            "udhari_summary:7",
            "udhari_entries:7:OPEN:2:20",
            "udhari_settlements:7:2:20",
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
            set_cache("udhari_summary:7", {}, ttl=0)


if __name__ == "__main__":
    unittest.main()
