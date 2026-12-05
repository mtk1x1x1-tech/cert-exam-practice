# 題庫自動產生工具架構

讓使用者能將**原始素材**（教材筆記、PDF、舊題庫、網頁內容）餵給 AI，自動產出符合系統格式的標準題庫 JSON。

---

## 📁 目錄結構

```
tools/question_bank_generator/
├── generate.py              # 主產生腳本
├── validate.py              # 格式驗證與清洗
├── convert.py               # 既有題庫格式轉換
├── prompts/                 # AI Prompt 模板
│   ├── base_prompt.txt      # 通用基礎 prompt
│   ├── cissp_prompt.txt     # CISSP 風格
│   ├── cism_prompt.txt      # CISM 風格
│   ├── cisa_prompt.txt      # CISA 風格
│   ├── ceh_prompt.txt       # CEH 風格
│   ├── ecih_prompt.txt      # ECIH 風格
│   └── custom_prompt.txt    # 自訂領域模板
├── schemas/
│   └── question_schema.json # JSON Schema 驗證規則
├── examples/
│   ├── input_sample.md      # 輸入素材範例
│   └── output_sample.json   # 輸出題庫範例
└── config.yaml              # 產生參數設定
```

---

## 🚀 快速開始

### 1. 安裝依賴

```bash
pip install pyyaml jsonschema openai requests tqdm
```

### 2. 設定 API Key（任選一）

```bash
# 選項 A: 環境變數
export OPENAI_API_KEY="sk-..."
export ANTHROPIC_API_KEY="sk-ant-..."
export GOOGLE_API_KEY="..."

# 選項 B: 編輯 config.yaml 填入
cp config.yaml.example config.yaml
# 編輯 config.yaml
```

### 3. 準備輸入素材

建立 `my_material.md`（支援 Markdown、純文字、PDF 轉文字後）：

```markdown
# CISSP 領域 1：安全與風險管理 - 核心概念

## CIA 三元組
- **機密性**: 資訊僅對授權主體可見。加密、存取控制、分類標記。
- **完整性**: 資訊準確、完整、未被竄改。雜湊、數位簽章、版本控制。
- **可用性**: 授權主體在需要時能存取。備份、冗余、災難復原、DDoS 緩解。

## 風險管理流程
1. 識別資產
2. 識別威脅
3. 識別脆弱性
4. 風險分析（定性/定量）
5. 風險評估
6. 風險處理（接受/規避/轉移/減輕）
7. 監控與審查

## 治理框架
- **COBIT**: IT 治理與管理框架
- **ISO 27001**: 資訊安全管理系統標準
- **NIST CSF**: 識別、保護、偵測、回應、復原
```

### 4. 執行產生

```bash
# 基本用法：指定認證類型、輸入檔、輸出檔
python generate.py \
  --cert cissp \
  --domain "1" \
  --input my_material.md \
  --output cissp_domain1_generated.json \
  --count 30 \
  --model gpt-4o

# 使用本地模型
python generate.py \
  --cert custom \
  --input my_notes.md \
  --output custom_bank.json \
  --model local \
  --local-endpoint http://localhost:1234/v1/chat/completions

# 批次產生多領域
python generate.py --batch --config batch_config.yaml
```

---

## ⚙️ 設定檔 `config.yaml`

```yaml
# AI 服務設定
ai_service:
  provider: "openai"          # openai / anthropic / google / local / custom
  model: "gpt-4o"             # 模型名稱
  api_key: ""                 # 留空則讀環境變數
  local_endpoint: "http://localhost:1234/v1/chat/completions"
  temperature: 0.3
  max_tokens: 3000

# 產生參數
generation:
  default_count: 20           # 每次產生題數
  question_types:             # 題型權重
    single_choice: 0.6
    multiple_choice: 0.3
    scenario_based: 0.1
  difficulty_distribution:    # 難度分布
    basic: 0.4
    intermediate: 0.4
    advanced: 0.2
  language: "zh-TW"           # 輸出語言

# 品質控管
quality:
  min_explanation_length: 50  # 詳解最小字數
  max_options: 5              # 選項上限
  min_options: 4              # 選項下限
  require_scenario_context: true  # 情境題需有情境描述
  deduplicate_threshold: 0.85     # 相似度去重閾值

# 輸出設定
output:
  pretty_print: true
  validate_schema: true
  save_raw_response: false
```

