#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
題庫驗證與清洗工具
- JSON Schema 結構驗證
- 內容品質檢查
- 重複題目偵測
- 自動修復常見問題
"""

import json
import sys
import argparse
from pathlib import Path
from typing import Dict, List, Any, Tuple
from dataclasses import dataclass
from datetime import datetime
import hashlib
import re
from difflib import SequenceMatcher
try:
    import jsonschema
except ImportError:
    jsonschema = None


@dataclass
class ValidationResult:
    """驗證結果"""
    valid: bool
    errors: List[str]
    warnings: List[str]
    stats: Dict[str, int]


class QuestionValidator:
    """題目驗證器"""

    def __init__(self, schema_path: str = None, quality_config: Dict = None):
        self.schema = None
        if schema_path and jsonschema:
            with open(schema_path, "r", encoding="utf-8") as f:
                self.schema = json.load(f)

        self.quality = quality_config or {
            "min_explanation_length": 50,
            "max_options": 5,
            "min_options": 4,
            "require_scenario_context": True,
            "deduplicate_threshold": 0.85
        }

    def validate_file(self, filepath: str, auto_fix: bool = False) -> ValidationResult:
        """驗證單一檔案"""
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)

        return self.validate_questions(data, auto_fix)

    def validate_questions(self, questions: List[Dict], auto_fix: bool = False) -> ValidationResult:
        """驗證題目列表"""
        errors = []
        warnings = []
        stats = {"total": len(questions), "valid": 0, "invalid": 0, "fixed": 0}

        # 1. 結構驗證
        for i, q in enumerate(questions):
            q_errors = self._validate_structure(q, i)
            errors.extend(q_errors)

        # 2. 內容品質檢查
        for i, q in enumerate(questions):
            q_warnings = self._check_quality(q, i)
            warnings.extend(q_warnings)

        # 3. 重複檢測
        dup_warnings = self._detect_duplicates(questions)
        warnings.extend(dup_warnings)

        # 4. 自動修復
        if auto_fix:
            questions, fix_count = self._auto_fix(questions)
            stats["fixed"] = fix_count

        stats["valid"] = len([q for q in questions if not self._validate_structure(q, 0)])
        stats["invalid"] = stats["total"] - stats["valid"]

        return ValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            stats=stats
        )

    def _validate_structure(self, q: Dict, index: int) -> List[str]:
        """驗證單一題目結構"""
        errors = []
        prefix = f"第 {index+1} 題 ({q.get('題號', '無題號')})"

        # 必填欄位
        required = ["題號", "題目", "選項", "正確答案", "詳解", "題型", "領域"]
        for field in required:
            if field not in q or not q[field]:
                errors.append(f"{prefix}: 缺少必填欄位 {field}")

        # 選項格式
        if "選項" in q:
            options = q["選項"]
            if not isinstance(options, dict):
                errors.append(f"{prefix}: 選項必須是物件格式")
            elif len(options) < 2:
                errors.append(f"{prefix}: 選項至少需要 2 個")
            else:
                # 檢查選項鍵值
                for k, v in options.items():
                    if not isinstance(k, str) or not k.strip():
                        errors.append(f"{prefix}: 選項鍵值無效")
                    if not isinstance(v, str) or not v.strip():
                        errors.append(f"{prefix}: 選項 {k} 內容為空")

        # 答案驗證
        if "正確答案" in q and "選項" in q:
            answer = q["正確答案"]
            options = q["選項"]
            if isinstance(answer, str):
                # 多選題答案如 "ABC"
                for ch in answer:
                    if ch not in options:
                        errors.append(f"{prefix}: 答案包含不存在的選項 {ch}")
            else:
                errors.append(f"{prefix}: 正確答案必須是字串")

        # 題型驗證
        valid_types = ["單選題", "多選題", "複選題", "配對題", "排序題"]
        if "題型" in q and q["題型"] not in valid_types:
            errors.append(f"{prefix}: 未知題型 {q['題型']}，有效值: {valid_types}")

        # JSON Schema 驗證
        if self.schema and jsonschema:
            try:
                jsonschema.validate(q, self.schema)
            except jsonschema.ValidationError as e:
                errors.append(f"{prefix}: Schema 驗證失敗 - {e.message}")

        return errors

    def _check_quality(self, q: Dict, index: int) -> List[str]:
        """品質檢查"""
        warnings = []
        prefix = f"第 {index+1} 題 ({q.get('題號', '無題號')})"

        # 詳解長度
        exp = q.get("詳解", "")
        if len(exp) < self.quality.get("min_explanation_length", 50):
            warnings.append(f"{prefix}: 詳解過短 ({len(exp)} 字)，建議補充說明")

        # 選項數量
        options = q.get("選項", {})
        opt_count = len(options)
        min_opt = self.quality.get("min_options", 4)
        max_opt = self.quality.get("max_options", 5)
        if opt_count < min_opt:
            warnings.append(f"{prefix}: 選項數 {opt_count} 少於建議最小值 {min_opt}")
        if opt_count > max_opt:
            warnings.append(f"{prefix}: 選項數 {opt_count} 超過建議最大值 {max_opt}")

        # 答案格式一致性
        answer = q.get("正確答案", "")
        qtype = q.get("題型", "")
        if qtype in ["多選題", "複選題"] and len(answer) == 1:
            warnings.append(f"{prefix}: 多選題但答案僅單一選項，確認是否為單選題")
        if qtype == "單選題" and len(answer) > 1:
            warnings.append(f"{prefix}: 單選題但答案包含多個選項")

        # 詳解品質關鍵字
        quality_keywords = ["正確", "錯誤", "因為", "所以", "記憶", "口訣", "考點", "延伸"]
        found = sum(1 for kw in quality_keywords if kw in exp)
        if found < 3:
            warnings.append(f"{prefix}: 詳解缺乏結構化說明（建議包含：正確原因、錯誤選項分析、記憶技巧）")

        # 情境題檢查
        if q.get("情境") and self.quality.get("require_scenario_context"):
            if not q.get("題目", "").strip():
                warnings.append(f"{prefix}: 情境題建議在題目中包含具體提問")

        return warnings

    def _detect_duplicates(self, questions: List[Dict]) -> List[str]:
        """偵測重複題目（語意相似度）"""
        warnings = []
        threshold = self.quality.get("deduplicate_threshold", 0.85)

        for i in range(len(questions)):
            for j in range(i + 1, len(questions)):
                q1, q2 = questions[i], questions[j]
                # 比較題目文字相似度
                sim = SequenceMatcher(None,
                    q1.get("題目", "").lower(),
                    q2.get("題目", "").lower()
                ).ratio()
                if sim >= threshold:
                    warnings.append(
                        f"疑似重複題目: {q1.get('題號')} ↔ {q2.get('題號')} "
                        f"(相似度 {sim:.2f})"
                    )
        return warnings

    def _auto_fix(self, questions: List[Dict]) -> Tuple[List[Dict], int]:
        """自動修復常見問題"""
        fixed_count = 0
        for q in questions:
            # 修復題號
            if not q.get("題號"):
                q["題號"] = f"AUTO-{hashlib.md5(q.get('題目','').encode()).hexdigest()[:8]}"
                fixed_count += 1

            # 修復題型
            if q.get("題型") == "複選題":
                q["題型"] = "多選題"
                fixed_count += 1

            # 確保選項鍵為大寫
            if "選項" in q:
                new_options = {}
                for k, v in q["選項"].items():
                    new_options[k.upper().strip()] = v.strip()
                q["選項"] = new_options
                # 同步修正答案
                if "正確答案" in q:
                    q["正確答案"] = q["正確答案"].upper()

            # 補齊預設欄位
            q.setdefault("難度", "基礎")
            q.setdefault("標籤", [])
            q.setdefault("情境", "")
            q.setdefault("來源", "AI生成")
            q.setdefault("建立時間", datetime.utcnow().isoformat() + "Z")

        return questions, fixed_count


def generate_report(result: ValidationResult, output_path: str = None):
    """產生 HTML 報表"""
    html = f"""
