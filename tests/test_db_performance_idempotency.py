import threading
import unittest
from decimal import Decimal
from unittest.mock import patch

import mysql.connector
from flask import Flask

import db
from services.settlements import build_group_page_settlement_summary


class FixtureCursor:
    def __init__(self, rows_by_query):
        self.rows_by_query = rows_by_query
        self.query_index = -1
        self.rows = []
        self.lastrowid = None

    def execute(self, query, params=None):
        self.last_query = query
        self.last_params = params
        self.query_index += 1
        self.rows = self.rows_by_query[self.query_index]

    def fetchall(self):
        return list(self.rows)

    def close(self):
        pass


class FixtureConnection:
    def __init__(self, rows_by_query):
        self.cursor_instance = FixtureCursor(rows_by_query)

    def cursor(self, dictionary=False, **kwargs):
        self.cursor_options = {"dictionary": dictionary, **kwargs}
        return self.cursor_instance

    def rollback(self):
        pass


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


class SharedCreationStore:
    def __init__(self, barrier):
        self.lock = threading.Lock()
        self.barrier = barrier
        self.groups = []
        self.members = []


class CreationCursor:
    def __init__(self, store):
        self.store = store
        self.rows = []
        self.lastrowid = None

    def execute(self, query, params=None):
        normalized_query = " ".join(query.split())
        if normalized_query.startswith("SELECT id, name, invite_code"):
            creator_id, token = params
            with self.store.lock:
                self.rows = [
                    group.copy()
                    for group in self.store.groups
                    if group["created_by"] == creator_id
                    and group["submission_token"] == token
                ]
            if not self.rows:
                self.store.barrier.wait(timeout=5)
        elif normalized_query.startswith("INSERT INTO expense_groups"):
            name, invite_code, creator_id, token = params
            with self.store.lock:
                if any(
                    group["created_by"] == creator_id
                    and group["submission_token"] == token
                    for group in self.store.groups
                ):
                    raise mysql.connector.IntegrityError(
                        "Duplicate creation token", errno=1062
                    )
                self.lastrowid = len(self.store.groups) + 1
                self.store.groups.append(
                    {
                        "id": self.lastrowid,
                        "name": name,
                        "invite_code": invite_code,
                        "created_by": creator_id,
                        "submission_token": token,
                    }
                )
                self.rows = []
        elif normalized_query.startswith("INSERT INTO group_members"):
            with self.store.lock:
                self.store.members.append(params)
            self.rows = []
        else:
            raise AssertionError("Unexpected query: {}".format(normalized_query))

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


class CreationConnection:
    def __init__(self, store):
        self.cursor_instance = CreationCursor(store)

    def cursor(self, dictionary=False, **kwargs):
        self.cursor_options = {"dictionary": dictionary, **kwargs}
        return self.cursor_instance

    def commit(self):
        pass

    def rollback(self):
        pass


