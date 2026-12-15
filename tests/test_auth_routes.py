import unittest
from unittest.mock import patch

from flask_login import UserMixin
from werkzeug.security import generate_password_hash

import app as app_module
from routes import auth as auth_routes


class TestConfig:
    SECRET_KEY = "test-secret"
    TESTING = True
    CACHE_TTL_SECONDS = 45


class TestUser(UserMixin):
    id = 7
    full_name = "Account Owner"
    password_hash = generate_password_hash("CorrectHorse1")


class AuthRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = app_module.create_app(TestConfig)
        self.client = self.app.test_client()

    def test_registration_is_removed_for_get_and_post(self):
        for method in (self.client.get, self.client.post):
            response = method("/register")
            self.assertEqual(response.status_code, 404)
            response.close()

        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertNotIn("Create your account", page)
        self.assertIn("Private sign-in for the account owner.", page)
        response.close()

    def test_group_and_split_routes_are_removed(self):
        for path in ("/groups", "/groups/1", "/groups/1/splits/1"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404)
            response.close()

        response = self.client.post("/groups/create")
        self.assertEqual(response.status_code, 404)
        response.close()

    def test_existing_user_can_sign_in(self):
        response = self.client.get("/login")
        response.close()
        with self.client.session_transaction() as session:
            csrf_token = session["_csrf_token"]

        with patch.object(
            auth_routes, "get_user_by_identifier", return_value=TestUser()
        ):
            response = self.client.post(
                "/login",
                data={
                    "csrf_token": csrf_token,
                    "identifier": "owner@example.com",
                    "password": "CorrectHorse1",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        response.close()
