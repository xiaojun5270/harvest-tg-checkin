#!/bin/sh
set -eu

main() {
    cd "$(dirname "$0")"
    git pull --ff-only
    revision=$(git rev-parse HEAD)
    image=xiaojun5270/tg-checkin:local

    docker build --build-arg "TG_BUILD_REVISION=$revision" -t "$image" .
    TG_CHECKIN_IMAGE="$image" docker compose up -d --pull never --wait tg-checkin
    printf 'TG 签到已更新到 %s\n' "$revision"
}

main
