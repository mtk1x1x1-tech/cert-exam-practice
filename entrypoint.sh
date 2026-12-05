#!/bin/bash
# 啟動前複製預設檔案到掛載目錄（避免空掛載覆蓋映像內容）

# 題庫預設值
if [ -d "/app/question_banks.default" ]; then
    mkdir -p /app/question_banks
    for f in /app/question_banks.default/*.json; do
        dest="/app/question_banks/$(basename "$f")"
        if [ ! -f "$dest" ]; then
            cp "$f" "$dest"
            echo "entrypoint: 複製預設題庫 $(basename "$f")"
        fi
    done
fi

# data 目錄
mkdir -p /app/data

exec "$@"
