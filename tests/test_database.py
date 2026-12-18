import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database import DBManager


class DatabaseRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        home = patch("database.Path.home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)

    def test_local_sqlite_still_works(self):
        db = DBManager()
        self.addCleanup(db.close)
        db.add_user(1, "local")
        db.update_settings(1, page=12, is_setup=True, send_time="08:00")
        self.assertEqual(db.get_user(1)["current_page"], 12)
        self.assertEqual(db.count_active_users(), 1)
        self.assertFalse(db.uses_turso)

    def configure_sdk(self):
        target = self.root / "sdk.db"
        os.environ.update(DATABASE_URL=f"file:{target}", DATABASE_AUTH_TOKEN="test-only")
        return target

    def test_real_sdk_inside_running_event_loop_and_persistence(self):
        self.configure_sdk()

        async def run():
            db = DBManager()
            try:
                self.assertTrue(db.uses_turso)
                db.add_user(12, "reader")
                db.update_settings(12, page=37, goal=3, is_setup=True,
                                   send_time="08:00", completed_khatmas=2)
                due = db.get_users_due("08:00", "08:01", "2026-12-18")
                self.assertEqual([u["user_id"] for u in due], [12])
                db.update_settings(12, last_sent_date="2026-12-18")
                self.assertEqual(db.get_users_due("08:00", "08:01", "2026-12-18"), [])
                db.add_group_member(-100, 12, "reader")
                self.assertEqual(db.get_group_members(-100)[0]["user_id"], 12)
                self.assertEqual(json.loads(db.export_json())[0]["current_page"], 37)
            finally:
                db.close()
            reopened = DBManager()
            try:
                self.assertEqual(reopened.get_user(12)["completed_khatmas"], 2)
                self.assertEqual(reopened.get_user(12)["current_page"], 37)
            finally:
                reopened.close()
            self.assertFalse((self.root / "QuranBotData" / "quran_bot.db").exists())

        asyncio.run(run())

    def test_existing_sdk_database_migration_preserves_rows(self):
        target = self.configure_sdk()
        with sqlite3.connect(target) as conn:
            conn.execute("""CREATE TABLE users (
                user_id INTEGER PRIMARY KEY, username TEXT, daily_goal INTEGER,
                current_page INTEGER, send_time TEXT, is_active INTEGER,
                last_sent_date TEXT
            )""")
            conn.execute("INSERT INTO users VALUES (8, 'existing', 2, 123, '08:00', 1, NULL)")
        db = DBManager()
        self.addCleanup(db.close)
        user = db.get_user(8)
        self.assertEqual(user["current_page"], 123)
        self.assertEqual(user["completed_khatmas"], 0)

    def test_connection_failure_never_creates_local_sqlite(self):
        self.configure_sdk()
        with patch("libsql_client.create_client_sync", side_effect=RuntimeError("test failure")):
            with self.assertRaisesRegex(RuntimeError, "Turso initialization failed"):
                DBManager()
        self.assertFalse((self.root / "QuranBotData" / "quran_bot.db").exists())

    def test_incomplete_credentials_fail(self):
        os.environ["DATABASE_URL"] = "libsql://unused.invalid"
        with self.assertRaisesRegex(RuntimeError, "Both DATABASE_URL"):
            DBManager()

    def test_missing_render_configuration_fails(self):
        os.environ["RENDER"] = "true"
        with self.assertRaisesRegex(RuntimeError, "required on Render"):
            DBManager()


if __name__ == "__main__":
    unittest.main()
