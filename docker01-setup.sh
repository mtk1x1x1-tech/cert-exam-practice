#!/usr/bin/env bash
# docker01 一鍵部署：自動挑最大且有足够空间的资料碟，把持久化资料全部搬过去，然后重建容器。
#
# 用法（在 docker01 上）：
#   bash docker01-setup.sh                 # 自动选资料碟
#   bash docker01-setup.sh /mnt/data       # 指定资料碟挂载点
#   DATA_DIR=/mnt/data bash docker01-setup.sh
#
# 做这些事：
#   1. 挑挂载点（排除 /、/var/lib/docker、/tmp、/dev、/proc、/sys、overlay、tmpfs）中可用空间最大者
#   2. 建立 <資料碟>/cert-exam/{question_banks,persist}
#   3. 把现有 question_banks 复制过去（-n 不覆盖）
#   4. 写 .env（DATA_ROOT / QUESTION_BANKS_DIR / ADMIN_TOKEN）
#   5. docker compose down && up -d --build，并印出 entrypoint 的持久化路径

set -euo pipefail

PROJ_DIR="${PROJ_DIR:-/temp/WEB/Cert}"
APP_NAME="cert-exam"

cd "$PROJ_DIR"

if [ ! -f docker-compose.yml ]; then
    echo "找不到 $PROJ_DIR/docker-compose.yml"; exit 1
fi

pick_disk() {
    df -hP -x tmpfs -x devtmpfs -x overlay 2>/dev/null | awk '
        NR>1 {
            mp=$6; avail=$4
            if (mp=="/" || mp ~ /^\/(var\/lib\/docker|tmp|dev|proc|sys|run|boot|home)/) next
            gsub(/[TG]/,"0",$4)
            n=$4+0; unit=substr($4,length($4),1)
            if (unit=="T") n=n*1024
            print n"\t"mp
        }' | sort -rn | head -1 | cut -f2
}

DATA_DIR="${1:-${DATA_DIR:-$(pick_disk || true)}}"
if [ -z "${DATA_DIR:-}" ] || [ "$DATA_DIR" = "/" ]; then
    echo "无法自动判定资料碟，请手动指定：bash $0 /mnt/<資料碟>"
    exit 1
fi

TARGET="$DATA_DIR/$APP_NAME"
echo "== 资料碟: $DATA_DIR  →  $TARGET"
mkdir -p "$TARGET/question_banks" "$TARGET/persist/notes"

if [ -d question_banks ] && [ -n "$(ls -A question_banks 2>/dev/null || true)" ]; then
    echo "== 复制现有题库（不覆盖）"
    cp -rn question_banks/. "$TARGET/question_banks/"
fi

TOKEN="${ADMIN_TOKEN:-}"
if [ -z "$TOKEN" ]; then
    if [ -f .env ] && grep -q '^ADMIN_TOKEN=' .env 2>/dev/null; then
        TOKEN="$(grep '^ADMIN_TOKEN=' .env | head -1 | cut -d= -f2-)"
    fi
fi
if [ -z "$TOKEN" ]; then
    TOKEN="admin"
    echo "!! ADMIN_TOKEN 未設定，先用預設值 admin（請自行修改 .env）"
fi

cat > .env <<EOF
DATA_ROOT=$TARGET/persist
QUESTION_BANKS_DIR=$TARGET/question_banks
ADMIN_TOKEN=$TOKEN
EOF
echo "== 已写 .env"
cat .env

echo "== 重建容器"
docker compose down
docker compose up -d --build

sleep 5
echo "== entrypoint 持久化路径"
docker compose logs --tail=40 | grep -E "entrypoint|Catalog|证|catalog" || true
echo "== 完成：http://localhost:5000/  后台 /admin/question_banks"