---

## 📝 Prompt 模板說明

### 基礎模板結構 (`prompts/base_prompt.txt`)

```txt
你是 {cert_name} 官方教材專家，負責出題。

【輸入素材】
{source_material}

【任務】
依據上述素材，產生 {count} 道 {domain_name} 領域的練習題。

【輸出格式】：嚴格遵循以下 JSON Schema，勿輸出任何多餘文字
{json_schema}

【出題原則】
1. 題目需覆蓋素材中的核心概念，避免冷門細節
2. 選項設計要有干擾性，錯誤選項需符合常見誤區
3. 詳解必須說明：正確答案為何對、每個錯誤選項為何錯、相關考點
4. 題型比例：單選 60%、多選 30%、情境 10%
5. 難度分布：基礎 40%、進階 40%、高階 20%
6. 語言：繁體中文（台灣用語）
```

### 認證專屬模板（如 `prompts/cissp_prompt.txt`）

```txt
[繼承 base_prompt.txt，並追加 CISSP 特定指引]

【CISSP 出題特徵】
- 強調「管理層視角」而非技術細節
- 重視流程、框架、治理、風險決策
- 關鍵字：CIA、風險處理四策略、年化損失預期 (ALE)、單一損失預期 (SLE)
- 情境題常見：高階主管決策、跨部門協調、法規遵循、供應鏈風險
- 避免純技術配置細節（如具體加密演算法參數）

【領域 {domain} 重點】
{domain_specific_guidance}
```

---

## 🔄 既有題庫轉換 (`convert.py`)

支援從多種格式轉為標準格式：

```bash
# 從 CSV 轉換
python convert.py --from csv --input old_bank.csv --output new_bank.json --cert cissp

# 從 Excel 轉換
python convert.py --from xlsx --input questions.xlsx --output cism_bank.json --cert cism

# 從簡易 JSON（不同欄位名）轉換
python convert.py --from json --input raw_questions.json --output standard.json --cert cisa

# 從 Anki 牌組轉換
python convert.py --from anki --input deck.apkg --output ecih_bank.json --cert ecih
```

---

## ✅ 驗證與清洗 (`validate.py`)

```bash
# 驗證單一檔案
python validate.py --input cissp_domain1.json

# 批次驗證並自動修復
python validate.py --input-dir question_banks/ --output-dir validated/ --auto-fix

# 品質報告
python validate.py --input cissp_domain1.json --report quality_report.html
```

**檢查項目**：
- JSON Schema 結構驗證
- 必填欄位完整性
- 答案是否存在於選項中
- 詳解品質（長度、關鍵字覆蓋）
- 重複題目偵測（語意相似度）
- 難度標籤一致性
- 領域標籤正確性

---

## 📊 輸出格式標準

```json
[
  {
    "題號": "CISSP-D1-001",
    "題目": "下列何者最能描述「機密性」的核心目標？",
    "選項": {
      "A": "確保資訊僅對授權主體可見",
      "B": "確保資訊在傳輸過程中未被竄改",
      "C": "確保系統在需要時可正常運作",
      "D": "確保使用者身分經過驗證"
    },
    "正確答案": "A",
    "詳解": "✅ 正確答案：A。機密性 確保資訊僅對授權主體可見，防止未授權存取。\n\n❌ B 錯誤：描述的是完整性。\n❌ C 錯誤：描述的是可用性。\n❌ D 錯誤：描述的是身分驗證，屬於機密性的實作手段之一，非核心定義。\n\n💡 記憶口訣：CIA 三元組 - C=Confidentiality(機密性) = 只有授權的人能看。\n📚 考點延伸：資料分類、加密、存取控制矩陣、最小權限原則皆為機密性實作。",
    "題型": "單選題",
    "領域": "1",
    "難度": "基礎",
    "標籤": ["CIA", "機密性", "核心概念"],
    "情境": "",
    "來源": "AI生成",
    "建立時間": "2026-12-05T10:30:00Z"
  }
]
```

