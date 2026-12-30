import os
import shutil
import datetime
import json
import sqlite3

class MaintenanceManager:
    """
    自動化維護管理工具
    負責在進行系統修改前自動執行備份與生成回滾計畫。
    """
    
    def __init__(self, base_dir="."):
        self.base_dir = base_dir
        self.backup_root = os.path.join(base_dir, "backups")
        self.version_file = os.path.join(base_dir, "VERSION")
        self.db_file = os.path.join(base_dir, "usage.db")
        self.question_dir = os.path.join(base_dir, "question_banks")
        
        if not os.path.exists(self.backup_root):
            os.makedirs(self.backup_root)

    def get_current_version(self):
        try:
            with open(self.version_file, 'r') as f:
                return f.read().strip()
        except Exception:
            return "unknown"

    def auto_backup(self, tag="auto_backup"):
        """
        執行自動備份
        """
        version = self.get_current_version()
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_name = f"{version}_{tag}_{timestamp}"
        target_path = os.path.join(self.backup_root, backup_name)
        
        os.makedirs(target_path, exist_ok=True)
        
        # 備份核心檔案
        core_files = ["app.py", "performance_enhancer.py", "VERSION", "GEMINI.md", "system_settings.json"]
        for f in core_files:
            src = os.path.join(self.base_dir, f)
            if os.path.exists(src):
                shutil.copy2(src, target_path)
        
        # 備份資料庫
        if os.path.exists(self.db_file):
            shutil.copy2(self.db_file, target_path)
            
        # 備份題庫目錄 (僅備份 JSON)
        q_backup_dir = os.path.join(target_path, "question_banks")
        os.makedirs(q_backup_dir, exist_ok=True)
        for f in os.listdir(self.question_dir):
            if f.endswith(".json"):
                shutil.copy2(os.path.join(self.question_dir, f), q_backup_dir)
                
        print(f"[SUCCESS] 備份已完成: {target_path}")
        return target_path

    def create_rollback_template(self, new_version, description):
        """
        生成回滾指南模板
        """
        old_version = self.get_current_version()
        template = f"""# 版本回滾指南 - {new_version}

## 📋 版本資訊
- **回滾版本**: {new_version}
- **目標版本**: {old_version}
- **回滾原因**: {description}

---

## 🛠️ 快速回滾步驟

### 1. 還原程式碼
從備份目錄還原檔案。

### 2. 驗證
檢查系統功能是否恢復正常。

---

## ⚠️ 注意事項
- 自動生成於 {datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
"""
        filename = f"ROLLBACK_GUIDE_{new_version}.md"
        with open(os.path.join(self.base_dir, filename), 'w', encoding='utf-8') as f:
            f.write(template)
        print(f"[SUCCESS] 回滾模板已生成: {filename}")

if __name__ == "__main__":
    # 簡單的 CLI 介面
    import sys
    manager = MaintenanceManager()
    
    if len(sys.argv) < 2:
        print("用法: python maintenance_manager.py [backup|template] [args...]")
        sys.exit(1)
        
    command = sys.argv[1]
    if command == "backup":
        tag = sys.argv[2] if len(sys.argv) > 2 else "manual"
        manager.auto_backup(tag)
    elif command == "template":
        if len(sys.argv) < 4:
            print("用法: python maintenance_manager.py template [new_version] [description]")
        else:
            manager.create_rollback_template(sys.argv[2], sys.argv[3])
