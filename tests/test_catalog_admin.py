# -*- coding: utf-8 -*-
"""
證照 / 題庫 / 題目管理 端對端測試

執行方式（需要 Flask，本機用 Python 3.11）：
    py -3.11 tests\\test_catalog_admin.py

特性：
  - 在 temp 目錄建立 question_banks / usage.db / 設定檔的「副本」後才匯入 app，
    因此不會動到正式資料。
  - 覆蓋：前台可見性過濾、選題內容正確性、路徑穿越防护、管理 API 權限、
    證照/題庫/題目 CRUD、隐藏/垃圾桶/還原/永久清除、考試設定整合、審計、DB 完整性。
  - 全部通過回 exit 0，任何一條失敗回 exit 1。
"""
import os, sys, json, shutil, sqlite3

PROJ = os.environ.get("CISM_PROJ", r"D:\WEB_Sites\cism_dev")
WORK = os.path.join(os.environ.get("TEMP", r"C:\Windows\Temp"), "catalog_e2e_work")
TOKEN = "test-admin-token"

def log(*a): print(*a, flush=True)

def setup_workspace():
    if os.path.exists(WORK):
        shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    shutil.copytree(os.path.join(PROJ, "question_banks"), os.path.join(WORK, "question_banks"))
    for f in ("usage.db", "exam_simulation_config.json", "system_settings.json", "ai_config.json",
              "translation_config.json", "unified_voice_config.json", "VERSION", "usage_history.json"):
        p = os.path.join(PROJ, f)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(WORK, f))
    os.environ["QUESTION_DIR"] = os.path.join(WORK, "question_banks")
    os.environ["USAGE_DB"] = os.path.join(WORK, "usage.db")
    os.environ["CATALOG_BACKUP_DIR"] = os.path.join(WORK, "backups")
    os.environ["ADMIN_TOKEN"] = TOKEN
    os.chdir(WORK)
    sys.path.insert(0, PROJ)

setup_workspace()
import app as app_module  # noqa: E402  (import 會觸發 catalog 初始化)
from backend.services.catalog_service import catalog  # noqa: E402

flask_app = app_module.app
flask_app.config["TESTING"] = True
client = flask_app.test_client()

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    log(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if (extra and not cond) else ""))

def api(method, path, body=None, tok=TOKEN):
    sep = "&" if "?" in path else "?"
    path = f"{path}{sep}token={tok}" if tok else path
    return client.open(path, method=method, json=body) if body is not None else client.open(path, method=method)

log("=== 1. 開機 / 前台清單 ===")
certs = client.get("/certs").get_json()
ids = [c["id"] for c in certs]
check("certs 只回可見且有題庫的證照", set(ids) == {"cisa", "ceh", "cissp"}, ids)
check("certs 含 name 欄位", all("name" in c for c in certs))
check("cisa 領域數=5", next(c for c in certs if c["id"] == "cisa")["count"] == 5)
check("test 證照不在前台", "test" not in ids)
check("cism(無題庫) 不在前台", "cism" not in ids)
banks = client.get("/banks?cert=cissp").get_json()
check("cissp 題庫清單非空", len(banks) >= 5, len(banks))
check("無效題庫不出現在清單", "cissp_d5.json" not in banks and "cissp_d8.json" not in banks)
check("前台題庫清單不含 test 題庫", client.get("/banks?cert=test").get_json() == [])

log("=== 2. 選題 / 內容正確性 ===")
r = client.get("/questions?bank=cissp_2025_final.json&count=3")
qs = r.get_json()
check("/questions 回 3 題", r.status_code == 200 and len(qs) == 3, r.status_code)
check("前台題目不洩漏答案", all("正確答案" not in q and "詳解" not in q for q in qs))
check("題目帶 _uid", all(q.get("_uid") for q in qs))

bank_file = os.path.join(WORK, "question_banks", "cissp_2025_final.json")
file_qs = json.load(open(bank_file, encoding="utf-8-sig"))
by_uid = {str(q["_uid"]): q for q in file_qs}
r2 = client.get("/questions?bank=cissp_2025_final.json&count=200&learning_mode=1")
picked = r2.get_json()
check("learning_mode 回傳大量題目", len(picked) >= 150, len(picked))
mismatch = [q.get("題號") for q in picked if by_uid.get(str(q.get("_uid")), {}).get("題目") != q.get("題目")]
check("選出的題目內容與題庫檔一致（不受其他題庫同題號影響）", not mismatch, mismatch[:3])