**欄位說明**：

| 欄位 | 必填 | 說明 |
|------|------|------|
| `題號` | ✅ | 唯一識別碼，建議格式 `{CERT}-D{域}-{流水號}` |
| `題目` | ✅ | 題目內容 |
| `選項` | ✅ | 物件格式，鍵為 A/B/C/D... |
| `正確答案` | ✅ | 如 "A" 或 "ABC" (多選) |
| `詳解` | ✅ | 詳細解析，建議含正確說明、錯誤選項逐一分析、記憶技巧 |
| `題型` | ✅ | `單選題` / `多選題` / `複選題` / `配對題` / `排序題` |
| `領域` | ✅ | 字串，對應認證領域編號 |
| `難度` | 否 | `基礎` / `進階` / `高階` |
| `標籤` | 否 | 陣列，便於篩選 |
| `情境` | 否 | 情境題專用，一般題留空字串 |
| `來源` | 否 | 如 `AI生成`、`官方練習題`、`教材習題` |
| `建立時間` | 否 | ISO 8601 格式 |

---

## 🎯 進階用法

### 1. 自訂領域 Prompt

編輯 `prompts/custom_prompt.txt`，或建立新檔：

```txt
你是 {domain_name} 領域專家。
目標受眾：{target_audience}
考試風格：{exam_style}
...
```

使用：
```bash
python generate.py --cert custom --prompt-file prompts/my_specialty_prompt.txt ...
```

### 2. 迭代式優化（人工審核循環）

```bash
# 第一輪產生
python generate.py --input material.md --output round1.json --count 50

# 人工審核，標記保留/修改/刪除
# 建立 review_round1.json（加入 human_review 欄位）

# 第二輪：餵入審核結果，要求 AI 改進
python generate.py --input material.md --review review_round1.json --output round2.json --count 20
```

### 3. 批次產生多認證

建立 `batch_config.yaml`：

```yaml
batches:
  - cert: cissp
    domains: ["1", "2", "3", "4", "5", "6", "7", "8"]
    count_per_domain: 25
    material_dir: "materials/cissp/"
    output_dir: "generated/cissp/"

  - cert: cism
    domains: ["1", "2", "3", "4"]
    count_per_domain: 30
    material_dir: "materials/cism/"
    output_dir: "generated/cism/"
```

執行：
```bash
python generate.py --batch --config batch_config.yaml
```

---

## 🔧 整合到主系統

產出的 JSON 直接放入 `question_banks/` 目錄，重新啟動系統即可自動掃描載入：

```bash
cp generated/cissp/cissp_domain1.json ../question_banks/cissp_domain1_generated.json
# 重啟 Flask 或等待背景同步
```

---

## ⚠️ 注意事項

1. **版權合規**：僅使用合法取得的教材、筆記、公開資料作為輸入素材
2. **品質把關**：AI 產出**必須經人工審核**才能正式使用，建議流程：AI 產出 → 專家審核 → 修正 → 匯入
3. **素材品質決定輸出品質**：輸入素材越結構化、越完整，產出題目越準確
4. **避免過度擬合**：不要只餵單一篇文章，應涵蓋該領域完整知識體系
5. **定期更新**：考試大綱變更時，需更新素材並重新產生

---

## 📚 參考資源

- [CISSP CBK 官方大綱](https://www.isc2.org/Certifications/CISSP)
- [CISM 考試大綱](https://www.isaca.org/credentialing/cism)
- [CISA 考試大綱](https://www.isaca.org/credentialing/cisa)
- [CEH v13 大綱](https://www.eccouncil.org/programs/certified-ethical-hacker-ceh/)
- [JSON Schema 規範](https://json-schema.org/)

---

## 🤝 貢獻

歡迎提交新的 Prompt 模板、轉換器、驗證規則！請遵循：

1. Prompt 模板放在 `prompts/`，命名 `{cert}_{domain}_prompt.txt`
2. 新增轉換器在 `convert.py` 加入 `--from` 選項
3. 驗證規則擴充在 `validate.py` 的 `QualityChecker` 類別