class DatabasePerformanceAndIdempotencyTests(unittest.TestCase):
    def test_db_connection_is_reused_and_returned_at_app_context_teardown(self):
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

    def test_home_group_overview_uses_two_batched_queries(self):
        groups = [
            {
                "id": 7,
                "name": "Weekend",
                "invite_code": "HK-ABCD2345",
                "created_by": 1,
                "created_at": None,
                "member_count": 2,
                "split_count": 1,
            }
        ]
        ledger = [
            {
                "group_id": 7,
                "user_id": 1,
                "amount": Decimal("90.00"),
                "full_name": "Asha",
            },
            {
                "group_id": 7,
                "user_id": 1,
                "amount": Decimal("-30.00"),
                "full_name": "Asha",
            },
            {
                "group_id": 7,
                "user_id": 2,
                "amount": Decimal("-60.00"),
                "full_name": "Bilal",
            },
        ]
        connection = FixtureConnection([groups, ledger])
        with patch.object(db, "get_connection", return_value=connection):
            overview = db.get_user_group_overview(1)

        self.assertEqual(connection.cursor_instance.query_index + 1, 2)
        self.assertEqual(overview["groups"][0]["user_net_balance"], Decimal("60.00"))
        self.assertTrue(overview["groups"][0]["is_unsettled"])
        self.assertEqual(overview["total_receive"], Decimal("60.00"))
        self.assertEqual(
            overview["group_vasooli_items"],
            [
                {
                    "group_id": 7,
                    "group_name": "Weekend",
                    "borrower_id": 2,
                    "borrower_name": "Bilal",
                    "amount": Decimal("60.00"),
                }
            ],
        )

    def test_group_page_uses_three_queries_and_batches_feed_data(self):
        group_rows = [
            {
                "group_id": 7,
                "name": "Weekend",
                "invite_code": "HK-ABCD2345",
                "created_by": 1,
                "created_at": None,
                "creator_name": "Asha",
                "member_id": 1,
                "member_name": "Asha",
                "member_username": "asha",
                "joined_at": None,
            },
            {
                "group_id": 7,
                "name": "Weekend",
                "invite_code": "HK-ABCD2345",
                "created_by": 1,
                "created_at": None,
                "creator_name": "Asha",
                "member_id": 2,
                "member_name": "Bilal",
                "member_username": "bilal",
                "joined_at": None,
            },
        ]
        split_rows = [
            {
                "id": 11,
                "title": "Dinner",
                "total_amount": Decimal("120.00"),
                "split_type": "equal",
                "created_at": None,
                "created_by": 1,
                "creator_name": "Asha",
                "share_user_id": 1,
                "share_amount": Decimal("60.00"),
                "share_user_name": "Asha",
            },
            {
                "id": 11,
                "title": "Dinner",
                "total_amount": Decimal("120.00"),
                "split_type": "equal",
                "created_at": None,
                "created_by": 1,
                "creator_name": "Asha",
                "share_user_id": 2,
                "share_amount": Decimal("60.00"),
                "share_user_name": "Bilal",
            },
        ]
        connection = FixtureConnection([group_rows, split_rows, []])
        with patch.object(db, "get_connection", return_value=connection):
            page_data = db.get_group_page_data(7, 1)

        self.assertEqual(connection.cursor_instance.query_index + 1, 3)
        self.assertEqual(len(page_data["members"]), 2)
        self.assertEqual(len(page_data["splits"]), 1)
        self.assertEqual(len(page_data["splits"][0]["shares"]), 2)

    def test_group_page_settlement_summary_computes_balances_in_memory(self):
        page_data = {
            "members": [
                {"id": 1, "full_name": "Asha"},
                {"id": 2, "full_name": "Bilal"},
                {"id": 3, "full_name": "Chirag"},
            ],
            "splits": [
                {
                    "created_by": 1,
                    "creator_name": "Asha",
                    "total_amount": Decimal("90.00"),
                    "shares": [
                        {"user_id": 1, "full_name": "Asha", "share_amount": Decimal("30.00")},
                        {"user_id": 2, "full_name": "Bilal", "share_amount": Decimal("30.00")},
                        {"user_id": 3, "full_name": "Chirag", "share_amount": Decimal("30.00")},
                    ],
                }
            ],
            "settlements": [
                {
                    "payer_id": 2,
                    "payee_id": 1,
                    "payer_name": "Bilal",
                    "payee_name": "Asha",
                    "amount": Decimal("10.00"),
                }
            ],
        }

        summary = build_group_page_settlement_summary(page_data, 2)

        self.assertEqual(summary["total_spend"], Decimal("90.00"))
        self.assertEqual(summary["members"][0]["total_paid"], Decimal("90.00"))
        self.assertEqual(summary["you_pay"][0]["amount"], Decimal("20.00"))
        self.assertEqual(summary["you_pay"][0]["payee_name"], "Asha")

    def test_concurrent_group_creation_with_same_token_creates_once(self):
        store = SharedCreationStore(threading.Barrier(2))
        results = []
        failures = []

        def create():
            try:
                results.append(db.create_group("Weekend", 3, "shared-token"))
            except Exception as error:
                failures.append(error)

        threads = [threading.Thread(target=create) for _ in range(2)]
        with patch.object(
            db, "get_connection", side_effect=lambda: CreationConnection(store)
        ):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(failures, [])
        self.assertEqual(len(store.groups), 1)
        self.assertEqual(len(store.members), 1)
        self.assertEqual(sum(result["already_created"] for result in results), 1)


if __name__ == "__main__":
    unittest.main()
