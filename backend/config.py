#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
設定管理模組 — 統一管理所有 JSON 設定檔的讀寫
"""
import os, json, pathlib
from datetime import date

# ── 設定檔路徑 ────────────────────────────────────────────
UNIFIED_VOICE_CONFIG_FILE = 'unified_voice_config.json'
SYSTEM_SETTINGS_FILE = 'system_settings.json'
AI_CONFIG_FILE = 'ai_config.json'
EXAM_SIMULATION_CONFIG_FILE = 'exam_simulation_config.json'
TRANSLATION_CONFIG_FILE = 'translation_config.json'
VERSION_FILE = pathlib.Path("VERSION")

# ═══════════════════════════════════════════════════════════
# 工廠模式：產生標準的 load/save 函數對
# ═══════════════════════════════════════════════════════════

def _make_json_config(file_path, get_default=None):
    """Factory：為 JSON 設定檔產生一致的 load/save 函數對"""
    def load():
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return get_default() if get_default else {}
        except json.JSONDecodeError as e:
            print(f"[WARNING] 無法載入 {file_path}: {e}")
            return get_default() if get_default else {}

    def save(config):
        try:
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"[ERROR] 寫入 {file_path} 失敗: {e}")
            return False

    return load, save

# ═══════════════════════════════════════════════════════════
# 語音設定 (已遷移至 unified_voice_config.json，保留相容接口)
# ═══════════════════════════════════════════════════════════

def load_voice_settings():
    unified = load_unified_voice_config()
    gs = unified.get('global_settings', {})
    browser = unified.get('services', {}).get('browser_tts', {})
    voices = browser.get('voices', {})
    return {
        'rate': gs.get('rate', 1),
        'pitch': gs.get('pitch', 1),
        'lang': 'zh',
        'voice_zh': voices.get('zh', ''),
        'voice_en': voices.get('en', '')
    }

def save_voice_settings(settings):
    pass

# ═══════════════════════════════════════════════════════════
# 系統設定 (system_settings.json)
# ═══════════════════════════════════════════════════════════

load_system_settings, save_system_settings = _make_json_config(
    SYSTEM_SETTINGS_FILE,
    get_default=lambda: {
        'shuffle_options': True,
        'enable_ai_explain': True,
        'enable_tts': True,
        'enable_translate': True
    }
)

# ═══════════════════════════════════════════════════════════
# 統一語音設定 (unified_voice_config.json)
# ═══════════════════════════════════════════════════════════

_API_KEY_ENV_MAP = [
    ('TTS_GOOGLE_API_KEY',      'google_tts',    'api_key'),
    ('TTS_ELEVENLABS_API_KEY',  'elevenlabs_tts', 'api_key'),
    ('TTS_AZURE_API_KEY',       'azure_tts',     'api_key'),
    ('TTS_AZURE_REGION',        'azure_tts',     'region'),
]

def get_default_unified_voice_config():
    return {
        "voice_priority": [
            "browser_tts", "edge_tts", "google_tts", "azure_tts", "elevenlabs_tts"
        ],
        "global_settings": {
            "rate": 1.0, "pitch": 1.0, "volume": 1.0
        },
        "services": {
            "browser_tts": {
                "enabled": True, "name": "瀏覽器內建語音", "type": "browser",
                "voices": {"zh": "", "en": ""},
                "cost": "免費", "quality": "中等",
                "description": "使用瀏覽器內建的語音合成功能，完全免費且無使用限制"
            },
            "edge_tts": {
                "enabled": True, "name": "Microsoft Edge TTS", "type": "free",
                "daily_limit": 10000, "used_today": 0, "last_reset": "",
                "voices": {"zh": "zh-TW-HsiaoChenNeural", "en": "en-US-AriaNeural"},
                "cost": "免費", "quality": "高",
                "description": "Microsoft Edge 提供的免費TTS服務，每日10,000字符限制"
            },
            "google_tts": {
                "enabled": False, "name": "Google Cloud TTS", "type": "free_trial",
                "monthly_limit": 4000000, "used_this_month": 0, "last_reset": "",
                "api_key": "", "region": "",
                "voices": {"zh": "cmn-TW-Standard-A", "en": "en-US-Standard-C"},
                "cost": "免費試用", "quality": "高",
                "description": "Google Cloud 提供的TTS服務，每月4,000,000字符免費額度"
            },
            "azure_tts": {
                "enabled": False, "name": "Azure Cognitive Services", "type": "free_trial",
                "monthly_limit": 500000, "used_this_month": 0, "last_reset": "",
                "api_key": "", "region": "eastus",
                "voices": {"zh": "zh-TW-HsiaoChenNeural", "en": "en-US-AriaNeural"},
                "cost": "免費試用", "quality": "高",
                "description": "Azure 認知服務提供的TTS，每月500,000字符免費額度"
            },
            "elevenlabs_tts": {
                "enabled": False, "name": "ElevenLabs AI Voice", "type": "free_trial",
                "monthly_limit": 10000, "used_this_month": 0, "last_reset": "",
                "api_key": "",
                "voices": {"zh": "pNInz6obpgDQGcFmaJgB", "en": "21m00Tcm4TlvDq8ikWAM"},
                "cost": "免費試用", "quality": "最高",
                "description": "ElevenLabs AI 語音合成，每月10,000字符免費額度"
            }
        }
    }

def _apply_env_overrides(config):
    for env_var, service, field in _API_KEY_ENV_MAP:
        val = os.environ.get(env_var)
        if val:
            svc = config.get('services', {}).get(service)
            if svc is not None:
                svc[field] = val
    return config

_load_unified_voice_raw, save_unified_voice_config = _make_json_config(
    UNIFIED_VOICE_CONFIG_FILE,
    get_default=get_default_unified_voice_config
)

def load_unified_voice_config():
    return _apply_env_overrides(_load_unified_voice_raw())

def update_unified_voice_usage(service_id, characters_used):
    config = load_unified_voice_config()
    if not config or service_id not in config['services']:
        return False
    service = config['services'][service_id]
    service_type = service.get('type', 'browser')
    if service_type == 'browser':
        return True
    if service_type == 'free':
        service['used_today'] = service.get('used_today', 0) + characters_used
    elif service_type == 'free_trial':
        service['used_this_month'] = service.get('used_this_month', 0) + characters_used
    return save_unified_voice_config(config)

# ═══════════════════════════════════════════════════════════
# AI 設定 (ai_config.json)
# ═══════════════════════════════════════════════════════════

load_ai_config, save_ai_config = _make_json_config(
    AI_CONFIG_FILE,
    get_default=lambda: {
        "default_prompt": "請用繁體中文，以初學者的角度，透過{organization} {cert} 官方教材的內容，詳細解釋這道題目，並說明正確答案為何，以及其他選項為何錯誤。",
        "ai_services": {
            "perplexity": {
                "name": "Perplexity AI", "enabled": True,
                "url_template": "https://www.perplexity.ai/search?q={prompt}",
                "type": "web", "description": "強大的AI搜索引擎，提供準確的答案和引用來源"
            },
            "chatgpt": {
                "name": "ChatGPT", "enabled": True,
                "url_template": "https://chat.openai.com/?model=gpt-4o&q={prompt}",
                "type": "web", "description": "OpenAI的ChatGPT，支援多種模型"
            },
            "grok": {
                "name": "Grok", "enabled": True,
                "url_template": "https://grok.com/?q={prompt}",
                "type": "web", "description": "X平台的AI助手"
            }
        },
        "display_settings": {
            "button_position": "top_right", "show_service_selector": True,
            "default_service": "perplexity",
            "popup_window": {"width": 800, "height": 700, "features": "scrollbars=yes,resizable=yes"}
        }
    }
)

# ═══════════════════════════════════════════════════════════
# 翻譯引擎設定 (translation_config.json)
# ═══════════════════════════════════════════════════════════

def get_default_translation_config():
    return {
        "enabled": True,
        "timeout": 10,
        "cache_max": 2000,
        "rate_limit_cooldown": 60,
        "engines": [
            {
                "id": "mymemory",
                "name": "MyMemory（免費）",
                "type": "mymemory",
                "enabled": True,
                "url": "https://api.mymemory.translated.net/get",
                "api_key": ""
            },
            {
                "id": "google_free",
                "name": "Google 免費端點",
                "type": "google_free",
                "enabled": True,
                "url": "https://translate.googleapis.com/translate_a/single",
                "api_key": ""
            },
            {
                "id": "bing",
                "name": "Bing 翻譯",
                "type": "bing",
                "enabled": True,
                "url": "https://api.cognitive.microsofttranslator.com/translate",
                "api_key": "",
                "region": ""
            },
            {
                "id": "tencent_hy",
                "name": "騰訊翻譯（混元／免 Key）",
                "type": "tencent_hunyuan",
                "enabled": True,
                "url": "https://hunyuan.tencentcloudapi.com",
                "free_url": "https://transmart.qq.com/api/imt",
                "secret_id": "",
                "secret_key": "",
                "region": "ap-guangzhou",
                "model": "hunyuan-lite",
                "prompt": ""
            },
            {
                "id": "tencent_tmt",
                "name": "騰訊雲 TMT 翻譯",
                "type": "tencent_tmt",
                "enabled": False,
                "url": "https://tmt.tencentcloudapi.com",
                "free_url": "https://transmart.qq.com/api/imt",
                "secret_id": "",
                "secret_key": "",
                "region": "ap-guangzhou",
                "project_id": 0
            },
            {
                "id": "llm",
                "name": "自訂 LLM 翻譯",
                "type": "llm",
                "enabled": False,
                "url": "http://localhost:1234/v1/chat/completions",
                "api_key": "",
                "model": "",
                "prompt": ""
            }
        ]
    }

load_translation_config, save_translation_config = _make_json_config(
    TRANSLATION_CONFIG_FILE,
    get_default=get_default_translation_config
)

# ═══════════════════════════════════════════════════════════
# 仿真考試設定 (exam_simulation_config.json)
# ═══════════════════════════════════════════════════════════

load_exam_simulation_config, save_exam_simulation_config = _make_json_config(
    EXAM_SIMULATION_CONFIG_FILE,
    get_default=lambda: {
        "exam_configs": {
            "cissp": {
                "name": "CISSP 資安系統專家認證",
                "total_questions": 150, "time_limit": 180,
                "domains": {
                    "1": {"name": "安全與風險管理", "description": "Enterprise Governance、Information Security Strategy", "percentage": 16},
                    "2": {"name": "資產安全", "description": "Information Security Risk Assessment、Information Security Risk Response", "percentage": 10},
                    "3": {"name": "安全架構與工程", "description": "Information Security Program Development、Information Security Program Management", "percentage": 13},
                    "4": {"name": "通訊與網路安全", "description": "Incident Management Readiness、Incident Management Operations", "percentage": 13},
                    "5": {"name": "身分和存取管理 (IAM)", "description": "Incident Management Readiness、Incident Management Operations", "percentage": 13},
                    "6": {"name": "安全評估和測試", "description": "Incident Management Readiness、Incident Management Operations", "percentage": 12},
                    "7": {"name": "安全營運", "description": "Incident Management Readiness、Incident Management Operations", "percentage": 13},
                    "8": {"name": "軟體開發安全", "description": "Incident Management Readiness、Incident Management Operations", "percentage": 10}
                }
            }
        }
    }
)

# ═══════════════════════════════════════════════════════════
# 版本管理 (VERSION) — 文字檔，獨立處理
# ═══════════════════════════════════════════════════════════

def get_version():
    try:
        if VERSION_FILE.exists():
            return VERSION_FILE.read_text(encoding='utf-8').strip()
        else:
            VERSION_FILE.write_text('0.41', encoding='utf-8')
            return '0.41'
    except Exception as e:
        print(f"[ERROR] 讀取版本號失敗: {e}")
        return '0.41'

def update_version(new_version):
    try:
        VERSION_FILE.write_text(new_version, encoding='utf-8')
        print(f"[INFO] 版本號已更新為: {new_version}")
        return True
    except Exception as e:
        print(f"[ERROR] 更新版本號失敗: {e}")
        return False

def increment_version(version_type='patch'):
    current_version = get_version()
    parts = current_version.split('.')
    if len(parts) == 2:
        major, minor = int(parts[0]), int(parts[1])
        patch = 0
    elif len(parts) == 3:
        major, minor, patch = int(parts[0]), int(parts[1]), int(parts[2])
    else:
        major, minor, patch = 1, 3, 2
    if version_type == 'major':
        major += 1; minor = 0; patch = 0
    elif version_type == 'minor':
        minor += 1; patch = 0
    else:
        patch += 1
        if patch >= 99:
            minor += 1; patch = 0
    new_version = f"{major}.{minor}.{patch}"
    update_version(new_version)
    return new_version