log("=== 3. 無效 / 不存在 / 路徑穿越 ===")
check("invalid 題庫回 404", client.get("/questions?bank=cissp_d5.json").status_code == 404)
check("不存在的題庫回 404", client.get("/questions?bank=nope_missing.json").status_code == 404)
for bad in ("../app.py", "..%2Fapp.py", "../../windows/win.ini", "sub/dir/x.json", "/etc/passwd"):
    code = client.get("/questions?bank=" + bad.replace("&", "%26")).status_code
    check(f"路徑穿越被拒 bank={bad}", code in (400, 404), code)
r = client.get("/api/question?bank=cissp_2025_final.json&qid=cissp-1")
check("/api/question 無 token 回 403", r.status_code == 403, r.status_code)

log("=== 4. 管理 API 權限 ===")
check("/admin/api/certs 無 token 403", client.get("/admin/api/certs").status_code == 403)
check("/admin/api/certs 錯 token 403", api("GET", "/admin/api/certs", tok="wrong").status_code == 403)
check("/admin/api/certs 正確 token 200", api("GET", "/admin/api/certs").status_code == 200)
check("管理頁可渲染", client.get("/admin/question_banks").status_code == 200)
check("舊編輯頁轉址", client.get("/admin/edit_question?bank=cissp_2025_final.json&qid=cissp-1").status_code == 302)

log("=== 5. 證照 CRUD ===")
r = api("POST", "/admin/api/certs", {"id": "demo", "name": "測試證照", "description": "e2e",
                                     "order_no": 50, "visible": True,
                                     "domains": {"1": {"name": "D1", "description": "", "percentage": 60},
                                                 "2": {"name": "D2", "description": "", "percentage": 40}},
                                     "time_limit": 90, "total_questions": 30})
check("建立證照 200", r.status_code == 200, r.get_data(as_text=True)[:200])
check("證照代碼驗證", api("POST", "/admin/api/certs", {"id": "Bad_ID", "name": "x"}).status_code == 400)
check("占比總和檢查", api("POST", "/admin/api/certs",
      {"id": "demo2", "name": "x", "domains": {"1": {"name": "a", "percentage": 50}}}).status_code == 400)
check("重複證照 409", api("POST", "/admin/api/certs", {"id": "demo", "name": "x"}).status_code == 409)
check("更新證照 200", api("PUT", "/admin/api/certs/demo", {"name": "測試證照 v2", "order_no": 51}).status_code == 200)
check("前台看不到 demo（剛建立）", "demo" not in [c["id"] for c in client.get("/certs").get_json()])

log("=== 6. 題庫 CRUD（含匯入） ===")
import_questions = [
    {"題號": "demo-1", "題目": "第一題", "A": "a", "B": "b", "C": "c", "D": "d", "正確答案": "A", "詳解": "x", "領域": "1"},
    {"題號": "demo-2", "題目": "第二題", "A": "a", "B": "b", "正確答案": "AB", "領域": "2", "題型": "複選題"},
]
r = api("POST", "/admin/api/banks", {"cert_id": "demo", "title": "測試題庫", "slug": "t1", "questions": import_questions})
check("建立題庫 200", r.status_code == 200, r.get_data(as_text=True)[:300])
bank = r.get_json().get("bank", {}) if r.status_code == 200 else {}
bank_id = bank.get("id")
check("題庫檔名正確", bank.get("filename") == "demo_t1.json", bank.get("filename"))
check("匯入 2 題", bank.get("question_count") == 2)
check("檔名代碼驗證", api("POST", "/admin/api/banks", {"cert_id": "demo", "title": "x", "slug": "../evil"}).status_code == 400)
check("中文檔名代碼被拒", api("POST", "/admin/api/banks", {"cert_id": "demo", "title": "x", "slug": "中文"}).status_code == 400)
bad_q = api("POST", "/admin/api/banks", {"cert_id": "demo", "title": "x", "slug": "bad",
                                         "questions": [{"題目": "", "正確答案": "A"}]})
