import asyncio
import re
import secrets
from dataclasses import dataclass
from math import ceil
from time import monotonic
from unicodedata import normalize

from telethon import TelegramClient, errors, events, functions, types

from .config import Settings
from .models import TELEGRAM_QUIZ_TIMEOUT, TELEGRAM_REPLY_TIMEOUT


class TelegramUnavailable(Exception):
    pass


class LoginProblem(Exception):
    pass


class LoginRateLimit(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"请等待 {retry_after} 秒后再申请验证码")


def login_code_hint(code_type) -> str:
    hints = {
        types.auth.SentCodeTypeApp: "请在已经登录的 Telegram App 中打开「Telegram」官方会话查看验证码。",
        types.auth.SentCodeTypeSms: "请查看登录手机号收到的短信。",
        types.auth.SentCodeTypeEmailCode: "请查看 Telegram 登录邮箱收到的验证码。",
        types.auth.SentCodeTypeCall: "请接听 Telegram 拨打的电话获取验证码。",
        types.auth.SentCodeTypeMissedCall: "请查看 Telegram 来电记录，按官方客户端提示获取验证码。",
    }
    return hints.get(type(code_type), "请在 Telegram 官方客户端查看本次登录的验证提示。")


@dataclass
class LoginChallenge:
    id: str
    phone: str
    code_hash: str
    expires: float
    needs_password: bool = False


