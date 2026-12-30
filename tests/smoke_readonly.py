# -*- coding: utf-8 -*-
"""
正式資料「唯讀」煙霧測試：只做 GET / 唯讀 POST，不改動任何題庫或資料庫內容。

執行方式（需要 Flask，本機用 Python 3.11）：
    py -3.11 tests\\smoke_readonly.py

用途：每次改動 catalog / 前台 API 後，快速確認正式資料仍然可用
（證照清單、各題庫可選題、跨題庫同題號內容正確、後台頁面與 API、usage.db 完整性）。
"""
import os, sys, json, sqlite3, collections

PROJ = os.environ.get("CISM_PROJ", r"D:\WEB_Sites\cism_dev")
TOKEN = os.environ.get("SMOKE_ADMIN_TOKEN", "smoke-readonly")
os.chdir(PROJ)
sys.path.insert(0, PROJ)
os.environ.setdefault("ADMIN_TOKEN", TOKEN)
import app as app_module  # noqa: E402
from backend.services.catalog_service import catalog  # noqa: E402

client = app_module.app.test_client()
tok = TOKEN
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL " + name + " | " + str(extra)[:200])

certs = client.get("/certs").get_json()
ids = [c["id"] for c in certs]
check("前台證照", set(ids) == {"cisa", "ceh", "cissp"}, ids)
check("證照有顯示名稱", all(c.get("name") for c in certs), certs[:1])
print("前台證照:", [(c["id"], c["name"], c["count"]) for c in certs])

for cert in ids:
    banks = client.get("/banks?cert=" + cert).get_json()
    check(f"{cert} 有題庫", len(banks) > 0)
    for b in banks[:3]:
        r = client.get(f"/questions?bank={b}&count=3")
        check(f"選題 {b}", r.status_code == 200 and len(r.get_json()) == 3, r.status_code)

# 跨題庫同題號：內容必須各算各的（舊版會互相覆蓋）
file_map = {}
for fn in os.listdir("question_banks"):
    if not fn.endswith(".json"):
        continue
    try:
        d = json.load(open(os.path.join("question_banks", fn), encoding="utf-8-sig"))
    except Exception:
        continue
    if isinstance(d, list):
        for q in d:
            if isinstance(q, dict):
                file_map.setdefault(str(q.get("題號")), set()).add(q.get("題目"))
shared = [k for k, v in file_map.items() if len(v) > 1][:5]
print("跨題庫同題號且內容不同(前5):", shared)
for qid in shared[:3]:
    for b in os.listdir("question_banks"):
        if not b.endswith(".json"):
            continue
        try:
            d = json.load(open(os.path.join("question_banks", b), encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(d, list):
            continue
        hit = [q for q in d if isinstance(q, dict) and str(q.get("題號")) == qid]
        if not hit:
            continue
        expect = hit[0].get("題目")
        r = client.get(f"/questions?bank={b}&count=500&learning_mode=1")
        if r.status_code != 200:
            continue
        got = [q for q in r.get_json() if str(q.get("題號")) == qid]
        if got:
            check(f"{b} 的 {qid} 內容正確", got[0].get("題目") == expect, got[0].get("題目")[:60])

# 後台
check("管理頁 200", client.get("/admin/question_banks").status_code == 200)
r = client.get("/admin/api/certs?token=" + tok)
check("管理 API 200", r.status_code == 200, r.status_code)
admin_certs = r.get_json()["certs"]
print("后台證照:", [(c["id"], c["name"], c["banks_live"], c["visible"]) for c in admin_certs])
check("后台含 test(隐藏)", any(c["id"] == "test" and not c["visible"] for c in admin_certs))
check("后台含 cism(無題庫)", any(c["id"] == "cism" for c in admin_certs))
info = client.get("/admin/api?token=" + tok).get_json()
print("catalog:", info["summary"], "cache", info["cache_version"])
banks_all = client.get("/admin/api/banks?token=" + tok).get_json()["banks"]
print("題庫狀態:", collections.Counter(b["status"] for b in banks_all))
print("invalid 題庫:", [(b["filename"], b["last_error"][:60]) for b in banks_all if b["status"] != "ok"])
invalid_names = {b["filename"] for b in banks_all if b["status"] != "ok"}
public_names = {b for c in ids for b in client.get("/banks?cert=" + c).get_json()}
check("invalid 題庫不出現在前台", not (invalid_names & public_names), invalid_names & public_names)
check("前台題庫全部 status=ok", all(b["status"] == "ok" for b in banks_all if b["filename"] in public_names))
qs = client.get("/admin/api/banks/1/questions?per_page=5&token=" + tok).get_json()
check("后台題目列表", qs.get("total", 0) > 0, qs.get("total"))
check("首页 200", client.get("/").status_code == 200)
check("/admin 200", client.get("/admin").status_code == 200)
check("/wrong_notes_generator 200", client.get("/wrong_notes_generator").status_code == 200)
check("SW v4", "qbank-v4" in open("service-worker-enhanced.js", encoding="utf-8").read())
check("前台顯示 name", "item.name || item.id.toUpperCase()" in open("templates/index.html", encoding="utf-8").read())

cfg = json.load(open("exam_simulation_config.json", encoding="utf-8"))
check("exam config 鏡像完整", set(cfg["exam_configs"]) >= {"cisa", "ceh", "cissp", "cism", "ecih", "juniper"},
      list(cfg["exam_configs"]))
db = sqlite3.connect("usage.db")
check("integrity ok", db.execute("pragma integrity_check").fetchall() == [("ok",)])
print("question_index:", db.execute("select count(*) from question_index").fetchone()[0])
print(f"=== 烟緒結果: {ok} 通過 / {fail} 失敗 ===")
sys.exit(1 if fail else 0)
