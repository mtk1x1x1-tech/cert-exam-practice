#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Flask 題庫系統：多認證、多題庫、歷史統計、回饋管理
改进版 - 解决重复题目问题
"""

from flask import send_from_directory, make_response, Flask, request, jsonify, render_template, Response, abort, send_file, redirect
import os, json, random, sqlite3, io, datetime, pathlib, csv, requests
try:
    from flask_compress import Compress
    _compress = True
except ImportError:
    Compress = None
    _compress = False
from collections import defaultdict, Counter
import threading, time
import hmac
from maintenance_manager import MaintenanceManager
from backend.services.catalog_service import catalog, CatalogError
from backend.data_admin_api import catalog_admin_bp
from backend.config import (
    load_system_settings, save_system_settings,
    load_unified_voice_config, save_unified_voice_config,
    get_default_unified_voice_config,
    update_unified_voice_usage,
    load_ai_config, save_ai_config,
    load_translation_config, save_translation_config,
    load_exam_simulation_config, save_exam_simulation_config,
    get_version, update_version, increment_version
)
from backend.services.translation_service import (
    translate_text as translate_text_with_config,
    translate_engine,
)
from backend.services.picker import (
    rr_pick, rr_pick_single_domain, rr_pick_proportional,
    detect_scenario_groups, expand_scenario_questions,
    get_question_usage_stats
)
from backend.services.tts_service import (
    synthesize_edge_tts, synthesize_google_tts,
    synthesize_azure_tts, synthesize_elevenlabs_tts
)

# ── 維護管理 ──────────────────────────────────────────
maintenance_mgr = MaintenanceManager()

# ── 基本參數 ────────────────────────────────────────────
QUESTION_DIR  = os.getenv("QUESTION_DIR", "./question_banks")
DB_PATH       = os.getenv("USAGE_DB",      "usage.db")
ADMIN_TOKEN   = os.getenv("ADMIN_TOKEN")
if not ADMIN_TOKEN:
    ADMIN_TOKEN = "admin"
    print("[WARN] 未設定環境變數 ADMIN_TOKEN，使用開發用預設值（生產環境請務必設定）")
HISTORY_FILE  = pathlib.Path("usage_history.json")
VERSION_FILE  = pathlib.Path("VERSION")
# 錯題筆記匯出目錄（Docker 部署會指向持久化磁碟，見 docker-compose.yml / entrypoint.sh）
NOTES_DIR     = os.getenv("NOTES_DIR", ".")
os.makedirs(NOTES_DIR, exist_ok=True)

# ── 證照 / 題庫 / 題目 目錄 ──────────────────────────────
# 題庫內容仍以 question_banks/*.json 為準；證照、題庫、題目索引、
# 前台可見性、垃圾桶與審計統一由 catalog 管理（usage.db）。

# ── SQLite: usage / wrong / feedback ───────────────────
def get_db():
    """獲取資料庫連接"""
    db = sqlite3.connect(DB_PATH, check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    return db

# 初始化資料庫結構（單次初始化，用完即關）
_init_conn = get_db()
_init_cur = _init_conn.cursor()
_init_cur.execute("CREATE TABLE IF NOT EXISTS question_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, question_id TEXT, source TEXT, status TEXT, UNIQUE(question_id, source))")
_init_cur.execute("CREATE TABLE IF NOT EXISTS usage (qid TEXT PRIMARY KEY, cnt INTEGER DEFAULT 0)")
_init_cur.execute("CREATE TABLE IF NOT EXISTS wrong  (qid TEXT PRIMARY KEY, wrong_cnt INTEGER DEFAULT 0)")
_init_cur.execute("CREATE TABLE IF NOT EXISTS questions (qid TEXT PRIMARY KEY, cert TEXT, bank TEXT, domain TEXT, scenario TEXT, content TEXT, last_sync TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
_init_cur.execute("""CREATE TABLE IF NOT EXISTS feedback (
      id   INTEGER PRIMARY KEY AUTOINCREMENT,
      qid  TEXT,
      msg  TEXT,
      cert TEXT,
      bank TEXT,
      ts   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""")
try: _init_cur.execute("ALTER TABLE feedback ADD COLUMN cert TEXT")
except: pass
try: _init_cur.execute("ALTER TABLE feedback ADD COLUMN bank TEXT")
except: pass
_init_conn.commit()
_init_conn.close()

# ── 初始化 catalog（首次啟動會自動遷移：指派 _uid、建立索引、修復舊索引） ──
_catalog_summary = catalog.init_catalog()
print(f"[INFO] 證照/題庫目錄已就緒: {_catalog_summary}")

class _ThreadSafeConnection:
    """Thread-safe wrapper: each thread gets its own connection."""
    _local = threading.local()

    def _get_conn(self):
        if not hasattr(self._local, 'conn'):
            self._local.conn = get_db()
        return self._local.conn

    def __getattr__(self, name):
        return getattr(self._get_conn(), name)

class _ThreadSafeCursor:
    """Thread-safe cursor: each thread gets its own cursor from the shared conn."""
    _local = threading.local()

    def _get_cur(self):
        if not hasattr(self._local, 'cur'):
            self._local.cur = conn.cursor()
        return self._local.cur

    def __getattr__(self, name):
        return getattr(self._get_cur(), name)

conn = _ThreadSafeConnection()
cur = _ThreadSafeCursor()

def normalize_question(q: dict) -> dict:
    """
    統一不同題庫的欄位名稱 (Normalization Layer)
    支援：正確答案/ans/correct_answer, 詳解/exp/explanation/解析/解釋
    """
    if not q or not isinstance(q, dict):
        return q
    
    # 標準化答案
    if "正確答案" not in q:
        q["正確答案"] = q.get("ans") or q.get("correct_answer") or q.get("answer") or ""
        
    # 標準化詳解
    if "詳解" not in q:
        q["詳解"] = q.get("exp") or q.get("explanation") or q.get("解析") or q.get("解釋") or ""
        
    # 標準化題目內容
    if "題目" not in q:
        q["題目"] = q.get("question") or ""
        
    # 標準化選項
    if "選項" not in q:
        q["選項"] = q.get("options") or {}
        
    # 標準化領域
    if "領域" not in q:
        q["領域"] = q.get("domain") or "1"
        
    # 確保題號一致性
    if "題號" not in q:
        q["題號"] = q.get("id") or q.get("qid") or ""
        
    return q

def _read_json_file(fpath: str):
    """嘗試多種編碼讀取 JSON 檔案，回傳 list/dict 或 None"""
    encodings = ['utf-8', 'utf-8-sig', 'gbk', 'gb2312', 'big5']
    for encoding in encodings:
        try:
            with open(fpath, 'r', encoding=encoding) as f:
                return json.load(f)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    try:
        with open(fpath, 'rb') as f:
            content = f.read()
        if content.startswith(b'\xef\xbb\xbf'):
            content = content[3:]
        return json.loads(content.decode('utf-8', errors='ignore'))
    except Exception:
        return None

def sync_questions_to_db(force=False):
    """相容舊呼叫：重建 catalog 索引（不再是 legacy questions 表同步）。"""
    report = catalog.reconcile(force=force)
    counts = {}
    for fn in (report.get("added_banks") or []):
        pass
    print(f"[INFO] 題庫索引同步完成: 新增題庫 {report.get('added_banks')}, 失效 {report.get('invalid')}")
    return counts

# ── 小工具 (新增 get_bank) ───────────────────────────────
from typing import Union

def get_bank(bank_fname: str) -> Union[list, None]:
    """取得題庫題目（僅前台可用：證照/題庫可見且未刪除、題目未隱藏、檔案可解析）。
    內容來源為 question_banks/*.json，由 catalog 統一管理快取。"""
    if not bank_fname:
        return None
    questions = catalog.get_bank(bank_fname, only_visible=True)
    if questions is None:
        return None
    return questions

def get_public_bank(bank_fname: str) -> Union[list, None]:
    """前台用：連不可見/已刪除/失效的題庫都直接回傳 None（供 API 回 404）。"""
    return get_bank(bank_fname)

def hide_answer(q:dict)->dict:
    q = normalize_question(q)
    d=q.copy()
    ans=d.pop("正確答案","")
    d.pop("詳解",None); d.pop("AI判斷",None)
    # 移除其他可能存在的異名詳解欄位以減少傳輸體積
    for alt in ["ans", "correct_answer", "answer", "exp", "explanation", "解析", "解釋"]:
        d.pop(alt, None)
    d["multi"] = q.get("題型") in {"複選題", "多選題"} or len(ans) > 1
    d["max_sel"] = q.get("最大選擇") or len(ans) or 1
    return d

def record_history(bank_fname:str, stats:dict):
    pref=bank_fname.split("_",1)[0].lower()
    entry={"timestamp":datetime.datetime.utcnow().isoformat() + "Z",
           "cert":bank_fname,
           "prefix":pref,
           "stats":stats}
    data=[]
    if HISTORY_FILE.exists():
        data=json.loads(HISTORY_FILE.read_text("utf-8"))
    data.append(entry)
    HISTORY_FILE.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")

# ── 管理員認證裝飾器 ─────────────────────────────
from functools import wraps

def admin_token_ok():
    """讀取 Authorization / query / form / JSON body 的 token 並做定時安全比較。"""
    token = (request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
             or request.args.get("token") or request.form.get("token") or "")
    if not token:
        data = request.get_json(silent=True)
        if isinstance(data, dict) and data.get("token"):
            token = str(data["token"]).strip()
    if not token or not ADMIN_TOKEN:
        return False
    return hmac.compare_digest(str(token), str(ADMIN_TOKEN))

def require_admin(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not admin_token_ok():
            abort(403)
        return f(*args, **kwargs)
    return decorated

# ── Voice Settings ────────────────────────────────────
app=Flask(__name__,template_folder="templates")
app.jinja_env.auto_reload = False
if _compress: Compress(app)
app.register_blueprint(catalog_admin_bp)

@app.errorhandler(CatalogError)
def _handle_catalog_error(e):
    """catalog 業務錯誤統一轉成對應 HTTP 狀態碼（避免外洩成 500）。"""
    return jsonify({"error": e.message, **e.extra}), e.status

# ── Config route factory ────────────────────────────
_CONFIG_ROUTES = [
    ('system_settings',       load_system_settings,       save_system_settings,       False),
    ('unified_voice_config',  load_unified_voice_config,  save_unified_voice_config,  False),
    ('ai_config',             load_ai_config,              save_ai_config,             False),
]

def _register_config_routes():
    for route, load_fn, save_fn, check_empty in _CONFIG_ROUTES:
        @app.route(f'/{route}', methods=['GET'], endpoint=f'get_{route}')
        def get_config(load_fn=load_fn, check_empty=check_empty, route=route):
            config = load_fn()
            if check_empty and not config:
                return jsonify({'error': f'{route} 不存在'}), 404
            return jsonify(config)

        @app.route(f'/{route}', methods=['POST'], endpoint=f'save_{route}')
        @require_admin
        def save_config(save_fn=save_fn, route=route):
            data = request.json
            if save_fn(data):
                return jsonify({'status': 'success'})
            return jsonify({'error': '儲存失敗'}), 500

_register_config_routes()

# ── 仿真考試配置（來源：catalog 證照考試設定） ──────────
@app.route('/exam_simulation_config', methods=['GET'])
def get_exam_simulation_config_route():
    """前台只取得可見證照的考試設定；管理員（含 token）可取得全部。"""
    include_hidden = admin_token_ok()
    return jsonify(catalog.get_exam_config(include_hidden=include_hidden))

@app.route('/exam_simulation_config', methods=['POST'])
@require_admin
def save_exam_simulation_config_route():
    data = request.get_json(silent=True)
    try:
        catalog.save_exam_config(data)
        return jsonify({'status': 'success'})
    except CatalogError as e:
        return jsonify({'error': e.message, **e.extra}), e.status
    except Exception as e:
        print(f"[ERROR] 儲存仿真考試配置失敗: {e}")
        return jsonify({'error': '儲存失敗'}), 500

# 翻譯引擎設定含 API Key／Secret，讀寫都需要管理員權限
@app.route('/translation_config', methods=['GET'])
@require_admin
def get_translation_config_route():
    return jsonify(load_translation_config())

@app.route('/translation_config', methods=['POST'])
@require_admin
def save_translation_config_route():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': '設定格式錯誤'}), 400
    if 'engines' in data and not isinstance(data['engines'], list):
        return jsonify({'error': 'engines 必須是陣列'}), 400
    if save_translation_config(data):
        return jsonify({'status': 'success'})
    return jsonify({'error': '儲存失敗'}), 500

@app.route('/version', methods=['GET'])
def get_version_route():
    """獲取當前版本號"""
    version = get_version()
    return jsonify({
        'version': version,
        'timestamp': datetime.datetime.utcnow().isoformat() + "Z"
    })

@app.route('/version', methods=['POST'])
@require_admin
def update_version_route():
    """更新版本號"""
    data = request.json or {}
    new_version = data.get('version')
    version_type = data.get('type', 'patch')  # major, minor, patch
    
    if new_version:
        # 手動設定版本號
        if update_version(new_version):
            return jsonify({
                'status': 'success', 
                'version': new_version,
                'message': f'版本號已手動更新為 {new_version}'
            })
        else:
            return jsonify({'error': '版本號更新失敗'}), 500
    else:
        # 自動遞增版本號
        new_version = increment_version(version_type)
        return jsonify({
            'status': 'success', 
            'version': new_version,
            'message': f'版本號已自動遞增為 {new_version} ({version_type})'
        })

@app.route('/api/proxy_ai_explain', methods=['POST'])
def proxy_ai_explain():
    """代理 AI 解釋請求以解決 CORS 問題"""
    import requests
    data = request.json
    
    # 從前端請求中獲取真實的 AI 服務 API URL
    # 注意：為了安全，真實的 URL 應該從後端配置中讀取，而不是由前端提供。
    # 這裡我們暫時硬編碼，但理想情況下應從 ai_config.json 讀取。
    ai_service_url = "http://192.168.10.135:1234/v1/chat/completions"

    try:
        # 將請求轉發到 AI 服務
        response = requests.post(
            ai_service_url,
            json=data,
            headers={'Content-Type': 'application/json'},
            timeout=60  # 設置較長的超時時間
        )
        response.raise_for_status()  # 如果請求失敗，則引發 HTTPError

        # 將 AI 服務的回應直接回傳給前端
        return jsonify(response.json()), response.status_code

    except requests.exceptions.RequestException as e:
        # 處理網絡錯誤
        return jsonify({'error': f'無法連接到 AI 服務: {str(e)}'}), 502
    except Exception as e:
        # 處理其他未知錯誤
        return jsonify({'error': f'代理請求時發生錯誤: {str(e)}'}), 500

@app.route('/ai_explain', methods=['POST'])
def ai_explain():
    """AI解釋API - 支援API調用方式，含題庫答案驗證與糾錯"""
    data = request.json
    question_text = data.get('question', '')
    options = data.get('options', {})
    bank_answer = data.get('answer', '')  # 題庫提供的答案
    cert = data.get('cert', '')
    domain = data.get('domain', '1')
    service_id = data.get('service', 'perplexity')
    
    if not question_text:
        return jsonify({'error': '題目內容不能為空'}), 400
    
    # 載入AI配置
    ai_config = load_ai_config()
    
    # 檢查服務是否存在且啟用
    if service_id not in ai_config['ai_services']:
        return jsonify({'error': f'AI服務 {service_id} 不存在'}), 400
    
    service = ai_config['ai_services'][service_id]
    if not service.get('enabled'):
        return jsonify({'error': f'AI服務 {service_id} 未啟用'}), 400
    
    # 構建prompt（使用專用 explanation_prompt，帶入題庫答案）
    prompt_template = ai_config.get('explanation_prompt', ai_config.get('default_prompt', ''))
    
    # 獲取組織名稱
    cert_to_org = {
        'cisa': 'ISACA', 
        'cissp': 'ISC2',
        'ecih': 'EC-Council',
        'juniper': 'Juniper'
    }
    organization = cert_to_org.get(cert.lower(), '相關')
    
    # 替換prompt中的變數（包含題庫答案）
    prompt = prompt_template.format(
        organization=organization,
        cert=cert.upper(),
        question=question_text,
        options=json.dumps(options, ensure_ascii=False),
        answer=bank_answer,
        domain=domain
    )
    
    # 根據服務類型處理
    if service['type'] == 'web':
        # Web服務，返回URL
        import urllib.parse
        encoded_prompt = urllib.parse.quote(prompt)
        url = service['url_template'].format(prompt=encoded_prompt)
        
        return jsonify({
            'type': 'web',
            'url': url,
            'service_name': service['name'],
            'prompt': prompt
        })
    
    elif service['type'] == 'api':
        # API服務，發送請求
        try:
            response_data = call_ai_api(service, prompt)
            # 取得 LLM 回傳的文字內容
            content_text = ''
            try:
                content_text = response_data['choices'][0]['message']['content']
            except Exception:
                content_text = str(response_data)
            
            # 自動回寫到題庫（若該題原本無詳解），改走 catalog
            bank_fname = request.json.get('_bank', '')
            question_id = request.json.get('_qid', '')
            question_uid = request.json.get('_uid', '')
            if bank_fname and (question_id or question_uid):
                try:
                    uid = catalog.resolve_uid(bank_fname, uid=question_uid, qid=question_id)
                    catalog.update_explanation(bank_fname, content_text, uid=uid, only_if_empty=True)
                    print(f"[INFO] AI 解析已自動回寫至 {bank_fname} uid {uid}")
                except Exception as save_err:
                    print(f"[WARNING] 自動回寫失敗: {save_err}")
            
            return jsonify({
                'type': 'api',
                'response': content_text,  # 純文字，非 JSON
                'service_name': service['name'],
                'bank_answer': bank_answer
            })
        except Exception as e:
            return jsonify({'error': f'API調用失敗: {str(e)}'}), 500
    
    else:
        return jsonify({'error': '不支援的服務類型'}), 400


@app.route('/api/translate', methods=['POST'])
def api_translate():
    """後端翻譯代理：依 translation_config.json 的引擎順序逐一嘗試"""
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    from_lang = (data.get('from') or 'auto').strip()
    to_lang = (data.get('to') or 'zh-TW').strip()

    if not text:
        return jsonify({'error': '翻譯文字不能為空'}), 400

    config = load_translation_config()
    try:
        result = translate_text_with_config(text, from_lang, to_lang, config)
        return jsonify(result)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except RuntimeError as e:
        attempts = getattr(e, 'attempts', [])
        status = 429 if getattr(e, 'rate_limited', False) else 502
        return jsonify({'error': str(e), 'attempts': attempts}), status
    except Exception as e:
        print(f"[ERROR] 翻譯代理失敗: {e}")
        return jsonify({'error': f'翻譯代理失敗: {str(e)}'}), 500


@app.route('/api/translate/test', methods=['POST'])
@require_admin
def api_translate_test():
    """管理後台測試單一翻譯引擎（可測試未啟用的引擎）"""
    data = request.get_json(silent=True) or {}
    engine_id = (data.get('engine_id') or '').strip()
    text = (data.get('text') or '').strip()
    from_lang = (data.get('from') or 'auto').strip()
    to_lang = (data.get('to') or 'zh-TW').strip()

    if not engine_id:
        return jsonify({'error': '缺少 engine_id'}), 400
    if not text:
        return jsonify({'error': '翻譯文字不能為空'}), 400

    config = load_translation_config()
    engines = config.get('engines') or []
    engine = next((e for e in engines if e.get('id') == engine_id), None)
    # 允許管理頁直接帶入尚未儲存的引擎設定做測試
    override = data.get('engine')
    if isinstance(override, dict):
        engine = {**(engine or {}), **override, 'id': engine_id}
    if not engine:
        return jsonify({'error': f'找不到翻譯引擎: {engine_id}'}), 404

    timeout = data.get('timeout') or config.get('timeout') or 10
    started = time.time()
    try:
        translated = translate_engine(text, from_lang, to_lang, engine, engine_id, timeout)
        return jsonify({
            'translated': translated,
            'engine': engine_id,
            'engine_name': engine.get('name') or engine_id,
            'engine_type': engine.get('type'),
            'elapsed_ms': int((time.time() - started) * 1000),
        })
    except Exception as e:
        return jsonify({'error': str(e), 'engine': engine_id}), 502


@app.post('/api/save_explanation')
@require_admin
def save_explanation():
    """將 AI 解析寫回題庫 JSON 的詳解欄位（改走 catalog，統一快取與索引）"""
    data = request.get_json(silent=True) or {}
    bank = data.get('bank')
    qid = data.get('qid')
    uid = data.get('uid')
    explanation = data.get('explanation')

    if not explanation or (not uid and not (bank and qid)):
        return jsonify({'error': '缺少參數 bank/qid/uid/explanation'}), 400

    try:
        uid = catalog.resolve_uid(bank, uid=uid, qid=qid)
        result = catalog.update_explanation(bank or "", explanation, uid=uid)
        try:
            from performance_enhancer import performance_enhancer as pe
            pe.clear_cache()
        except Exception:
            pass
        return jsonify({'status': 'success', 'message': '解析已存回題庫', 'uid': uid, 'updated': result.get('updated')})
    except CatalogError as e:
        return jsonify({'error': e.message, **e.extra}), e.status
    except Exception as e:
        print(f"[ERROR] 寫回解析失敗: {e}")
        return jsonify({'error': str(e)}), 500

def call_ai_api(service_config, prompt):
    """調用AI API"""
    import requests
    
    endpoint = service_config.get('api_endpoint')
    api_key = service_config.get('api_key', '')
    headers = service_config.get('headers', {})
    request_format = service_config.get('request_format', {})
    
    if not endpoint:
        raise Exception('API端點未設置')
    
    print(f"[DEBUG] 調用AI API: {endpoint}")
    print(f"[DEBUG] API金鑰: {'已設定' if api_key else '未設定'}")
    
    # 準備headers
    prepared_headers = {}
    for key, value in headers.items():
        if '{api_key}' in str(value) and api_key:
            prepared_headers[key] = value.format(api_key=api_key)
        else:
            prepared_headers[key] = value
    
    # 如果有API金鑰且headers中沒有Authorization，自動添加
    if api_key and 'Authorization' not in prepared_headers:
        prepared_headers['Authorization'] = f'Bearer {api_key}'
    
    print(f"[DEBUG] 請求Headers: {prepared_headers}")
    
    # 準備請求體
    request_body = request_format.copy()
    
    # 替換prompt
    if 'messages' in request_body:
        for message in request_body['messages']:
            if 'content' in message and '{prompt}' in str(message['content']):
                message['content'] = str(message['content']).format(prompt=prompt)
    
    # 確保messages欄位存在且不為空
    if 'messages' not in request_body or not request_body['messages']:
        request_body['messages'] = [
            {
                "role": "user",
                "content": prompt
            }
        ]
    
    # 確保每個message都有必要的欄位
    for message in request_body['messages']:
        if 'role' not in message:
            message['role'] = 'user'
        if 'content' not in message or not message['content']:
            message['content'] = prompt
    
    print(f"[DEBUG] 請求體: {request_body}")
    
    try:
        # 發送請求
        response = requests.post(
            endpoint,
            headers=prepared_headers,
            json=request_body,
            timeout=30
        )
        
        print(f"[DEBUG] 回應狀態碼: {response.status_code}")
        print(f"[DEBUG] 回應內容: {response.text[:500]}...")
        
        if response.status_code == 200:
            return response.json()
        else:
            raise Exception(f'API返回錯誤: {response.status_code} - {response.text}')
            
    except requests.exceptions.ConnectionError as e:
        raise Exception(f'無法連接到API服務器: {endpoint} - {str(e)}')
    except requests.exceptions.Timeout as e:
        raise Exception(f'API請求超時: {str(e)}')
    except Exception as e:
        raise Exception(f'API調用失敗: {str(e)}')

@app.route('/tts_synthesize', methods=['POST'])
def tts_synthesize():
    """TTS語音合成API - 支援統一語音配置"""
    data = request.json
    text = data.get('text', '')
    lang = data.get('lang', 'zh')
    custom_service = data.get('service')  # 指定特定服務
    custom_voice = data.get('voice')      # 指定特定語音
    rate = data.get('rate', 1.0)          # 語音速度
    pitch = data.get('pitch', 1.0)        # 聲調
    volume = data.get('volume', 1.0)      # 音量
    
    if not text:
        return jsonify({'error': '文本不能為空'}), 400
    
    # 載入統一語音配置
    unified_config = load_unified_voice_config()
    
    # 如果指定了特定服務，使用指定的服務
    if custom_service:
        if custom_service == 'browser_tts':
            return jsonify({
                'use_browser': True,
                'text': text,
                'lang': lang,
                'rate': rate,
                'pitch': pitch,
                'volume': volume,
                'voice': custom_voice or unified_config['services']['browser_tts']['voices'].get(lang, ''),
                'message': '使用瀏覽器內建語音'
            })
        else:
            # 使用指定的TTS服務
            return handle_tts_service(custom_service, text, lang, rate, pitch, volume, custom_voice)
    
    # 按優先順序嘗試可用的服務
    for service_id in unified_config['voice_priority']:
        service_config = unified_config['services'].get(service_id)
        if not service_config or not service_config.get('enabled'):
            continue
            
        if service_id == 'browser_tts':
            return jsonify({
                'use_browser': True,
                'text': text,
                'lang': lang,
                'rate': rate,
                'pitch': pitch,
                'volume': volume,
                'voice': service_config['voices'].get(lang, ''),
                'message': '使用瀏覽器內建語音'
            })
        else:
            try:
                return handle_tts_service(service_id, text, lang, rate, pitch, volume)
            except Exception as e:
                print(f"[WARNING] 語音服務 {service_id} 失敗: {e}")
                continue
    
    # 所有服務都失敗，回退到瀏覽器語音
    return jsonify({
        'use_browser': True,
        'text': text,
        'lang': lang,
        'rate': rate,
        'pitch': pitch,
        'volume': volume,
        'voice': '',
        'message': '所有TTS服務不可用，回退到瀏覽器內建語音'
    })

def handle_tts_service(service_id, text, lang, rate=1.0, pitch=1.0, volume=1.0, custom_voice=None):
    """處理TTS服務請求"""
    
    # 獲取統一語音配置
    unified_config = load_unified_voice_config()
    service_config = unified_config['services'].get(service_id)
    
    if not service_config:
        return jsonify({
            'error': f'服務 {service_id} 不存在',
            'fallback_to_browser': True,
            'message': '將使用瀏覽器內建語音'
        }), 200
    
    # 檢查服務是否可用
    if not service_config.get('enabled'):
        return jsonify({
            'error': f'服務 {service_id} 未啟用',
            'fallback_to_browser': True
        }), 200
    
    # 如果指定了自定義語音，臨時替換語音設定
    if custom_voice:
        service_config = service_config.copy()
        service_config['voices'] = service_config['voices'].copy()
        service_config['voices'][lang] = custom_voice
    
    try:
        # 根據服務類型調用相應的TTS API
        if service_id == 'edge_tts':
            audio_data = synthesize_edge_tts(text, lang, service_config)
        elif service_id == 'google_tts':
            audio_data = synthesize_google_tts(text, lang, service_config)
        elif service_id == 'azure_tts':
            audio_data = synthesize_azure_tts(text, lang, service_config)
        elif service_id == 'elevenlabs_tts':
            audio_data = synthesize_elevenlabs_tts(text, lang, service_config)
        else:
            raise Exception(f"不支援的TTS服務: {service_id}")
        
        if audio_data:
            # 更新使用量
            update_unified_voice_usage(service_id, len(text))
            
            # 返回音頻數據（base64編碼）
            import base64
            audio_base64 = base64.b64encode(audio_data).decode('utf-8')
            return jsonify({
                'success': True,
                'audio': audio_base64,
                'service': service_id,
                'service_name': service_config.get('name', service_id)
            })
        else:
            raise Exception("TTS合成失敗")
            
    except Exception as e:
        print(f"[ERROR] TTS合成錯誤: {e}")
        # 如果TTS服務失敗，返回fallback指示
        return jsonify({
            'error': str(e),
            'fallback_to_browser': True,
            'message': '外部TTS服務失敗，將使用瀏覽器內建語音'
        }), 200



@app.route("/")
def home():
    system_settings = load_system_settings()
    return render_template("index.html", system_settings=system_settings)

@app.get("/certs")
def certs():  # 前台：僅回傳可見且有可用題庫的證照（id、name、領域數）
    try:
        return jsonify(catalog.list_certs_public())
    except Exception as e:
        print(f"[ERROR] 獲取認證清單失敗: {e}")
        return jsonify([])

@app.route('/admin/edit_question')
def edit_question_page():
    """舊題目修改頁已整併到證照與題庫管理頁，保留轉址避免既有連結失效。"""
    params = {k: v for k, v in request.args.items() if k in ("bank", "qid", "cert", "token")}
    from urllib.parse import urlencode
    return redirect(f"/admin/question_banks?{urlencode(params)}", code=302)

@app.get("/api/question")
@require_admin
def get_single_question():
    """獲取單一題目詳情（管理用，含答案與詳解）。"""
    bank = request.args.get("bank", "")
    qid  = request.args.get("qid", "")
    uid  = request.args.get("uid", "")

    if not bank and not uid:
        return jsonify({"error": "缺少必要參數"}), 400

    try:
        if uid:
            rec = catalog.get_question_admin(uid)
            return jsonify(rec.get("question") or {})
        try:
            uid = catalog.resolve_uid(bank, qid=qid)
        except CatalogError as e:
            return jsonify({"error": e.message, **e.extra}), e.status
        rec = catalog.get_question_admin(uid)
        return jsonify(rec.get("question") or {})
    except Exception as e:
        print(f"[ERROR] 獲取題目詳情失敗: {e}")
        return jsonify({"error": str(e)}), 500

@app.post("/api/save_question")
@require_admin
def save_question():
    """相容舊版題目編輯：改走 catalog（uid 優先，其次 bank+qid）。"""
    data_req = request.get_json(silent=True) or {}
    bank = data_req.get("bank")
    qid  = data_req.get("qid")
    uid  = data_req.get("uid") or (data_req.get("question") or {}).get("_uid")
    updated_q = data_req.get("question")

    if not updated_q or (not uid and not (bank and qid)):
        return jsonify({"error": "缺少必要資料"}), 400

    try:
        uid = catalog.resolve_uid(bank, uid=uid, qid=qid)
        result = catalog.update_question(uid, updated_q)
        try:
            from performance_enhancer import performance_enhancer as pe
            pe.clear_cache()
        except Exception as pe_err:
            print(f"[WARNING] 清除快取失敗: {pe_err}")
        return jsonify({"status": "success", "message": "題目已成功儲存", "uid": result["uid"], "qid": result["qid"]})
    except CatalogError as e:
        return jsonify({"error": e.message, **e.extra}), e.status
    except Exception as e:
        print(f"[ERROR] 儲存題目失敗: {e}")
        return jsonify({"error": str(e)}), 500

@app.get("/banks")
def banks():
    return jsonify(catalog.list_banks_public(request.args.get("cert", "")))

@app.get("/questions")
def questions():
    # 仿真考試配置（來源：catalog 證照考試設定）
    exam_config = catalog.get_exam_config().get('exam_configs', {})

    simulation_mode = request.args.get("simulation_mode") == "1"
    cert_name = ""

    try:
        print(f"[DEBUG] 收到請求參數: {dict(request.args)}")
        bank_name = request.args.get("bank")

        # 前台只能取得：可見證照下、可見、未刪除、可解析的題庫
        qs = get_bank(bank_name)
        if qs is None:
            return jsonify({"error": f"Bank '{bank_name}' not found"}), 404

        rec = catalog.get_bank_record(bank_name) or {}
        cert_name = str(rec.get("cert_id", "")).lower()

        # 仿真模式：以證照考試設定覆蓋題數
        if simulation_mode and cert_name in exam_config:
            config = exam_config[cert_name]
            print(f"[INFO] 仿真模式 - 證照: {cert_name}, 配置題數: {config.get('question_count')}")
            count = config.get('question_count', 10)
        else:
            count = int(request.args.get("count", 10))
        domains = [str(x) for x in request.args.get("domains","").split(",") if x.isdigit()]
        wrong_only = request.args.get("wrong_only")=="1"
        ratios_str = request.args.get("ratios")
        is_simulation_mode = request.args.get("simulation_mode")=="1"
        
        print(f"[DEBUG] 解析後參數: bank={bank_name}, count={count}, domains={domains}, wrong_only={wrong_only}, ratios_str={ratios_str}, simulation_mode={is_simulation_mode}")
    except Exception as e:
        print(f"[ERROR] 參數解析失敗: {e}")
        return jsonify({"error": f"參數解析失敗: {str(e)}"}), 400

    ratios = {}
    if ratios_str:
        try:
            for part in ratios_str.split(","):
                domain, _, percent = part.partition(":")
                if domain and percent:
                    ratios[domain] = float(percent)
        except:
            ratios = {}

    # 篩選條件 (注意：domains 可能是字串也可能是整數，統一轉字串比較)
    if wrong_only:
        cur.execute("SELECT qid FROM wrong WHERE wrong_cnt>0")
        wset={str(r[0]) for r in cur.fetchall()}
        qs=[q for q in qs if str(q.get("題號")) in wset]
    # A mixed practice test has no per-question domain classification.
    if qs and all(str(q.get("領域")) == "0" for q in qs):
        ratios = {}
    elif domains:
        qs=[q for q in qs if str(q.get("領域")) in domains]
    
    if not qs: 
        return jsonify({"error":"無符合題目"}),400
    
    try:
        # 選題
        picked_ids = rr_pick([str(q.get("題號")) for q in qs], count, qs, ratios=ratios if ratios else None, is_simulation_mode=is_simulation_mode, db_cursor=cur, db_conn=conn, bank_name=bank_name)
        
        # 題目內容一律以題庫檔（catalog 快取）為準，不再讀 legacy questions 表，
        # 避免不同題庫相同題號互相覆蓋內容。
        by_qid = {}
        for q in qs:
            if isinstance(q, dict):
                by_qid.setdefault(str(q.get("題號")), q)
        chosen = []
        for pid in picked_ids:
            q = by_qid.get(str(pid))
            if q is not None:
                chosen.append({**q, 'source': bank_name})
        
        # 檢測情境題組並標記
        scenario_groups = detect_scenario_groups(chosen)
        for i, question in enumerate(chosen):
            qid = str(question.get("題號"))
            question["is_scenario_question"] = False
            question["scenario_group"] = None
            question["scenario_position"] = None
            question["scenario_total"] = None
            
            # 檢查是否屬於情境組
            for group_key, group_questions in scenario_groups.items():
                if any(str(q.get("題號")) == qid for q in group_questions):
                    question["is_scenario_question"] = True
                    question["scenario_group"] = group_key
                    question["scenario_position"] = next(
                        j for j, q in enumerate(group_questions) 
                        if str(q.get("題號")) == qid
                    )
                    question["scenario_total"] = len(group_questions)
                    break
        
        # 顯示最終選取的領域分布
        final_distribution = Counter([q["領域"] for q in chosen])
        print("最終選取的領域分布：", dict(final_distribution))
        
        # 最终验证选择结果的唯一性
        selected_qids = [str(q["題號"]) for q in chosen]
        if len(selected_qids) != len(set(selected_qids)):
            print(f"[ERROR] 最终返回的题目包含重复！重复的题目ID: {[qid for qid in selected_qids if selected_qids.count(qid) > 1]}")
            # 强制去重，保持原有顺序
            seen = set()
            unique_chosen = []
            for q in chosen:
                qid = str(q["題號"])
                if qid not in seen:
                    unique_chosen.append(q)
                    seen.add(qid)
            chosen = unique_chosen
            print(f"[INFO] 已强制去重，最终返回 {len(chosen)} 题")
        
        # 如果去重後題目數量不足，補充題目
        if len(chosen) < count:
            remaining_needed = count - len(chosen)
            used_qids = set(str(q["題號"]) for q in chosen)
            available_qs = [q for q in qs if str(q["題號"]) not in used_qids]
            
            if available_qs and remaining_needed > 0:
                additional_count = min(remaining_needed, len(available_qs))
                additional_qs = available_qs[:additional_count]
                chosen.extend(additional_qs)
                print(f"[INFO] 補充了 {additional_count} 題，最終返回 {len(chosen)} 題")
        
        print(f"[DEBUG] 選題成功，返回 {len(chosen)} 題")
        
        # 學習模式判斷：如果是學習模式，則不隱藏答案
        learning_mode = request.args.get("learning_mode") == "1"
        if learning_mode:
            print("[INFO] 學習模式：返回包含答案的原始題目。")
            return jsonify(chosen)
        else:
            return jsonify([hide_answer(q) for q in chosen])
        
    except Exception as e:
        print(f"[ERROR] 選題過程失敗: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"選題失敗: {str(e)}"}), 500

@app.route('/mark_question_completed', methods=['POST'])
def mark_question_completed():
    question_id = request.form.get('question_id')
    source = request.form.get('source')
    status = request.form.get('status')

    if not all([question_id, source, status]):
        return jsonify(success=False, message='Missing parameters'), 400

    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("INSERT INTO question_usage (question_id, source, status) VALUES (?, ?, ?) ON CONFLICT(question_id, source) DO UPDATE SET status=excluded.status", (question_id, source, status))
        conn.commit()
        conn.close()
        return jsonify(success=True)
    except sqlite3.Error as e:
        return jsonify(success=False, message=str(e)), 500

@app.post("/submit")
def submit():
    bank_name = request.args.get("bank")
    qs = get_bank(bank_name)
    if qs is None: return jsonify({"error": f"Bank '{bank_name}' not found"}), 400
    payload=request.get_json(silent=True) or []
    results, stats = [], {}
    
    for it in payload:
        qid=str(it.get("題號",""))
        user_answer = it.get("作答","")
        ref=next((q for q in qs if str(q["題號"])==qid),None)
        if not ref: continue
        
        # 檢查題型
        question_type = ref.get("題型", "單選題")
        correct_answer = ref.get("正確答案", "")
        dom = ref["領域"]
        
        # 根據題型處理答案比較
        if question_type == "配對題":
            # 配對題：用戶答案是配對關係的JSON字符串
            try:
                if isinstance(user_answer, str):
                    user_pairs = json.loads(user_answer) if user_answer else {}
                else:
                    user_pairs = user_answer or {}
                
                if isinstance(correct_answer, str):
                    correct_pairs = json.loads(correct_answer)
                else:
                    correct_pairs = correct_answer
                
                # 比較配對關係
                right = user_pairs == correct_pairs
                user_answer_display = json.dumps(user_pairs, ensure_ascii=False)
                correct_answer_display = json.dumps(correct_pairs, ensure_ascii=False)
                
            except (json.JSONDecodeError, TypeError) as e:
                print(f"[ERROR] 配對題答案解析失敗: {e}")
                right = False
                user_answer_display = str(user_answer)
                correct_answer_display = str(correct_answer)
                
        elif question_type == "排序題":
            # 排序題：用戶答案是排序後的列表
            try:
                if isinstance(user_answer, str):
                    user_order = json.loads(user_answer) if user_answer else []
                else:
                    user_order = user_answer or []
                
                if isinstance(correct_answer, str):
                    correct_order = json.loads(correct_answer)
                else:
                    correct_order = correct_answer
                
                # 比較排序順序
                right = user_order == correct_order
                user_answer_display = json.dumps(user_order, ensure_ascii=False)
                correct_answer_display = json.dumps(correct_order, ensure_ascii=False)
                
            except (json.JSONDecodeError, TypeError) as e:
                print(f"[ERROR] 排序題答案解析失敗: {e}")
                right = False
                user_answer_display = str(user_answer)
                correct_answer_display = str(correct_answer)
                
        else:
            # 單選題、複選題：原有邏輯
            ua_set = set(user_answer) if isinstance(user_answer, str) else set(str(user_answer))
            corr = set(correct_answer) if isinstance(correct_answer, str) else set(str(correct_answer))
            right = (ua_set == corr)
            user_answer_display = "".join(sorted(ua_set))
            correct_answer_display = "".join(sorted(corr))
        
        # 統計
        stats.setdefault(dom,{"總題數":0,"答對":0})
        stats[dom]["總題數"]+=1
        if right: 
            stats[dom]["答對"]+=1
        else: 
            cur.execute("INSERT INTO wrong(qid,wrong_cnt) VALUES(?,1) ON CONFLICT(qid) DO UPDATE SET wrong_cnt=wrong_cnt+1",(qid,))
        
        # 結果
        results.append({
            "題號": qid,
            "題型": question_type,
            "使用者答案": user_answer_display,
            "正確答案": correct_answer_display,
            "正確與否": right,
            "詳解": ref.get("詳解","")
        })
    
    conn.commit()
    for d,s in stats.items(): s["正確率"]=round(s["答對"]/s["總題數"]*100,2)
    record_history(bank_name, stats)
    return jsonify({"結果":results,"統計":stats})

@app.route("/stats", methods=["POST"])
def get_stats():
    """獲取答題統計數據"""
    try:
        data = request.get_json() or {}
        cert = data.get("cert", "")
        bank = data.get("bank", "")
        selected_domains = data.get("domains", [])
        
        if not cert or not bank:
            return jsonify({"統計": {}})
        
        # 載入題庫
        questions = get_bank(bank)
        if not questions:
            return jsonify({"統計": {}})
        
        # 獲取所有題目ID
        all_qids = [str(q["題號"]) for q in questions]
        
        # 獲取答題記錄
        placeholders = ",".join("?" * len(all_qids))
        cur.execute(f"""
            SELECT qid, correct, total FROM (
                SELECT question_id AS qid,
                       SUM(CASE WHEN status = 'correct' THEN 1 ELSE 0 END) as correct,
                       COUNT(*) as total
                FROM question_usage
                WHERE question_id IN ({placeholders}) AND source = ?
                GROUP BY question_id
            )
        """, tuple(all_qids) + (bank,))
        
        usage_stats = {qid: {"correct": correct, "total": total} 
                      for qid, correct, total in cur.fetchall()}
        
        # 按領域統計
        domain_stats = defaultdict(lambda: {"答對": 0, "總題數": 0})
        
        for q in questions:
            qid = str(q["題號"])
            domain = q["領域"]
            
            # 如果指定了領域，只統計選定的領域
            if selected_domains and domain not in selected_domains:
                continue
                
            stats = usage_stats.get(qid, {"correct": 0, "total": 0})
            domain_stats[domain]["答對"] += stats["correct"]
            domain_stats[domain]["總題數"] += stats["total"]
        
        # 計算正確率
        for domain, stats in domain_stats.items():
            if stats["總題數"] > 0:
                stats["正確率"] = round((stats["答對"] / stats["總題數"]) * 100, 1)
            else:
                stats["正確率"] = 0
        
        return jsonify({"統計": dict(domain_stats)})
        
    except Exception as e:
        print(f"[ERROR] 統計查詢失敗: {e}")
        return jsonify({"統計": {}})

@app.get("/history")
def history():
    p=request.args.get("cert","").lower()
    if not HISTORY_FILE.exists(): return jsonify([])
    data=json.loads(HISTORY_FILE.read_text("utf-8"))
    hit=[e for e in data if
         e.get("prefix")==p or
         e.get("cert","").lower()==p or
         e.get("cert","").lower().startswith(p+"_") or
         e.get("cert","").lower().startswith(p+".")]
    return jsonify(hit)

# ── Feedback & Admin ──────────────────────────────────
@app.post("/feedback")
def feedback():
    j=request.get_json(silent=True) or {}
    qid=str(j.get("qid","")); msg=(j.get("msg") or "").strip()
    cert=str(j.get("cert","")); bank=str(j.get("bank",""))
    if not qid or not msg: return jsonify({"error":"缺少參數"}),400
    cur.execute("INSERT INTO feedback(qid,msg,cert,bank) VALUES(?,?,?,?)",(qid,msg,cert,bank)); conn.commit()
    return jsonify({"msg":"received"})

@app.get("/admin")
def admin_page():
    return render_template("admin_feedback.html")

@app.get("/admin/voice")
def unified_voice_admin():
    """統一語音系統管理頁面"""
    return render_template("unified_voice_admin.html")

@app.route('/browser_voices', methods=['GET'])
def get_browser_voices():
    """取得瀏覽器可用語音列表的API端點"""
    # 這個端點主要是為了前端JavaScript調用
    # 實際的語音列表需要在前端通過speechSynthesis.getVoices()獲取
    return jsonify({
        'message': '請在前端使用 speechSynthesis.getVoices() 獲取瀏覽器語音列表',
        'example_usage': 'const voices = speechSynthesis.getVoices();'
    })

@app.get("/admin/ai")
def ai_admin():
    """AI功能管理頁面"""
    return render_template("ai_admin.html")

@app.get("/admin/translation")
def translation_admin():
    """翻譯引擎管理頁面"""
    return render_template("translation_admin.html")

@app.get("/admin/exam_simulation")
def exam_simulation_admin():
    """仿真考試配置管理頁面"""
    return render_template("exam_simulation_admin.html")

@app.get("/admin/question_banks")
def question_bank_admin_page():
    """證照與題庫管理頁面（新增/修改/刪除、前台隱藏、題目管理）"""
    return render_template("admin_question_banks.html")

@app.get("/admin/feedback")
def fb_json():
    # 移除Admin Token要求，讓題目回饋列表更容易存取
    cur.execute("SELECT id,qid,msg,cert,bank,ts FROM feedback ORDER BY id DESC")
    return jsonify([dict(zip(("id","qid","msg","cert","bank","ts"),r)) for r in cur.fetchall()])

@app.get("/admin/feedback.csv")
def fb_csv():
    # 移除Admin Token要求，讓CSV下載更容易存取
    cur.execute("SELECT id,qid,msg,cert,bank,ts FROM feedback ORDER BY id DESC")
    buf=io.StringIO(); csv.writer(buf).writerows([("id","qid","msg","cert","bank","ts"),*cur.fetchall()])
    return Response(buf.getvalue(),mimetype="text/csv",
        headers={"Content-Disposition":"attachment; filename=feedback.csv"})

# ── 管理：快速重載與重啟 ───────────────────────────
@app.post('/admin/reload_templates')
@require_admin
def admin_reload_templates():
    if not admin_token_ok():
        abort(403)
    try:
        app.jinja_env.cache.clear()
        return jsonify({"status":"success","message":"模板快取已清除"})
    except Exception as e:
        return jsonify({"status":"error","message":str(e)}), 500

@app.post('/admin/clear_bank_cache')
@require_admin
def admin_clear_bank_cache():
    try:
        catalog.clear_cache()
        try:
            from performance_enhancer import performance_enhancer as pe
            pe.clear_cache()
        except Exception:
            pass
        return jsonify({"status":"success","message":"題庫快取已清除"})
    except Exception as e:
        return jsonify({"status":"error","message":str(e)}), 500

@app.post('/admin/sync')
@require_admin
def admin_sync():
    try:
        force = request.args.get('force') == '1'
        report = catalog.reconcile(force=force)
        counts = {}
        for rec in catalog.list_banks_admin():
            counts[rec["filename"]] = rec.get("question_count")
        return jsonify({"status":"success","message":"題庫已同步","force":force,"counts":counts,
                        "added_banks": report.get("added_banks"), "invalid": report.get("invalid")})
    except Exception as e:
        return jsonify({"status":"error","message":str(e)}), 500

@app.post('/admin/restart')
@require_admin
def admin_restart():
    # 先回應前端，再延遲退出，由外部進程管理器拉起
    def _delayed_exit():
        time.sleep(1.0)
        # 優先嘗試 werkzeug 的 shutdown（若存在）
        try:
            func = request.environ.get('werkzeug.server.shutdown')
            if func:
                func()
                return
        except Exception:
            pass
        os._exit(0)
    threading.Thread(target=_delayed_exit, daemon=True).start()
    return jsonify({"status":"success","message":"系統將於數秒內重啟（需外部監控）"})

# ── 歷史統計相關API ───────────────────────────
@app.get("/admin/history")
def get_history():
    """獲取答題歷史統計數據"""
    cert = request.args.get('cert', 'cissp')
    
    try:
        if HISTORY_FILE.exists():
            with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                all_history = json.load(f)
            
            # 過濾指定認證的歷史記錄 - 兼容舊格式和新格式
            cert_history = []
            for entry in all_history:
                # 新格式：有 prefix 欄位
                if 'prefix' in entry:
                    if entry.get('prefix') == cert:
                        cert_history.append(entry)
                # 舊格式：沒有 prefix 欄位，從 cert 欄位推導
                else:
                    cert_file = entry.get('cert', '')
                    if cert_file.lower().startswith(cert + '_') or cert_file.lower().startswith(cert + '.'):
                        # 為舊記錄添加 prefix 欄位
                        entry['prefix'] = cert_file.split('_')[0].lower() if '_' in cert_file else cert_file.split('.')[0].lower()
                        cert_history.append(entry)
            
            return jsonify(cert_history)
        else:
            return jsonify([])
    except Exception as e:
        print(f"載入歷史數據錯誤: {e}")
        return jsonify([])

@app.get("/admin/clear_history")
@require_admin
def clear_history():
    """清空指定認證的歷史記錄"""
    cert = request.args.get('cert', 'cissp')
    
    try:
        if HISTORY_FILE.exists():
            with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                all_history = json.load(f)
            
            # 計算要清空的記錄數 - 兼容舊格式和新格式
            cert_records = []
            remaining_history = []
            
            for entry in all_history:
                should_remove = False
                # 新格式：有 prefix 欄位
                if 'prefix' in entry:
                    if entry.get('prefix') == cert:
                        should_remove = True
                # 舊格式：沒有 prefix 欄位，從 cert 欄位推導
                else:
                    cert_file = entry.get('cert', '')
                    if cert_file.lower().startswith(cert + '_') or cert_file.lower().startswith(cert + '.'):
                        should_remove = True
                
                if should_remove:
                    cert_records.append(entry)
                else:
                    remaining_history.append(entry)
            
            count = len(cert_records)
            
            with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
                json.dump(remaining_history, f, ensure_ascii=False, indent=2)
            
            return jsonify({"status": "success", "count": count, "message": f"已清空 {cert.upper()} 的 {count} 筆記錄"})
        else:
            return jsonify({"status": "success", "count": 0, "message": "沒有歷史記錄需要清空"})
    except Exception as e:
        print(f"清空歷史數據錯誤: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

# ── Reset (optional) ───────────────────────────
@app.post("/reset_usage")
@require_admin
def reset_usage():
    cur.execute("UPDATE usage SET cnt=0"); conn.commit()
    return jsonify({"msg":"usage cleared"})

@app.post("/reset_wrong")
@require_admin
def reset_wrong():
    cur.execute("UPDATE wrong SET wrong_cnt=0"); conn.commit()
    return jsonify({"msg":"wrong cleared"})

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(app.root_path, 'static/icons'),
                               'icon-192.png', mimetype='image/png')

@app.route('/service-worker-enhanced.js')
def sw_enhanced_js():
    resp = send_from_directory(os.path.dirname(__file__), 'service-worker-enhanced.js')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Content-Type'] = 'application/javascript'
    return resp

@app.route('/manifest.webmanifest')
def manifest_json():
    resp = send_from_directory(os.path.dirname(__file__), 'manifest.webmanifest')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Content-Type'] = 'application/manifest+json'
    return resp

@app.route('/offline.html')
def offline_page():
    return send_from_directory(os.path.dirname(__file__), 'offline.html')

# ── 智能錯題筆記功能 ──────────────────────────────────
@app.route('/wrong_notes_generator')
def wrong_notes_generator_page():
    """錯題筆記生成器頁面"""
    return render_template('wrong_notes_generator_v2.html')

@app.route('/wrong_notes_preview', methods=['POST'])
def wrong_notes_preview():
    """預覽錯題統計"""
    try:
        data = request.get_json() or {}
        cert = data.get('cert', None)
        bank = data.get('bank', None)
        
        # 從資料庫獲取錯題記錄
        wrong_questions = get_wrong_questions_from_db(cert, bank)
        
        if not wrong_questions:
            return jsonify({
                'success': False,
                'message': '沒有找到錯題記錄'
            })
        
        domain_stats = Counter(q['domain'] for q in wrong_questions)
        
        preview_data = {
            'total_questions': len(wrong_questions),
            'total_wrong_count': sum(q['wrong_count'] for q in wrong_questions),
            'avg_wrong_per_question': sum(q['wrong_count'] for q in wrong_questions) / len(wrong_questions),
            'domain_distribution': dict(domain_stats),
            'high_frequency_questions': len([q for q in wrong_questions if q['wrong_count'] >= 3])
        }
        
        return jsonify({
            'success': True,
            'data': preview_data
        })
        
    except Exception as e:
        print(f"[ERROR] 錯題預覽失敗: {e}")
        return jsonify({
            'success': False,
            'message': f'預覽失敗: {str(e)}'
        })

@app.route('/generate_wrong_notes', methods=['POST'])
def generate_wrong_notes():
    """生成智能錯題筆記"""
    try:
        data = request.get_json() or {}
        cert = data.get('cert', None)
        bank = data.get('bank', None)
        domains = data.get('domains', [])
        include_ai = data.get('include_ai', True)
        export_format = data.get('format', 'html')
        batch_mode = data.get('batch_mode', False)
        complete_processing = data.get('complete_processing', False)  # 新增：完整處理模式
        
        # 獲取錯題記錄
        wrong_questions = get_wrong_questions_from_db(cert, bank, domains)
        
        if not wrong_questions:
            return jsonify({
                'success': False,
                'message': '沒有找到錯題記錄'
            })
        
        if complete_processing:
            # 完整處理模式：分批處理所有題目，最後合併
            return process_complete_wrong_notes(wrong_questions, cert, bank, domains, include_ai, export_format)
        else:
            # 原有的單批次處理
            if batch_mode:
                # 限制每個領域最多10題
                limited_questions = []
                domain_counts = {}
                
                for q in wrong_questions:
                    domain = q['domain']
                    if domain not in domain_counts:
                        domain_counts[domain] = 0
                    
                    if domain_counts[domain] < 10:
                        limited_questions.append(q)
                        domain_counts[domain] += 1
                
                wrong_questions = limited_questions
                print(f"[INFO] 批次模式：限制為 {len(wrong_questions)} 題")
            
            # 生成筆記數據
            notes_data = generate_notes_data(wrong_questions, cert, bank, include_ai, batch_mode)
            
            if export_format == 'html':
                timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
                domain_suffix = f"_{'_'.join(domains)}" if domains else ""
                filename = f"wrong_notes_{cert or 'all'}{domain_suffix}_{timestamp}.html"
                filepath = export_notes_to_html(notes_data, filename)
                
                return jsonify({
                    'success': True,
                    'message': f'成功生成 {len(wrong_questions)} 道錯題的複習筆記',
                    'download_url': f'/download_notes/{filename}',
                    'filename': filename,
                    'stats': notes_data['summary']
                })
            else:
                return jsonify({
                    'success': True,
                    'data': notes_data
                })
            
    except Exception as e:
        print(f"[ERROR] 生成錯題筆記失敗: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': f'生成錯題筆記失敗: {str(e)}'
        })

def process_complete_wrong_notes(wrong_questions, cert, bank, domains, include_ai, export_format):
    """完整處理模式：分批處理所有題目，最後合併成一個檔案"""
    try:
        print(f"[INFO] 開始完整處理模式，總題目數：{len(wrong_questions)}")
        
        # 分批處理，每批10題
        batch_size = 10
        batches = []
        
        for i in range(0, len(wrong_questions), batch_size):
            batch = wrong_questions[i:i + batch_size]
            batches.append(batch)
        
        print(f"[INFO] 分為 {len(batches)} 批次處理")
        
        # 處理每個批次
        all_processed_questions = []
        batch_analyses = []
        
        for batch_idx, batch_questions in enumerate(batches):
            print(f"[INFO] 處理第 {batch_idx + 1}/{len(batches)} 批次，{len(batch_questions)} 題")
            
            if include_ai:
                # 為這批題目進行AI分析
                batch_analysis = analyze_question_batch(batch_questions, batch_idx + 1)
                batch_analyses.append(batch_analysis)
                
                # 為每個題目添加AI分析
                for i, question in enumerate(batch_questions):
                    if i < len(batch_analysis.get('individual_analyses', [])):
                        question['ai_analysis'] = batch_analysis['individual_analyses'][i]
            
            all_processed_questions.extend(batch_questions)
        
        # 生成整體分析
        overall_analysis = ""
        domain_analyses = {}
        
        if include_ai and batch_analyses:
            print("[INFO] 生成整體分析...")
            overall_analysis = generate_overall_analysis_from_batches(all_processed_questions, batch_analyses)
            
            # 生成領域分析
            domain_stats = Counter(q['domain'] for q in all_processed_questions)
            for domain in domain_stats.keys():
                domain_questions = [q for q in all_processed_questions if q['domain'] == domain]
                domain_analyses[f'domain_{domain}'] = generate_domain_analysis_from_questions(domain, domain_questions)
        
        # 組合最終數據
        domain_stats = Counter(q['domain'] for q in all_processed_questions)
        total_wrong_count = sum(q['wrong_count'] for q in all_processed_questions)
        
        final_notes_data = {
            'generated_time': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'cert': cert or '所有認證',
            'bank': bank or '所有題庫',
            'domains': domains,
            'processing_mode': 'complete',
            'total_batches': len(batches),
            'summary': {
                'total_questions': len(all_processed_questions),
                'total_wrong_count': total_wrong_count,
                'avg_wrong_per_question': total_wrong_count / len(all_processed_questions) if all_processed_questions else 0,
                'domain_distribution': dict(domain_stats)
            },
            'wrong_questions': all_processed_questions,
            'ai_analysis': {
                'overall': overall_analysis,
                **domain_analyses
            }
        }
        
        if export_format == 'html':
            timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            domain_suffix = f"_{'_'.join(domains)}" if domains else ""
            filename = f"wrong_notes_complete_{cert or 'all'}{domain_suffix}_{timestamp}.html"
            filepath = export_notes_to_html(final_notes_data, filename)
            
            return jsonify({
                'success': True,
                'message': f'成功完整處理 {len(all_processed_questions)} 道錯題，分 {len(batches)} 批次處理',
                'download_url': f'/download_notes/{filename}',
                'filename': filename,
                'stats': final_notes_data['summary'],
                'processing_info': {
                    'total_batches': len(batches),
                    'batch_size': batch_size,
                    'processing_mode': 'complete'
                }
            })
        else:
            return jsonify({
                'success': True,
                'data': final_notes_data
            })
            
    except Exception as e:
        print(f"[ERROR] 完整處理模式失敗: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': f'完整處理失敗: {str(e)}'
        })

@app.route('/download_notes/<filename>')
def download_notes(filename):
    """下載錯題筆記檔案"""
    try:
        safe_name = os.path.basename(filename)
        return send_from_directory(NOTES_DIR, safe_name, as_attachment=True, download_name=safe_name)
    except Exception as e:
        return f"下載失敗: {str(e)}", 404

def get_wrong_questions_from_db(cert=None, bank=None, domains=None):
    """從資料庫獲取錯題記錄"""
    wrong_questions = []
    
    try:
        # 查詢錯題記錄
        cur.execute("SELECT qid, wrong_cnt FROM wrong WHERE wrong_cnt > 0")
        wrong_records = cur.fetchall()
        
        if not wrong_records:
            return []
        
        # 統計錯誤次數
        wrong_stats = {}
        for qid, wrong_cnt in wrong_records:
            wrong_stats[qid] = wrong_cnt
        
        # 從題庫中獲取完整題目資料
        # 只掃描前台可見的證照與題庫（隐藏/刪除/失效題庫不列入錯題筆記）
        cert_ids = [cert] if cert else [c["id"] for c in catalog.list_certs_public()]
        for cert_id in cert_ids:
            for bank_name in catalog.list_banks_public(cert_id):
                # 如果指定了題庫，進行過濾
                if bank and bank_name != bank:
                    continue
                
                # 動態載入題庫
                questions = get_bank(bank_name)
                if not questions:
                    continue
                    
                for question in questions:
                    qid = str(question.get('題號', ''))
                    if qid in wrong_stats:
                        wrong_question = {
                            'cert': bank_name.split('_')[0].upper(),
                            'bank': bank_name,
                            'question_id': qid,
                            'question_text': question.get('題目', ''),
                            'correct_answer': question.get('正確答案', ''),
                            'options': question.get('選項', {}),
                            'explanation': question.get('詳解', ''),
                            'domain': str(question.get('領域', '未分類')),  # 確保領域是字符串
                            'wrong_count': wrong_stats[qid],
                            'last_wrong_date': datetime.datetime.now().strftime('%Y-%m-%d')
                        }
                        wrong_questions.append(wrong_question)
        
        # 如果指定了領域，進行過濾
        if domains:
            wrong_questions = [q for q in wrong_questions if str(q['domain']) in [str(d) for d in domains]]
        
        # 按錯誤次數排序
        wrong_questions.sort(key=lambda x: x['wrong_count'], reverse=True)
        
    except Exception as e:
        print(f"[ERROR] 從資料庫獲取錯題失敗: {e}")
    
    return wrong_questions

def generate_notes_data(wrong_questions, cert, bank, include_ai, batch_mode=False):
    """生成筆記數據"""
    domain_stats = Counter(q['domain'] for q in wrong_questions)
    total_wrong_count = sum(q['wrong_count'] for q in wrong_questions)
    
    notes_data = {
        'generated_time': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'cert': cert or '所有認證',
        'bank': bank or '所有題庫',
        'summary': {
            'total_questions': len(wrong_questions),
            'total_wrong_count': total_wrong_count,
            'avg_wrong_per_question': total_wrong_count / len(wrong_questions) if wrong_questions else 0,
            'domain_distribution': dict(domain_stats)
        },
        'wrong_questions': wrong_questions,
        'ai_analysis': {}
    }
    
    if include_ai:
        print("🤖 正在進行AI分析...")
        
        if batch_mode:
            print("   - 批次模式：優化AI分析範圍")
            # 批次模式：限制AI分析範圍，避免超時
            
            # 只分析主要領域（題目數最多的1-2個領域）
            main_domains = [domain for domain, count in domain_stats.most_common(2)]
            
            # 整體分析（簡化版）
            notes_data['ai_analysis']['overall'] = analyze_overall_pattern_batch(wrong_questions)
            
            # 領域分析（只分析主要領域）
            for domain in main_domains:
                domain_questions = [q for q in wrong_questions if q['domain'] == domain]
                if len(domain_questions) <= 8:  # 限制領域題目數
                    notes_data['ai_analysis'][f'domain_{domain}'] = analyze_domain_pattern_batch(domain, domain_questions)
            
            # 高頻錯題分析（最多3題）
            high_freq_questions = [q for q in wrong_questions if q['wrong_count'] >= 3][:3]
            for i, q in enumerate(high_freq_questions):
                q['ai_analysis'] = analyze_single_question_batch(q)
        else:
            # 完整模式
            # 整體分析
            notes_data['ai_analysis']['overall'] = analyze_overall_pattern(wrong_questions)
            
            # 領域分析
            for domain in domain_stats.keys():
                notes_data['ai_analysis'][f'domain_{domain}'] = analyze_domain_pattern(domain, wrong_questions)
            
            # 高頻錯題分析
            high_freq_questions = [q for q in wrong_questions if q['wrong_count'] >= 3]
            for i, q in enumerate(high_freq_questions[:5]):  # 只分析前5道
                q['ai_analysis'] = analyze_single_question(q)
    
    return notes_data

def analyze_overall_pattern(wrong_questions):
    """分析整體錯題模式"""
    if not wrong_questions:
        return "沒有錯題記錄"
    
    total_wrong = len(wrong_questions)
    domain_stats = Counter(q['domain'] for q in wrong_questions)
    avg_wrong_count = sum(q['wrong_count'] for q in wrong_questions) / total_wrong
    main_weak_domains = [str(domain) for domain, count in domain_stats.most_common(3)]
    high_frequency_errors = [q for q in wrong_questions if q['wrong_count'] >= 3]
    
    prompt = f"""作為資訊安全認證考試專家，請分析用戶的整體錯題模式：

總錯題數：{total_wrong}
平均錯誤次數：{avg_wrong_count:.1f}
主要錯誤領域：{', '.join(main_weak_domains)}
高頻錯題數量：{len(high_frequency_errors)}

領域分布：
{chr(10).join([f"- {str(domain)}: {count}題" for domain, count in domain_stats.most_common()])}

請提供：
1. 整體學習狀況評估
2. 主要知識盲點識別
3. 個人化學習計劃建議
4. 考試準備策略
5. 複習時間分配建議

請用繁體中文回答，提供系統性的改進方案。"""
    
    return call_local_ai(prompt)

def analyze_domain_pattern(domain, wrong_questions):
    """分析領域錯題模式"""
    domain_questions = [q for q in wrong_questions if q['domain'] == domain]
    total_wrong = len(domain_questions)
    avg_wrong_count = sum(q['wrong_count'] for q in domain_questions) / total_wrong if total_wrong > 0 else 0
    most_wrong_questions = sorted(domain_questions, key=lambda x: x['wrong_count'], reverse=True)[:3]
    
    summary = f"""領域：{domain}
錯題總數：{total_wrong}
平均錯誤次數：{avg_wrong_count:.1f}
最常錯的題目：
"""
    
    for i, q in enumerate(most_wrong_questions, 1):
        summary += f"{i}. {q['question_text'][:50]}... (錯誤{q['wrong_count']}次)\n"
    
    prompt = f"""作為資訊安全認證考試專家，請分析用戶在「{domain}」領域的錯題模式：

{summary}

請提供：
1. 該領域薄弱環節分析
2. 核心概念總結
3. 學習優先順序建議
4. 實戰應用要點
5. 考試重點提醒

請用繁體中文回答，提供具體可行的學習建議。"""
    
    return call_local_ai(prompt)

def analyze_single_question(wrong_question):
    """分析單個錯題"""
    prompt = f"""作為資訊安全認證考試專家，請分析以下錯題：

題目：{wrong_question['question_text']}
正確答案：{wrong_question['correct_answer']}
錯誤次數：{wrong_question['wrong_count']}
領域：{wrong_question['domain']}

請提供：
1. 錯誤原因分析
2. 核心知識點總結
3. 記憶技巧建議
4. 相關概念關聯
5. 複習重點提醒

請用繁體中文回答，語言簡潔易懂。"""
    
    return call_local_ai(prompt)

def call_local_ai(prompt, max_tokens=1000):
    """呼叫本地AI服務"""
    try:
        ai_config = load_ai_config()
        if not ai_config or 'local_server' not in ai_config['ai_services']:
            return "AI服務未配置"
        
        local_config = ai_config['ai_services']['local_server']
        if not local_config.get('enabled', False):
            return "本地AI服務未啟用"
        
        # 檢查prompt長度，避免超過上下文限制
        if len(prompt) > 7000:  # 調整為8000上下文的87.5%，更好利用空間
            prompt = prompt[:7000] + "...\n\n請基於以上內容進行分析。"
            print(f"[WARNING] Prompt過長，已截斷至7000字符")
        
        # 準備請求數據
        request_data = local_config['request_format'].copy()
        request_data['messages'][0]['content'] = prompt
        request_data['max_tokens'] = min(max_tokens, 1000)  # 限制回應長度
        
        # 發送請求
        response = requests.post(
            local_config['api_endpoint'],
            headers=local_config['headers'],
            json=request_data,
            timeout=60
        )
        
        if response.status_code == 200:
            result = response.json()
            if 'choices' in result and len(result['choices']) > 0:
                return result['choices'][0]['message']['content']
            else:
                return "AI回應格式錯誤"
        else:
            return f"AI服務錯誤: {response.status_code}"
            
    except Exception as e:
        return f"呼叫AI服務失敗: {str(e)}"

# 批次模式的AI分析函數（簡化版）
def analyze_overall_pattern_batch(wrong_questions):
    """批次模式：簡化的整體錯題模式分析"""
    if not wrong_questions:
        return "沒有錯題記錄"
    
    total_wrong = len(wrong_questions)
    domain_stats = Counter(q['domain'] for q in wrong_questions)
    avg_wrong_count = sum(q['wrong_count'] for q in wrong_questions) / total_wrong
    
    prompt = f"""請簡要分析以下錯題模式：
總錯題數：{total_wrong}
平均錯誤次數：{avg_wrong_count:.1f}
主要錯誤領域：{', '.join([str(d) for d, c in domain_stats.most_common(3)])}

請提供：
1. 學習狀況評估
2. 主要改進建議
3. 複習重點

請用繁體中文，簡潔回答（300字內）。"""
    
    return call_local_ai(prompt, max_tokens=500)

def analyze_domain_pattern_batch(domain, wrong_questions):
    """批次模式：簡化的領域錯題模式分析"""
    total_wrong = len(wrong_questions)
    avg_wrong_count = sum(q['wrong_count'] for q in wrong_questions) / total_wrong if total_wrong > 0 else 0
    
    prompt = f"""請分析「領域{domain}」的錯題模式：
錯題數：{total_wrong}
平均錯誤次數：{avg_wrong_count:.1f}

請提供：
1. 該領域主要問題
2. 學習建議
3. 重點提醒

請用繁體中文，簡潔回答（200字內）。"""
    
    return call_local_ai(prompt, max_tokens=400)

def analyze_single_question_batch(wrong_question):
    """批次模式：簡化的單題分析"""
    prompt = f"""請簡要分析此錯題：
題目：{wrong_question['question_text'][:200]}...
正確答案：{wrong_question['correct_answer']}
錯誤次數：{wrong_question['wrong_count']}

請提供：
1. 錯誤原因
2. 記憶要點

請用繁體中文，簡潔回答（150字內）。"""
    
    return call_local_ai(prompt, max_tokens=300)

def analyze_question_batch(questions, batch_number):
    """分析一批題目（10題為一批）"""
    print(f"[INFO] 開始分析第 {batch_number} 批次的 {len(questions)} 題")
    
    # 確定認證類型和組織
    cert_info = get_cert_info_from_questions(questions)
    organization = cert_info['organization']
    cert = cert_info['cert']
    
    # 構建完整的批次分析prompt
    batch_prompt = f"""作為資訊安全認證考試專家，請分析以下第{batch_number}批次的錯題。

請用繁體中文，以初學者的角度，透過{organization} {cert}官方教材的內容，詳細解釋每道題目的核心概念、錯誤原因和學習要點。

第{batch_number}批次錯題：

"""
    
    # 添加每個題目的完整資訊
    for i, q in enumerate(questions, 1):
        batch_prompt += f"""
題目 {i}：
{q['question_text']}

選項："""
        
        # 確保顯示所有選項
        if q.get('options'):
            for key, value in q['options'].items():
                batch_prompt += f"\n{key}. {value}"
        else:
            batch_prompt += "\n（此題無選項資訊）"
        
        batch_prompt += f"""

正確答案：{q['correct_answer']}
錯誤次數：{q['wrong_count']}次
領域：{q['domain']}
"""
        
        # 添加現有的題庫解析（如果有且內容充足）
        if q.get('explanation') and len(q['explanation'].strip()) > 50:
            batch_prompt += f"原始解析：{q['explanation'][:200]}...\n"
        
        batch_prompt += "\n" + "="*60 + "\n"
    
    batch_prompt += f"""
請針對這{len(questions)}題提供：

直接進行逐題解析（請嚴格按照以下格式，每題單獨分析）：

題目1: [基於題目內容和選項，簡潔說明：為什麼答案是X選項，核心概念是什麼]
題目2: [基於題目內容和選項，簡潔說明：為什麼答案是X選項，核心概念是什麼]
題目3: [基於題目內容和選項，簡潔說明：為什麼答案是X選項，核心概念是什麼]
...以此類推

請用繁體中文回答，每題分析控制在150字內，務必按順序編號。
重要：基於完整的題目內容和選項，直接說明為什麼正確答案是對的，不要猜測，不要廢話，簡潔明瞭。"""
    
    # 檢查prompt長度
    if len(batch_prompt) > 7500:  # 調整為8000上下文的更大限制
        # 如果太長，簡化題目內容但保留更多資訊
        batch_prompt = f"""作為資訊安全認證考試專家，請分析以下第{batch_number}批次的{len(questions)}道錯題：

"""
        for i, q in enumerate(questions, 1):
            batch_prompt += f"""題目{i}：
{q['question_text'][:250]}

選項："""
            
            # 保留完整選項資訊
            if q.get('options'):
                for key, value in q['options'].items():
                    batch_prompt += f"\n{key}. {value[:80]}"
            else:
                batch_prompt += "\n（此題無選項資訊）"
            
            batch_prompt += f"""

正確答案：{q['correct_answer']} | 錯誤{q['wrong_count']}次 | 領域{q['domain']}

"""
        
        batch_prompt += f"""請提供：
1. 這批題目的整體學習重點（100字內）
2. 每題的詳細解析（按題目順序編號，每題300字內）

請用繁體中文，以初學者的角度，透過{organization} {cert}官方教材的內容，詳細解釋每道題目。"""
    
    try:
        ai_response = call_local_ai(batch_prompt, max_tokens=3000)  # 調整為更大的token限制，利用8000上下文
        
        print(f"[DEBUG] AI回應長度: {len(ai_response)} 字符")
        print(f"[DEBUG] AI回應前500字符: {ai_response[:500]}...")
        
        # 改進的AI回應解析 - 使用更強健的方法
        overall_analysis = ""
        individual_analyses = []
        
        # 方法1: 嘗試按標準格式解析
        sections = ai_response.split('2.')
        if len(sections) >= 2:
            overall_analysis = sections[0].strip()
            individual_section = '2.' + sections[1]
            
            # 解析個別分析
            import re
            # 分割個別分析
            parts = re.split(r'(?:題目\d+|第\d+題|\d+\.|（\d+）)', individual_section)
            
            # 清理和組織分析
            for i, part in enumerate(parts[1:], 1):  # 跳過第一個空部分
                if i <= len(questions):
                    analysis = part.strip()
                    if analysis:
                        individual_analyses.append(f"題目{i}: {analysis}")
        
        # 方法2: 如果方法1失敗，嘗試直接按題目分割
        if len(individual_analyses) < len(questions):
            print(f"[DEBUG] 方法1解析不足，嘗試方法2...")
            individual_analyses = []
            
            # 按"題目"關鍵字分割
            parts = ai_response.split('題目')
            for i, part in enumerate(parts[1:], 1):  # 跳過第一部分
                if i <= len(questions):
                    analysis = f"題目{part}".strip()
                    individual_analyses.append(analysis)
        
        # 方法3: 如果還是不足，嘗試按數字分割
        if len(individual_analyses) < len(questions):
            print(f"[DEBUG] 方法2解析不足，嘗試方法3...")
            individual_analyses = []
            
            import re
            # 按數字開頭的行分割
            lines = ai_response.split('\n')
            current_analysis = ""
            question_num = 0
            
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                
                # 檢查是否是新題目開始
                match = re.match(r'^(\d+)[\.\):]', line)
                if match and int(match.group(1)) <= len(questions):
                    if current_analysis and question_num > 0:
                        individual_analyses.append(current_analysis.strip())
                    current_analysis = line + "\n"
                    question_num = int(match.group(1))
                else:
                    current_analysis += line + "\n"
            
            # 添加最後一個分析
            if current_analysis:
                individual_analyses.append(current_analysis.strip())
        
        # 方法4: 最後的備用方案 - 平均分割
        if len(individual_analyses) < len(questions):
            print(f"[DEBUG] 前面方法都不足，使用備用方案...")
            # 移除整體分析部分
            content = ai_response
            if '2.' in content:
                content = content.split('2.', 1)[1]
            elif '逐題' in content:
                content = content.split('逐題', 1)[1]
            
            # 平均分割剩餘內容
            lines = [line.strip() for line in content.split('\n') if line.strip()]
            if lines:
                lines_per_question = max(1, len(lines) // len(questions))
                individual_analyses = []
                
                for i in range(len(questions)):
                    start_idx = i * lines_per_question
                    end_idx = min((i + 1) * lines_per_question, len(lines))
                    question_lines = lines[start_idx:end_idx]
                    
                    if question_lines:
                        analysis = f"題目{i+1}: " + " ".join(question_lines)
                        individual_analyses.append(analysis)
        
        # 確保數量匹配
        while len(individual_analyses) < len(questions):
            individual_analyses.append(f"題目{len(individual_analyses)+1}: 請參考整體分析中的相關內容。")
        
        # 截斷多餘的分析
        individual_analyses = individual_analyses[:len(questions)]
        
        print(f"[DEBUG] 最終解析出 {len(individual_analyses)} 個分析")
        
        return {
            'batch_number': batch_number,
            'overall_analysis': overall_analysis.strip() if overall_analysis else ai_response[:500] + "...",
            'individual_analyses': individual_analyses,
            'raw_response': ai_response  # 保留原始回應用於調試
        }
        
    except Exception as e:
        print(f"[ERROR] 批次分析失敗: {e}")
        return {
            'batch_number': batch_number,
            'overall_analysis': f"第{batch_number}批次AI分析失敗: {str(e)}",
            'individual_analyses': ["AI分析失敗"] * len(questions)
        }

def generate_overall_analysis_from_batches(all_questions, batch_analyses):
    """從所有批次分析生成整體分析"""
    total_questions = len(all_questions)
    domain_stats = Counter(q['domain'] for q in all_questions)
    avg_wrong_count = sum(q['wrong_count'] for q in all_questions) / total_questions
    
    # 確定認證資訊
    cert_info = get_cert_info_from_questions(all_questions)
    organization = cert_info['organization']
    cert = cert_info['cert']
    
    # 收集所有批次的整體分析
    batch_summaries = []
    for analysis in batch_analyses:
        if analysis.get('overall_analysis'):
            batch_summaries.append(f"批次{analysis['batch_number']}：{analysis['overall_analysis'][:200]}...")
    
    prompt = f"""請用繁體中文，以初學者的角度，透過{organization} {cert}官方教材的內容，基於分批處理的結果，提供整體學習分析：

總題目數：{total_questions}
平均錯誤次數：{avg_wrong_count:.1f}
領域分布：{dict(domain_stats)}

各批次分析摘要：
{chr(10).join(batch_summaries)}

請提供：
1. 整體學習狀況評估（基於{cert}考試要求）
2. 主要知識盲點（對應{organization}官方教材章節）
3. 學習優先順序建議（依據{cert}考試重點）
4. 複習策略（結合官方教材和實務經驗）

請用繁體中文，控制在500字內，以初學者能理解的方式詳細說明。"""
    
    return call_local_ai(prompt, max_tokens=1000)

def get_cert_info_from_questions(questions):
    """從題目中識別認證類型和組織資訊"""
    if not questions:
        return {'organization': '(ISC)²', 'cert': 'CISSP'}
    
    # 從第一個題目的bank資訊推斷認證類型
    first_question = questions[0]
    bank = first_question.get('bank', '').lower()
    
    cert_mapping = {
        'cisa': {'organization': 'ISACA', 'cert': 'CISA'},
        'cissp': {'organization': '(ISC)²', 'cert': 'CISSP'},
        'ecih': {'organization': 'EC-Council', 'cert': 'ECIH'},
        'juniper': {'organization': 'Juniper Networks', 'cert': 'Juniper認證'}
    }
    
    for key, info in cert_mapping.items():
        if key in bank:
            return info
    
    # 預設返回CISSP
    return {'organization': '(ISC)²', 'cert': 'CISSP'}

def generate_domain_analysis_from_questions(domain, domain_questions):
    """從領域題目生成領域分析"""
    total_wrong = len(domain_questions)
    avg_wrong_count = sum(q['wrong_count'] for q in domain_questions) / total_wrong if total_wrong > 0 else 0
    
    # 確定認證資訊
    cert_info = get_cert_info_from_questions(domain_questions)
    organization = cert_info['organization']
    cert = cert_info['cert']
    
    # 選擇最高頻的錯題作為例子
    top_questions = sorted(domain_questions, key=lambda x: x['wrong_count'], reverse=True)[:3]
    examples = []
    for q in top_questions:
        examples.append(f"• {q['question_text'][:100]}... (錯誤{q['wrong_count']}次)")
    
    prompt = f"""請用繁體中文，以初學者的角度，透過{organization} {cert}官方教材的內容，分析領域{domain}的學習狀況：

錯題數量：{total_wrong}
平均錯誤次數：{avg_wrong_count:.1f}

主要錯題例子：
{chr(10).join(examples)}

請提供：
1. 該領域在{cert}考試中的重要性和主要問題
2. 核心概念重點和官方教材要點
3. 具體的學習建議和記憶技巧

請用繁體中文，控制在400字內，以初學者能理解的方式詳細說明。"""
    
    return call_local_ai(prompt, max_tokens=800)

def export_notes_to_html(notes_data, filename):
    """匯出筆記為HTML格式 (使用 templates/wrong_notes.html)"""
    try:
        from flask import render_template
        # 移除 AI 生成內容中的 Markdown 標籤以確保渲染正常
        if "ai_analysis" in notes_data and notes_data["ai_analysis"]:
            notes_data["ai_analysis"] = notes_data["ai_analysis"].replace("```markdown", "").replace("```", "")

        # 這裡需要一個 request context 才能呼叫 render_template，
        # 如果是在後台執行緒，可以使用 app.app_context()
        with app.app_context():
            html_content = render_template("wrong_notes.html", data=notes_data)
        
        os.makedirs(NOTES_DIR, exist_ok=True)
        out_path = os.path.join(NOTES_DIR, os.path.basename(filename))
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
        return True
    except Exception as e:
        print(f"[ERROR] 匯出HTML失敗: {e}")
        return False

if __name__=="__main__":
    app.run(host="0.0.0.0", port=5005, debug=False, threaded=True)