class Telegram:
    def __init__(self, settings: Settings):
        self.client = TelegramClient(
            str(settings.data_dir / "telegram"),
            settings.api_id,
            settings.api_hash,
            proxy=settings.proxy,
            timeout=12,
            connection_retries=1,
            request_retries=0,
            raise_last_call_error=True,
            flood_sleep_threshold=0,
        )
        self.lock = asyncio.Lock()
        self.challenge: LoginChallenge | None = None
        self.code_retry_at = 0.0
        self.account: dict | None = None
        self.active_peers: set[int] = set()
        self.discovered_bots: dict[int, types.User] = {}
        self.avatar_slots = asyncio.Semaphore(3)

    async def connect(self):
        if not self.client.is_connected():
            await asyncio.wait_for(self.client.connect(), 18)

    async def status(self) -> dict:
        async with self.lock:
            try:
                await self.connect()
                user = await asyncio.wait_for(self.client.get_me(), 10)
            except (OSError, TimeoutError, errors.RPCError) as error:
                raise TelegramUnavailable("暂时无法连接 Telegram，请检查容器网络和代理") from error
            if (self.account or {}).get("id") != (user.id if user else None):
                self.discovered_bots.clear()
            self.account = (
                {"id": user.id, "username": user.username, "first_name": user.first_name} if user else None
            )
            return {"authorized": self.account is not None, "account": self.account}

    async def login_start(self, phone: str) -> dict:
        async with self.lock:
            retry_after = ceil(self.code_retry_at - monotonic())
            if retry_after > 0:
                raise LoginRateLimit(retry_after)
            await self.connect()
            if self.account or await asyncio.wait_for(self.client.is_user_authorized(), 10):
                raise LoginProblem("已有 Telegram 会话")
            async with asyncio.timeout(20):
                try:
                    sent = await self.request_login_code(phone)
                except (errors.FloodWaitError, errors.FloodTestPhoneWaitError) as error:
                    retry_after = max(1, error.seconds)
                    self.code_retry_at = monotonic() + retry_after
                    raise LoginRateLimit(retry_after) from None
                if isinstance(sent, types.auth.SentCodeSuccess):
                    user = await self.client.get_me()
                    if user is None:
                        raise LoginProblem("Telegram 未返回登录账号，请重新申请验证码")
                    return self.finish_login(user)
            if isinstance(sent, types.auth.SentCodePaymentRequired):
                raise LoginProblem("Telegram 对此号码要求在官方客户端完成额外验证")
            if not isinstance(sent, types.auth.SentCode) or not sent.phone_code_hash:
                raise LoginProblem("Telegram 未创建验证码，请稍后再试")
            if isinstance(sent.type, types.auth.SentCodeTypeSetUpEmailRequired):
                raise LoginProblem("Telegram 要求先设置登录邮箱，请在官方客户端完成")
            self.challenge = LoginChallenge(secrets.token_urlsafe(24), phone, sent.phone_code_hash, monotonic() + 300)
            self.code_retry_at = monotonic() + 30
            return {
                "state": "code_required",
                "challenge": self.challenge.id,
                "retry_after": 30,
                "code_hint": login_code_hint(sent.type),
            }

    async def request_login_code(self, phone: str):
        number = phone.removeprefix("+")
        send = functions.auth.SendCodeRequest(number, self.client.api_id, self.client.api_hash, types.CodeSettings())
        challenge = self.challenge
        if challenge and challenge.phone == phone and not challenge.needs_password and challenge.expires > monotonic():
            try:
                resend = functions.auth.ResendCodeRequest(number, challenge.code_hash)
                return await self.send_auth_request(resend)
            except errors.PhoneCodeExpiredError:
                pass
        return await self.send_auth_request(send)

    async def send_auth_request(self, request):
        initial_dc = self.client.session.dc_id
        try:
            return await self.client(request)
        except (errors.PhoneMigrateError, errors.NetworkMigrateError, errors.UserMigrateError) as error:
            # Telethon already switched the session to the requested DC before raising.
            if error.new_dc == initial_dc or self.client.session.dc_id != error.new_dc:
                raise
            return await self.client(request)

    def check_challenge(self, identifier: str, password: bool) -> LoginChallenge:
        current = self.challenge
        if (
            current is None or current.expires <= monotonic()
            or not secrets.compare_digest(current.id.encode(), identifier.encode())
            or current.needs_password != password
        ):
            raise LoginProblem("登录验证已过期或步骤不匹配，请重新发送验证码")
        return current

    async def login_code(self, identifier: str, code: str) -> dict:
        async with self.lock:
            current = self.check_challenge(identifier, password=False)
            await self.connect()
            try:
                user = await asyncio.wait_for(self.client.sign_in(
                    phone=current.phone, code=code, phone_code_hash=current.code_hash
                ), 20)
            except errors.SessionPasswordNeededError:
                current.needs_password = True
                return {"state": "password_required", "challenge": current.id}
            return self.finish_login(user)

    async def login_password(self, identifier: str, password: str) -> dict:
        async with self.lock:
            self.check_challenge(identifier, password=True)
            await self.connect()
            user = await asyncio.wait_for(self.client.sign_in(password=password), 20)
            return self.finish_login(user)

    def finish_login(self, user) -> dict:
        self.discovered_bots.clear()
        self.account = {"id": user.id, "username": user.username, "first_name": user.first_name}
        self.challenge = None
        return {"state": "authorized", "account": self.account}

    async def require_client(self):
        async with self.lock:
            if self.account is None:
                raise TelegramUnavailable("请先授权 Telegram 账号")
            try:
                await self.connect()
            except (OSError, TimeoutError, errors.RPCError) as error:
                raise TelegramUnavailable("暂时无法连接 Telegram") from error
        return self.client

    async def discover(self) -> list[dict]:
        client = await self.require_client()
        account_id = self.account["id"]
        bots = []
        discovered = {}
        async with asyncio.timeout(30):
            async for dialog in client.iter_dialogs(limit=None, folder=None):
                user = dialog.entity
                if not isinstance(user, types.User) or not user.bot:
                    continue
                username = user.username or next(
                    (alias.username for alias in user.usernames or [] if alias.active),
                    None,
                )
                if username:
                    bot = {"username": username, "name": dialog.name or username, "peer_id": user.id}
                    if isinstance(user.photo, types.UserProfilePhoto):
                        bot["avatar_id"] = user.photo.photo_id
                        discovered[user.id] = user
                    bots.append(bot)
        if account_id != (self.account or {}).get("id"):
            raise TelegramUnavailable("Telegram 登录状态已变更，请重新识别 Bot")
        self.discovered_bots = discovered
        return bots

    async def discovered_avatar(self, peer_id: int, avatar_id: int) -> bytes | None:
        async with self.avatar_slots:
            user = self.discovered_bots.get(peer_id)
            if user is None or user.photo.photo_id != avatar_id:
                return None
            account_id = self.account["id"]
            client = await self.require_client()
            if account_id != (self.account or {}).get("id"):
                return None
            async with asyncio.timeout(12):
                photo = await client.download_profile_photo(user, file=bytes, download_big=False)
            return photo if account_id == (self.account or {}).get("id") else None

    async def avatar(self, username: str) -> bytes | None:
        async with self.avatar_slots:
            client = await self.require_client()
            async with asyncio.timeout(12):
                entity = await client.get_entity(username)
                if not isinstance(entity, types.User) or not entity.bot:
                    return None
                return await client.download_profile_photo(entity, file=bytes, download_big=False)

    async def checkin(self, bot: dict, on_outbound) -> tuple[str, dict]:
        client = await self.require_client()
        for attempt in range(bot["retry_count"] + 1):
            try:
                entity = await asyncio.wait_for(client.get_entity(bot["username"]), bot["timeout_seconds"])
                break
            except (OSError, TimeoutError):
                if attempt == bot["retry_count"]:
                    raise
        if not isinstance(entity, types.User) or not entity.bot:
            return "failed", {"message": "目标账号不是 Telegram Bot"}
        if entity.id in self.active_peers:
            return "failed", {"message": "这个 Telegram 会话已有签到任务"}
        self.active_peers.add(entity.id)
        try:
            return await run_commands(client, entity, bot, on_outbound)
        finally:
            self.active_peers.remove(entity.id)