<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>題庫驗證報表</title>
<style>
body {{ font-family: system-ui; max-width: 900px; margin: 2rem auto; padding: 0 1rem; }}
h1 {{ color: #333; }}
.summary {{ display: flex; gap: 1rem; margin: 1rem 0; }}
.card {{ flex: 1; padding: 1rem; border-radius: 8px; background: #f5f5f5; }}
.card.valid {{ background: #d4edda; color: #155724; }}
.card.invalid {{ background: #f8d7da; color: #721c24; }}
.card.warning {{ background: #fff3cd; color: #856404; }}
.card.fixed {{ background: #cce5ff; color: #004085; }}
.section {{ margin: 2rem 0; }}
.item {{ padding: 0.5rem; margin: 0.5rem 0; border-left: 4px solid #ddd; background: #fafafa; }}
.item.error {{ border-color: #dc3545; }}
.item.warning {{ border-color: #ffc107; }}
code {{ background: #f0f0f0; padding: 0.2rem 0.4rem; border-radius: 3px; }}
</style></head><body>
<h1>📋 題庫驗證報表</h1>
<p>產生時間: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>

<div class="summary">
  <div class="card valid">✅ 通過: {result.stats['valid']}</div>
  <div class="card invalid">❌ 失敗: {result.stats['invalid']}</div>
  <div class="card warning">⚠️ 警告: {len(result.warnings)}</div>
  <div class="card fixed">🔧 已修復: {result.stats.get('fixed', 0)}</div>
</div>

<div class="section">
<h2>❌ 錯誤 ({len(result.errors)})</h2>
{''.join(f'<div class="item error"><code>{e}</code></div>' for e in result.errors) or '<p>無錯誤</p>'}
</div>

<div class="section">
<h2>⚠️ 警告 ({len(result.warnings)})</h2>
{''.join(f'<div class="item warning"><code>{w}</code></div>' for w in result.warnings) or '<p>無警告</p>'}
</div>
</body></html>
"""
    if output_path:
        Path(output_path).write_text(html, encoding="utf-8")
        print(f"[INFO] 報表已輸出: {output_path}")
    return html


def main():
    parser = argparse.ArgumentParser(description="題庫驗證與清洗工具")
    parser.add_argument("--input", help="輸入 JSON 檔案")
    parser.add_argument("--input-dir", help="輸入目錄（批次處理）")
    parser.add_argument("--output", help="輸出修正後的 JSON 檔案")
    parser.add_argument("--output-dir", help="輸出目錄（批次處理）")
    parser.add_argument("--auto-fix", action="store_true", help="自動修復常見問題")
    parser.add_argument("--report", help="輸出 HTML 報表路徑")
    parser.add_argument("--schema", default="schemas/question_schema.json", help="JSON Schema 路徑")
    args = parser.parse_args()

    if not args.input and not args.input_dir:
        parser.error("需指定 --input 或 --input-dir")

    validator = QuestionValidator(args.schema)

    if args.input:
        # 單檔處理
        result = validator.validate_file(args.input, args.auto_fix)
        print(f"\n=== 驗證結果: {args.input} ===")
        print(f"總計: {result.stats['total']} 題")
        print(f"通過: {result.stats['valid']}")
        print(f"失敗: {result.stats['invalid']}")
        print(f"警告: {len(result.warnings)}")
        if result.stats.get('fixed'):
            print(f"已修復: {result.stats['fixed']}")

        if result.errors:
            print("\n❌ 錯誤:")
            for e in result.errors:
                print(f"  - {e}")

        if result.warnings:
            print("\n⚠️ 警告:")
            for w in result.warnings:
                print(f"  - {w}")

        # 輸出修正後檔案
        if args.output and args.auto_fix:
            with open(args.input, "r", encoding="utf-8") as f:
                data = json.load(f)
            data, _ = validator._auto_fix(data)
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"\n[INFO] 已輸出修正檔案: {args.output}")

        # 輸出報表
        if args.report:
            generate_report(result, args.report)

        sys.exit(0 if result.valid else 1)

    else:
        # 批次處理
        input_dir = Path(args.input_dir)
        output_dir = Path(args.output_dir) if args.output_dir else input_dir / "validated"
        output_dir.mkdir(parents=True, exist_ok=True)

        json_files = list(input_dir.glob("*.json"))
        print(f"[INFO] 發現 {len(json_files)} 個 JSON 檔案")

        all_results = {}
        for f in json_files:
            result = validator.validate_file(str(f), args.auto_fix)
            all_results[f.name] = result

            # 輸出修正檔
            if args.auto_fix:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                data, _ = validator._auto_fix(data)
                out_file = output_dir / f.name
                with open(out_file, "w", encoding="utf-8") as fp:
                    json.dump(data, fp, ensure_ascii=False, indent=2)

        # 總結報表
        total_q = sum(r.stats['total'] for r in all_results.values())
        total_valid = sum(r.stats['valid'] for r in all_results.values())
        total_warnings = sum(len(r.warnings) for r in all_results.values())

        print(f"\n=== 批次驗證總結 ===")
        print(f"檔案數: {len(json_files)}")
        print(f"總題數: {total_q}")
        print(f"通過題數: {total_valid}")
        print(f"總警告數: {total_warnings}")

        if args.report:
            # 合併報表
            combined = ValidationResult(
                valid=all(r.valid for r in all_results.values()),
                errors=[e for r in all_results.values() for e in r.errors],
                warnings=[w for r in all_results.values() for w in r.warnings],
                stats={"total": total_q, "valid": total_valid, "invalid": total_q - total_valid, "fixed": 0}
            )
            generate_report(combined, args.report)


if __name__ == "__main__":
    main()