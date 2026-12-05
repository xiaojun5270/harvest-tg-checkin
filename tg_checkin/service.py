import asyncio
import json
import logging
from datetime import datetime

import httpx
from telethon import errors

from .config import Settings
from .store import Store
from .telegram import Telegram, TelegramUnavailable

logger = logging.getLogger(__name__)


def due(bot: dict, now: datetime) -> bool:
    return bool(
        bot["enabled"] and bot["schedule"] and now.isoweekday() in bot["weekdays"]
        and now.strftime("%H:%M") >= bot["schedule"]
    )


class Service:
    def __init__(self, settings: Settings, store: Store, telegram: Telegram):
        self.settings = settings
        self.store = store
        self.telegram = telegram
        self.wake = asyncio.Event()
        self.workers: set[asyncio.Task] = set()

    def day(self) -> str:
        return datetime.now(self.settings.timezone).date().isoformat()

    async def run(self):
        try:
            while True:
                self.wake.clear()
                await self.dispatch()
                try:
                    await asyncio.wait_for(self.wake.wait(), 15)
                except TimeoutError:
                    pass
        finally:
            remaining = list(self.workers)
            for worker in remaining:
                worker.cancel()
            if remaining:
                await asyncio.gather(*remaining, return_exceptions=True)

    async def dispatch(self):
        if self.telegram.account is None and self.telegram.client.session.auth_key is not None:
            try:
                await self.telegram.status()
            except TelegramUnavailable:
                return
        if self.telegram.account is None:
            return
        now = datetime.now(self.settings.timezone)
        day = now.date().isoformat()
        for bot in self.store.list_bots():
            if due(bot, now):
                self.store.enqueue(bot, "scheduled", day)
        available = self.settings.concurrency - len(self.workers)
        for job in self.store.pending_jobs(available):
            worker = asyncio.create_task(self.execute(job), name=f"checkin-{job['id']}")
            self.workers.add(worker)
            worker.add_done_callback(self.worker_done)

    def worker_done(self, task: asyncio.Task):
        self.workers.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("签到任务出错，错误类型 %s", type(task.exception()).__name__)
        self.wake.set()

    async def execute(self, job: dict):
        job_id = job["id"]
        if not self.store.start(job_id):
            return
        if job["trigger"] == "scheduled" and job["day"] != self.day():
            self.store.finish(job_id, "skipped", {"message": "定时任务已过期"})
            return
        outbound = False

        def mark_outbound():
            nonlocal outbound
            if not outbound:
                self.store.mark_outbound(job_id)
                outbound = True

        try:
            state, result = await self.telegram.checkin(json.loads(job["config"]), mark_outbound)
        except asyncio.CancelledError:
            # Startup recovery distinguishes unsent jobs from possibly sent jobs.
            raise
        except errors.FloodWaitError as error:
            state = "uncertain" if outbound else "failed"
            result = {"message": f"Telegram 要求等待 {error.seconds} 秒"}
        except (OSError, TimeoutError, errors.RPCError, TelegramUnavailable) as error:
            state = "uncertain" if outbound else "failed"
            result = {"message": f"Telegram 操作失败（{type(error).__name__}）"}
        except Exception as error:
            logger.error("签到任务 %s 出错，错误类型 %s", job_id, type(error).__name__)
            state = "uncertain" if outbound else "failed"
            result = {"message": "签到任务执行异常"}
        self.store.finish(job_id, state, result, self.day())
        if state == "success" and self.settings.wecom_webhook:
            await self.notify_success(job, result)

    async def notify_success(self, job: dict, result: dict):
        lines = [f"TG Bot 签到成功 @{job['username']}"]
        lines += [reply["response"] for reply in result.get("replies", [])]
        try:
            async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
                response = await client.post(self.settings.wecom_webhook, json={
                    "msgtype": "text", "text": {"content": "\n".join(lines)[:600]},
                })
                response.raise_for_status()
                if response.json().get("errcode") != 0:
                    raise ValueError("wecom rejected notification")
            result["notification"] = "sent"
        except (httpx.HTTPError, ValueError, AttributeError):
            result["notification"] = "failed"
        self.store.set_notification_result(job["id"], result)