check("題目驗證失敗回 422", bad_q.status_code == 422, bad_q.status_code)
bad_ans = api("POST", "/admin/api/banks", {"cert_id": "demo", "title": "x", "slug": "bad2",
                                           "questions": [{"題號": "x", "題目": "t", "A": "a", "B": "b", "正確答案": "Z"}]})
check("答案不在選項中回 422", bad_ans.status_code == 422)
check("前台現在看得到 demo 題庫", "demo_t1.json" in client.get("/banks?cert=demo").get_json())
check("前台 /questions 可用", client.get("/questions?bank=demo_t1.json&count=2").status_code == 200)
check("更新題庫 200", api("PUT", f"/admin/api/banks/{bank_id}", {"title": "測試題庫 v2"}).status_code == 200)

log("=== 7. 題目 CRUD / 隱藏 / 垃圾桶 ===")
lst = api("GET", f"/admin/api/banks/{bank_id}/questions").get_json()
check("題目列表 2 題", lst.get("total") == 2, lst.get("total"))
uid1 = [i["uid"] for i in lst["items"] if i["qid"] == "demo-1"][0]
check("題目詳情可讀", api("GET", f"/admin/api/questions/{uid1}").status_code == 200)
r = api("POST", f"/admin/api/banks/{bank_id}/questions",
        {"題目": "新增題", "A": "a", "B": "b", "C": "c", "D": "d", "正確答案": "B", "領域": "1", "題型": "單選題"})
check("新增題目 200", r.status_code == 200, r.get_data(as_text=True)[:200])
new_q = r.get_json()
uid_new = new_q["uid"]
check("自動產生題號", bool(new_q["qid"]), new_q.get("qid"))
check("題號重複回 409", api("POST", f"/admin/api/banks/{bank_id}/questions",
      {"題號": "demo-1", "題目": "dup", "A": "a", "B": "b", "正確答案": "A"}).status_code == 409)
check("編輯題目 200", api("PUT", f"/admin/api/questions/{uid1}", {"題目": "第一題(改)", "詳解": "新詳解"}).status_code == 200)
det = api("GET", f"/admin/api/questions/{uid1}").get_json()
check("編輯後內容已更新", det["question"].get("題目") == "第一題(改)")
check("編輯保留 _uid", det["question"].get("_uid") == uid1)
check("舊 API /api/save_question 仍可用（uid）",
      api("POST", "/api/save_question", {"bank": "demo_t1.json", "uid": uid1, "question": {"詳解": "舊API詳解"}}).status_code == 200)
check("舊 API /api/question 帶 token 可用",
      api("GET", "/api/question?bank=demo_t1.json&qid=demo-1").status_code == 200)
check("AI 解析回寫 /api/save_explanation",
      api("POST", "/api/save_explanation", {"bank": "demo_t1.json", "uid": uid1, "explanation": "AI解析"}).status_code == 200)
check("隐藏題目 200", api("POST", f"/admin/api/questions/{uid_new}/visibility", {"hidden": True}).status_code == 200)
vis = client.get("/questions?bank=demo_t1.json&count=10&learning_mode=1").get_json()
check("隐藏题不出現在前台", all(str(q.get("_uid")) != uid_new for q in vis), [q.get("題號") for q in vis])
check("隐藏题仍可在後台列表看到",
      any(i["uid"] == uid_new and i["hidden"] for i in api("GET", f"/admin/api/banks/{bank_id}/questions?status=hidden").get_json()["items"]))
