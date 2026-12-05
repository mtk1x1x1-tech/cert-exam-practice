#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
既有題庫格式轉換工具
支援來源格式：CSV、Excel (xlsx)、簡易 JSON、Anki (apkg)、PDF 文字
目標格式：標準題庫 JSON
"""

import json
import csv
import sys
import argparse
from pathlib import Path
from typing import Dict, List, Any, Optional
from datetime import datetime
import hashlib

# 可選依賴
try:
    import openpyxl
except ImportError:
    openpyxl = None

try:
    import genanki
except ImportError:
    genanki = None


class FormatConverter:
    """格式轉換器"""

    # 標準欄位對應表
    FIELD_MAPPING = {
        # 題號
        "id": "題號",
        "qid": "題號",
        "question_id": "題號",
        "number": "題號",
        "no": "題號",
        # 題目
        "question": "題目",
        "content": "題目",
        "text": "題目",
        "stem": "題目",
        # 選項
        "options": "選項",
        "choices": "選項",
        "answers": "選項",
        "alternatives": "選項",
        # 正確答案
        "answer": "正確答案",
        "correct_answer": "正確答案",
        "correct": "正確答案",
        "ans": "正確答案",
        "key": "正確答案",
        # 詳解
        "explanation": "詳解",
        "exp": "詳解",
        "rationale": "詳解",
        "analysis": "詳解",
        "solution": "詳解",
        "解析": "詳解",
        "解釋": "詳解",
        # 題型
        "type": "題型",
        "qtype": "題型",
        "question_type": "題型",
        # 領域
        "domain": "領域",
        "category": "領域",
        "section": "領域",
        "topic": "領域",
        # 難度
        "difficulty": "難度",
        "level": "難度",
        # 標籤
        "tags": "標籤",
        "keywords": "標籤",
        # 情境
        "scenario": "情境",
        "context": "情境",
        "case": "情境",
        # 來源
        "source": "來源",
        "origin": "來源",
    }

    def __init__(self, cert: str = "custom"):
        self.cert = cert.upper()

    def convert(self, input_path: str, output_path: str, from_format: str,
                domain: str = "1", **kwargs):
        """主轉換入口"""
        input_path = Path(input_path)
        if not input_path.exists():
            raise FileNotFoundError(f"找不到輸入檔案: {input_path}")

        print(f"[INFO] 讀取 {from_format.upper()} 格式: {input_path}")

        if from_format == "csv":
            questions = self._from_csv(input_path, domain, **kwargs)
        elif from_format in ("xlsx", "excel"):
            questions = self._from_excel(input_path, domain, **kwargs)
        elif from_format == "json":
            questions = self._from_json(input_path, domain, **kwargs)
        elif from_format == "anki":
            questions = self._from_anki(input_path, domain, **kwargs)
        elif from_format == "txt":
            questions = self._from_txt(input_path, domain, **kwargs)
        else:
            raise ValueError(f"不支援的來源格式: {from_format}")

        print(f"[INFO] 成功解析 {len(questions)} 題")

        # 正規化並輸出
        normalized = self._normalize(questions, domain)
        self._save(normalized, output_path)
        print(f"[INFO] 已輸出標準格式: {output_path}")

    def _from_csv(self, path: Path, domain: str, **kwargs) -> List[Dict]:
        """從 CSV 讀取"""
        encoding = kwargs.get("encoding", "utf-8-sig")
        delimiter = kwargs.get("delimiter", ",")
        questions = []

        with open(path, "r", encoding=encoding, newline="") as f:
            # 自動偵測標題列
            sample = f.read(1024)
            f.seek(0)
            sniffer = csv.Sniffer()
            has_header = sniffer.has_header(sample)
            dialect = sniffer.sniff(sample, delimiters=delimiter)

            reader = csv.DictReader(f, dialect=dialect)
            if not has_header:
                # 無標題列，使用預設欄位名
                fieldnames = ["題號", "題目", "選項A", "選項B", "選項C", "選項D", "正確答案", "詳解", "領域", "題型"]
                f.seek(0)
                reader = csv.DictReader(f, fieldnames=fieldnames, dialect=dialect)

            for i, row in enumerate(reader):
                # 正規化欄位名
                norm_row = {self.FIELD_MAPPING.get(k.lower().strip(), k): v for k, v in row.items()}

                # 處理分散在多欄的選項
                options = {}
                for key in list(norm_row.keys()):
                    if key.startswith("選項") and len(key) > 2:
                        opt_key = key[-1].upper()  # 選項A -> A
                        options[opt_key] = norm_row.pop(key)

                if not options and "選項" in norm_row:
                    # 嘗試解析 JSON 字串
                    try:
                        options = json.loads(norm_row["選項"])
                    except:
                        pass

                norm_row["選項"] = options or {"A": "", "B": "", "C": "", "D": ""}

                # 確保必要欄位
                norm_row.setdefault("題號", f"{self.cert}-D{domain}-{i+1:03d}")
                norm_row.setdefault("領域", domain)
                norm_row.setdefault("題型", "單選題")

                questions.append(norm_row)

        return questions

    def _from_excel(self, path: Path, domain: str, **kwargs) -> List[Dict]:
        """從 Excel 讀取"""
        if not openpyxl:
            raise RuntimeError("需要安裝 openpyxl: pip install openpyxl")

        sheet_name = kwargs.get("sheet", 0)
        header_row = kwargs.get("header_row", 1)  # 1-based
        start_row = kwargs.get("start_row", header_row + 1)

        wb = openpyxl.load_workbook(path, read_only=True)
        ws = wb[sheet_name] if isinstance(sheet_name, str) else wb.worksheets[sheet_name]

        # 讀取標題列
        headers = []
        for cell in ws[header_row]:
            headers.append(self.FIELD_MAPPING.get(str(cell.value).lower().strip(), cell.value))

        questions = []
        for row_idx, row in enumerate(ws.iter_rows(min_row=start_row, values_only=True), start=start_row):
            if all(v is None for v in row):
                continue

            row_data = dict(zip(headers, row))

            # 處理選項欄位
            options = {}
            for key in list(row_data.keys()):
                if key and str(key).startswith("選項") and len(str(key)) > 2:
                    opt_key = str(key)[-1].upper()
                    options[opt_key] = row_data.pop(key)

            if not options and "選項" in row_data:
                try:
                    options = json.loads(str(row_data["選項"]))
                except:
                    pass

            row_data["選項"] = options or {"A": "", "B": "", "C": "", "D": ""}
            row_data.setdefault("題號", f"{self.cert}-D{domain}-{row_idx:03d}")
            row_data.setdefault("領域", domain)
            row_data.setdefault("題型", "單選題")

            questions.append(row_data)

        return questions

    def _from_json(self, path: Path, domain: str, **kwargs) -> List[Dict]:
        """從簡易 JSON 讀取（不同欄位名稱）"""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # 支援陣列或物件包裝
        if isinstance(data, dict):
            # 尋找陣列欄位
            for key in ["questions", "data", "items", "quiz", "bank"]:
                if key in data and isinstance(data[key], list):
                    data = data[key]
                    break
            else:
                data = [data]

        questions = []
        for i, item in enumerate(data):
            norm_item = {}
            for k, v in item.items():
                std_key = self.FIELD_MAPPING.get(k.lower(), k)
                norm_item[std_key] = v

            # 確保選項為物件
            if "選項" in norm_item and isinstance(norm_item["選項"], list):
                opts = norm_item["選項"]
                norm_item["選項"] = {chr(65+j): str(v) for j, v in enumerate(opts)}

            norm_item.setdefault("題號", f"{self.cert}-D{domain}-{i+1:03d}")
            norm_item.setdefault("領域", domain)
            norm_item.setdefault("題型", "單選題")

            questions.append(norm_item)

        return questions

    def _from_anki(self, path: Path, domain: str, **kwargs) -> List[Dict]:
        """從 Anki 牌組讀取"""
        if not genanki:
            raise RuntimeError("需要安裝 genanki: pip install genanki")

        # Anki 匯出為 .apkg 實際上是 SQLite，這裡簡化處理
        # 建議使用 anki-export 工具先轉為 JSON
        raise NotImplementedError("Anki .apkg 請先用 anki-export 轉為 JSON 再轉換")

    def _from_txt(self, path: Path, domain: str, **kwargs) -> List[Dict]:
        """從結構化文字讀取（簡易格式）"""
        content = path.read_text(encoding="utf-8")

        # 簡易格式範例：
        # Q: 題目內容
        # A: 選項A
        # B: 選項B
        # C: 選項C
        # D: 選項D
        # ANS: A
        # EXP: 詳解內容
        # ---
        questions = []
        blocks = content.split("---")

        for i, block in enumerate(blocks):
            block = block.strip()
            if not block:
                continue

            lines = block.split("\n")
            q_data = {"選項": {}}

            for line in lines:
                line = line.strip()
                if line.startswith("Q:") or line.startswith("題目:"):
                    q_data["題目"] = line.split(":", 1)[1].strip()
                elif line.startswith("A:") or line.startswith("選項A:"):
                    q_data["選項"]["A"] = line.split(":", 1)[1].strip()
                elif line.startswith("B:") or line.startswith("選項B:"):
                    q_data["選項"]["B"] = line.split(":", 1)[1].strip()
                elif line.startswith("C:") or line.startswith("選項C:"):
                    q_data["選項"]["C"] = line.split(":", 1)[1].strip()
                elif line.startswith("D:") or line.startswith("選項D:"):
                    q_data["選項"]["D"] = line.split(":", 1)[1].strip()
                elif line.startswith("ANS:") or line.startswith("答案:"):
                    q_data["正確答案"] = line.split(":", 1)[1].strip().upper()
                elif line.startswith("EXP:") or line.startswith("詳解:"):
                    q_data["詳解"] = line.split(":", 1)[1].strip()
                elif line.startswith("TYPE:") or line.startswith("題型:"):
                    q_data["題型"] = line.split(":", 1)[1].strip()

            if q_data.get("題目"):
                q_data.setdefault("題號", f"{self.cert}-D{domain}-{i+1:03d}")
                q_data.setdefault("領域", domain)
                q_data.setdefault("題型", "單選題")
                questions.append(q_data)

        return questions

    def _normalize(self, questions: List[Dict], domain: str) -> List[Dict]:
        """正規化為標準格式"""
        normalized = []

        for q in questions:
            # 確保選項格式
            options = q.get("選項", {})
            if isinstance(options, list):
                options = {chr(65+j): str(v) for j, v in enumerate(options)}
            elif isinstance(options, str):
                try:
                    options = json.loads(options)
                except:
                    options = {"A": options}

            # 確保選項鍵為大寫單字母
            clean_options = {}
            for k, v in options.items():
                key = str(k).strip().upper()
                if len(key) == 1 and key.isalpha():
                    clean_options[key] = str(v).strip()
                else:
                    # 嘗試提取字母
                    for ch in key:
                        if ch.isalpha():
                            clean_options[ch] = str(v).strip()
                            break

            # 如果選項鍵不連續，重新排序
            sorted_keys = sorted(clean_options.keys())
            final_options = {k: clean_options[k] for k in sorted_keys}

            # 正規化答案
            answer = str(q.get("正確答案", "")).strip().upper()
            # 若答案包含多個字母且無分隔，拆分
            if len(answer) > 1 and all(c in final_options for c in answer):
                pass  # 多選題格式 "ABC"
            elif answer not in final_options:
                # 嘗試匹配選項內容
                for k, v in final_options.items():
                    if answer in v or v in answer:
                        answer = k
                        break

            norm = {
                "題號": str(q.get("題號", "")).strip() or f"{self.cert}-D{domain}-{len(normalized)+1:03d}",
                "題目": str(q.get("題目", "")).strip(),
                "選項": final_options,
                "正確答案": answer,
                "詳解": str(q.get("詳解", "")).strip(),
                "題型": str(q.get("題型", "單選題")).strip(),
                "領域": str(q.get("領域", domain)).strip(),
                "難度": str(q.get("難度", "基礎")).strip(),
                "標籤": q.get("標籤", []) if isinstance(q.get("標籤"), list) else [],
                "情境": str(q.get("情境", "")).strip(),
                "來源": str(q.get("來源", "轉換匯入")).strip(),
                "建立時間": datetime.utcnow().isoformat() + "Z"
            }

            # 驗證基本完整性
            if not norm["題目"]:
                print(f"[WARN] 跳過空題目: {norm['題號']}")
                continue
            if not norm["選項"]:
                print(f"[WARN] 跳過無選項題目: {norm['題號']}")
                continue

            normalized.append(norm)

        return normalized

    def _save(self, questions: List[Dict], output_path: str):
        """儲存 JSON"""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(questions, f, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(description="題庫格式轉換工具")
    parser.add_argument("--from", dest="from_format", required=True,
                        choices=["csv", "xlsx", "excel", "json", "anki", "txt"],
                        help="來源格式")
    parser.add_argument("--input", required=True, help="輸入檔案路徑")
    parser.add_argument("--output", required=True, help="輸出 JSON 路徑")
    parser.add_argument("--cert", default="custom", help="認證代碼 (用於題號前綴)")
    parser.add_argument("--domain", default="1", help="領域編號")
    parser.add_argument("--encoding", default="utf-8-sig", help="CSV 編碼")
    parser.add_argument("--delimiter", default=",", help="CSV 分隔符")
    parser.add_argument("--sheet", default=0, help="Excel 工作表索引或名稱")
    parser.add_argument("--header-row", type=int, default=1, help="Excel 標題列 (1-based)")
    parser.add_argument("--start-row", type=int, default=2, help="Excel 資料起始列 (1-based)")

    args = parser.parse_args()

    converter = FormatConverter(args.cert)
    try:
        converter.convert(
            args.input, args.output, args.from_format, args.domain,
            encoding=args.encoding,
            delimiter=args.delimiter,
            sheet=args.sheet,
            header_row=args.header_row,
            start_row=args.start_row
        )
    except Exception as e:
        print(f"[ERROR] 轉換失敗: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()