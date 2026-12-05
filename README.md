# Harvest TG 签到服务

在 Docker 中运行 Telegram Bot 签到。每个实例连接一个 Telegram 账号，管理多个 Bot，支持定时签到、手动签到和执行记录。

## 首次安装

1. 在服务器创建一个部署目录，把 [compose.yaml](compose.yaml) 和 [.env.example](.env.example) 放进去。复制 `.env.example` 为 `.env`。
2. 编辑 `.env`，填好以下字段。[获取 Telegram 应用凭据](https://my.telegram.org/apps)

| 配置项 | 填写内容 |
| --- | --- |
| `TG_API_ID`、`TG_API_HASH` | Telegram 应用凭据 |
| `TG_SERVICE_TOKEN` | 至少 32 个字符的随机访问令牌，可用 `openssl rand -hex 32` 生成。面板和 App 使用同一个令牌 |
| `TG_PROXY` | 容器能访问的 HTTP CONNECT 或 SOCKS5 代理，例如 `http://192.168.9.2:3040`。容器能直连 Telegram 时留空 |
| `TG_TIMEZONE` | 定时签到的时区，默认 `Asia/Shanghai` |
| `TG_BIND_HOST` | 默认 `127.0.0.1`。手机从局域网访问时，填写服务器的局域网 IP，例如 `192.168.9.107` |
| `TG_PORT` | 宿主机访问端口，默认 `8787` |
| `TG_WECOM_WEBHOOK` | 可选，填写企业微信机器人 Webhook，用于接收签到成功通知 |
| `TG_HARVEST_URL`、`TG_HARVEST_USERNAME`、`TG_HARVEST_PASSWORD` | 留空 Webhook 时，可用这三项复用现有 Harvest 企业微信通知配置 |

3. 在 `compose.yaml` 所在目录执行以下命令。

   ```sh
   docker compose config --quiet
   docker compose up -d --pull always tg-checkin
   docker compose ps
   ```

默认镜像为 `xiaojun5270/tg-checkin:latest`。需要固定版本时，在 `.env` 里设置 `TG_CHECKIN_IMAGE`，例如 `xiaojun5270/tg-checkin:v0.2.1`。[查看已发布的镜像标签](https://hub.docker.com/r/xiaojun5270/tg-checkin/tags)

## 中文面板与 iOS

浏览器打开 `http://服务器地址:8787/`，输入 `TG_SERVICE_TOKEN`。在「Telegram 账号」里用国际格式手机号授权，再添加或自动识别 Bot，填写签到命令与计划。页首显示版本和构建提交，也可通过 `/version` 查询。

网页以卡片展示 Bot 和执行记录。已添加的 Bot 与自动识别结果都会按需加载 Telegram 头像，暂无头像时显示纸飞机图标。

iOS 端打开「站点 → TG 签到 → 账号」，填写同一个服务地址和访问令牌。容器已授权时可以直接使用。旧版 App 的 Bot 配置可在账号页导入。

Bot 开启面板点击后，服务端可回答「9 + 1 = ?」这类单步整数算术选择题，答对后继续等待签到确认。无法唯一匹配答案时，执行记录会提示在 Telegram 中手动处理。

等待 Bot 回复或答题结果超时后，可以再次点击「签到」或「全部签到」发起新任务。定时签到每天最多自动执行一次。

从服务端 0.2.3 起，支持为 iOS「自动识别 Bot」列表提供头像，包括尚未添加到签到配置的 Bot。

配置企业微信渠道后，可在中文面板点「企业微信通知 → 发送测试」。每次签到成功后的转发结果可在执行记录中查看。

支持 `net.unraid.docker.icon` 标签的容器管理界面可使用部署配置中的 Logo。也可以在 `.env` 里通过 `TG_ICON_URL` 指定管理界面能访问的图片地址，例如 `http://192.168.9.107:8787/panel/logo.png`。

需要从外网管理时，可以在 Lucky 配置 HTTPS 反向代理，目标填写 Lucky 能访问的服务地址和宿主机端口。

## 日常更新

在原部署目录运行 `docker compose up -d --pull always tg-checkin`。如果 `.env` 固定了版本标签，先换成要安装的已发布标签。更新后在面板页首核对版本。

通过 Git 克隆的源码部署可运行 `sh update.sh`，脚本会拉取当前分支、重新构建并启动服务。源码构建会把 Git 提交号写入镜像。

## 数据保存与迁移

默认使用 `tg_checkin_data` 命名卷保存 Telegram 会话、Bot 配置和执行记录。升级时使用原部署目录及 Compose 项目名，继续挂载原卷。

如果现有部署已经使用 `./data:/data`，继续挂载原目录。容器以 `10001:10001` 运行，需要能读写该目录和已有数据库文件。

从命名卷切换到 `./data` 时，先在**旧挂载仍在使用**的部署目录执行下面的命令。脚本会从现有容器取得卷名，停服后复制到空的 `./data`。

```sh
(
  set -eu
  container=$(docker compose ps -aq tg-checkin)
  volume=$(docker inspect --format '{{range .Mounts}}{{if and (eq .Type "volume") (eq .Destination "/data")}}{{.Name}}{{end}}{{end}}' "$container")
  test -n "$volume"
  docker volume inspect "$volume" >/dev/null
  mkdir -p ./data
  test -z "$(ls -A ./data)" || { printf '%s\n' './data 必须为空，请先核对已有数据。'; exit 1; }
  docker compose stop tg-checkin
  docker run --rm --user 0:0 \
    --mount "type=volume,src=$volume,dst=/old,readonly" \
    --mount "type=bind,src=$PWD/data,dst=/new" \
    alpine sh -ec 'test -z "$(ls -A /new)"; cp -a /old/. /new/; chown -R 10001:10001 /new'
)
```

复制成功后，把 `services.tg-checkin.volumes` 中的 `tg_checkin_data:/data` 改为 `./data:/data`，再执行 `docker compose up -d tg-checkin`。旧卷可用于恢复。备份数据时请先停服，并私下保存包含 Telegram 登录会话的备份。

## 常见问题

- **找不到 `.env`**。确认文件名是 `.env`，与 `compose.yaml` 同目录。运行 `docker compose config --quiet` 检查配置。
- **容器一直重启，日志提示 `unable to open database file`**。检查 `/data` 的挂载。若用 `./data:/data`，在原部署目录确认目标文件夹后执行 `sudo chown -R 10001:10001 ./data`，再启动容器。
- **启动后手机访问不了**。运行 `docker compose ps -a` 和 `docker compose logs --tail=30 tg-checkin`，确认服务已启动。手机访问需要宿主机通过局域网或 HTTPS 代理开放相应端口。

`/health` 检查服务状态。开发调试和 iOS 配置导入接口在 `/api-docs`。

## 镜像发布

GitHub Actions 使用 `DOCKERHUB_USERNAME` 和 `DOCKERHUB_TOKEN` 发布 `amd64`、`arm64` 镜像。推送 `v*` 标签或手动运行发布流程并选择已有版本标签，会更新对应标签和 `latest`。
