# Harvest TG 签到服务

独立的 Telegram Bot 签到服务。每个实例支持一个 Telegram 账号，可管理多个 Bot，执行定时或手动签到，并查看执行记录。

## 部署

1. 安装 Docker 和 Docker Compose，复制 `.env.example` 为 `.env`。
2. 填写 `TG_API_ID`、`TG_API_HASH` 和至少 32 个字符的随机 `TG_SERVICE_TOKEN`。[获取 Telegram 应用凭据](https://my.telegram.org/apps)
3. 按需设置 `TG_PROXY`（容器可访问的 HTTP CONNECT 或 SOCKS5 地址）、`TG_TIMEZONE`（默认 `Asia/Shanghai`）和 `TG_WECOM_WEBHOOK`。

Docker Hub 镜像为 `xiaojun5270/tg-checkin:latest`。镜像发布后，使用 `docker compose up -d` 启动。也可以从源码构建并启动。

```sh
docker build --build-arg TG_BUILD_REVISION="$(git rev-parse --short HEAD)" -t xiaojun5270/tg-checkin:latest .
docker compose up -d --pull never
```

## 授权与使用

打开 `http://127.0.0.1:8787/`，输入 `TG_SERVICE_TOKEN`。按页面提示完成 Telegram 授权，即可从最近会话自动识别 Bot、设置签到时间并查看记录。页首显示版本和构建提交。

`/docs` 会打开中文面板。API 调试与 iOS 配置导入入口为 `/api-docs`。`/health` 检查服务状态，`/version` 返回版本和构建提交。

## 数据与外网访问

Telegram 会话和签到数据保存在 `tg_checkin_data` 卷。升级时沿用原卷，迁移时停服后备份并恢复该卷。

外网访问可用 Lucky 配置 HTTPS 反向代理，目标为 Lucky 能访问的服务地址及 `8787` 端口。默认仅监听宿主机 `127.0.0.1`，可通过 `TG_BIND_HOST` 调整。

## 维护

在 GitHub 仓库的 Actions Secrets 中配置 `DOCKERHUB_USERNAME` 和有推送权限的 `DOCKERHUB_TOKEN`。推送 `v*` 版本标签后，GitHub Actions 会测试并发布 `amd64`、`arm64` 镜像，同时更新版本标签和 `latest`。
