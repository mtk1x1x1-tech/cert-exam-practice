#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
證照 / 題庫 / 題目 目錄服務 (Catalog Service)

角色：
  - JSON 題庫檔仍是「題目內容」的權威來源（每題帶穩定 `_uid`）
  - SQLite (usage.db) 儲存：證照目錄 certs、題庫目錄 banks、題目索引 question_index、
    垃圾桶 question_trash、審計 admin_audit、catalog_meta
  - 所有寫入都經過此服務：全域鎖 + 原子寫入 + 快照備份 + 索引同步 + 快取失效

命名規則：證照 id = 題庫檔名前綴（第一個 `_` 之前），例如 cissp_2025_final.json → cissp
"""
import os
import re
import json
import time
import uuid
import shutil
import sqlite3
import datetime
import threading

QUESTION_DIR = os.getenv("QUESTION_DIR", "./question_banks")
DB_PATH = os.getenv("USAGE_DB", "usage.db")
BACKUP_ROOT = os.getenv("CATALOG_BACKUP_DIR", "./backups")
SNAPSHOT_DIR = os.path.join(BACKUP_ROOT, "catalog_snapshots")
TRASH_DIR = os.path.join(BACKUP_ROOT, "trash")
TRASH_BANKS_DIR = os.path.join(TRASH_DIR, "banks")
EXAM_CONFIG_FILE = "exam_simulation_config.json"

CERT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
RESERVED_CERT_IDS = {"admin", "api", "static", "templates", "new", "null", "undefined"}
CHOICE_TYPES = {"單選題", "複選題", "多選題", ""}
KNOWN_TYPES = {"單選題", "複選題", "多選題", "情境題", "配對題", "排序題", ""}
OPTION_LETTERS = "ABCDEFGH"

SNAPSHOT_KEEP = 8


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json_loads(text, default=None):
    try:
        return json.loads(text) if text else default
    except Exception:
        return default


def read_json_file(fpath):
    """多編碼讀取 JSON；回傳 (data, error_str)。"""
    last_err = None
    try:
        raw = open(fpath, "rb").read()
    except Exception as e:
        return None, f"讀取失敗: {e}"
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    for enc in ("utf-8", "gbk", "big5"):
        try:
            return json.loads(raw.decode(enc)), None
        except UnicodeDecodeError as e:
            last_err = e
            continue
        except json.JSONDecodeError as e:
            last_err = e
            continue
    return None, f"JSON 解析失敗: {last_err}"


def atomic_write_text(fpath, text):
    tmp = f"{fpath}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, fpath)


def atomic_write_json(fpath, data):
    atomic_write_text(fpath, json.dumps(data, ensure_ascii=False, indent=2))


def _qid_of(q):
    return str(q.get("題號", q.get("id", "")) if isinstance(q, dict) else "")


def _domain_of(q):
    return str(q.get("領域", q.get("domain", "1")) or "1")


def _qtype_of(q):
    return str(q.get("題型", "") or "")


def _scenario_of(q):
    return str(q.get("情境", "") or q.get("scenario", "") or "")


def _cert_from_filename(fn):
    return fn.split("_", 1)[0].lower()


def _new_uid():
    return uuid.uuid4().hex[:16]


def normalize_question(q: dict) -> dict:
    """與 app.normalize_question 相同的別名正規化（不覆蓋既有值）。"""
    if not isinstance(q, dict):
        return q
    if "正確答案" not in q:
        q["正確答案"] = q.get("ans") or q.get("correct_answer") or q.get("answer") or ""
    if "詳解" not in q:
        q["詳解"] = q.get("exp") or q.get("explanation") or q.get("解析") or q.get("解釋") or ""
    if "題目" not in q:
        q["題目"] = q.get("question") or ""
    if "選項" not in q:
        opts = q.get("options") or {}
        if isinstance(opts, dict) and opts:
            q["選項"] = opts
    if "領域" not in q:
        q["領域"] = q.get("domain") or "1"
    if "題號" not in q:
        q["題號"] = q.get("id") or q.get("qid") or ""
    return q


def option_labels(q):
    """回傳此題可用的選項字母集合。"""
    labels = set()
    if not isinstance(q, dict):
        return labels
    for k in q.keys():
        if isinstance(k, str) and len(k) == 1 and k.upper() in OPTION_LETTERS and k.isalpha():
            labels.add(k.upper())
    opts = q.get("選項", q.get("options"))
    if isinstance(opts, dict):
        for k in opts.keys():
            if isinstance(k, str) and len(k) == 1 and k.upper() in OPTION_LETTERS and k.isalpha():
                labels.add(k.upper())
    return labels


def validate_question_payload(q):
    """回傳錯誤訊息 list（空 list = 通過）。"""
    errors = []
    if not isinstance(q, dict):
        return ["題目資料必須是物件"]
    text = str(q.get("題目") or q.get("question") or "").strip()
    if not text:
        errors.append("題目內容不可為空")
    qtype = str(q.get("題型", "") or "")
    if qtype and qtype not in KNOWN_TYPES:
        errors.append(f"不支援的題型: {qtype}")
    if qtype in CHOICE_TYPES:
        ans = str(q.get("正確答案") or q.get("ans") or "").strip().upper()
        if not ans:
            errors.append("正確答案不可為空")
        else:
            letters = [c for c in ans if c.isalpha()]
            bad = [c for c in letters if c not in OPTION_LETTERS]
            if bad:
                errors.append(f"正確答案含無效字母: {''.join(bad)}")
            avail = option_labels(q)
            if avail:
                missing = [c for c in letters if c not in avail]
                if missing:
                    errors.append(f"正確答案 {''.join(missing)} 不在選項 {''.join(sorted(avail))} 中")
            if qtype in ("單選題", "") and len(set(letters)) > 1:
                errors.append("單選題的正確答案只能有一個字母")
    elif qtype == "配對題":
        ans = q.get("正確答案")
        if ans in (None, ""):
            errors.append("配對題的正確答案不可為空")
        elif isinstance(ans, str):
            try:
                json.loads(ans)
            except Exception:
                errors.append("配對題正確答案必須是 JSON 物件字串")
    elif qtype == "排序題":
        ans = q.get("正確答案")
        if ans in (None, "", []):
            errors.append("排序題的正確答案不可為空")
        elif isinstance(ans, str):
            try:
                json.loads(ans)
            except Exception:
                errors.append("排序題正確答案必須是 JSON 陣列字串")
    else:
        if str(q.get("正確答案") or q.get("ans") or "").strip() == "":
            errors.append("正確答案不可為空")
    opts = q.get("選項")
    if opts is not None and not isinstance(opts, (dict, list)):
        errors.append("選項必須是物件或陣列")
    return errors


class CatalogError(Exception):
    def __init__(self, message, status=400, extra=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.extra = extra or {}


class CatalogService:
    def __init__(self):
        self._lock = threading.RLock()
        self._schema_ready = False
        self._banks_cache = {}     # filename -> list[dict] (raw, all questions)
        self._hidden_cache = {}    # filename -> set(uid)
        self._cert_domain_cache = {}  # cert_id -> set(domain ids) or None
        self._cache_version = None
        self._initialized = False

    # ── 連線 / schema ──────────────────────────────────────
    def _connect(self):
        conn = sqlite3.connect(DB_PATH, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=20000")
        except Exception:
            pass
        return conn

    def _ensure_schema(self, conn):
        if self._schema_ready:
            return
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS certs (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                order_no INTEGER NOT NULL DEFAULT 999,
                visible INTEGER NOT NULL DEFAULT 1,
                exam_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT, updated_at TEXT, deleted_at TEXT
            );
            CREATE TABLE IF NOT EXISTS banks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cert_id TEXT NOT NULL,
                filename TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                order_no INTEGER NOT NULL DEFAULT 999,
                visible INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'ok',
                last_error TEXT NOT NULL DEFAULT '',
                trash_path TEXT NOT NULL DEFAULT '',
                created_at TEXT, updated_at TEXT, deleted_at TEXT
            );
            CREATE TABLE IF NOT EXISTS question_index (
                uid TEXT PRIMARY KEY,
                bank_id INTEGER NOT NULL,
                qid TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT '1',
                qtype TEXT NOT NULL DEFAULT '',
                scenario TEXT NOT NULL DEFAULT '',
                hidden INTEGER NOT NULL DEFAULT 0,
                pos INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_qi_bank ON question_index(bank_id);
            CREATE INDEX IF NOT EXISTS idx_qi_qid ON question_index(bank_id, qid);
            CREATE TABLE IF NOT EXISTS question_trash (
                uid TEXT PRIMARY KEY,
                bank_id INTEGER NOT NULL,
                cert_id TEXT,
                filename TEXT,
                qid TEXT,
                domain TEXT,
                qtype TEXT,
                hidden INTEGER DEFAULT 0,
                pos INTEGER DEFAULT 0,
                content TEXT NOT NULL,
                deleted_at TEXT
            );
            CREATE TABLE IF NOT EXISTS admin_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                action TEXT,
                target_type TEXT,
                target_id TEXT,
                detail TEXT
            );
            CREATE TABLE IF NOT EXISTS catalog_meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        conn.commit()
        self._schema_ready = True

    @staticmethod
    def _get_meta(conn, key, default=None):
        row = conn.execute("SELECT value FROM catalog_meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    @staticmethod
    def _set_meta(conn, key, value):
        conn.execute("INSERT INTO catalog_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, str(value)))

    def _bump_cache_version(self, conn):
        try:
            cur = int(self._get_meta(conn, "cache_version", "0") or 0)
        except Exception:
            cur = 0
        self._set_meta(conn, "cache_version", cur + 1)
        self._cache_version = str(cur + 1)

    def cache_version(self):
        if self._cache_version is not None:
            return self._cache_version
        try:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                self._cache_version = self._get_meta(conn, "cache_version", "0") or "0"
            finally:
                conn.close()
        except Exception:
            return "0"
        return self._cache_version

    def _audit(self, conn, action, target_type, target_id, detail=None):
        try:
            dt = json.dumps(detail, ensure_ascii=False)[:1500] if detail is not None else ""
        except Exception:
            dt = str(detail)[:1500]
        conn.execute("INSERT INTO admin_audit(ts, action, target_type, target_id, detail) VALUES(?,?,?,?,?)",
                     (_now(), action, target_type, str(target_id), dt))

    def clear_cache(self):
        with self._lock:
            self._banks_cache.clear()
            self._hidden_cache.clear()
            self._cert_domain_cache.clear()

    # ── 啟動 / 遷移 ────────────────────────────────────────
    def init_catalog(self):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                if self._get_meta(conn, "bootstrapped") != "1":
                    self._bootstrap(conn)
                else:
                    self._reconcile(conn, force=False)
                if self._get_meta(conn, "legacy_index_repaired") != "1":
                    self._repair_legacy_sqlite_indexes(conn)
                self._initialized = True
                self._cache_version = self._get_meta(conn, "cache_version", "0") or "0"
            except Exception as e:
                conn.rollback()
                print(f"[ERROR] catalog init 失敗: {e}")
                raise
            finally:
                conn.close()
            self.clear_cache()
        return self.summary()

    def _repair_legacy_sqlite_indexes(self, conn):
        """修復舊 DB 的 sqlite_autoindex (wrong/usage 主鍵索引)。
        舊索引與資料列不一致時無法直接 REINDEX，改為全表掃描去重後重建這兩張表。"""
        try:
            conn.commit()
            rows = conn.execute("PRAGMA integrity_check").fetchall()
            problems = [r[0] for r in rows if r and r[0] != "ok"]
            if problems:
                for table, col in (("usage", "cnt"), ("wrong", "wrong_cnt")):
                    try:
                        data = conn.execute(f"SELECT qid, {col} FROM {table} NOT INDEXED").fetchall()
                    except Exception as e:
                        print(f"[WARNING] 讀取 {table} 失敗: {e}")
                        continue
                    seen = {}
                    for qid, val in data:
                        if qid is None:
                            continue
                        try:
                            v = int(val or 0)
                        except Exception:
                            v = 0
                        if qid in seen:
                            seen[qid] = max(seen[qid], v)
                        else:
                            seen[qid] = v
                    conn.execute(f"DROP TABLE IF EXISTS {table}")
                    conn.execute(f"CREATE TABLE {table} (qid TEXT PRIMARY KEY, {col} INTEGER)")
                    conn.executemany(f"INSERT INTO {table}(qid, {col}) VALUES(?, ?)", list(seen.items()))
                    conn.commit()
                    print(f"[INFO] 已重建 {table} 表：{len(data)} 列 → {len(seen)} 筆唯一 qid")
                try:
                    conn.execute("REINDEX")
                    conn.commit()
                except Exception as e:
                    print(f"[WARNING] REINDEX 失敗: {e}")
                rows = conn.execute("PRAGMA integrity_check").fetchall()
                problems = [r[0] for r in rows if r and r[0] != "ok"]
                if problems:
                    print(f"[WARNING] usage.db 完整性仍有問題: {problems[:3]}")
                else:
                    print("[INFO] usage.db 完整性檢查通過 (ok)")
                    self._audit(conn, "repair_sqlite_index", "db", "usage.db", {"issues": len(problems)})
            self._set_meta(conn, "legacy_index_repaired", "1")
            conn.commit()
        except Exception as e:
            print(f"[WARNING] 舊 DB 索引修復失敗（不影響 catalog）: {e}")

    def _bootstrap(self, conn):
        print("[INFO] catalog bootstrap：建立證照/題庫目錄…")
        exam_configs = {}
        if os.path.exists(EXAM_CONFIG_FILE):
            cfg, err = read_json_file(EXAM_CONFIG_FILE)
            if isinstance(cfg, dict):
                exam_configs = cfg.get("exam_configs", {}) or {}
        now = _now()

        # 1) 證照：先由考試配置建立
        order_fallback = 900
        for cid, cfg in exam_configs.items():
            cid_l = str(cid).lower()
            if not CERT_ID_RE.match(cid_l):
                continue
            visible = 0 if cid_l == "test" else 1
            conn.execute(
                "INSERT OR IGNORE INTO certs(id,name,description,order_no,visible,exam_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (cid_l, str(cfg.get("name") or cid_l.upper()), str(cfg.get("description") or ""),
                 int(cfg.get("order", order_fallback) or order_fallback), visible,
                 json.dumps(cfg, ensure_ascii=False), now, now))
            order_fallback += 1

        # 2) 掃描 JSON 檔
        files = []
        if os.path.isdir(QUESTION_DIR):
            files = sorted(f for f in os.listdir(QUESTION_DIR)
                           if f.endswith(".json") and not f.endswith(".stats.json") and not f.startswith("."))
        for fn in files:
            cid = _cert_from_filename(fn)
            if cid not in exam_configs and CERT_ID_RE.match(cid):
                visible = 0 if cid == "test" else 1
                max_order = conn.execute("SELECT COALESCE(MAX(order_no), 900) AS m FROM certs").fetchone()["m"]
                conn.execute(
                    "INSERT OR IGNORE INTO certs(id,name,description,order_no,visible,exam_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (cid, cid.upper(), "", int(max_order) + 1, visible, "{}", now, now))

        # 3) 題庫 + 索引
        report = {"dup_qids": [], "invalid": []}
        for fn in files:
            cid = _cert_from_filename(fn)
            exists = conn.execute("SELECT id FROM banks WHERE filename=?", (fn,)).fetchone()
            if exists:
                continue
            conn.execute(
                "INSERT INTO banks(cert_id,filename,title,description,order_no,visible,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (cid, fn, fn[:-5], "", 999, 1, "ok", now, now))
            bank_id = conn.execute("SELECT id FROM banks WHERE filename=?", (fn,)).fetchone()["id"]
            self._sync_bank_file(conn, dict(conn.execute("SELECT * FROM banks WHERE id=?", (bank_id,)).fetchone()),
                                 force=True, repair=True, report=report)

        self._set_meta(conn, "schema_version", "1")
        self._set_meta(conn, "cache_version", "1")
        self._set_meta(conn, "bootstrapped", "1")
        self._audit(conn, "bootstrap", "catalog", "v1", report)
        conn.commit()
        self._bump_cache_version(conn)
        conn.commit()
        self._mirror_exam_config(conn)
        if report["invalid"]:
            print(f"[WARNING] 無法解析的題庫檔（已標記 invalid，未改動檔案）: {report['invalid']}")
        if report["dup_qids"]:
            print(f"[INFO] 已重新命名 {len(report['dup_qids'])} 個重複題號（同題庫內）")

    def _mirror_exam_config(self, conn):
        """把 certs 的考試設定輸出回 exam_simulation_config.json（匯出鏡像）。"""
        try:
            cfg = self._build_exam_config(conn, include_hidden=True, include_deleted=False)
            atomic_write_json(EXAM_CONFIG_FILE, cfg)
        except Exception as e:
            print(f"[WARNING] 寫出 {EXAM_CONFIG_FILE} 失敗: {e}")

    def _build_exam_config(self, conn, include_hidden=False, include_deleted=False):
        rows = conn.execute("SELECT * FROM certs ORDER BY order_no, id").fetchall()
        out = {}
        for r in rows:
            if not include_deleted and r["deleted_at"]:
                continue
            if not include_hidden and not r["visible"]:
                continue
            ej = _json_loads(r["exam_json"], {}) or {}
            cfg = dict(ej) if isinstance(ej, dict) else {}
            cfg["name"] = r["name"] or cfg.get("name") or r["id"].upper()
            cfg["order"] = r["order_no"]
            cfg.setdefault("domains", {})
            out[r["id"]] = cfg
        return {"exam_configs": out}

    # ── 檔案 / 索引同步 ────────────────────────────────────
    def _bank_questions(self, filename):
        """從快取或檔案載入題目（原始，含 hidden）。"""
        if filename in self._banks_cache:
            return self._banks_cache[filename]
        path = os.path.join(QUESTION_DIR, filename)
        data, err = read_json_file(path)
        if err or not isinstance(data, list):
            raise CatalogError(f"題庫檔無法解析: {err}", 422)
        self._banks_cache[filename] = data
        return data

    def _hidden_set(self, filename, bank_id):
        if filename in self._hidden_cache:
            return self._hidden_cache[filename]
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            rows = conn.execute("SELECT uid FROM question_index WHERE bank_id=? AND hidden=1", (bank_id,)).fetchall()
            s = {r["uid"] for r in rows}
        finally:
            conn.close()
        self._hidden_cache[filename] = s
        return s

    def _snapshot_bank(self, filename):
        """寫入前快照（只留最近 N 份）。"""
        src = os.path.join(QUESTION_DIR, filename)
        if not os.path.exists(src):
            return
        try:
            d = os.path.join(SNAPSHOT_DIR, filename)
            os.makedirs(d, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            shutil.copy2(src, os.path.join(d, f"{ts}.json"))
            olds = sorted(os.listdir(d))
            for old in olds[:-SNAPSHOT_KEEP]:
                try:
                    os.remove(os.path.join(d, old))
                except Exception:
                    pass
        except Exception as e:
            print(f"[WARNING] 題庫快照失敗 {filename}: {e}")

    def _write_bank(self, filename, questions, snapshot=True):
        if snapshot:
            self._snapshot_bank(filename)
        path = os.path.join(QUESTION_DIR, filename)
        atomic_write_json(path, questions)
        self._banks_cache[filename] = questions

    def _sync_bank_file(self, conn, bank, force=False, repair=False, report=None, allow_repair=True):
        """讀取單一題庫檔 → 指派 _uid → 重建該題庫索引。回傳題數。"""
        filename = bank["filename"]
        bank_id = bank["id"]
        path = os.path.join(QUESTION_DIR, filename)
        if not os.path.exists(path):
            conn.execute("UPDATE banks SET status='missing', last_error=?, updated_at=? WHERE id=?",
                         ("檔案不存在", _now(), bank_id))
            conn.execute("DELETE FROM question_index WHERE bank_id=?", (bank_id,))
            self._banks_cache.pop(filename, None)
            self._hidden_cache.pop(filename, None)
            self._set_meta(conn, f"bank_sig:{filename}", "")
            return 0
        st = os.stat(path)
        sig = f"{st.st_mtime_ns}:{st.st_size}"
        if not force and self._get_meta(conn, f"bank_sig:{filename}") == sig and bank["status"] == "ok":
            return conn.execute("SELECT COUNT(*) AS c FROM question_index WHERE bank_id=?", (bank_id,)).fetchone()["c"]
        data, err = read_json_file(path)
        if err or not isinstance(data, list):
            msg = err or "題庫檔內容不是陣列"
            conn.execute("UPDATE banks SET status='invalid', last_error=?, updated_at=? WHERE id=?",
                         (msg[:300], _now(), bank_id))
            conn.execute("DELETE FROM question_index WHERE bank_id=?", (bank_id,))
            self._banks_cache.pop(filename, None)
            self._hidden_cache.pop(filename, None)
            if report is not None:
                report["invalid"].append({"filename": filename, "error": msg[:300]})
            return 0

        old_hidden = {}
        for r in conn.execute("SELECT uid, hidden FROM question_index WHERE bank_id=?", (bank_id,)).fetchall():
            old_hidden[r["uid"]] = r["hidden"]

        changed = False
        # 同題庫重複題號：保留第一筆，其餘改名 <qid>-dupN
        seen_qids = {}
        seen_uids = set()
        rows = []
        now = _now()
        for i, q in enumerate(data):
            if not isinstance(q, dict):
                continue
            qid = _qid_of(q)
            if qid in seen_qids:
                if allow_repair:
                    orig_qid = qid
                    n = 2
                    new_qid = f"{orig_qid}-dup{n}"
                    while new_qid in seen_qids:
                        n += 1
                        new_qid = f"{orig_qid}-dup{n}"
                    q["題號"] = new_qid
                    qid = new_qid
                    changed = True
                    if report is not None:
                        report["dup_qids"].append({"filename": filename, "from": orig_qid, "to": new_qid})
                else:
                    continue
            seen_qids[qid] = True
            uid = str(q.get("_uid") or "")
            if not uid or uid in seen_uids:
                uid = _new_uid()
                while uid in seen_uids:
                    uid = _new_uid()
                q["_uid"] = uid
                changed = True
            seen_uids.add(uid)
            q.setdefault("題號", qid)
            dom = _domain_of(q)
            hidden = old_hidden.get(uid, 0)
            rows.append((uid, bank_id, qid, dom, _qtype_of(q), _scenario_of(q), hidden, i, now))

        if changed:
            self._write_bank(filename, data, snapshot=True)
            st = os.stat(path)
            sig = f"{st.st_mtime_ns}:{st.st_size}"

        # 保留垃圾桶裡的 uid 不被重用影響（垃圾桶是獨立表）
        conn.execute("DELETE FROM question_index WHERE bank_id=?", (bank_id,))
        conn.executemany(
            "INSERT OR REPLACE INTO question_index(uid,bank_id,qid,domain,qtype,scenario,hidden,pos,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            rows)
        conn.execute("UPDATE banks SET status='ok', last_error='', updated_at=? WHERE id=?", (now, bank_id))
        self._set_meta(conn, f"bank_sig:{filename}", sig)
        self._banks_cache[filename] = data
        self._hidden_cache[filename] = {r[0] for r in rows if r[6]}
        return len(rows)

    def reconcile(self, force=False):
        """掃描 question_banks：登記新檔、更新變動檔案、重建索引。"""
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                report = self._reconcile(conn, force=force)
                if report.get("changed"):
                    self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self.clear_cache()
        return report

    def _reconcile(self, conn, force=False):
        now = _now()
        files = []
        if os.path.isdir(QUESTION_DIR):
            files = sorted(f for f in os.listdir(QUESTION_DIR)
                           if f.endswith(".json") and not f.endswith(".stats.json") and not f.startswith("."))
        report = {"added_banks": [], "invalid": [], "dup_qids": [], "missing": [], "changed": False}
        for fn in files:
            row = conn.execute("SELECT * FROM banks WHERE filename=?", (fn,)).fetchone()
            if row is None:
                cid = _cert_from_filename(fn)
                if CERT_ID_RE.match(cid):
                    if not conn.execute("SELECT id FROM certs WHERE id=?", (cid,)).fetchone():
                        max_order = conn.execute("SELECT COALESCE(MAX(order_no), 900) AS m FROM certs").fetchone()["m"]
                        conn.execute(
                            "INSERT INTO certs(id,name,description,order_no,visible,exam_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                            (cid, cid.upper(), "", int(max_order) + 1, 0 if cid == "test" else 1, "{}", now, now))
                conn.execute(
                    "INSERT INTO banks(cert_id,filename,title,description,order_no,visible,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (cid, fn, fn[:-5], "", 999, 1, "ok", now, now))
                row = conn.execute("SELECT * FROM banks WHERE filename=?", (fn,)).fetchone()
                report["added_banks"].append(fn)
                report["changed"] = True
            if row["deleted_at"]:
                continue
            before_sig = self._get_meta(conn, f"bank_sig:{fn}", "")
            n = self._sync_bank_file(conn, dict(row), force=force, repair=False, report=report, allow_repair=True)
            if self._get_meta(conn, f"bank_sig:{fn}", "") != before_sig:
                report["changed"] = True
        # 登記但檔案消失的題庫
        for row in conn.execute("SELECT * FROM banks WHERE deleted_at IS NULL").fetchall():
            if row["filename"] not in files:
                self._sync_bank_file(conn, dict(row), force=True, report=report)
                if row["status"] != "missing":
                    report["missing"].append(row["filename"])
                    report["changed"] = True
        if report["invalid"] or report["dup_qids"] or report["added_banks"] or report["missing"]:
            self._audit(conn, "reconcile", "catalog", "", report)
            self._mirror_exam_config(conn)
        return report

    # ── 讀取：公開/前台 ────────────────────────────────────
    def get_bank_record(self, filename):
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        try:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = conn.execute("SELECT * FROM banks WHERE filename=?", (filename,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()
        except Exception:
            return None

    def get_bank_record_by_id(self, bank_id):
        try:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._bank_row(conn, bank_id)
                if not row:
                    return None
                d = self._bank_admin_dict(dict(row))
                d["question_count"] = conn.execute(
                    "SELECT COUNT(*) AS c FROM question_index WHERE bank_id=?", (row["id"],)).fetchone()["c"]
                d["trash_count"] = conn.execute(
                    "SELECT COUNT(*) AS c FROM question_trash WHERE bank_id=?", (row["id"],)).fetchone()["c"]
                return d
            finally:
                conn.close()
        except Exception:
            return None

    def is_cert_public(self, cert_id):
        if not cert_id:
            return False
        try:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = conn.execute("SELECT visible, deleted_at FROM certs WHERE id=?", (str(cert_id).lower(),)).fetchone()
                return bool(row and row["visible"] and not row["deleted_at"])
            finally:
                conn.close()
        except Exception:
            return False

    def is_bank_public(self, filename):
        rec = self.get_bank_record(filename)
        if not rec:
            return False
        if rec["deleted_at"] or not rec["visible"] or rec["status"] != "ok":
            return False
        return self.is_cert_public(rec["cert_id"])

    def get_bank(self, filename, only_visible=True):
        """前台用：回傳題目 list（only_visible=True 時排除隱藏題）；題庫不存在/不可用回傳 None。"""
        rec = self.get_bank_record(filename)
        if not rec:
            return None
        if only_visible:
            if rec["deleted_at"] or not rec["visible"] or rec["status"] != "ok" or not self.is_cert_public(rec["cert_id"]):
                return None
        try:
            data = self._bank_questions(filename)
        except CatalogError:
            return None
        if only_visible:
            hidden = self._hidden_set(filename, rec["id"])
            if hidden:
                return [q for q in data if isinstance(q, dict) and str(q.get("_uid")) not in hidden]
        return data

    def list_certs_public(self):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            certs = conn.execute(
                "SELECT * FROM certs WHERE deleted_at IS NULL AND visible=1 ORDER BY order_no, id").fetchall()
            out = []
            for c in certs:
                banks = conn.execute(
                    "SELECT id, status, visible, deleted_at FROM banks WHERE cert_id=? AND deleted_at IS NULL AND visible=1",
                    (c["id"],)).fetchall()
                live = [b for b in banks if b["status"] == "ok"]
                if not live:
                    continue
                ej = _json_loads(c["exam_json"], {}) or {}
                domains = ej.get("domains", {}) if isinstance(ej, dict) else {}
                out.append({"id": c["id"], "name": c["name"] or c["id"].upper(),
                            "description": c["description"] or "", "count": len(domains)})
            return out
        finally:
            conn.close()

    def list_banks_public(self, cert_id):
        cert_id = str(cert_id or "").lower()
        if not self.is_cert_public(cert_id):
            return []
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            rows = conn.execute(
                "SELECT filename FROM banks WHERE cert_id=? AND deleted_at IS NULL AND visible=1 AND status='ok' ORDER BY order_no, id",
                (cert_id,)).fetchall()
            return [r["filename"] for r in rows]
        finally:
            conn.close()

    def get_exam_config(self, include_hidden=False):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            return self._build_exam_config(conn, include_hidden=include_hidden, include_deleted=False)
        finally:
            conn.close()

    # ── 考試設定（與 exam_simulation_config 整合） ─────────
    def save_exam_config(self, config):
        if not isinstance(config, dict) or not isinstance(config.get("exam_configs"), dict):
            raise CatalogError("設定格式錯誤：缺少 exam_configs", 400)
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                now = _now()
                for raw_id, cfg in config["exam_configs"].items():
                    cid = str(raw_id).strip().lower()
                    if not CERT_ID_RE.match(cid):
                        raise CatalogError(f"無效的證照代碼: {raw_id}", 400)
                    if not isinstance(cfg, dict):
                        raise CatalogError(f"證照 {cid} 設定格式錯誤", 400)
                    row = conn.execute("SELECT * FROM certs WHERE id=?", (cid,)).fetchone()
                    name = str(cfg.get("name") or (row["name"] if row else "") or cid.upper())
                    try:
                        order_no = int(cfg.get("order", row["order_no"] if row else 999))
                    except Exception:
                        order_no = 999
                    ej = dict(cfg)
                    ej.pop("visible", None)
                    exam_json = json.dumps(ej, ensure_ascii=False)
                    if row:
                        conn.execute("UPDATE certs SET name=?, order_no=?, exam_json=?, updated_at=? WHERE id=?",
                                     (name, order_no, exam_json, now, cid))
                    else:
                        conn.execute(
                            "INSERT INTO certs(id,name,description,order_no,visible,exam_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                            (cid, name, "", order_no, 1, exam_json, now, now))
                self._audit(conn, "save_exam_config", "cert", "bulk", {"certs": list(config["exam_configs"].keys())})
                self._bump_cache_version(conn)
                conn.commit()
                self._mirror_exam_config(conn)
            finally:
                conn.close()
            self._cert_domain_cache.clear()
        return self.get_exam_config(include_hidden=True)

    # ── 管理：證照 ─────────────────────────────────────────
    def _cert_row(self, conn, cert_id):
        return conn.execute("SELECT * FROM certs WHERE id=?", (str(cert_id).lower(),)).fetchone()

    def _validate_domains(self, domains):
        if domains is None:
            return {}
        if not isinstance(domains, dict):
            raise CatalogError("領域設定必須是物件", 400)
        total = 0.0
        clean = {}
        for k, v in domains.items():
            did = str(k).strip()
            if not did:
                raise CatalogError("領域 id 不可為空", 400)
            if not isinstance(v, dict):
                raise CatalogError(f"領域 {did} 設定格式錯誤", 400)
            try:
                pct = float(v.get("percentage", 0) or 0)
            except Exception:
                raise CatalogError(f"領域 {did} 占比必須是數字", 400)
            if pct < 0 or pct > 100:
                raise CatalogError(f"領域 {did} 占比必須在 0-100", 400)
            total += pct
            clean[did] = {
                "name": str(v.get("name", "") or ""),
                "description": str(v.get("description", "") or ""),
                "percentage": pct if pct != int(pct) else int(pct),
            }
        if clean and abs(total - 100) > 0.05:
            raise CatalogError(f"領域占比總和必須為 100（目前 {total:g}）", 400)
        return clean

    def list_certs_admin(self, include_deleted=False):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            q = "SELECT * FROM certs" + ("" if include_deleted else " WHERE deleted_at IS NULL") + " ORDER BY order_no, id"
            rows = conn.execute(q).fetchall()
            out = []
            for r in rows:
                ej = _json_loads(r["exam_json"], {}) or {}
                counts = conn.execute(
                    "SELECT COUNT(*) AS total, SUM(CASE WHEN deleted_at IS NULL THEN 1 ELSE 0 END) AS live FROM banks WHERE cert_id=?",
                    (r["id"],)).fetchone()
                out.append({
                    "id": r["id"], "name": r["name"], "description": r["description"],
                    "order_no": r["order_no"], "visible": bool(r["visible"]), "deleted": bool(r["deleted_at"]),
                    "domains": ej.get("domains", {}) if isinstance(ej, dict) else {},
                    "time_limit": ej.get("time_limit"), "total_questions": ej.get("total_questions"),
                    "banks_total": counts["total"] or 0, "banks_live": counts["live"] or 0,
                    "created_at": r["created_at"], "updated_at": r["updated_at"], "deleted_at": r["deleted_at"],
                })
            return out
        finally:
            conn.close()

    def create_cert(self, data):
        if not isinstance(data, dict):
            raise CatalogError("資料格式錯誤", 400)
        cid = str(data.get("id", "")).strip().lower()
        if not CERT_ID_RE.match(cid) or cid in RESERVED_CERT_IDS:
            raise CatalogError("證照代碼只能用英文字母開頭的小寫英數與連字號（最長 20 字）", 400)
        name = str(data.get("name", "") or "").strip()
        if not name:
            raise CatalogError("證照名稱不可為空", 400)
        domains = self._validate_domains(data.get("domains", {}))
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                if self._cert_row(conn, cid):
                    raise CatalogError("證照代碼已存在", 409)
                now = _now()
                ej = {"name": name, "order": int(data.get("order_no", 999) or 999), "domains": domains}
                if data.get("time_limit") not in (None, ""):
                    ej["time_limit"] = int(data["time_limit"])
                if data.get("total_questions") not in (None, ""):
                    ej["total_questions"] = int(data["total_questions"])
                visible = 1 if data.get("visible", True) else 0
                conn.execute(
                    "INSERT INTO certs(id,name,description,order_no,visible,exam_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (cid, name, str(data.get("description", "") or ""), int(data.get("order_no", 999) or 999),
                     visible, json.dumps(ej, ensure_ascii=False), now, now))
                self._audit(conn, "create_cert", "cert", cid, {"name": name, "visible": visible})
                self._bump_cache_version(conn)
                conn.commit()
                self._mirror_exam_config(conn)
            finally:
                conn.close()
            self._cert_domain_cache.pop(cid, None)
        return next(c for c in self.list_certs_admin() if c["id"] == cid)

    def update_cert(self, cert_id, data):
        cid = str(cert_id).lower()
        if not isinstance(data, dict):
            raise CatalogError("資料格式錯誤", 400)
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._cert_row(conn, cid)
                if not row or row["deleted_at"]:
                    raise CatalogError("找不到證照", 404)
                ej = _json_loads(row["exam_json"], {}) or {}
                if "domains" in data:
                    ej["domains"] = self._validate_domains(data["domains"])
                name = str(data.get("name", row["name"]) or "").strip()
                if not name:
                    raise CatalogError("證照名稱不可為空", 400)
                description = str(data.get("description", row["description"]) or "")
                try:
                    order_no = int(data.get("order_no", row["order_no"]))
                except Exception:
                    raise CatalogError("排序必須是整數", 400)
                visible = row["visible"] if "visible" not in data else (1 if data["visible"] else 0)
                if "time_limit" in data:
                    if data["time_limit"] in (None, ""):
                        ej.pop("time_limit", None)
                    else:
                        ej["time_limit"] = int(data["time_limit"])
                if "total_questions" in data:
                    if data["total_questions"] in (None, ""):
                        ej.pop("total_questions", None)
                    else:
                        ej["total_questions"] = int(data["total_questions"])
                ej["name"] = name
                ej["order"] = order_no
                conn.execute("UPDATE certs SET name=?, description=?, order_no=?, visible=?, exam_json=?, updated_at=? WHERE id=?",
                             (name, description, order_no, visible, json.dumps(ej, ensure_ascii=False), _now(), cid))
                self._audit(conn, "update_cert", "cert", cid,
                            {"name": name, "visible": bool(visible), "domains": list(ej.get("domains", {}).keys())})
                self._bump_cache_version(conn)
                conn.commit()
                self._mirror_exam_config(conn)
            finally:
                conn.close()
            self._cert_domain_cache.pop(cid, None)
        return next(c for c in self.list_certs_admin(include_deleted=True) if c["id"] == cid)

    def set_cert_visible(self, cert_id, visible):
        return self.update_cert(cert_id, {"visible": bool(visible)})

    def delete_cert(self, cert_id, force=False):
        cid = str(cert_id).lower()
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._cert_row(conn, cid)
                if not row or row["deleted_at"]:
                    raise CatalogError("找不到證照", 404)
                banks = conn.execute("SELECT * FROM banks WHERE cert_id=? AND deleted_at IS NULL", (cid,)).fetchall()
                if banks and not force:
                    raise CatalogError("此證照底下還有題庫，請先刪除/移動題庫，或選擇連同題庫一併刪除",
                                       409, {"banks": [b["filename"] for b in banks]})
                for b in banks:
                    self._delete_bank_row(conn, dict(b))
                conn.execute("UPDATE certs SET deleted_at=?, updated_at=? WHERE id=?", (_now(), _now(), cid))
                self._audit(conn, "delete_cert", "cert", cid, {"force": bool(force), "banks": len(banks)})
                self._bump_cache_version(conn)
                conn.commit()
                self._mirror_exam_config(conn)
            finally:
                conn.close()
            self.clear_cache()
        return {"deleted": cid, "banks": len(banks)}

    def restore_cert(self, cert_id):
        """還原證照，並一併還原該證照下「尚未永久刪除」的題庫（避免還原後前台仍看不到）。"""
        cid = str(cert_id).lower()
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._cert_row(conn, cid)
                if not row or not row["deleted_at"]:
                    raise CatalogError("找不到已刪除的證照", 404)
                conn.execute("UPDATE certs SET deleted_at=NULL, updated_at=? WHERE id=?", (_now(), cid))
                banks = conn.execute("SELECT * FROM banks WHERE cert_id=? AND deleted_at IS NOT NULL", (cid,)).fetchall()
                restored_banks = []
                for b in banks:
                    src = b["trash_path"]
                    dst = os.path.join(QUESTION_DIR, b["filename"])
                    if src and os.path.exists(src):
                        if os.path.exists(dst):
                            continue
                        os.makedirs(QUESTION_DIR, exist_ok=True)
                        shutil.move(src, dst)
                    elif not os.path.exists(dst):
                        continue
                    conn.execute("UPDATE banks SET deleted_at=NULL, trash_path='', updated_at=? WHERE id=?", (_now(), b["id"]))
                    restored_banks.append(b["filename"])
                self._audit(conn, "restore_cert", "cert", cid, {"banks": restored_banks})
                self._bump_cache_version(conn)
                conn.commit()
                self._mirror_exam_config(conn)
            finally:
                conn.close()
            self.clear_cache()
        if restored_banks:
            self.reconcile(force=True)
        return {"restored": cid, "banks": restored_banks}

    # ── 管理：題庫 ─────────────────────────────────────────
    def _bank_row(self, conn, bank_id):
        try:
            return conn.execute("SELECT * FROM banks WHERE id=?", (int(bank_id),)).fetchone()
        except Exception:
            return None

    def _next_bank_slug(self, conn, cert_id):
        rows = conn.execute("SELECT filename FROM banks WHERE cert_id=?", (cert_id,)).fetchall()
        n = 1
        used = {r["filename"] for r in rows}
        if os.path.isdir(QUESTION_DIR):
            used |= set(os.listdir(QUESTION_DIR))
        while f"{cert_id}_bank-{n}.json" in used:
            n += 1
        return f"bank-{n}"

    def _assign_uids_and_validate(self, questions, cert_id, conn):
        """匯入/新增題庫用：檢查格式、指派 _uid、確保題號唯一、寫入索引資料。"""
        if not isinstance(questions, list):
            raise CatalogError("題目資料必須是陣列", 400)
        if len(questions) > 20000:
            raise CatalogError("單一題庫最多 20000 題", 400)
        existing_qids = set()
        out = []
        errors = []
        for i, q in enumerate(questions):
            if not isinstance(q, dict):
                errors.append(f"第 {i + 1} 題不是物件")
                continue
            q = dict(q)
            q.pop("_uid", None)
            normalize_question(q)
            errs = validate_question_payload(q)
            qid = _qid_of(q).strip()
            if not qid:
                errs.append("題號不可為空")
            elif qid in existing_qids:
                errs.append(f"題號重複: {qid}")
            if errs:
                errors.append(f"第 {i + 1} 題: " + "；".join(errs))
                continue
            existing_qids.add(qid)
            q["題號"] = qid
            q["_uid"] = _new_uid()
            out.append(q)
        if errors:
            raise CatalogError("題目驗證失敗", 422, {"errors": errors[:50], "error_count": len(errors)})
        return out

    def create_bank(self, data):
        """新增題庫（可同時匯入題目）。"""
        if not isinstance(data, dict):
            raise CatalogError("資料格式錯誤", 400)
        cid = str(data.get("cert_id", "")).strip().lower()
        title = str(data.get("title", "") or "").strip()
        if not title:
            raise CatalogError("題庫名稱不可為空", 400)
        slug = str(data.get("slug", "") or "").strip()
        questions_in = data.get("questions") or []
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                cert = self._cert_row(conn, cid)
                if not cert or cert["deleted_at"]:
                    raise CatalogError("找不到證照", 404)
                if not slug:
                    slug = self._next_bank_slug(conn, cid)
                if slug.endswith(".json"):
                    slug = slug[:-5]
                if not SLUG_RE.match(slug) or ".." in slug:
                    raise CatalogError("檔名代碼只能使用英數字、. _ -（不接受中文或路徑）", 400)
                filename = f"{cid}_{slug}.json"
                if conn.execute("SELECT id FROM banks WHERE filename=?", (filename,)).fetchone():
                    raise CatalogError("題庫檔名已存在", 409)
                if os.path.exists(os.path.join(QUESTION_DIR, filename)):
                    raise CatalogError("磁碟上已有同名題庫檔", 409)
                questions = self._assign_uids_and_validate(questions_in, cid, conn)
                os.makedirs(QUESTION_DIR, exist_ok=True)
                self._write_bank(filename, questions, snapshot=False)
                now = _now()
                cur = conn.execute(
                    "INSERT INTO banks(cert_id,filename,title,description,order_no,visible,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (cid, filename, title, str(data.get("description", "") or ""),
                     int(data.get("order_no", 999) or 999), 1 if data.get("visible", True) else 0, "ok", now, now))
                bank_id = cur.lastrowid
                self._replace_index(conn, bank_id, filename, questions, {})
                st = os.stat(os.path.join(QUESTION_DIR, filename))
                self._set_meta(conn, f"bank_sig:{filename}", f"{st.st_mtime_ns}:{st.st_size}")
                self._audit(conn, "create_bank", "bank", filename, {"cert": cid, "title": title, "questions": len(questions)})
                self._bump_cache_version(conn)
                conn.commit()
                new_bank_id = bank_id
            finally:
                conn.close()
            self.clear_cache()
        return self.get_bank_record_by_id(new_bank_id)

    def _replace_index(self, conn, bank_id, filename, questions, hidden_map):
        now = _now()
        conn.execute("DELETE FROM question_index WHERE bank_id=?", (bank_id,))
        rows = []
        for i, q in enumerate(questions):
            uid = str(q.get("_uid"))
            rows.append((uid, bank_id, _qid_of(q), _domain_of(q), _qtype_of(q), _scenario_of(q),
                         1 if hidden_map.get(uid) else 0, i, now))
        conn.executemany(
            "INSERT OR REPLACE INTO question_index(uid,bank_id,qid,domain,qtype,scenario,hidden,pos,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            rows)

    def _bank_admin_dict(self, rec):
        return {
            "id": rec["id"], "cert_id": rec["cert_id"], "filename": rec["filename"], "title": rec["title"],
            "description": rec["description"], "order_no": rec["order_no"], "visible": bool(rec["visible"]),
            "status": rec["status"], "last_error": rec["last_error"], "deleted": bool(rec["deleted_at"]),
            "created_at": rec["created_at"], "updated_at": rec["updated_at"], "deleted_at": rec["deleted_at"],
        }

    def list_banks_admin(self, cert_id=None, include_deleted=False):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            sql = "SELECT * FROM banks WHERE 1=1"
            args = []
            if cert_id:
                sql += " AND cert_id=?"
                args.append(str(cert_id).lower())
            if not include_deleted:
                sql += " AND deleted_at IS NULL"
            sql += " ORDER BY order_no, id"
            rows = conn.execute(sql, args).fetchall()
            out = []
            for r in rows:
                d = self._bank_admin_dict(r)
                cnt = conn.execute("SELECT COUNT(*) AS c FROM question_index WHERE bank_id=?", (r["id"],)).fetchone()["c"]
                d["question_count"] = cnt
                tcnt = conn.execute("SELECT COUNT(*) AS c FROM question_trash WHERE bank_id=?", (r["id"],)).fetchone()["c"]
                d["trash_count"] = tcnt
                out.append(d)
            return out
        finally:
            conn.close()

    def _live_bank_for_update(self, conn, bank_id):
        row = self._bank_row(conn, bank_id)
        if not row or row["deleted_at"]:
            raise CatalogError("找不到題庫", 404)
        if row["status"] != "ok":
            raise CatalogError(f"題庫目前狀態為 {row['status']}，無法編輯內容（{row['last_error']}）", 409)
        return dict(row)

    def update_bank(self, bank_id, data):
        if not isinstance(data, dict):
            raise CatalogError("資料格式錯誤", 400)
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._bank_row(conn, bank_id)
                if not row or row["deleted_at"]:
                    raise CatalogError("找不到題庫", 404)
                title = str(data.get("title", row["title"]) or "").strip()
                if not title:
                    raise CatalogError("題庫名稱不可為空", 400)
                description = str(data.get("description", row["description"]) or "")
                try:
                    order_no = int(data.get("order_no", row["order_no"]))
                except Exception:
                    raise CatalogError("排序必須是整數", 400)
                visible = row["visible"] if "visible" not in data else (1 if data["visible"] else 0)
                conn.execute("UPDATE banks SET title=?, description=?, order_no=?, visible=?, updated_at=? WHERE id=?",
                             (title, description, order_no, visible, _now(), row["id"]))
                self._audit(conn, "update_bank", "bank", row["filename"],
                            {"title": title, "visible": bool(visible), "order_no": order_no})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self.clear_cache()
        return self._bank_admin_dict(self.get_bank_record(row["filename"]))

    def set_bank_visible(self, bank_id, visible):
        return self.update_bank(bank_id, {"visible": bool(visible)})

    def _delete_bank_row(self, conn, row):
        """軟刪除題庫：檔案搬到 backups/trash/banks/，索引移除。"""
        filename = row["filename"]
        src = os.path.join(QUESTION_DIR, filename)
        now = _now()
        trash_path = ""
        if os.path.exists(src):
            os.makedirs(TRASH_BANKS_DIR, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            dst = os.path.join(TRASH_BANKS_DIR, f"{ts}__{filename}")
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(TRASH_BANKS_DIR, f"{ts}_{n}__{filename}")
                n += 1
            shutil.move(src, dst)
            trash_path = dst
        conn.execute("UPDATE banks SET deleted_at=?, trash_path=?, updated_at=? WHERE id=?", (now, trash_path, now, row["id"]))
        conn.execute("DELETE FROM question_index WHERE bank_id=?", (row["id"],))
        self._audit(conn, "delete_bank", "bank", filename, {"trash_path": os.path.basename(trash_path) if trash_path else ""})
        self._set_meta(conn, f"bank_sig:{filename}", "")

    def delete_bank(self, bank_id):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._bank_row(conn, bank_id)
                if not row or row["deleted_at"]:
                    raise CatalogError("找不到題庫", 404)
                self._delete_bank_row(conn, dict(row))
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self.clear_cache()
        return {"deleted": row["filename"]}

    def restore_bank(self, bank_id):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._bank_row(conn, bank_id)
                if not row or not row["deleted_at"]:
                    raise CatalogError("找不到已刪除的題庫", 404)
                src = row["trash_path"]
                dst = os.path.join(QUESTION_DIR, row["filename"])
                if src and os.path.exists(src):
                    if os.path.exists(dst):
                        raise CatalogError("題庫檔已存在於 question_banks，無法還原", 409)
                    os.makedirs(QUESTION_DIR, exist_ok=True)
                    shutil.move(src, dst)
                elif not os.path.exists(dst):
                    raise CatalogError("找不到垃圾桶中的題庫檔，無法還原", 409)
                conn.execute("UPDATE banks SET deleted_at=NULL, trash_path='', updated_at=? WHERE id=?", (_now(), row["id"]))
                self._audit(conn, "restore_bank", "bank", row["filename"])
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self.clear_cache()
        self.reconcile(force=True)
        return self._bank_admin_dict(self.get_bank_record(row["filename"]))

    def purge_bank(self, bank_id):
        """永久刪除『已在垃圾桶』的題庫（檔案 + 垃圾桶題目 + 目錄列）。"""
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                row = self._bank_row(conn, bank_id)
                if not row or not row["deleted_at"]:
                    raise CatalogError("只能永久刪除已在垃圾桶的題庫", 409)
                if row["trash_path"] and os.path.exists(row["trash_path"]):
                    os.remove(row["trash_path"])
                conn.execute("DELETE FROM question_trash WHERE bank_id=?", (row["id"],))
                conn.execute("DELETE FROM banks WHERE id=?", (row["id"],))
                self._audit(conn, "purge_bank", "bank", row["filename"])
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self.clear_cache()
        return {"purged": True}

    # ── 管理：題目 ─────────────────────────────────────────
    def _index_rows(self, conn, bank_id):
        return {r["uid"]: dict(r) for r in conn.execute(
            "SELECT * FROM question_index WHERE bank_id=? ORDER BY pos", (bank_id,)).fetchall()}

    def _next_qid(self, cert_id, existing_qids):
        n = 1
        pat = re.compile(r"^" + re.escape(cert_id) + r"-(\d+)$")
        for qid in existing_qids:
            m = pat.match(qid)
            if m:
                n = max(n, int(m.group(1)) + 1)
        while f"{cert_id}-{n}" in existing_qids:
            n += 1
        return f"{cert_id}-{n}"

    def list_questions_admin(self, bank_id, status="all", search="", domain="", qtype="", page=1, per_page=50):
        """status: all | visible | hidden | trash"""
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            bank = self._bank_row(conn, bank_id)
            if not bank:
                raise CatalogError("找不到題庫", 404)
            page = max(1, int(page or 1))
            per_page = min(200, max(1, int(per_page or 50)))
            search_l = str(search or "").strip().lower()
            if status == "trash":
                rows = conn.execute("SELECT * FROM question_trash WHERE bank_id=? ORDER BY deleted_at DESC, pos", (bank_id,)).fetchall()
                items = []
                for r in rows:
                    content = _json_loads(r["content"], {}) or {}
                    text = str(content.get("題目") or content.get("question") or "")
                    if domain and str(r["domain"]) != str(domain):
                        continue
                    if qtype and str(r["qtype"] or "") != qtype:
                        continue
                    if search_l and search_l not in text.lower() and search_l not in str(r["qid"]).lower():
                        continue
                    items.append({"uid": r["uid"], "qid": r["qid"], "text": text, "domain": r["domain"],
                                  "qtype": r["qtype"], "hidden": bool(r["hidden"]), "deleted": True,
                                  "deleted_at": r["deleted_at"]})
            else:
                questions = self._bank_questions(bank["filename"])
                idx = self._index_rows(conn, bank["id"])
                items = []
                for i, q in enumerate(questions):
                    if not isinstance(q, dict):
                        continue
                    uid = str(q.get("_uid") or "")
                    meta = idx.get(uid, {})
                    hidden = bool(meta.get("hidden", 0))
                    if status == "visible" and hidden:
                        continue
                    if status == "hidden" and not hidden:
                        continue
                    qid = _qid_of(q)
                    dom = _domain_of(q)
                    qt = _qtype_of(q)
                    if domain and dom != str(domain):
                        continue
                    if qtype and qt != qtype:
                        continue
                    text = str(q.get("題目") or q.get("question") or "")
                    if search_l and search_l not in text.lower() and search_l not in qid.lower():
                        continue
                    items.append({"uid": uid, "qid": qid, "text": text, "domain": dom, "qtype": qt or "單選題",
                                  "hidden": hidden, "deleted": False, "pos": i})
            total = len(items)
            start = (page - 1) * per_page
            return {"items": items[start:start + per_page], "total": total, "page": page, "per_page": per_page,
                    "bank": self._bank_admin_dict(dict(bank))}
        finally:
            conn.close()

    def get_question_admin(self, uid):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            t = conn.execute("SELECT * FROM question_trash WHERE uid=?", (uid,)).fetchone()
            if t:
                content = _json_loads(t["content"], {}) or {}
                return {"uid": uid, "question": content, "hidden": bool(t["hidden"]), "deleted": True,
                        "deleted_at": t["deleted_at"], "bank_id": t["bank_id"], "filename": t["filename"], "qid": t["qid"]}
            idx = conn.execute("SELECT * FROM question_index WHERE uid=?", (uid,)).fetchone()
            if not idx:
                raise CatalogError("找不到題目", 404)
            bank = self._bank_row(conn, idx["bank_id"])
            if not bank:
                raise CatalogError("找不到題庫", 404)
            questions = self._bank_questions(bank["filename"])
            q = next((x for x in questions if isinstance(x, dict) and str(x.get("_uid")) == uid), None)
            if q is None:
                raise CatalogError("找不到題目", 404)
            return {"uid": uid, "question": q, "hidden": bool(idx["hidden"]), "deleted": False,
                    "bank_id": bank["id"], "filename": bank["filename"], "qid": _qid_of(q)}
        finally:
            conn.close()

    def add_question(self, bank_id, data):
        if not isinstance(data, dict):
            raise CatalogError("資料格式錯誤", 400)
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                bank = self._live_bank_for_update(conn, bank_id)
                questions = self._bank_questions(bank["filename"])
                q = dict(data)
                q.pop("_uid", None)
                normalize_question(q)
                existing_qids = {_qid_of(x) for x in questions if isinstance(x, dict)}
                qid = _qid_of(q).strip()
                if not qid:
                    qid = self._next_qid(bank["cert_id"], existing_qids)
                    q["題號"] = qid
                if qid in existing_qids:
                    raise CatalogError(f"題號已存在: {qid}", 409)
                errors = validate_question_payload(q)
                if errors:
                    raise CatalogError("題目驗證失敗", 422, {"errors": errors})
                uid = _new_uid()
                while conn.execute("SELECT uid FROM question_index WHERE uid=?", (uid,)).fetchone():
                    uid = _new_uid()
                q["_uid"] = uid
                questions.append(q)
                self._write_bank(bank["filename"], questions)
                pos = len(questions) - 1
                conn.execute(
                    "INSERT OR REPLACE INTO question_index(uid,bank_id,qid,domain,qtype,scenario,hidden,pos,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (uid, bank["id"], qid, _domain_of(q), _qtype_of(q), _scenario_of(q), 0, pos, _now()))
                self._update_bank_sig(conn, bank["filename"])
                self._audit(conn, "add_question", "question", uid, {"bank": bank["filename"], "qid": qid})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self._hidden_cache.pop(bank["filename"], None)
        return {"uid": uid, "qid": qid, "question": q}

    def update_question(self, uid, data, partial=True):
        if not isinstance(data, dict):
            raise CatalogError("資料格式錯誤", 400)
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                idx = conn.execute("SELECT * FROM question_index WHERE uid=?", (uid,)).fetchone()
                if not idx:
                    raise CatalogError("找不到題目", 404)
                bank = self._live_bank_for_update(conn, idx["bank_id"])
                questions = self._bank_questions(bank["filename"])
                pos = next((i for i, x in enumerate(questions) if isinstance(x, dict) and str(x.get("_uid")) == uid), None)
                if pos is None:
                    raise CatalogError("找不到題目", 404)
                existing = questions[pos]
                newq = dict(existing) if partial else {}
                for k, v in data.items():
                    if k == "_uid":
                        continue
                    newq[k] = v
                newq["_uid"] = uid
                normalize_question(newq)
                qid = _qid_of(newq).strip()
                if not qid:
                    raise CatalogError("題號不可為空", 400)
                if qid != _qid_of(existing):
                    for i, x in enumerate(questions):
                        if i != pos and isinstance(x, dict) and _qid_of(x) == qid:
                            raise CatalogError(f"題號已存在: {qid}", 409)
                errors = validate_question_payload(newq)
                if errors:
                    raise CatalogError("題目驗證失敗", 422, {"errors": errors})
                questions[pos] = newq
                self._write_bank(bank["filename"], questions)
                conn.execute(
                    "UPDATE question_index SET qid=?, domain=?, qtype=?, scenario=?, updated_at=? WHERE uid=?",
                    (qid, _domain_of(newq), _qtype_of(newq), _scenario_of(newq), _now(), uid))
                self._update_bank_sig(conn, bank["filename"])
                self._audit(conn, "update_question", "question", uid,
                            {"bank": bank["filename"], "qid": qid, "fields": sorted(data.keys())[:30]})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self._hidden_cache.pop(bank["filename"], None)
        return {"uid": uid, "qid": qid, "question": newq}

    def _update_bank_sig(self, conn, filename):
        try:
            st = os.stat(os.path.join(QUESTION_DIR, filename))
            self._set_meta(conn, f"bank_sig:{filename}", f"{st.st_mtime_ns}:{st.st_size}")
        except Exception:
            pass

    def _find_uid_by_bank_qid(self, conn, filename, qid):
        bank = conn.execute("SELECT * FROM banks WHERE filename=?", (filename,)).fetchone()
        if not bank or bank["deleted_at"]:
            raise CatalogError("找不到題庫", 404)
        rows = conn.execute("SELECT uid FROM question_index WHERE bank_id=? AND qid=?", (bank["id"], str(qid))).fetchall()
        if len(rows) == 1:
            return rows[0]["uid"], dict(bank)
        if len(rows) > 1:
            raise CatalogError("此題號在題庫中不唯一，請改用 uid 指定", 409, {"uids": [r["uid"] for r in rows]})
        # 可能在垃圾桶
        t = conn.execute("SELECT uid FROM question_trash WHERE bank_id=? AND qid=?", (bank["id"], str(qid))).fetchone()
        if t:
            raise CatalogError("此題目已在垃圾桶", 409, {"uid": t["uid"]})
        raise CatalogError(f"找不到題號: {qid}", 404)

    def resolve_uid(self, bank, uid=None, qid=None):
        if uid:
            return str(uid)
        if not bank or not qid:
            raise CatalogError("缺少 bank 與 uid/qid", 400)
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            res = self._find_uid_by_bank_qid(conn, bank, qid)
            return res[0]
        finally:
            conn.close()

    def delete_question(self, uid):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                idx = conn.execute("SELECT * FROM question_index WHERE uid=?", (uid,)).fetchone()
                if not idx:
                    if conn.execute("SELECT uid FROM question_trash WHERE uid=?", (uid,)).fetchone():
                        raise CatalogError("題目已在垃圾桶", 409)
                    raise CatalogError("找不到題目", 404)
                bank = self._live_bank_for_update(conn, idx["bank_id"])
                questions = self._bank_questions(bank["filename"])
                pos = next((i for i, x in enumerate(questions) if isinstance(x, dict) and str(x.get("_uid")) == uid), None)
                if pos is None:
                    raise CatalogError("找不到題目", 404)
                q = questions.pop(pos)
                self._write_bank(bank["filename"], questions)
                conn.execute(
                    "INSERT OR REPLACE INTO question_trash(uid,bank_id,cert_id,filename,qid,domain,qtype,hidden,pos,content,deleted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (uid, bank["id"], bank["cert_id"], bank["filename"], _qid_of(q), _domain_of(q), _qtype_of(q),
                     idx["hidden"], pos, json.dumps(q, ensure_ascii=False), _now()))
                conn.execute("DELETE FROM question_index WHERE uid=?", (uid,))
                # 重算剩餘位置
                conn.execute("UPDATE question_index SET pos = pos - 1 WHERE bank_id=? AND pos > ?", (bank["id"], pos))
                self._update_bank_sig(conn, bank["filename"])
                self._audit(conn, "delete_question", "question", uid, {"bank": bank["filename"], "qid": _qid_of(q)})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self._hidden_cache.pop(bank["filename"], None)
        return {"deleted": uid, "trashed": True}

    def restore_question(self, uid):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                t = conn.execute("SELECT * FROM question_trash WHERE uid=?", (uid,)).fetchone()
                if not t:
                    raise CatalogError("垃圾桶中找不到題目", 404)
                bank = self._live_bank_for_update(conn, t["bank_id"])
                questions = self._bank_questions(bank["filename"])
                if any(isinstance(x, dict) and (str(x.get("_uid")) == uid or _qid_of(x) == t["qid"]) for x in questions):
                    raise CatalogError(f"題號 {t['qid']} 已存在於題庫，請先修改或刪除現有題目", 409)
                q = _json_loads(t["content"], {}) or {}
                q["_uid"] = uid
                questions.append(q)
                self._write_bank(bank["filename"], questions)
                pos = len(questions) - 1
                conn.execute(
                    "INSERT OR REPLACE INTO question_index(uid,bank_id,qid,domain,qtype,scenario,hidden,pos,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (uid, bank["id"], t["qid"], _domain_of(q), _qtype_of(q), _scenario_of(q), t["hidden"], pos, _now()))
                conn.execute("DELETE FROM question_trash WHERE uid=?", (uid,))
                self._update_bank_sig(conn, bank["filename"])
                self._audit(conn, "restore_question", "question", uid, {"bank": bank["filename"], "qid": t["qid"]})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
            self._hidden_cache.pop(t["filename"], None)
        return {"restored": uid, "qid": t["qid"]}

    def purge_question(self, uid):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                t = conn.execute("SELECT * FROM question_trash WHERE uid=?", (uid,)).fetchone()
                if not t:
                    raise CatalogError("只能永久刪除垃圾桶中的題目", 409)
                conn.execute("DELETE FROM question_trash WHERE uid=?", (uid,))
                self._audit(conn, "purge_question", "question", uid, {"filename": t["filename"], "qid": t["qid"]})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
        return {"purged": uid}

    def set_question_hidden(self, uid, hidden):
        with self._lock:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                idx = conn.execute("SELECT * FROM question_index WHERE uid=?", (uid,)).fetchone()
                if not idx:
                    raise CatalogError("找不到題目", 404)
                bank = self._bank_row(conn, idx["bank_id"])
                conn.execute("UPDATE question_index SET hidden=?, updated_at=? WHERE uid=?", (1 if hidden else 0, _now(), uid))
                self._audit(conn, "hide_question" if hidden else "unhide_question", "question", uid, {"qid": idx["qid"]})
                self._bump_cache_version(conn)
                conn.commit()
                filename = bank["filename"] if bank else ""
            finally:
                conn.close()
            if filename:
                self._hidden_cache.pop(filename, None)
        return {"uid": uid, "hidden": bool(hidden)}

    def update_explanation(self, filename, text, uid=None, qid=None, only_if_empty=False):
        """AI 解析 / 手動解析回寫。"""
        with self._lock:
            uid = self.resolve_uid(filename, uid=uid, qid=qid)
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                idx = conn.execute("SELECT * FROM question_index WHERE uid=?", (uid,)).fetchone()
                if not idx:
                    raise CatalogError("找不到題目", 404)
                bank = self._live_bank_for_update(conn, idx["bank_id"])
                if bank["filename"] != filename:
                    raise CatalogError("題目與題庫不符", 400)
                questions = self._bank_questions(filename)
                pos = next((i for i, x in enumerate(questions) if isinstance(x, dict) and str(x.get("_uid")) == uid), None)
                if pos is None:
                    raise CatalogError("找不到題目", 404)
                q = questions[pos]
                if only_if_empty and str(q.get("詳解", "") or "").strip():
                    return {"uid": uid, "updated": False}
                q["詳解"] = text
                self._write_bank(filename, questions)
                self._update_bank_sig(conn, filename)
                self._audit(conn, "update_explanation", "question", uid, {"bank": filename})
                self._bump_cache_version(conn)
                conn.commit()
            finally:
                conn.close()
        return {"uid": uid, "updated": True}

    # ── 管理：審計 / 摘要 ─────────────────────────────────
    def list_audit(self, limit=100):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            rows = conn.execute("SELECT * FROM admin_audit ORDER BY id DESC LIMIT ?", (min(500, int(limit or 100)),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def counts(self):
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            out = {}
            for t in ("certs", "banks", "question_index", "question_trash", "admin_audit"):
                out[t] = conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            out["banks_ok"] = conn.execute("SELECT COUNT(*) AS c FROM banks WHERE status='ok' AND deleted_at IS NULL").fetchone()["c"]
            out["banks_invalid"] = conn.execute("SELECT COUNT(*) AS c FROM banks WHERE status='invalid' AND deleted_at IS NULL").fetchone()["c"]
            return out
        finally:
            conn.close()

    def summary(self):
        try:
            conn = self._connect()
            try:
                self._ensure_schema(conn)
                certs = conn.execute("SELECT COUNT(*) AS c FROM certs WHERE deleted_at IS NULL").fetchone()["c"]
                banks = conn.execute("SELECT COUNT(*) AS c FROM banks WHERE deleted_at IS NULL").fetchone()["c"]
                qs = conn.execute("SELECT COUNT(*) AS c FROM question_index").fetchone()["c"]
                return {"certs": certs, "banks": banks, "questions": qs,
                        "cache_version": self._get_meta(conn, "cache_version", "0")}
            finally:
                conn.close()
        except Exception as e:
            return {"error": str(e)}


catalog = CatalogService()
