import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .models import BotInput, TELEGRAM_QUIZ_TIMEOUT, TELEGRAM_REPLY_TIMEOUT


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode = WAL;
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS bots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                config TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bot_id INTEGER REFERENCES bots(id) ON DELETE SET NULL,
                username TEXT NOT NULL,
                config TEXT NOT NULL,
                trigger TEXT NOT NULL,
                day TEXT NOT NULL,
                outcome_day TEXT,
                state TEXT NOT NULL,
                outbound INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                result TEXT NOT NULL DEFAULT '{}'
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_job
                ON jobs(bot_id) WHERE state IN ('queued', 'running');
            CREATE UNIQUE INDEX IF NOT EXISTS one_scheduled_job_per_day
                ON jobs(bot_id, day) WHERE trigger = 'scheduled';
            CREATE INDEX IF NOT EXISTS jobs_bot_history ON jobs(bot_id, id DESC);
            CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(state, id);
        """)
        with self.db:
            self.db.execute(
                "UPDATE jobs SET state='queued', started_at=NULL WHERE state='running' AND outbound=0"
            )
            self.db.execute(
                "UPDATE jobs SET state='uncertain', finished_at=?, result=? WHERE state='running'",
                (timestamp(), json.dumps({"message": "服务重启，Telegram 可能已收到命令，请核对回复"})),
            )

    @staticmethod
    def bot(row: sqlite3.Row) -> dict:
        return {"id": row["id"], **json.loads(row["config"])}

    def list_bots(self) -> list[dict]:
        return [self.bot(row) for row in self.db.execute("SELECT * FROM bots ORDER BY id")]

    def get_bot(self, bot_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM bots WHERE id=?", (bot_id,)).fetchone()
        return self.bot(row) if row else None

    def save_bot(self, config: BotInput, bot_id: int | None = None) -> dict | None:
        with self.db:
            if bot_id is None:
                cursor = self.db.execute(
                    "INSERT INTO bots(username,config) VALUES (?,?)", (config.username, config.model_dump_json())
                )
                bot_id = cursor.lastrowid
            else:
                self.db.execute(
                    "UPDATE bots SET username=?, config=? WHERE id=?",
                    (config.username, config.model_dump_json(), bot_id),
                )
        return self.get_bot(bot_id)

    def import_bots(self, configs: list[BotInput]) -> dict:
        count = 0
        with self.db:
            for config in configs:
                cursor = self.db.execute(
                    "INSERT INTO bots(username,config) VALUES (?,?) ON CONFLICT(username) DO NOTHING",
                    (config.username, config.model_dump_json()),
                )
                count += cursor.rowcount
        return {"imported": count, "skipped": len(configs) - count}

    def has_active_job(self, bot_id: int) -> bool:
        return self.db.execute(
            "SELECT 1 FROM jobs WHERE bot_id=? AND state IN ('queued','running')", (bot_id,)
        ).fetchone() is not None

    def delete_bot(self, bot_id: int) -> bool:
        with self.db:
            cursor = self.db.execute("DELETE FROM bots WHERE id=?", (bot_id,))
        return cursor.rowcount > 0

    def enqueue(self, bot: dict, trigger: str, day: str, allow_uncertain: bool = False) -> int | None:
        with self.db:
            active = self.db.execute(
                "SELECT id FROM jobs WHERE bot_id=? AND state IN ('queued','running')", (bot["id"],)
            ).fetchone()
            if active:
                return active["id"] if trigger == "manual" else None
            last = self.db.execute(
                "SELECT state, result FROM jobs WHERE bot_id=? AND (day=? OR outcome_day=?)"
                " AND state IN ('success','uncertain') ORDER BY id DESC LIMIT 1",
                (bot["id"], day, day),
            ).fetchone()
            if trigger == "scheduled" and last:
                return None
            if trigger == "manual" and last and last["state"] == "uncertain" and not allow_uncertain:
                message = json.loads(last["result"]).get("message")
                # Existing jobs record timeout reasons in the result message.
                if message not in (TELEGRAM_REPLY_TIMEOUT, TELEGRAM_QUIZ_TIMEOUT):
                    return None
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO jobs(bot_id,username,config,trigger,day,state,created_at)"
                " VALUES (?,?,?,?,?,'queued',?)",
                (bot["id"], bot["username"], json.dumps(bot, ensure_ascii=False), trigger, day, timestamp()),
            )
            return cursor.lastrowid if cursor.rowcount else None

    def pending_jobs(self, limit: int) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT ?", (limit,)
        )]

    def start(self, job_id: int) -> bool:
        with self.db:
            cursor = self.db.execute(
                "UPDATE jobs SET state='running', started_at=? WHERE id=? AND state='queued'",
                (timestamp(), job_id),
            )
        return cursor.rowcount > 0

    def mark_outbound(self, job_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE jobs SET outbound=1 WHERE id=?", (job_id,))

    def finish(self, job_id: int, state: str, result: dict, outcome_day: str | None = None):
        with self.db:
            self.db.execute(
                "UPDATE jobs SET state=?, finished_at=?, result=?, outcome_day=? WHERE id=?",
                (state, timestamp(), json.dumps(result, ensure_ascii=False), outcome_day, job_id),
            )

    def set_notification_result(self, job_id: int, result: dict):
        with self.db:
            self.db.execute("UPDATE jobs SET result=? WHERE id=?", (json.dumps(result, ensure_ascii=False), job_id))

    @staticmethod
    def job(row: sqlite3.Row) -> dict:
        value = dict(row)
        value.pop("config")
        value.pop("outbound")
        value["result"] = json.loads(value["result"])
        return value

    def get_job(self, job_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self.job(row) if row else None

    def history(self, bot_id: int | None, before: int | None, limit: int) -> list[dict]:
        return [self.job(row) for row in self.db.execute(
            "SELECT * FROM jobs WHERE (? IS NULL OR bot_id=?) AND (? IS NULL OR id<?) ORDER BY id DESC LIMIT ?",
            (bot_id, bot_id, before, before, limit),
        )]