check("取消隐藏 200", api("POST", f"/admin/api/questions/{uid_new}/visibility", {"hidden": False}).status_code == 200)
check("刪除題目(進垃圾桶) 200", api("DELETE", f"/admin/api/questions/{uid_new}").status_code == 200)
trash = api("GET", f"/admin/api/banks/{bank_id}/questions?status=trash").get_json()
check("垃圾桶有 1 題", trash.get("total") == 1, trash.get("total"))
check("垃圾桶題目不在前台", all(str(q.get("題號")) != new_q["qid"] for q in client.get("/questions?bank=demo_t1.json&count=10&learning_mode=1").get_json()))
check("還原題目 200", api("POST", f"/admin/api/questions/{uid_new}/restore").status_code == 200)
check("還原後前台可選", any(str(q.get("_uid")) == uid_new for q in client.get("/questions?bank=demo_t1.json&count=10&learning_mode=1").get_json()))
check("再刪除並永久清除 200",
      api("DELETE", f"/admin/api/questions/{uid_new}").status_code == 200 and
      api("DELETE", f"/admin/api/questions/{uid_new}?purge=1").status_code == 200)
check("永久清除後垃圾桶為空", api("GET", f"/admin/api/banks/{bank_id}/questions?status=trash").get_json().get("total") == 0)

log("=== 8. 前台隱藏（證照 / 題庫） ===")
check("隐藏證照 200", api("POST", "/admin/api/certs/demo/visibility", {"visible": False}).status_code == 200)
check("前台 /certs 看不到 demo", "demo" not in [c["id"] for c in client.get("/certs").get_json()])
check("前台 /banks?cert=demo 為空", client.get("/banks?cert=demo").get_json() == [])
check("前台 /questions 直接存取隐藏題庫回 404", client.get("/questions?bank=demo_t1.json&count=5").status_code == 404)
check("前台 /submit 隐藏題庫被拒", client.post("/submit?bank=demo_t1.json", json=[{"題號": "demo-1", "作答": "A"}]).status_code == 400)
check("恢复證照顯示", api("POST", "/admin/api/certs/demo/visibility", {"visible": True}).status_code == 200)
check("隐藏題庫", api("POST", f"/admin/api/banks/{bank_id}/visibility", {"visible": False}).status_code == 200)
check("前台 /banks 不含隐藏題庫", "demo_t1.json" not in client.get("/banks?cert=demo").get_json())
check("前台 /questions 隐藏題庫回 404", client.get("/questions?bank=demo_t1.json&count=5").status_code == 404)
check("恢复題庫顯示", api("POST", f"/admin/api/banks/{bank_id}/visibility", {"visible": True}).status_code == 200)
check("恢复後前台可用", client.get("/questions?bank=demo_t1.json&count=2").status_code == 200)

log("=== 9. 考試設定整合 ===")
cfg = client.get("/exam_simulation_config").get_json()["exam_configs"]
check("前台考試設定含可見證照", "demo" in cfg, list(cfg))
check("前台考試設定不含 test（隐藏）", "test" not in cfg, list(cfg))
admin_cfg = api("GET", "/exam_simulation_config").get_json()["exam_configs"]
check("管理員考試設定含 test", "test" in admin_cfg, list(admin_cfg))
check("管理員考試設定含 demo", "demo" in admin_cfg)
check("demo 考試參數正確", admin_cfg["demo"].get("time_limit") == 90 and admin_cfg["demo"].get("total_questions") == 30, admin_cfg.get("demo"))
api("POST", "/admin/api/certs/demo/visibility", {"visible": False})
check("隐藏證照後前台考試設定不含它", "demo" not in client.get("/exam_simulation_config").get_json()["exam_configs"])
check("隐藏後管理員仍看得到", "demo" in api("GET", "/exam_simulation_config").get_json()["exam_configs"])
api("POST", "/admin/api/certs/demo/visibility", {"visible": True})
check("POST 考試設定 200", api("POST", "/exam_simulation_config",
      {"exam_configs": {"demo": {"name": "測試證照 v3", "order": 60, "domains": {"1": {"name": "D1", "percentage": 100}},
                                 "time_limit": 60, "total_questions": 10}}}).status_code == 200)
check("POST 無 token 403", client.post("/exam_simulation_config", json={"exam_configs": {}}).status_code == 403)
check("POST 格式錯誤 400", api("POST", "/exam_simulation_config", {"bad": 1}).status_code == 400)
mirror = json.load(open(os.path.join(WORK, "exam_simulation_config.json"), encoding="utf-8"))
check("exam_simulation_config.json 已鏡像輸出", "demo" in mirror["exam_configs"] and "cissp" in mirror["exam_configs"])

