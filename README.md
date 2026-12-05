# Harvest TG 签到服务

独立的 Telegram Bot 签到服务。每个实例支持一个 Telegram 账号，可管理多个 Bot，执行定时或手动签到，并查看执行记录。

## 部署

1. 安装 Docker 和 Docker Compose，复制 `.env.example` 为 `.env`。
2. 填写 `TG_API_ID`、`TG_API_HASH` 和至少 32 个字符的随机 `TG_SERVICE_TOKEN`。[获取 Telegram 应用凭据](https://my.telegram.org/apps)
3. 按需设置 `TG_PROXY`（容器可访问的 HTTP CONNECT 或 SOCKS5 地址）、`TG_TIMEZONE`（默认 `Asia/Shanghai`）和 `TG_WECOM_WEBHOOK`。

公开镜像发布后，使用 `docker compose up -d` 启动。从源码部署时，先在 `.env` 中设置 `TG_CHECKIN_IMAGE=harvest-tg-checkin:local`，然后执行下列命令。

```sh
docker build -t harvest-tg-checkin:local .
docker compose up -d --pull never
```

## 授权与使用

打开 `http://127.0.0.1:8787/docs`，点击 **Authorize** 并输入 `TG_SERVICE_TOKEN`。依次调用 `/api/v1/telegram/login/start` 和 `/api/v1/telegram/login/code`，按需完成 `/api/v1/telegram/login/password`。

授权后可在 `/docs` 中添加 Bot、导入 iOS Bot 配置、发起签到和查询记录。`/health` 用于检查服务运行状态。

## 数据与外网访问

Telegram 会话和签到数据保存在 `tg_checkin_data` 卷。升级时沿用原卷，迁移时停服后备份并恢复该卷。

外网访问可用 Lucky 配置 HTTPS 反向代理，目标为 Lucky 能访问的服务地址及 `8787` 端口。默认仅监听宿主机 `127.0.0.1`，可通过 `TG_BIND_HOST` 调整。

## 维护

推送 `v*` 版本标签后，GitHub Actions 会运行测试并将 `amd64`、`arm64` 镜像发布到 GHCR。