def evaluate(text: str, bot: dict) -> str:
    value = text.casefold()
    failures = [*bot["failure_keywords"], "签到失败", "未能签到", "操作失败", "check-in failed"]
    if any(word.casefold() in value for word in failures):
        return "failed"
    successes = [
        *bot["success_keywords"], "签到成功", "已签到", "已经签到", "签到过", "今日已签",
        "签到完成", "打卡成功", "already checked in", "check-in successful",
    ]
    if any(word.casefold() in value for word in successes):
        return "success"
    return "unmatched"


ARITHMETIC_QUESTION = re.compile(
    r"^[ \t]*([+-]?[0-9]{1,9})[ \t]*([+\-×xX*÷/])[ \t]*([+-]?[0-9]{1,9})[ \t]*=[ \t]*\?[ \t]*$",
    re.MULTILINE,
)
ANSWER_PROMPTS = ("请选择正确答案", "请选择答案", "请回答以下问题")
CLICKABLE_BUTTONS = (types.KeyboardButton, types.KeyboardButtonCallback)


def find_quiz_answer(text: str, buttons) -> tuple[bool, object | None]:
    normalized = normalize("NFKC", text).replace("−", "-").replace("\r\n", "\n")
    equations = ARITHMETIC_QUESTION.findall(normalized)
    has_prompt = any(prompt in normalized for prompt in ANSWER_PROMPTS) or any(
        line.rstrip().endswith("签到验证") for line in normalized.splitlines()
    )
    if not equations and not has_prompt:
        return False, None
    if len(equations) != 1:
        return True, None
    left, operator, right = equations[0]
    left, right = int(left), int(right)
    if operator == "+":
        answer = left + right
    elif operator == "-":
        answer = left - right
    elif operator in "×xX*":
        answer = left * right
    elif right != 0 and left % right == 0:
        answer = left // right
    else:
        return True, None
    matches = []
    for row in buttons or ():
        for button in row:
            label = normalize("NFKC", button.text).replace("−", "-").strip()
            if isinstance(button.button, CLICKABLE_BUTTONS) and label == str(answer):
                matches.append(button)
    return True, matches[0] if len(matches) == 1 else None


