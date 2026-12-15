import unittest
from unittest.mock import patch

from flask import Flask

import db


class PoolConnection:
    def __init__(self):
        self.rollbacks = 0
        self.closes = 0

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closes += 1


class FixturePool:
    def __init__(self, **kwargs):
        self.options = kwargs
        self.connection = PoolConnection()
        self.checkouts = 0

    def get_connection(self):
        self.checkouts += 1
        return self.connection


class DatabaseConnectionPoolTests(unittest.TestCase):
    def test_connection_is_reused_and_returned_at_app_context_teardown(self):
        app = Flask(__name__)
        app.config.update(
            MYSQL_HOST="db.invalid",
            MYSQL_PORT=4000,
            MYSQL_USER="user",
            MYSQL_PASSWORD="password",
            MYSQL_DATABASE="hisab_kitab",
            MYSQL_POOL_SIZE=1,
            MYSQL_CONNECT_TIMEOUT=1,
        )
        db.init_db_app(app)

        with patch.object(db, "MySQLConnectionPool", FixturePool):
            with app.test_request_context("/"):
                first = db.get_db()
                second = db.get_db()
                self.assertIs(first, second)
                self.assertEqual(app.extensions["mysql_pool"].checkouts, 1)

        connection = app.extensions["mysql_pool"].connection
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.closes, 1)
        self.assertTrue(app.extensions["mysql_pool_semaphore"].acquire(blocking=False))
        app.extensions["mysql_pool_semaphore"].release()


if __name__ == "__main__":
    unittest.main()
