import re
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

TELEGRAM_REPLY_TIMEOUT = "命令可能已发送，等待 Telegram 回复超时"
TELEGRAM_QUIZ_TIMEOUT = "答题结果待确认，请在 Telegram 中核对"

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class BotInput(BaseModel):
    name: str = Field(default="", max_length=100)
    username: str
    commands: list[ShortText] = Field(default_factory=lambda: ["/checkin"], min_length=1, max_length=8)
    enabled: bool = True
    schedule: str | None = None
    weekdays: list[int] = Field(default_factory=lambda: list(range(1, 8)), min_length=1, max_length=7)
    success_keywords: list[ShortText] = Field(default_factory=list, max_length=20)
    failure_keywords: list[ShortText] = Field(default_factory=list, max_length=20)
    press_panel: bool = True
    panel_keywords: list[ShortText] = Field(default_factory=lambda: ["签到"], max_length=20)
    timeout_seconds: int = Field(default=30, ge=5, le=120)
    retry_count: int = Field(default=1, ge=0, le=3)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        value = re.sub(r"^(?:https?://)?(?:t\.me|telegram\.me)/", "", value.strip(), flags=re.I)
        value = value.lstrip("@").removesuffix("/").lower()
        if not re.fullmatch(r"[a-z0-9_]{3,32}", value):
            raise ValueError("请填写 Telegram Bot 用户名")
        return value

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.schedule and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.schedule):
            raise ValueError("请使用 HH:mm 格式填写执行时间")
        if any(not 1 <= day <= 7 for day in self.weekdays):
            raise ValueError("星期范围为 1（周一）到 7（周日）")
        self.weekdays = sorted(set(self.weekdays))
        self.schedule = self.schedule or None
        return self


class LoginStart(BaseModel):
    phone: str = Field(pattern=r"^\+[1-9][0-9]{6,14}$")


class LoginCode(BaseModel):
    challenge: str = Field(min_length=1, max_length=100)
    code: str = Field(pattern=r"^[0-9]{3,10}$")


class LoginPassword(BaseModel):
    challenge: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=512, repr=False)
