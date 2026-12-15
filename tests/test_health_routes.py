import unittest
from unittest.mock import patch

import mysql.connector

from app import create_app


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class HealthRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app(TestConfig).test_client()

    def test_health_is_public_for_get_and_head(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})
        response.close()

        response = self.client.head("/healthz")
        self.assertEqual(response.status_code, 200)
        response.close()

    @patch("routes.health.get_db")
    def test_database_probe_returns_healthy(self, get_db):
        response = self.client.get("/healthz?db=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})
        get_db.assert_called_once_with()
        response.close()

    @patch("routes.health.get_db")
    def test_database_probe_returns_degraded_on_database_error(self, get_db):
        get_db.side_effect = mysql.connector.Error("database unavailable")

        response = self.client.get("/healthz?db=1")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {"status": "degraded"})
        response.close()


if __name__ == "__main__":
    unittest.main()
