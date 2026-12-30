#!/bin/bash
# Docker 快速啟動腳本
# 使用方式: 在 Linux 主機上執行 ./docker-run.sh

echo "啟動資訊安全認證練習測驗系統"
echo "=================================================="

if ! command -v docker &> /dev/null; then
    echo "Docker 未安裝，請先安裝 Docker"
    exit 1
fi

# 檢查 /temp/WEB/Cert 是否存在
if [ ! -d "/temp/WEB/Cert" ]; then
    echo "警告: /temp/WEB/Cert 不存在，正在建立..."
    mkdir -p /temp/WEB/Cert
    echo "請將專案檔案複製到 /temp/WEB/Cert 後重新執行"
    exit 1
fi

echo "使用 docker compose 啟動..."
echo "  專案目錄: /temp/WEB/Cert"
echo "  對外埠號: 5000"
echo ""

# 設定 ADMIN_TOKEN（可改為自訂值）
export ADMIN_TOKEN=${ADMIN_TOKEN:-dev-token}

docker compose up -d --build

echo ""
echo "系統啟動完成！"
echo "  網址: http://localhost:5000"
echo "  Token: $ADMIN_TOKEN"
echo ""
echo "常用命令:"
echo "  檢視日誌: docker compose logs -f"
echo "  停止系統: docker compose down"
echo "  重啟系統: docker compose restart"
echo ""
echo "更新檔案後自動生效（因掛載 /temp/WEB/Cert:/app）"
