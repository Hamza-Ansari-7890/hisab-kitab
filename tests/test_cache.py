import unittest
from unittest.mock import patch

from services.cache import (
    clear_all_cache,
    get_cache,
    get_cache_version,
    invalidate_group_cache,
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

        invalidate_group_cache(8)
        self.assertIsNone(get_cache("group_detail:8:7"))
        self.assertIsNone(get_cache("group_detail:8:10"))
        self.assertIsNotNone(get_cache("group_detail:9:7"))
        self.assertIsNotNone(get_cache("homepage_summary:7"))

        invalidate_user_cache(7)
        self.assertIsNone(get_cache("homepage_summary:7"))
        self.assertIsNone(get_cache("group_detail:9:7"))
        self.assertIsNotNone(get_cache("homepage_summary:10"))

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
