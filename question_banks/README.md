# question_banks

本目錄在乾淨版 repo 中**不包含任何題庫檔**。

- 題庫格式：`<證照id>_*.json`，檔名前綴對應 `usage.db` 的 `certs.id`（例如 `ceh_v13-01.json` → `ceh`）。
- 實際部署時把題庫 JSON 放進來（或掛載外部目錄，見 `docker-compose.yml` 的 `QUESTION_BANKS_DIR`）。
- 練習模式統計會在此目錄產生 `<題庫檔>.stats.json`（已被 `.gitignore` 排除）。
- 格式細節與管理方式見 `交接文件_20261230_證照題庫管理.md`。