async def run_commands(client, entity, bot: dict, on_outbound) -> tuple[str, dict]:
    inbox = asyncio.Queue(maxsize=32)
    replies = []
    timeout = bot["timeout_seconds"]

    async def receive(event):
        if inbox.full():
            inbox.get_nowait()
        inbox.put_nowait(event.message)

    async def receive_reply(after: int, edited_since=None):
        while True:
            message = await inbox.get()
            if message.id > after:
                return message
            if message.id == after and edited_since is not None and (
                message.edit_date != edited_since.edit_date
                or message.raw_text != edited_since.raw_text
                or message.reply_markup != edited_since.reply_markup
            ):
                return message

    def quiz_result(text: str) -> str:
        if any(word in text for word in ("回答错误", "答案错误", "答错", "答题超时", "题目已过期")):
            return "failed"
        if find_quiz_answer(text, None)[0]:
            return "unmatched"
        return evaluate(text, bot)

    async def click_button(button, reply, result):
        clicked = await button.click()
        if isinstance(button.button, types.KeyboardButton):
            reply = await receive_reply(clicked.id)
        else:
            notice = getattr(clicked, "message", None) or ""
            if result(notice) != "unmatched":
                return reply, notice
            reply = await receive_reply(reply.id, edited_since=reply)
        return reply, reply.raw_text or ""

    client.add_event_handler(receive, events.NewMessage(chats=entity, incoming=True))
    client.add_event_handler(receive, events.MessageEdited(chats=entity, incoming=True))
    try:
        for command in bot["commands"]:
            quiz_question = None
            try:
                async with asyncio.timeout(timeout):
                    on_outbound()
                    sent = await client.send_message(entity, command, parse_mode=None)
                    reply = await receive_reply(sent.id)
                text = reply.raw_text or ""
                state = evaluate(text, bot)
                is_quiz, answer = find_quiz_answer(text, reply.buttons)
                if bot["press_panel"] and not is_quiz and state == "unmatched" and reply.buttons:
                    words = bot["panel_keywords"] or ["签到"]
                    button = next((
                        button for row in reply.buttons for button in row
                        if isinstance(button.button, CLICKABLE_BUTTONS)
                        and any(word.casefold() in button.text.casefold() for word in words)
                    ), None)
                    if button is not None:
                        async with asyncio.timeout(timeout):
                            reply, text = await click_button(button, reply, lambda text: evaluate(text, bot))
                        state = evaluate(text, bot)
                        is_quiz, answer = find_quiz_answer(text, reply.buttons)
                if is_quiz:
                    quiz_question = text
                    if not bot["press_panel"] or answer is None:
                        replies.append({"command": command, "response": text, "state": "unmatched"})
                        return "uncertain", {"message": "请在 Telegram 中手动完成签到答题", "replies": replies}
                    async with asyncio.timeout(timeout):
                        reply, text = await click_button(answer, reply, quiz_result)
                        state = quiz_result(text)
                        while state == "unmatched":
                            reply = await receive_reply(reply.id, edited_since=reply)
                            text = reply.raw_text or ""
                            state = quiz_result(text)
                elif state == "unmatched" and text and not bot["success_keywords"] and not reply.buttons:
                    state = "success"
                replies.append({"command": command, "response": text, "state": state})
                if state != "success":
                    break
            except TimeoutError:
                if quiz_question is not None:
                    replies.append({"command": command, "response": quiz_question, "state": "unmatched"})
                    return "uncertain", {"message": TELEGRAM_QUIZ_TIMEOUT, "replies": replies}
                return "uncertain", {"message": TELEGRAM_REPLY_TIMEOUT, "replies": replies}
        return replies[-1]["state"], {"replies": replies}
    finally:
        client.remove_event_handler(receive)
