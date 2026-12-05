import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo


def proxy_settings(address: str) -> dict | None:
    if not address.strip():
        return None
    try:
        url = urlsplit(address.strip())
        host, port = url.hostname, url.port
    except ValueError:
        raise ValueError("TG_PROXY 格式无效") from None
    if (
        url.scheme not in {"http", "socks5"}
        or not host or any(c.isspace() for c in host)
        or not port or url.path not in {"", "/"} or url.query or url.fragment
    ):
        raise ValueError("TG_PROXY 需要填写 HTTP 或 SOCKS5 的地址和端口")
    return {
        "proxy_type": url.scheme,
        "addr": host,
        "port": port,
        "rdns": True,
        "username": unquote(url.username) if url.username is not None else None,
        "password": unquote(url.password) if url.password is not None else None,
    }


@dataclass(frozen=True)
class Settings:
    token: str
    api_id: int
    api_hash: str
    data_dir: Path
    timezone: ZoneInfo
    proxy: dict | None = None
    wecom_webhook: str = ""
    concurrency: int = 4
    harvest_url: str = ""
    harvest_username: str = ""
    harvest_password: str = ""

    @classmethod
    def from_env(cls):
        token = os.getenv("TG_SERVICE_TOKEN", "")
        api_id = int(os.getenv("TG_API_ID", "0"))
        api_hash = os.getenv("TG_API_HASH", "")
        webhook = os.getenv("TG_WECOM_WEBHOOK", "").strip()
        harvest_url = os.getenv("TG_HARVEST_URL", "").strip().rstrip("/")
        harvest_username = os.getenv("TG_HARVEST_USERNAME", "").strip()
        harvest_password = os.getenv("TG_HARVEST_PASSWORD", "")
        if len(token) < 32 or token == "replace-with-a-random-service-token":
            raise ValueError("请在 .env 中配置至少 32 个字符的随机 TG_SERVICE_TOKEN")
        if api_id <= 0 or len(api_hash) != 32 or any(c not in "0123456789abcdefABCDEF" for c in api_hash):
            raise ValueError("请在 .env 中配置 Telegram API ID 和 API Hash")
        if webhook:
            url = urlsplit(webhook)
            if url.scheme != "https" or url.netloc != "qyapi.weixin.qq.com" or url.path != "/cgi-bin/webhook/send":
                raise ValueError("TG_WECOM_WEBHOOK 需要填写企业微信机器人 HTTPS 地址")
        if harvest_url:
            url = urlsplit(harvest_url)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError("TG_HARVEST_URL 需要填写 Harvest 服务地址")
            if not harvest_username or not harvest_password:
                raise ValueError("使用 Harvest 企业微信通知时需要设置 TG_HARVEST_USERNAME 和 TG_HARVEST_PASSWORD")
        concurrency = int(os.getenv("TG_WORKERS", "4"))
        if not 1 <= concurrency <= 12:
            raise ValueError("TG_WORKERS 的范围为 1–12")
        return cls(
            token, api_id, api_hash, Path(os.getenv("TG_DATA_DIR", "./data")),
            ZoneInfo(os.getenv("TG_TIMEZONE", "Asia/Shanghai")), proxy_settings(os.getenv("TG_PROXY", "")),
            webhook, concurrency, harvest_url, harvest_username, harvest_password,
        )