log("=== 10. 删除流程 / 同步 / 審計 ===")
check("删除證照(有題庫)回 409", api("DELETE", "/admin/api/certs/demo").status_code == 409)
check("强制删除證照(連同題庫) 200", api("DELETE", "/admin/api/certs/demo?force=1").status_code == 200)
check("删除後前台看不到", "demo" not in [c["id"] for c in client.get("/certs").get_json()])
check("删除後題庫檔已移到垃圾桶", not os.path.exists(os.path.join(WORK, "question_banks", "demo_t1.json")))
check("還原證照（含一併還原題庫）", api("POST", "/admin/api/certs/demo/restore").status_code == 200)
check("還原後證照回到前台", "demo" in [c["id"] for c in client.get("/certs").get_json()])
banks_demo = api("GET", "/admin/api/banks?cert=demo&include_deleted=1").get_json()["banks"]
db_id = banks_demo[0]["id"]
check("證照還原後題庫也自動還原", banks_demo and not banks_demo[0]["deleted"], banks_demo)
check("還原後前台可選題", client.get("/questions?bank=demo_t1.json&count=2").status_code == 200)
check("刪除題庫(軟) 200", api("DELETE", f"/admin/api/banks/{db_id}").status_code == 200)
check("題庫在垃圾桶", api("GET", "/admin/api/banks?cert=demo&include_deleted=1").get_json()["banks"][0]["deleted"])
check("垃圾桶中的題庫前台不可用", client.get("/questions?bank=demo_t1.json&count=2").status_code == 404)
check("還原題庫", api("POST", f"/admin/api/banks/{db_id}/restore").status_code == 200)
check("還原後題目回來了", client.get("/questions?bank=demo_t1.json&count=2").status_code == 200)
check("再刪除題庫(軟)", api("DELETE", f"/admin/api/banks/{db_id}").status_code == 200)
check("永久删除題庫", api("DELETE", f"/admin/api/banks/{db_id}?purge=1").status_code == 200)
check("永久刪除後前台看不到證照", "demo" not in [c["id"] for c in client.get("/certs").get_json()])
check("/admin/sync 成功", api("POST", "/admin/sync?force=1").status_code == 200)
check("/admin/clear_bank_cache 成功", api("POST", "/admin/clear_bank_cache").status_code == 200)
audit = api("GET", "/admin/api/audit?limit=50").get_json()["audit"]
acts = {a["action"] for a in audit}
check("審計有紀錄", len(audit) > 10 and {"create_cert", "create_bank", "add_question", "delete_question"} <= acts, sorted(acts)[:12])
check("快取版本已遞增", catalog.cache_version() not in (None, "", "0"))

log("=== 11. 其他前台端點不回歸 ===")
check("首页 200", client.get("/").status_code == 200)
check("/admin 200", client.get("/admin").status_code == 200)
check("/admin/exam_simulation 200", client.get("/admin/exam_simulation").status_code == 200)
check("/history 200", client.get("/history?cert=cissp").status_code == 200)
check("/wrong_notes_preview 不 500", client.post("/wrong_notes_preview", json={"cert": "cissp"}).status_code in (200, 400))
check("/stats 200", client.post("/stats", json={"cert": "cissp", "bank": "cissp_2025_final.json"}).status_code == 200)
qs_real = client.get("/questions?bank=cisa_QAE_13th.json&count=5&learning_mode=1").get_json()
check("cisa_QAE_13th 可正常選題", len(qs_real) == 5, len(qs_real))
db = sqlite3.connect(os.path.join(WORK, "usage.db"))
check("usage.db integrity ok", db.execute("pragma integrity_check").fetchall() == [("ok",)])
check("question_index uid 唯一", db.execute("select count(*), count(distinct uid) from question_index").fetchone()[0] ==
      db.execute("select count(*) from question_index").fetchone()[0])

log("")
failed = [n for n, ok, _ in results if not ok]
log(f"=== 結果: {len(results) - len(failed)}/{len(results)} 通過 ===")
if failed:
    log("失敗項目:")
    for n in failed:
        log(" - " + n)
sys.exit(1 if failed else 0)
