#!/bin/bash
# 容器入口：把「需要長期保存的資料」集中到 PERSIST_DIR（由 docker-compose 掛到另一顆硬碟），
# 並做第一次啟動的初始化（把映像內的預設值复制過去），後續啟動只沿用 persist 內容。
#
# 可調環境變數：
#   APP_DIR      預設 /app        （容器内的应用目录）
#   PERSIST_DIR  預設 /app/persist（host 挂进来的持久化目录）

set -u

APP_DIR="${APP_DIR:-/app}"
PERSIST_DIR="${PERSIST_DIR:-$APP_DIR/persist}"

mkdir -p "$PERSIST_DIR"
mkdir -p "$PERSIST_DIR/notes"

# ── 題庫預設檔：僅在 /app/question_banks 缺檔時補上（host 挂載为空时才会发生） ──
if [ -d "$APP_DIR/question_banks.default" ]; then
    mkdir -p "$APP_DIR/question_banks"
    for f in "$APP_DIR"/question_banks.default/*.json; do
        [ -e "$f" ] || continue
        dest="$APP_DIR/question_banks/$(basename "$f")"
        if [ ! -f "$dest" ]; then
            cp "$f" "$dest"
            echo "entrypoint: 复制预设题库 $(basename "$f")"
        fi
    done
fi

# ── 单一檔案的持久化：persist 有就沿用，没有就从映像预设复制过去 ──
persist_file() {
    name="$1"
    if [ -e "$PERSIST_DIR/$name" ]; then
        : # 已存在，沿用 host 資料
    elif [ -f "$APP_DIR/$name" ]; then
        cp -p "$APP_DIR/$name" "$PERSIST_DIR/$name"
        echo "entrypoint: 初始化 $name → $PERSIST_DIR/$name"
    else
        : > "$PERSIST_DIR/$name"
        echo "entrypoint: 建立空 $name → $PERSIST_DIR/$name"
    fi
    # 用符號連接到 persist，让应用仍用旧路径读写
    if [ -L "$APP_DIR/$name" ] || [ -f "$APP_DIR/$name" ]; then
        rm -f "$APP_DIR/$name"
    fi
    ln -sfn "$PERSIST_DIR/$name" "$APP_DIR/$name"
}

# ── 目录的持久化 ──
persist_dir() {
    name="$1"
    mkdir -p "$PERSIST_DIR/$name"
    if [ -L "$APP_DIR/$name" ] || [ -d "$APP_DIR/$name" ]; then
        # 已是目录或符号链接：把里面尚未保存的档案补进去（第一次迁移用）
        for f in "$APP_DIR/$name"/*; do
            [ -e "$f" ] || continue
            base="$(basename "$f")"
            if [ ! -e "$PERSIST_DIR/$name/$base" ] && [ -L "$APP_DIR/$name/$base" ]; then
                cp -rp "$f" "$PERSIST_DIR/$name/$base" 2>/dev/null || true
            fi
        done
        rm -rf "$APP_DIR/$name"
    fi
    ln -sfn "$PERSIST_DIR/$name" "$APP_DIR/$name"
    echo "entrypoint: $name → $PERSIST_DIR/$name"
}

for f in usage_history.json exam_simulation_config.json system_settings.json \
         ai_config.json translation_config.json unified_voice_config.json VERSION; do
    persist_file "$f"
done

persist_dir backups

# usage.db 不用符號連接地：SQLite 的 -wal / -shm 必须跟数据库同目录，
# 直接用 USAGE_DB 指向 persist 路径最安全。
export USAGE_DB="${USAGE_DB:-$PERSIST_DIR/usage.db}"
export NOTES_DIR="${NOTES_DIR:-$PERSIST_DIR/notes}"
if [ ! -f "$USAGE_DB" ]; then
    echo "entrypoint: 初始化 usage.db → $USAGE_DB"
fi

echo "entrypoint: 持久化目录 = $PERSIST_DIR"
echo "entrypoint: USAGE_DB=$USAGE_DB  NOTES_DIR=$NOTES_DIR"

exec "$@"
