import unittest

from routes.auth import _registration_errors


class RegistrationPasswordValidationTests(unittest.TestCase):
    def registration_form(self, password):
        return {
            "full_name": "Ayesha Khan",
            "email": "ayesha@example.com",
            "phone": "+923001234567",
            "username": "ayesha",
            "password": password,
        }

    def test_password_length_boundaries_are_inclusive(self):
        self.assertNotIn(
            "password",
            _registration_errors(self.registration_form("Abcdef1x")),
        )
        self.assertNotIn(
            "password",
            _registration_errors(self.registration_form("A" + ("b" * 118) + "1")),
        )

    def test_password_length_outside_range_is_rejected(self):
        too_short = _registration_errors(self.registration_form("Abcde1x"))
        too_long = _registration_errors(self.registration_form("A" + ("b" * 119) + "1"))

        self.assertIn("password", too_short)
        self.assertIn("password", too_long)


if __name__ == "__main__":
    unittest.main()
