import unittest

from app import create_app


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class ProgressiveWebAppTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app(TestConfig).test_client()

    def test_manifest_and_icons_are_served(self):
        manifest_response = self.client.get("/static/manifest.json")
        self.assertEqual(manifest_response.status_code, 200)
        manifest = manifest_response.get_json()
        self.assertEqual(manifest["name"], "Hisab Kitab")
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            response = self.client.get(icon["src"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/png")
            response.close()
        manifest_response.close()

    def test_service_worker_has_root_scope_and_offline_page_is_session_free(self):
        worker_response = self.client.get("/sw.js")
        self.assertEqual(worker_response.status_code, 200)
        self.assertEqual(worker_response.headers["Service-Worker-Allowed"], "/")
        self.assertEqual(worker_response.mimetype, "text/javascript")
        worker_response.close()

        offline_response = self.client.get("/offline")
        self.assertEqual(offline_response.status_code, 200)
        self.assertIn(b"You're offline right now.", offline_response.data)
        self.assertNotIn(b"csrf_token", offline_response.data)
        offline_response.close()


if __name__ == "__main__":
    unittest.main()
