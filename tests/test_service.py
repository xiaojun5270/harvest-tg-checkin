import asyncio
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from tg_checkin.app import create_app, ios_bot
from tg_checkin.config import Settings, proxy_settings
from tg_checkin.models import BotInput
from tg_checkin.service import due
from tg_checkin.store import Store
from tg_checkin.telegram import evaluate, run_commands


class StoreTests(unittest.TestCase):
    def test_restart_and_uncertain_deduplication(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            store = Store(path)
            bot = store.save_bot(BotInput(username="checkin_bot"))
            other = store.save_bot(BotInput(username="other_bot"))
            day = "2026-12-05"
            sent = store.enqueue(bot, "manual", day)
            unsent = store.enqueue(other, "scheduled", day)
            self.assertEqual(store.enqueue(bot, "manual", day), sent)
            self.assertTrue(store.start(sent))
            self.assertTrue(store.start(unsent))
            store.mark_outbound(sent)
            store.db.close()

            store = Store(path)
            try:
                self.assertEqual(store.get_job(sent)["state"], "uncertain")
                self.assertEqual(store.get_job(unsent)["state"], "queued")
                self.assertIsNone(store.enqueue(bot, "scheduled", day))
                self.assertIsNone(store.enqueue(bot, "manual", day))
                self.assertIsNotNone(store.enqueue(bot, "manual", day, allow_uncertain=True))
                store.finish(unsent, "success", {}, "2026-12-06")
                self.assertIsNone(store.enqueue(other, "scheduled", "2026-12-06"))
            finally:
                store.db.close()

    def test_migration_and_weekday(self):
        bot = ios_bot({
            "username": "https://t.me/ExampleBot", "command": " /start ",
            "additionalCommands": ["/checkin", "/start"],
            "scheduleEnabled": True, "scheduleMinute": 480, "weekdays": [1, 2],
        }).model_dump()
        self.assertEqual(bot["username"], "examplebot")
        self.assertEqual(bot["commands"], ["/start", "/checkin"])
        self.assertEqual(bot["weekdays"], [1, 7])
        self.assertFalse(due(bot, datetime(2026, 12, 6, 7, 59)))
        self.assertTrue(due(bot, datetime(2026, 12, 6, 8)))
        self.assertFalse(due(bot, datetime(2026, 12, 5, 8)))

    def test_proxy_format(self):
        proxy = proxy_settings("http://192.168.9.2:3040")
        self.assertEqual((proxy["proxy_type"], proxy["addr"], proxy["port"]), ("http", "192.168.9.2", 3040))
        self.assertEqual(proxy_settings("socks5://user:p%40ss@proxy:1080")["password"], "p@ss")
        self.assertIsNone(proxy_settings(""))
        with self.assertRaises(ValueError):
            proxy_settings("http://proxy:3040/route")


class FakeTelegram:
    def __init__(self, _settings):
        self.account = {"id": 1}
        self.client = SimpleNamespace(session=SimpleNamespace(auth_key=None), disconnect=self.disconnect)
        self.active = 0
        self.peak_active = 0

    async def disconnect(self):
        pass

    async def checkin(self, config, on_outbound):
        on_outbound()
        self.active += 1
        self.peak_active = max(self.active, self.peak_active)
        try:
            await asyncio.sleep(0.025)
            return "success", {"replies": [{"command": config["commands"][0], "response": "ok"}]}
        finally:
            self.active -= 1


class APITests(unittest.TestCase):
    def test_auth_and_queue(self):
        token = "test-token-for-local-integration-only"
        headers = {"Authorization": f"Bearer {token}"}
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(token, 1, "0" * 32, Path(directory), ZoneInfo("Asia/Shanghai"))
            with TestClient(create_app(settings, FakeTelegram)) as api:
                self.assertEqual(api.get("/health").status_code, 200)
                self.assertEqual(api.get("/api/v1/bots").status_code, 401)
                for username in ("checkin_bot", "other_bot"):
                    created = api.post("/api/v1/bots", headers=headers, json={"username": username})
                    self.assertEqual(created.status_code, 201, created.text)
                result = api.post("/api/v1/bots/run-all", headers=headers)
                self.assertEqual(result.status_code, 202, result.text)
                jobs = result.json()["jobs"]
                self.assertEqual(len(jobs), 2)
                for job in jobs:
                    for _ in range(100):
                        reply = api.get(f"/api/v1/jobs/{job['job_id']}", headers=headers).json()
                        if reply["state"] == "success":
                            break
                        time.sleep(0.01)
                    self.assertEqual(reply["state"], "success", reply)
                    self.assertNotIn("config", reply)
                self.assertEqual(api.app.state.service.telegram.peak_active, 2)
                invalid = api.post("/api/v1/telegram/login/password", headers=headers, json={
                    "challenge": "", "password": "must-not-be-returned",
                })
                self.assertEqual(invalid.status_code, 422)
                self.assertNotIn("must-not-be-returned", invalid.text)


class ReplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_ready_reply_and_multiple_commands(self):
        sent = []

        class Client:
            def add_event_handler(self, function, _event):
                self.handler = function

            def remove_event_handler(self, _function):
                self.handler = None

            async def send_message(self, _entity, command, **_options):
                sent.append(command)
                message_id = len(sent) * 2
                await self.handler(SimpleNamespace(message=SimpleNamespace(
                    id=message_id + 1, raw_text="签到奖励 +1", buttons=None,
                )))
                return SimpleNamespace(id=message_id)

        config = BotInput(username="checkin_bot", commands=["/start", "/checkin"]).model_dump()
        outbound = []
        state, result = await run_commands(Client(), object(), config, lambda: outbound.append(True))
        self.assertEqual(state, "success")
        self.assertEqual(sent, config["commands"])
        self.assertEqual(len(result["replies"]), 2)
        self.assertEqual(len(outbound), 2)
        self.assertEqual(evaluate("签到失败", config), "failed")


if __name__ == "__main__":
    unittest.main()
