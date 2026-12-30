#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多引擎翻譯服務（後端代理）

依 translation_config.json 的 engines 順序，逐一嘗試已啟用的引擎，
任何一個成功即回傳；全部失敗才拋出錯誤，由呼叫端決定是否退回前端直接呼叫。
支援：MyMemory（免費）、Google 免費端點、Bing 翻譯、騰訊雲 TMT、
騰訊混元 Hy（ChatCompletions）、自訂 OpenAI 相容 LLM。
"""
import hashlib
import hmac
import json
import re
import threading
import time
import urllib.parse
from collections import OrderedDict

import requests

DEFAULT_TIMEOUT = 10
DEFAULT_COOLDOWN = 60
MAX_CACHE_SIZE = 2000
MAX_TEXT_LEN = 20000


class TranslationError(Exception):
    """單一引擎翻譯失敗"""


class RateLimitError(TranslationError):
    """引擎限流／額度用盡"""


# ── 快取與限流冷卻（記憶體，執行緒安全）──────────────────
_cache = OrderedDict()
_cooldowns = {}
_lock = threading.Lock()


def reset_runtime_state():
    """清空快取與冷卻紀錄（測試或重置設定用）"""
    with _lock:
        _cache.clear()
        _cooldowns.clear()


def _cache_get(key):
    with _lock:
        value = _cache.get(key)
        if value is not None:
            _cache.move_to_end(key)
        return value


def _cache_set(key, value, max_size=MAX_CACHE_SIZE):
    with _lock:
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > max_size:
            _cache.popitem(last=False)


def _engine_in_cooldown(engine_id):
    with _lock:
        until = _cooldowns.get(engine_id, 0)
        return until > time.time()


def _set_cooldown(engine_id, seconds):
    with _lock:
        _cooldowns[engine_id] = time.time() + max(1, int(seconds or DEFAULT_COOLDOWN))


def _clear_cooldown(engine_id):
    with _lock:
        _cooldowns.pop(engine_id, None)


# ── 文字切塊 ────────────────────────────────────────────
_BREAK_CHARS = set(' \t\r\n\u3000，。！？；：、,.!?;:)')


def _split_text(text, limit, by_bytes=False):
    """把長文字切成不超過 limit 的區塊，盡量在空白或標點處切，並保留結尾空白。"""
    if not text:
        return []
    if by_bytes:
        if len(text.encode('utf-8')) <= limit:
            return [text]
    elif len(text) <= limit:
        return [text]

    chunks = []
    i = 0
    n = len(text)
    while i < n:
        size = 0
        end = i
        last_break = None
        while end < n:
            ch = text[end]
            ch_size = len(ch.encode('utf-8')) if by_bytes else 1
            if size + ch_size > limit:
                break
            size += ch_size
            end += 1
            if ch in _BREAK_CHARS:
                last_break = end
        if end == i:
            end = i + 1
        if end < n and last_break is not None and last_break > i:
            end = last_break
        chunks.append(text[i:end])
        i = end
    return chunks


def _translate_chunked(text, limit, translate_chunk, by_bytes=False):
    """逐塊翻譯並保留原本的結尾空白（讓中英文拼接都自然）"""
    results = []
    for chunk in _split_text(text, limit, by_bytes=by_bytes):
        stripped = chunk.strip()
        if not stripped:
            results.append(chunk)
            continue
        trailing = chunk[len(chunk.rstrip()):]
        results.append(translate_chunk(stripped) + trailing)
    return ''.join(results)


# ── 語言代碼對應 ─────────────────────────────────────────
def _has_han(text):
    return bool(re.search(r'[\u4e00-\u9fff]', text or ''))


def _norm_target(to_lang):
    if not to_lang or to_lang == 'zh':
        return 'zh-TW'
    return to_lang


def _map_google(lang):
    if lang == 'zh':
        return 'zh-TW'
    return lang


def _map_mymemory(lang):
    if lang == 'zh':
        return 'zh-TW'
    return lang


def _resolve_mymemory_source(text, from_lang, to_lang):
    if from_lang and from_lang != 'auto':
        return _map_mymemory(from_lang)
    target = _norm_target(to_lang)
    if _has_han(text):
        return 'zh-TW' if target.lower().startswith('zh-cn') else 'zh-CN'
    return 'en'


def _map_bing(lang):
    mapping = {
        'zh': 'zh-Hant',
        'zh-TW': 'zh-Hant',
        'zh-CN': 'zh-Hans',
        'zh-Hans': 'zh-Hans',
        'zh-Hant': 'zh-Hant',
    }
    return mapping.get(lang, lang)


def _map_tencent(lang):
    if lang == 'zh':
        return 'zh-TW'
    return lang


def _tencent_source(from_lang):
    if not from_lang or from_lang in ('auto', 'zh'):
        return 'auto'
    return from_lang


_LANG_NAMES = {
    'zh': '繁體中文',
    'zh-TW': '繁體中文（台灣）',
    'zh-CN': '簡體中文',
    'en': 'English',
    'ja': '日本語',
    'ko': '한국어',
    'fr': 'Français',
    'de': 'Deutsch',
    'es': 'Español',
}


def _lang_name(code):
    return _LANG_NAMES.get(code, code or '')


def _default_llm_prompt(from_lang, to_lang, text):
    return (
        f"Translate the following text from {_lang_name(from_lang)} to {_lang_name(_norm_target(to_lang))}. "
        "Output only the translated text, without explanations or quotation marks.\n\n"
        f"{text}"
    )


# ── 各引擎實作 ───────────────────────────────────────────
def _translate_mymemory(text, from_lang, to_lang, engine, timeout):
    url = engine.get('url') or 'https://api.mymemory.translated.net/get'
    source = _resolve_mymemory_source(text, from_lang, to_lang)
    target = _map_mymemory(to_lang or 'en')

    def one(chunk):
        try:
            resp = requests.get(url, params={'q': chunk, 'langpair': f'{source}|{target}'}, timeout=timeout)
        except requests.RequestException as e:
            raise TranslationError(f'MyMemory 連線失敗: {e}')
        if resp.status_code == 429:
            raise RateLimitError('MyMemory 限流')
        if resp.status_code >= 400:
            raise TranslationError(f'MyMemory 回應錯誤: HTTP {resp.status_code}')
        try:
            data = resp.json()
        except ValueError:
            raise TranslationError('MyMemory 回應非 JSON')
        raw_status = data.get('responseStatus')
        try:
            status = int(raw_status) if raw_status is not None else 0
        except (TypeError, ValueError):
            status = 0
        if status == 429:
            raise RateLimitError('MyMemory 額度用盡')
        if status != 200:
            raise TranslationError(f"MyMemory 翻譯失敗: {data.get('responseDetails') or status}")
        translated = (data.get('responseData') or {}).get('translatedText') or ''
        if re.search(r'MYMEMORY WARNING', translated, re.IGNORECASE):
            raise RateLimitError('MyMemory 額度用盡')
        if not translated.strip():
            raise TranslationError('MyMemory 回傳空結果')
        return translated

    return _translate_chunked(text, 500, one, by_bytes=True)


def _translate_google_free(text, from_lang, to_lang, engine, timeout):
    url = engine.get('url') or 'https://translate.googleapis.com/translate_a/single'
    sl = 'auto' if not from_lang or from_lang == 'auto' else _map_google(from_lang)
    tl = _map_google(_norm_target(to_lang))

    def one(chunk):
        params = {'client': 'gtx', 'dt': 't', 'sl': sl, 'tl': tl, 'q': chunk}
        try:
            resp = requests.get(url, params=params, timeout=timeout)
        except requests.RequestException as e:
            raise TranslationError(f'Google 翻譯連線失敗: {e}')
        if resp.status_code == 429:
            raise RateLimitError('Google 免費端點限流')
        if resp.status_code >= 400:
            raise TranslationError(f'Google 翻譯回應錯誤: HTTP {resp.status_code}')
        try:
            data = resp.json()
        except ValueError:
            raise TranslationError('Google 翻譯回應非 JSON')
        if isinstance(data, list) and data and isinstance(data[0], list):
            translated = ''.join(
                seg[0] for seg in data[0]
                if isinstance(seg, list) and seg and isinstance(seg[0], str)
            )
            if translated.strip():
                return translated
        raise TranslationError('Google 翻譯結果解析失敗')

    return _translate_chunked(text, 1500, one)


_BROWSER_HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'),
}

# Bing 免費網頁端點的驗證參數快取（免 API Key）
_bing_free_auth = None
_bing_free_lock = threading.Lock()
_bing_free_counter = 0


class _BingFreeAuthError(TranslationError):
    """Bing 免費端點的 token / IG 失效，需重新取得"""


def _clear_bing_free_auth():
    global _bing_free_auth
    with _bing_free_lock:
        _bing_free_auth = None


def _get_bing_free_auth(timeout, force_refresh=False):
    """取得 Bing 翻譯網頁的 IG / IID / token / key，並快取到 token 到期前"""
    global _bing_free_auth
    with _bing_free_lock:
        if not force_refresh and _bing_free_auth and _bing_free_auth['expires'] > time.time():
            return _bing_free_auth

    try:
        resp = requests.get('https://www.bing.com/translator', headers=_BROWSER_HEADERS, timeout=timeout)
    except requests.RequestException as e:
        raise TranslationError(f'Bing 免費端點連線失敗: {e}')
    if resp.status_code == 429:
        raise RateLimitError('Bing 免費端點限流')
    if resp.status_code >= 400:
        raise TranslationError(f'Bing 免費端點回應錯誤: HTTP {resp.status_code}')

    text = resp.text
    helper = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)",(\d+)\]', text)
    ig_match = re.search(r'IG:"([0-9A-F]+)"', text)
    iid_match = re.search(r'data-iid="([^"]+)"', text)
    if not helper or not ig_match or not iid_match:
        raise TranslationError('Bing 免費端點頁面格式已變更，無法取得驗證參數')

    key_value, token, duration_ms = helper.groups()
    try:
        ttl = min(max(int(duration_ms) / 1000.0, 60), 900)
    except (TypeError, ValueError):
        ttl = 600
    auth = {
        'ig': ig_match.group(1),
        'iid': iid_match.group(1),
        'token': token,
        'key': key_value,
        'expires': time.time() + ttl,
    }
    with _bing_free_lock:
        _bing_free_auth = auth
    return auth


def _translate_bing_free_chunk(chunk, from_lang, to_lang, timeout, force_refresh=False):
    global _bing_free_counter
    auth = _get_bing_free_auth(timeout, force_refresh=force_refresh)
    with _bing_free_lock:
        _bing_free_counter += 1
        counter = _bing_free_counter
    source = 'auto-detect' if not from_lang or from_lang == 'auto' else _map_bing(from_lang)
    params = {
        'isVertical': '1',
        'IG': auth['ig'],
        'IID': f"{auth['iid']}.{counter}",
    }
    data = {
        'fromLang': source,
        'text': chunk,
        'to': _map_bing(_norm_target(to_lang)),
        'token': auth['token'],
        'key': auth['key'],
    }
    headers = {
        **_BROWSER_HEADERS,
        'Referer': 'https://www.bing.com/translator',
        'Origin': 'https://www.bing.com',
    }
    try:
        resp = requests.post('https://www.bing.com/ttranslatev3', params=params, data=data,
                             headers=headers, timeout=timeout)
    except requests.RequestException as e:
        raise TranslationError(f'Bing 免費端點連線失敗: {e}')
    if resp.status_code == 429:
        raise RateLimitError('Bing 免費端點限流')
    if resp.status_code in (401, 403, 404):
        raise _BingFreeAuthError(f'Bing 免費端點驗證失效 (HTTP {resp.status_code})')
    if resp.status_code >= 400:
        raise TranslationError(f'Bing 免費端點回應錯誤: HTTP {resp.status_code}')
    try:
        payload = resp.json()
    except ValueError:
        raise TranslationError('Bing 免費端點回應非 JSON')
    if isinstance(payload, dict):
        status_code = payload.get('statusCode')
        if status_code in (205, 429):
            raise _BingFreeAuthError(f"Bing 免費端點驗證失敗或限流: {payload.get('errorMessage') or status_code}")
        raise TranslationError(f"Bing 免費端點回應錯誤: {payload.get('errorMessage') or status_code or payload}")
    try:
        translated = payload[0]['translations'][0]['text']
    except (KeyError, IndexError, TypeError):
        raise TranslationError('Bing 免費端點回應格式錯誤')
    if not translated or not str(translated).strip():
        raise TranslationError('Bing 免費端點回傳空結果')
    return str(translated)


def _translate_bing_free(text, from_lang, to_lang, timeout):
    """免 API Key：走 Bing 翻譯網頁（www.bing.com/translator）使用的端點"""
    def one(chunk):
        try:
            return _translate_bing_free_chunk(chunk, from_lang, to_lang, timeout)
        except _BingFreeAuthError:
            _clear_bing_free_auth()
            try:
                return _translate_bing_free_chunk(chunk, from_lang, to_lang, timeout, force_refresh=True)
            except _BingFreeAuthError as e:
                raise RateLimitError(f'Bing 免費端點限流或驗證失敗: {e}')

    return _translate_chunked(text, 1000, one)


def _translate_bing(text, from_lang, to_lang, engine, timeout):
    api_key = (engine.get('api_key') or '').strip()
    if not api_key:
        return _translate_bing_free(text, from_lang, to_lang, timeout)
    base = engine.get('url') or 'https://api.cognitive.microsofttranslator.com/translate'
    region = (engine.get('region') or '').strip()
    url = base
    params = {'api-version': engine.get('api_version') or '3.0', 'to': _map_bing(_norm_target(to_lang))}
    if from_lang and from_lang != 'auto':
        params['from'] = _map_bing(from_lang)
    headers = {
        'Ocp-Apim-Subscription-Key': api_key,
        'Content-Type': 'application/json',
    }
    if region:
        headers['Ocp-Apim-Subscription-Region'] = region

    def one(chunk):
        try:
            resp = requests.post(url, params=params, headers=headers, json=[{'Text': chunk}], timeout=timeout)
        except requests.RequestException as e:
            raise TranslationError(f'Bing 翻譯連線失敗: {e}')
        if resp.status_code == 429:
            raise RateLimitError('Bing 翻譯限流')
        if resp.status_code in (401, 403):
            raise TranslationError(f'Bing 翻譯金鑰或 region 錯誤 (HTTP {resp.status_code})')
        if resp.status_code >= 400:
            raise TranslationError(f'Bing 翻譯回應錯誤: HTTP {resp.status_code}')
        try:
            data = resp.json()
            translated = data[0]['translations'][0]['text']
        except (ValueError, KeyError, IndexError, TypeError):
            raise TranslationError('Bing 翻譯回應格式錯誤')
        if not translated or not str(translated).strip():
            raise TranslationError('Bing 翻譯回傳空結果')
        return str(translated)

    return _translate_chunked(text, 4000, one)


def _sha256_hex(value):
    if isinstance(value, str):
        value = value.encode('utf-8')
    return hashlib.sha256(value).hexdigest()


def _hmac_sha256(key, msg):
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()


def _tencent_api_call(engine, service, action, version, payload, timeout):
    secret_id = (engine.get('secret_id') or engine.get('api_key') or '').strip()
    secret_key = (engine.get('secret_key') or '').strip()
    if not secret_id or not secret_key:
        raise TranslationError('騰訊翻譯未設定 SecretId / SecretKey')
    base = engine.get('url') or f'https://{service}.tencentcloudapi.com'
    parsed = urllib.parse.urlparse(base)
    host = parsed.netloc or f'{service}.tencentcloudapi.com'
    scheme = parsed.scheme or 'https'
    region = (engine.get('region') or 'ap-guangzhou').strip()

    payload_json = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    timestamp = int(time.time())
    date = time.strftime('%Y-%m-%d', time.gmtime(timestamp))
    content_type = 'application/json; charset=utf-8'
    canonical_headers = (
        f'content-type:{content_type}\n'
        f'host:{host}\n'
        f'x-tc-action:{action.lower()}\n'
    )
    signed_headers = 'content-type;host;x-tc-action'
    canonical_request = '\n'.join([
        'POST', '/', '', canonical_headers, signed_headers, _sha256_hex(payload_json),
    ])
    credential_scope = f'{date}/{service}/tc3_request'
    string_to_sign = '\n'.join([
        'TC3-HMAC-SHA256', str(timestamp), credential_scope, _sha256_hex(canonical_request),
    ])
    secret_date = _hmac_sha256(('TC3' + secret_key).encode('utf-8'), date)
    secret_service = _hmac_sha256(secret_date, service)
    secret_signing = _hmac_sha256(secret_service, 'tc3_request')
    signature = hmac.new(secret_signing, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()
    authorization = (
        f'TC3-HMAC-SHA256 Credential={secret_id}/{credential_scope}, '
        f'SignedHeaders={signed_headers}, Signature={signature}'
    )
    headers = {
        'Authorization': authorization,
        'Content-Type': content_type,
        'Host': host,
        'X-TC-Action': action,
        'X-TC-Timestamp': str(timestamp),
        'X-TC-Version': version,
    }
    if region:
        headers['X-TC-Region'] = region

    try:
        resp = requests.post(f'{scheme}://{host}', headers=headers, data=payload_json.encode('utf-8'), timeout=timeout)
    except requests.RequestException as e:
        raise TranslationError(f'騰訊 {service} 連線失敗: {e}')
    try:
        body = resp.json()
    except ValueError:
        if resp.status_code == 429:
            raise RateLimitError(f'騰訊 {service} 限流')
        raise TranslationError(f'騰訊 {service} 回應非 JSON (HTTP {resp.status_code})')
    response = body.get('Response') or {}
    error = response.get('Error')
    if error:
        code = str(error.get('Code') or '')
        message = str(error.get('Message') or code)
        if 'LimitExceeded' in code or 'RequestLimit' in code or resp.status_code == 429:
            raise RateLimitError(f'騰訊 {service} 限流: {message}')
        raise TranslationError(f'騰訊 {service} 錯誤: {code} {message}')
    if resp.status_code >= 400:
        raise TranslationError(f'騰訊 {service} HTTP {resp.status_code}')
    return response


def _has_tencent_credentials(engine):
    secret_id = (engine.get('secret_id') or engine.get('api_key') or '').strip()
    secret_key = (engine.get('secret_key') or '').strip()
    return bool(secret_id and secret_key)


_TRASMART_URL = 'https://transmart.qq.com/api/imt'
_TRASMART_TARGET_MAP = {
    'zh': 'zh-TW',
    'zh-TW': 'zh-TW',
    'zh-Hant': 'zh-TW',
    'zh-CN': 'zh',
    'zh-Hans': 'zh',
}


def _map_trasmart_target(lang):
    code = _norm_target(lang)
    return _TRASMART_TARGET_MAP.get(code, code)


def _map_trasmart_source(from_lang):
    if not from_lang or from_lang == 'auto':
        return 'auto'
    mapping = {'zh': 'zh', 'zh-TW': 'zh-TW', 'zh-Hant': 'zh-TW', 'zh-CN': 'zh', 'zh-Hans': 'zh'}
    return mapping.get(from_lang, from_lang)


def _translate_tencent_free(text, from_lang, to_lang, engine, timeout):
    """免 Key：騰訊 TranSmart（transmart.qq.com）免費翻譯端點"""
    url = (engine.get('free_url') or _TRASMART_URL).strip()
    headers = {
        **_BROWSER_HEADERS,
        'Content-Type': 'application/json',
        'Referer': 'https://transmart.qq.com/zh-CN/index',
        'Origin': 'https://transmart.qq.com',
    }
    source = _map_trasmart_source(from_lang)
    target = _map_trasmart_target(to_lang)

    def one(chunk):
        payload = {
            'header': {
                'fn': 'auto_translation',
                'client_key': 'browser-chrome-131.0.0-Windows_10-000000-000000',
            },
            'type': 'plain',
            'model_category': 'normal',
            'source': {'lang': source, 'text_list': [chunk]},
            'target': {'lang': target},
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as e:
            raise TranslationError(f'騰訊 TranSmart 連線失敗: {e}')
        if resp.status_code == 429:
            raise RateLimitError('騰訊 TranSmart 限流')
        if resp.status_code >= 400:
            raise TranslationError(f'騰訊 TranSmart 回應錯誤: HTTP {resp.status_code}')
        try:
            data = resp.json()
        except ValueError:
            raise TranslationError('騰訊 TranSmart 回應非 JSON')
        if not isinstance(data, dict):
            raise TranslationError('騰訊 TranSmart 回應格式錯誤')
        header = data.get('header') if isinstance(data.get('header'), dict) else {}
        ret_code = str(header.get('ret_code') or '').lower()
        if ret_code and ret_code not in ('succ', 'success', '0'):
            message = data.get('message') or header.get('message') or ret_code
            if 'limit' in ret_code or 'limit' in str(message).lower() or '频率' in str(message):
                raise RateLimitError(f'騰訊 TranSmart 限流: {message}')
            raise TranslationError(f'騰訊 TranSmart 錯誤: {message}')
        items = data.get('auto_translation')
        if not isinstance(items, list) or not items:
            raise TranslationError('騰訊 TranSmart 回應缺少譯文')
        translated = '\n'.join(str(x) for x in items if x is not None).strip()
        if not translated:
            raise TranslationError('騰訊 TranSmart 回傳空結果')
        return translated

    return _translate_chunked(text, 2000, one)


def _translate_tencent_tmt(text, from_lang, to_lang, engine, timeout):
    if not _has_tencent_credentials(engine):
        return _translate_tencent_free(text, from_lang, to_lang, engine, timeout)
    source = _tencent_source(from_lang)
    target = _map_tencent(_norm_target(to_lang))
    project_id = engine.get('project_id', 0)
    try:
        project_id = int(project_id or 0)
    except (TypeError, ValueError):
        project_id = 0

    def one(chunk):
        payload = {
            'SourceText': chunk,
            'Source': source,
            'Target': target,
            'ProjectId': project_id,
        }
        response = _tencent_api_call(engine, 'tmt', 'TextTranslate', '2018-03-21', payload, timeout)
        translated = response.get('TargetText')
        if not translated or not str(translated).strip():
            raise TranslationError('騰訊 TMT 回傳空結果')
        return str(translated)

    return _translate_chunked(text, 2000, one)


def _translate_tencent_hunyuan(text, from_lang, to_lang, engine, timeout):
    if not _has_tencent_credentials(engine):
        return _translate_tencent_free(text, from_lang, to_lang, engine, timeout)
    model = (engine.get('model') or 'hunyuan-lite').strip()
    target_name = _lang_name(_norm_target(to_lang))
    source_name = 'auto' if not from_lang or from_lang == 'auto' else _lang_name(from_lang)
    prompt_template = (engine.get('prompt') or '').strip()

    def one(chunk):
        if prompt_template:
            chunk_prompt = (prompt_template
                            .replace('{from}', source_name)
                            .replace('{to}', target_name)
                            .replace('{text}', chunk))
        else:
            chunk_prompt = f'請將以下文字翻譯成{target_name}，只輸出譯文，不要解釋：\n\n{chunk}'
        payload = {
            'Model': model,
            'Messages': [{'Role': 'user', 'Content': chunk_prompt}],
            'Stream': False,
            'Temperature': 0,
        }
        response = _tencent_api_call(engine, 'hunyuan', 'ChatCompletions', '2023-09-01', payload, timeout)
        try:
            translated = response['Choices'][0]['Message']['Content']
        except (KeyError, IndexError, TypeError):
            raise TranslationError('騰訊混元回應格式錯誤')
        if not translated or not str(translated).strip():
            raise TranslationError('騰訊混元回傳空結果')
        return str(translated).strip()

    return _translate_chunked(text, 3000, one)


def _translate_llm(text, from_lang, to_lang, engine, timeout):
    url = (engine.get('url') or '').strip()
    if not url:
        raise TranslationError('LLM 翻譯未設定 API URL')
    api_key = (engine.get('api_key') or '').strip()
    model = (engine.get('model') or '').strip()
    prompt_template = (engine.get('prompt') or '').strip()
    from_name = 'auto' if not from_lang or from_lang == 'auto' else _lang_name(from_lang)
    to_name = _lang_name(_norm_target(to_lang))

    def one(chunk):
        if prompt_template:
            prompt = (prompt_template
                      .replace('{from}', from_name)
                      .replace('{to}', to_name)
                      .replace('{text}', chunk))
        else:
            prompt = _default_llm_prompt(from_name, to_name, chunk)
        payload = {
            'messages': [{'role': 'user', 'content': prompt}],
            'temperature': 0,
            'stream': False,
        }
        if model:
            payload['model'] = model
        headers = {'Content-Type': 'application/json'}
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as e:
            raise TranslationError(f'LLM 翻譯連線失敗: {e}')
        if resp.status_code == 429:
            raise RateLimitError('LLM 翻譯限流')
        if resp.status_code in (401, 403):
            raise TranslationError(f'LLM 翻譯金鑰錯誤 (HTTP {resp.status_code})')
        if resp.status_code >= 400:
            detail = resp.text[:200] if resp.text else ''
            raise TranslationError(f'LLM 翻譯回應錯誤: HTTP {resp.status_code} {detail}')
        try:
            data = resp.json()
            translated = data['choices'][0]['message']['content']
        except (ValueError, KeyError, IndexError, TypeError):
            raise TranslationError('LLM 翻譯回應格式錯誤')
        translated = str(translated or '').strip()
        if len(translated) >= 2 and translated[0] == translated[-1] and translated[0] in ('"', "'", '「', '『'):
            translated = translated[1:-1].strip()
        if not translated:
            raise TranslationError('LLM 翻譯回傳空結果')
        return translated

    return _translate_chunked(text, 3000, one)


_ENGINE_FUNCS = {
    'mymemory': _translate_mymemory,
    'google_free': _translate_google_free,
    'bing': _translate_bing,
    'tencent_tmt': _translate_tencent_tmt,
    'tencent_hunyuan': _translate_tencent_hunyuan,
    'llm': _translate_llm,
}

ENGINE_TYPE_LABELS = {
    'mymemory': 'MyMemory（免費）',
    'google_free': 'Google 免費端點（無 Key）',
    'bing': 'Microsoft Bing 翻譯',
    'tencent_tmt': '騰訊雲 TMT 翻譯',
    'tencent_hunyuan': '騰訊混元 Hy 翻譯',
    'llm': '自訂 LLM（OpenAI 相容）',
}


def _engine_name(engine, engine_id):
    return engine.get('name') or ENGINE_TYPE_LABELS.get(engine.get('type')) or engine_id


def translate_engine(text, from_lang, to_lang, engine, engine_id='engine', timeout=DEFAULT_TIMEOUT):
    """使用單一引擎翻譯，回傳譯文字串"""
    engine_type = (engine.get('type') or '').strip()
    func = _ENGINE_FUNCS.get(engine_type)
    if not func:
        raise TranslationError(f'不支援的翻譯引擎類型: {engine_type or "(未設定)"}')
    try:
        timeout = float(engine.get('timeout') or timeout)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    result = func(text, from_lang, to_lang, engine, timeout)
    if not result or not result.strip():
        raise TranslationError('翻譯結果為空')
    return result


def translate_text(text, from_lang, to_lang, config, engine_id=None, ignore_cooldown=False):
    """
    依設定順序嘗試引擎。
    回傳 dict: {translated, engine, engine_name, engine_type, cached}
    全部失敗時拋出 RuntimeError，並把每次嘗試掛在 error.attempts / error.rate_limited。
    """
    text = (text or '').strip()
    if not text:
        raise ValueError('翻譯文字不能為空')
    if len(text) > MAX_TEXT_LEN:
        text = text[:MAX_TEXT_LEN]

    config = config or {}
    from_lang = from_lang or 'auto'
    to_lang = to_lang or 'zh-TW'
    timeout = config.get('timeout') or DEFAULT_TIMEOUT
    cooldown = config.get('rate_limit_cooldown') or DEFAULT_COOLDOWN
    cache_max = config.get('cache_max') or MAX_CACHE_SIZE
    try:
        cache_max = max(100, min(10000, int(cache_max)))
    except (TypeError, ValueError):
        cache_max = MAX_CACHE_SIZE

    engines = config.get('engines') or []
    if engine_id:
        candidates = [(engine_id, e) for e in engines if e.get('id') == engine_id]
        if not candidates:
            raise RuntimeError(f'找不到翻譯引擎: {engine_id}')
    else:
        if config.get('enabled') is False:
            raise RuntimeError('翻譯功能已在後端設定停用')
        candidates = [(e.get('id') or f'engine_{i}', e) for i, e in enumerate(engines) if e.get('enabled')]
        if not candidates:
            raise RuntimeError('未啟用任何翻譯引擎')

    cache_key = None
    use_cache = not engine_id
    if use_cache:
        cache_key = f'{from_lang}|{to_lang}|{text}'
        cached = _cache_get(cache_key)
        if cached is not None:
            return {**cached, 'cached': True}

    attempts = []
    rate_limit_count = 0
    for eid, engine in candidates:
        if not ignore_cooldown and _engine_in_cooldown(eid):
            attempts.append({'engine': eid, 'name': _engine_name(engine, eid), 'error': '限流冷卻中，暫時跳過', 'rate_limited': True})
            rate_limit_count += 1
            continue
        try:
            translated = translate_engine(text, from_lang, to_lang, engine, eid, timeout)
            _clear_cooldown(eid)
            result = {
                'translated': translated,
                'engine': eid,
                'engine_name': _engine_name(engine, eid),
                'engine_type': engine.get('type'),
                'cached': False,
            }
            if use_cache:
                _cache_set(cache_key, {k: v for k, v in result.items() if k != 'cached'}, cache_max)
            return result
        except RateLimitError as e:
            rate_limit_count += 1
            if not engine_id:
                _set_cooldown(eid, cooldown)
            attempts.append({'engine': eid, 'name': _engine_name(engine, eid), 'error': str(e), 'rate_limited': True})
        except Exception as e:  # noqa: BLE001 - 單一引擎失敗要繼續試下一個
            attempts.append({'engine': eid, 'name': _engine_name(engine, eid), 'error': str(e), 'rate_limited': False})

    error = RuntimeError('所有翻譯引擎均失敗')
    error.attempts = attempts
    error.rate_limited = rate_limit_count == len(candidates) and len(candidates) > 0
    raise error
