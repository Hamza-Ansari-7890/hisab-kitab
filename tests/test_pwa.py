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
        self.assertEqual(manifest_response.mimetype, "application/manifest+json")
        manifest = manifest_response.get_json()
        self.assertEqual(manifest["name"], "Hisab Kitab")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["scope"], "/")
        icon_paths = {icon["src"] for icon in manifest["icons"]}
        self.assertIn("/static/icons/icon-192x192.png", icon_paths)
        for icon in manifest["icons"]:
            response = self.client.get(icon["src"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/png")
            response.close()
        touch_icon = self.client.get("/static/icons/icon-180.png")
        self.assertEqual(touch_icon.status_code, 200)
        self.assertEqual(touch_icon.mimetype, "image/png")
        touch_icon.close()
        manifest_response.close()

    def test_service_worker_has_root_scope_and_offline_page_is_session_free(self):
        worker_response = self.client.get("/sw.js")
        self.assertEqual(worker_response.status_code, 200)
        self.assertEqual(worker_response.headers["Service-Worker-Allowed"], "/")
        self.assertEqual(worker_response.mimetype, "application/javascript")
        worker_source = worker_response.get_data(as_text=True)
        self.assertIn('if (request.method !== "GET") return;', worker_source)
        self.assertIn('request.mode === "navigate"', worker_source)
        self.assertIn('redirect: "error"', worker_source)
        self.assertIn("!response.redirected", worker_source)
        self.assertIn('self.addEventListener("push"', worker_source)
        self.assertIn('self.addEventListener("notificationclick"', worker_source)
        worker_response.close()

        offline_response = self.client.get("/offline")
        self.assertEqual(offline_response.status_code, 200)
        self.assertIn(b"You're offline right now.", offline_response.data)
        self.assertNotIn(b"csrf_token", offline_response.data)
        offline_response.close()

    def test_login_page_has_ios_install_metadata_and_public_guidance_asset(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('<link rel="manifest" href="/static/manifest.json">', page)
        self.assertIn('name="apple-mobile-web-app-title" content="Hisab Kitab"', page)
        self.assertIn('sizes="180x180" href="/static/icons/icon-180.png"', page)
        self.assertIn(
            'sizes="192x192" href="/static/icons/icon-192x192.png"', page
        )
        response.close()

        script = self.client.get("/static/js/pwa.js")
        self.assertEqual(script.status_code, 200)
        source = script.get_data(as_text=True)
        self.assertIn("window.localStorage.getItem", source)
        self.assertIn("window.localStorage.setItem", source)
        self.assertIn("Open this page in Safari", source)
        self.assertIn("Add to Home Screen", source)
        script.close()

    def test_device_push_script_is_public_and_old_inbox_route_is_removed(self):
        response = self.client.get("/static/js/push.js")
        self.assertEqual(response.status_code, 200)
        script = response.get_data(as_text=True)
        self.assertIn("/api/push/subscribe", script)
        self.assertIn("/api/push/unsubscribe", script)
        self.assertIn("Add to Home Screen", script)
        response.close()

        inbox = self.client.get("/notifications")
        self.assertEqual(inbox.status_code, 404)
        inbox.close()


if __name__ == "__main__":
    unittest.main()
