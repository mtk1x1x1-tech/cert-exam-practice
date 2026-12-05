#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
題庫自動產生主程式
支援多種 AI 服務：OpenAI、Anthropic、Google、本地模型、自訂端點
"""

import os
import sys
import json
import yaml
import argparse
import asyncio
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, asdict
from datetime import datetime
import hashlib

# 可選依賴
try:
    import openai
except ImportError:
    openai = None

try:
    import anthropic
except ImportError:
    anthropic = None

try:
    import google.generativeai as genai
except ImportError:
    genai = None

try:
    import requests
except ImportError:
    requests = None

from tqdm import tqdm


@dataclass
class Question:
    """標準題目資料結構"""
    題號: str
    題目: str
    選項: Dict[str, str]
    正確答案: str
    詳解: str
    題型: str = "單選題"
    領域: str = "1"
    難度: str = "基礎"
    標籤: List[str] = None
    情境: str = ""
    來源: str = "AI生成"
    建立時間: str = None

    def __post_init__(self):
        if self.標籤 is None:
            self.標籤 = []
        if self.建立時間 is None:
            self.建立時間 = datetime.utcnow().isoformat() + "Z"

    def to_dict(self) -> Dict:
        return asdict(self)

    def validate(self) -> List[str]:
        """驗證題目完整性，回傳錯誤訊息列表"""
        errors = []
        if not self.題號:
            errors.append("缺少題號")
        if not self.題目:
            errors.append("缺少題目內容")
        if not self.選項 or len(self.選項) < 2:
            errors.append("選項至少需要 2 個")
        if self.正確答案 not in self.選項:
            # 多選題答案可能是 "ABC" 格式
            if not all(c in self.選項 for c in self.正確答案):
                errors.append(f"正確答案 {self.正確答案} 不在選項中")
        if not self.詳解 or len(self.詳解) < 20:
            errors.append("詳解過短或缺失")
        if self.題型 not in ["單選題", "多選題", "複選題", "配對題", "排序題"]:
            errors.append(f"未知題型: {self.題型}")
        return errors


class AIClient:
    """統一 AI 服務客戶端"""

    def __init__(self, config: Dict):
        self.config = config
        self.provider = config.get("provider", "openai")
        self.model = config.get("model", "gpt-4o")
        self.temperature = config.get("temperature", 0.3)
        self.max_tokens = config.get("max_tokens", 3000)

        # 初始化各服務客戶端
        if self.provider == "openai" and openai:
            self.client = openai.OpenAI(api_key=config.get("api_key") or os.getenv("OPENAI_API_KEY"))
        elif self.provider == "anthropic" and anthropic:
            self.client = anthropic.Anthropic(api_key=config.get("api_key") or os.getenv("ANTHROPIC_API_KEY"))
        elif self.provider == "google" and genai:
            genai.configure(api_key=config.get("api_key") or os.getenv("GOOGLE_API_KEY"))
            self.client = genai.GenerativeModel(self.model)
        elif self.provider == "local":
            self.endpoint = config.get("local_endpoint", "http://localhost:1234/v1/chat/completions")
            self.api_key = config.get("api_key", "")
        else:
            raise ValueError(f"不支援的 AI 服務: {self.provider}")

    async def generate(self, prompt: str) -> str:
        """呼叫 AI 產生內容"""
        if self.provider == "openai":
            return await self._generate_openai(prompt)
        elif self.provider == "anthropic":
            return await self._generate_anthropic(prompt)
        elif self.provider == "google":
            return await self._generate_google(prompt)
        elif self.provider == "local":
            return await self._generate_local(prompt)
        else:
            raise ValueError(f"未實作的服務: {self.provider}")

    async def _generate_openai(self, prompt: str) -> str:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": "你是專業的資安認證出題專家，嚴格遵循輸出格式要求。"},
                {"role": "user", "content": prompt}
            ],
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            response_format={"type": "json_object"}
        )
        return response.choices[0].message.content

    async def _generate_anthropic(self, prompt: str) -> str:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            system="你是專業的資安認證出題專家，嚴格遵循輸出格式要求，只輸出有效 JSON。",
            messages=[{"role": "user", "content": prompt}]
        )
        return response.content[0].text

    async def _generate_google(self, prompt: str) -> str:
        response = await self.client.generate_content_async(
            prompt,
            generation_config=genai.types.GenerationConfig(
                temperature=self.temperature,
                max_output_tokens=self.max_tokens,
                response_mime_type="application/json"
            )
        )
        return response.text

    async def _generate_local(self, prompt: str) -> str:
        if not requests:
            raise RuntimeError("需要安裝 requests: pip install requests")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "你是專業的資安認證出題專家，嚴格遵循輸出格式要求。"},
                {"role": "user", "content": prompt}
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False
        }
        resp = requests.post(self.endpoint, headers=headers, json=payload, timeout=120)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]


class QuestionBankGenerator:
    """題庫產生器核心類別"""

    def __init__(self, config_path: str = "config.yaml"):
        self.config = self._load_config(config_path)
        self.ai_client = AIClient(self.config["ai_service"])
        self.quality_config = self.config.get("quality", {})
        self.generation_config = self.config.get("generation", {})

        # 載入 Prompt 模板
        self.prompts_dir = Path(__file__).parent / "prompts"
        self.base_prompt = self._load_prompt("base_prompt.txt")
        self.cert_prompts = {}
        for p in self.prompts_dir.glob("*_prompt.txt"):
            cert = p.stem.replace("_prompt", "")
            self.cert_prompts[cert] = self._load_prompt(p.name)

        # 載入 JSON Schema
        schema_path = Path(__file__).parent / "schemas" / "question_schema.json"
        if schema_path.exists():
            with open(schema_path, "r", encoding="utf-8") as f:
                self.schema = json.load(f)
        else:
            self.schema = None

    def _load_config(self, path: str) -> Dict:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)

    def _load_prompt(self, filename: str) -> str:
        path = self.prompts_dir / filename
        if path.exists():
            return path.read_text(encoding="utf-8")
        return ""

    def _build_prompt(self, cert: str, domain: str, material: str, count: int,
                      domain_name: str = "", domain_guidance: str = "") -> str:
        """組裝完整 Prompt"""
        # 選擇認證專用 prompt， fallback 到 base
        cert_prompt = self.cert_prompts.get(cert, self.base_prompt)

        # 取得認證中文名稱
        cert_names = {
            "cissp": "CISSP 認證資訊系統安全專家",
            "cism": "CISM 認證資訊安全經理",
            "cisa": "CISA 認證資訊系統審計師",
            "ceh": "CEH 認證道德駭客",
            "eci": "ECIH 電腦駭客事件處理師",
            "juniper": "Juniper 網路認證",
            "custom": "自訂領域認證"
        }
        cert_name = cert_names.get(cert.lower(), cert.upper())

        # 組裝 JSON Schema 範例
        schema_example = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "題號": {"type": "string", "example": f"{cert.upper()}-D{domain}-001"},
                    "題目": {"type": "string"},
                    "選項": {"type": "object", "additionalProperties": {"type": "string"}},
                    "正確答案": {"type": "string", "example": "A"},
                    "詳解": {"type": "string"},
                    "題型": {"type": "string", "enum": ["單選題", "多選題", "複選題", "配對題", "排序題"]},
                    "領域": {"type": "string", "example": domain},
                    "難度": {"type": "string", "enum": ["基礎", "進階", "高階"]},
                    "標籤": {"type": "array", "items": {"type": "string"}},
                    "情境": {"type": "string"},
                    "來源": {"type": "string", "example": "AI生成"},
                    "建立時間": {"type": "string", "format": "date-time"}
                },
                "required": ["題號", "題目", "選項", "正確答案", "詳解", "題型", "領域"]
            }
        }

        prompt = cert_prompt.format(
            cert_name=cert_name,
            cert=cert.upper(),
            domain=domain,
            domain_name=domain_name or f"領域 {domain}",
            domain_specific_guidance=domain_guidance or "請依據官方大綱核心概念出題",
            count=count,
            source_material=material,
            json_schema=json.dumps(schema_example, ensure_ascii=False, indent=2),
            language=self.generation_config.get("language", "zh-TW")
        )
        return prompt

    async def generate(self, cert: str, domain: str, material: str, count: int,
                       domain_name: str = "", domain_guidance: str = "") -> List[Question]:
        """產生題目"""
        prompt = self._build_prompt(cert, domain, material, count, domain_name, domain_guidance)

        print(f"[INFO] 正在呼叫 {self.ai_client.provider} ({self.ai_client.model}) 產生 {count} 題...")
        raw_response = await self.ai_client.generate(prompt)

        # 解析 JSON
        try:
            data = json.loads(raw_response)
        except json.JSONDecodeError as e:
            # 嘗試提取 JSON 區塊
            import re
            json_match = re.search(r'\[.*\]', raw_response, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group())
            else:
                raise ValueError(f"AI 回應非有效 JSON: {e}\n原始回應前 500 字: {raw_response[:500]}")

        # 轉換為 Question 物件並驗證
        questions = []
        for i, item in enumerate(data):
            # 確保題號格式
            if "題號" not in item or not item["題號"]:
                item["題號"] = f"{cert.upper()}-D{domain}-{i+1:03d}"
            item.setdefault("領域", domain)
            item.setdefault("題型", "單選題")
            item.setdefault("難度", "基礎")
            item.setdefault("標籤", [])
            item.setdefault("情境", "")
            item.setdefault("來源", "AI生成")
            item.setdefault("建立時間", datetime.utcnow().isoformat() + "Z")

            q = Question(**item)
            errors = q.validate()
            if errors:
                print(f"[WARN] 題目 {q.題號} 驗證失敗: {errors}")
                continue
            questions.append(q)

        print(f"[INFO] 成功產生 {len(questions)} 題（目標 {count} 題）")
        return questions

    def save(self, questions: List[Question], output_path: str):
        """儲存為 JSON 檔案"""
        output_data = [q.to_dict() for q in questions]
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(output_data, f, ensure_ascii=False, indent=2)
        print(f"[INFO] 已儲存至: {output_path}")


async def main():
    parser = argparse.ArgumentParser(description="資安認證題庫自動產生工具")
    parser.add_argument("--cert", required=True, help="認證類型: cissp/cism/cisa/ceh/ecih/juniper/custom")
    parser.add_argument("--domain", required=True, help="領域編號 (如: 1, 2, 3...)")
    parser.add_argument("--input", required=True, help="輸入素材檔案")
    parser.add_argument("--output", required=True, help="輸出 JSON 檔案路徑")
    parser.add_argument("--count", type=int, default=20, help="產生題數")
    parser.add_argument("--model", help="覆蓋模型名稱")
    parser.add_argument("--provider", help="覆蓋 AI 服務提供者")
    parser.add_argument("--local-endpoint", help="本地模型端點")
    parser.add_argument("--domain-name", help="領域中文名稱")
    parser.add_argument("--domain-guidance", help="領域出題指引")
    parser.add_argument("--config", default="config.yaml", help="設定檔路徑")

    args = parser.parse_args()

    # 讀取輸入素材
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"[ERROR] 找不到輸入檔案: {args.input}")
        sys.exit(1)
    material = input_path.read_text(encoding="utf-8")

    # 載入設定
    generator = QuestionBankGenerator(args.config)

    # 覆蓋模型設定
    if args.model:
        generator.ai_client.model = args.model
    if args.provider:
        generator.ai_client.provider = args.provider
    if args.local_endpoint:
        generator.ai_client.endpoint = args.local_endpoint

    # 產生題目
    questions = await generator.generate(
        cert=args.cert,
        domain=args.domain,
        material=material,
        count=args.count,
        domain_name=args.domain_name or "",
        domain_guidance=args.domain_guidance or ""
    )

    # 儲存
    generator.save(questions, args.output)

    # 顯示統計
    type_dist = {}
    diff_dist = {}
    for q in questions:
        type_dist[q.題型] = type_dist.get(q.題型, 0) + 1
        diff_dist[q.難度] = diff_dist.get(q.難度, 0) + 1
    print(f"[STAT] 題型分布: {type_dist}")
    print(f"[STAT] 難度分布: {diff_dist}")


if __name__ == "__main__":
    asyncio.run(main())