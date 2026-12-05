# 多重資安認證題庫練習系統

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.8%2B-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-green.svg)](https://flask.palletsprojects.com/)
[![Docker](https://img.shields.io/badge/Docker-Ready-blue.svg)](https://www.docker.com/)

支援 **CISM、CISSP、CISA、CEH、ECIH、Juniper** 等國際資安認證的練習與模擬考試系統。  
採用 **Flask + SQLite** 架構，內建 **PWA 離線支援**、**AI 智能解析**、**多引擎 TTS 語音**、**錯題複習**、**情境題群組**、**領域比例選題** 等功能。

---

## 🎯 功能特色

| 功能 | 說明 |
|------|------|
| **三種練習模式** | 練習模式（自選領域/題數/比例）、模擬考試模式（依官方配比計時）、學習模式（直接顯示答案與解析） |
| **智能選題演算法** | 輪盤法 + 領域比例 + 錯題優先 + 情境題群組保持 |
| **AI 解析** | 整合 ChatGPT / Claude / Grok / Perplexity / 本地 LM Studio / Ollama，自動驗證題庫答案正確性 |
| **多引擎 TTS** | 瀏覽器內建 / Microsoft Edge TTS（免費） / Google Cloud / Azure / ElevenLabs，可設優先順序 |
| **錯題管理** | 自動記錄、分類、匯出 HTML、複習模式 |
| **PWA 離線** | Service Worker + Manifest，可安裝為手機 App |
| **響應式設計** | 深/淺色模式、行動裝置優化、鍵盤快捷鍵 |
| **Docker 部署** | 一鍵啟動，含健康檢查與自動避開埠口衝突 |

---

## 🏗️ 專案結構

```
cert-exam-practice/
├── app.py                      # 主程式進入點
├── backend/                    # 後端模組
│   ├── config.py               # 設定檔管理（工廠模式）
│   └── services/
│       ├── picker.py           # 選題核心邏輯
│       └── tts_service.py      # TTS 服務整合
├── templates/                  # Jinja2 模板
│   ├── index.html              # 主介面
│   ├── admin_feedback.html     # 回饋管理
│   ├── ai_admin.html           # AI 服務管理
│   ├── exam_simulation_admin.html # 模擬考試配置
│   ├── unified_voice_admin.html    # TTS 配置
│   └── wrong_notes.html        # 錯題筆記
├── static/                     # 靜態資源
│   ├── css/
│   ├── js/
│   └── icons/
├── tools/question_bank_generator/  # 題庫自動產生工具
├── requirements.txt            # Python 依賴
├── Dockerfile                  # 容器映像
├── docker-compose.yml          # 容器編排
├── entrypoint.sh               # 容器啟動腳本
├── .env.example                # 環境變數範例
├── .gitignore                  # Git 忽略清單
├── LICENSE                     # Apache 2.0 授權
├── VERSION                     # 版本號
├── system_settings.json        # 系統設定
├── exam_simulation_config.json # 考試模擬配置（官方領域比例）
├── ai_config.json              # AI 服務配置（已去敏感化）
└── unified_voice_config.json   # TTS 配置（已去敏感化）
```

> **注意**：`question_banks/` 目錄**不包含在版控中**（版權題庫請自行合法取得並放入）。系統啟動時會自動掃描該目錄下的 `*.json` 檔案。

---

## 🚀 快速開始

### 1. 使用 Docker（推薦）

```bash
git clone https://github.com/mtk1x1x1-tech/cert-exam-practice.git
cd cert-exam-practice

# 複製環境變數範例並編輯
cp .env.example .env
# 編輯 .env 填入 ADMIN_TOKEN、API Keys 等

# 建立題庫目錄並放入合法取得的 JSON 題庫
mkdir -p question_banks
# 將您的 cissp_*.json、cism_*.json、cisa_*.json 等放入此目錄

# 啟動
docker-compose up -d
```

服務預設運行於 `http://localhost:5005`。

### 2. 手動部署

```bash
# 建立虛擬環境
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 安裝依賴
pip install -r requirements.txt

# 複製環境變數並編輯
cp .env.example .env

# 建立題庫目錄並放入 JSON 題庫
mkdir -p question_banks

# 啟動
python app.py
```

---

## ⚙️ 環境變數設定

| 變數 | 必填 | 說明 |
|------|------|------|
| `ADMIN_TOKEN` | ✅ | 管理員權杖（生產環境請用強雜湊值，如 `openssl rand -hex 32`） |
| `QUESTION_DIR` | 否 | 題庫目錄（預設 `./question_banks`） |
| `USAGE_DB` | 否 | SQLite 資料庫路徑（預設 `usage.db`） |
| `TTS_ELEVENLABS_API_KEY` | 否 | ElevenLabs API Key |
| `TTS_GOOGLE_API_KEY` | 否 | Google Cloud TTS API Key |
| `TTS_AZURE_API_KEY` | 否 | Azure TTS API Key |
| `TTS_AZURE_REGION` | 否 | Azure 區域（預設 `eastus`） |

詳細請見 `.env.example`。

---

## 📚 題庫 JSON 格式

系統支援多種欄位名稱別名（自動正規化）：

```json
{
  "題號": "CISSP-001",
  "題目": "下列何者是資訊安全的三大支柱？",
  "選項": {
    "A": "機密性、完整性、可用性",
    "B": "認證、授權、稽核"
  },
  "正確答案": "A",          // 也支援 ans / correct_answer / answer
  "詳解": "CIA 三元組...",    // 也支援 exp / explanation / 解析 / 解釋
  "題型": "單選題",          // 單選題 / 多選題 / 複選題 / 配對題 / 排序題
  "領域": "1",               // 也支援 domain
  "情境": "情境描述...",      // 也支援 scenario（情境題群組用）
  "最大選擇": 1              // 多選題用
}
```

---

## 🔧 管理介面

| 路徑 | 功能 |
|------|------|
| `/ai_admin` | AI 服務啟用/停用、Prompt 模板編輯 |
| `/exam_simulation_admin` | 各認證考試時間、題數、領域比例配置 |
| `/unified_voice_admin` | TTS 引擎優先順序、語音參數、API Key 設定 |
| `/admin_feedback` | 使用者回饋查看與處理 |
| `/wrong_notes.html` | 錯題筆記產生與匯出 |

所有管理介面需攜帶 `Authorization: Bearer <ADMIN_TOKEN>` 標頭或 `?token=` 參數。

---

## 🛠️ 題庫自動產生工具 (`tools/question_bank_generator/`)

讓使用者能將**原始素材**（教材筆記、PDF 文字、舊題庫）餵給 AI，自動產出符合系統格式的標準題庫 JSON。

### 功能特色

- 🤖 **多 AI 支援**：OpenAI / Anthropic / Google / 本地模型 (LM Studio, Ollama)
- 📝 **認證專屬 Prompt**：CISSP / CISM / CISA / CEH / ECIH / Juniper 內建出題風格
- 🔄 **格式轉換**：CSV / Excel / JSON / Anki / 文字 → 標準 JSON
- ✅ **驗證清洗**：JSON Schema 驗證、品質檢查、重複偵測、自動修復
- 📦 **批次產生**：一次產生多認證、多領域題庫

### 快速開始

```bash
cd tools/question_bank_generator

# 1. 安裝依賴
pip install pyyaml jsonschema openai requests tqdm

# 2. 設定 API Key (環境變數或編輯 config.yaml)
export OPENAI_API_KEY="sk-..."

# 3. 準備素材 (Markdown/文字)
# 參考 examples/input_sample.md

# 4. 產生題庫
python generate.py \
  --cert cissp \
  --domain 1 \
  --input ../../my_material.md \
  --output ../../question_banks/cissp_domain1_generated.json \
  --count 30

# 5. 驗證品質
python validate.py --input ../../question_banks/cissp_domain1_generated.json --report report.html
```

詳細文件請見 [`tools/question_bank_generator/README.md`](tools/question_bank_generator/README.md)

---

## 📄 授權條款

本專案採用 **Apache License 2.0** 授權。詳見 [LICENSE](LICENSE)。

> **重要提醒**：本系統**不包含任何題庫內容**。使用者需自行合法取得題庫（如官方練習題、授權教材題庫）並置於 `question_banks/` 目錄。請尊重智慧財產權，勿將受版權保護的題庫上傳至公開倉庫。

---

## 🤝 貢獻指南

1. Fork 專案並建立功能分支
2. 確保程式碼通過 `flake8` / `black` 檢查
3. 更新相關文件（README、CHANGELOG）
4. 發起 Pull Request

---

## 📞 技術支援

- **Issues**: [GitHub Issues](https://github.com/mtk1x1x1-tech/cert-exam-practice/issues)
- **文件**: 本 README 與程式碼內註解
- **變更記錄**: [CHANGELOG.md](CHANGELOG.md)

---

> **免責聲明**：本系統僅供個人學習練習使用，不保證題目正確性或考試通過率。請以官方教材為準。