#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
證照 / 題庫 / 題目 管理 API（後台專用）

所有端點都掛在 /admin/api 之下，且一律要求 ADMIN_TOKEN。
實際商業邏輯全部在 backend.services.catalog_service，此處只做參數解析與錯誤轉譯。
"""
import os
import hmac
from functools import wraps

from flask import Blueprint, request, jsonify

from backend.services.catalog_service import catalog, CatalogError

catalog_admin_bp = Blueprint("catalog_admin", __name__, url_prefix="/admin/api")


@catalog_admin_bp.errorhandler(CatalogError)
def _catalog_error(e):
    return jsonify({"error": e.message, **e.extra}), e.status

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN") or "admin"


def admin_token_ok():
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
            return jsonify({"error": "未授權：需要 Admin Token"}), 403
        return f(*args, **kwargs)
    return decorated


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _handler(func):
    """把 CatalogError 轉成 HTTP 回應。"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except CatalogError as e:
            return jsonify({"error": e.message, **e.extra}), e.status
        except Exception as e:
            print(f"[ERROR] catalog admin api 失敗: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({"error": str(e)}), 500
    return wrapper


# ── 總覽 ──────────────────────────────────────────────
@catalog_admin_bp.get("")
@catalog_admin_bp.get("/")
@require_admin
def api_catalog_info():
    return jsonify({
        "summary": catalog.summary(),
        "cache_version": catalog.cache_version(),
    })


@catalog_admin_bp.get("/summary")
@require_admin
def api_counts():
    return jsonify(catalog.counts())


@catalog_admin_bp.post("/reindex")
@require_admin
def api_reindex():
    force = request.args.get("force") == "1"
    report = catalog.reconcile(force=force)
    return jsonify({"status": "success", "report": report, "summary": catalog.summary()})


# ── 證照 ──────────────────────────────────────────────
@catalog_admin_bp.get("/certs")
@require_admin
def api_list_certs():
    include_deleted = request.args.get("include_deleted") == "1"
    return jsonify({"certs": catalog.list_certs_admin(include_deleted=include_deleted)})


@catalog_admin_bp.post("/certs")
@require_admin
def api_create_cert():
    cert = catalog.create_cert(_json_body())
    return jsonify({"status": "success", "cert": cert})


@catalog_admin_bp.put("/certs/<cert_id>")
@require_admin
def api_update_cert(cert_id):
    cert = catalog.update_cert(cert_id, _json_body())
    return jsonify({"status": "success", "cert": cert})


@catalog_admin_bp.delete("/certs/<cert_id>")
@require_admin
def api_delete_cert(cert_id):
    force = request.args.get("force") == "1"
    return jsonify({"status": "success", **catalog.delete_cert(cert_id, force=force)})


@catalog_admin_bp.post("/certs/<cert_id>/restore")
@require_admin
def api_restore_cert(cert_id):
    return jsonify({"status": "success", **catalog.restore_cert(cert_id)})


@catalog_admin_bp.post("/certs/<cert_id>/visibility")
@require_admin
def api_cert_visibility(cert_id):
    body = _json_body()
    cert = catalog.set_cert_visible(cert_id, bool(body.get("visible", True)))
    return jsonify({"status": "success", "cert": cert})


# ── 題庫 ──────────────────────────────────────────────
@catalog_admin_bp.get("/banks")
@require_admin
def api_list_banks():
    cert_id = request.args.get("cert")
    include_deleted = request.args.get("include_deleted") == "1"
    return jsonify({"banks": catalog.list_banks_admin(cert_id=cert_id, include_deleted=include_deleted)})


@catalog_admin_bp.post("/banks")
@require_admin
def api_create_bank():
    bank = catalog.create_bank(_json_body())
    return jsonify({"status": "success", "bank": bank})


@catalog_admin_bp.get("/banks/<int:bank_id>")
@require_admin
def api_get_bank(bank_id):
    rec = catalog.get_bank_record_by_id(bank_id)
    if not rec:
        return jsonify({"error": "找不到題庫"}), 404
    return jsonify({"bank": rec})


@catalog_admin_bp.put("/banks/<int:bank_id>")
@require_admin
def api_update_bank(bank_id):
    bank = catalog.update_bank(bank_id, _json_body())
    return jsonify({"status": "success", "bank": bank})


@catalog_admin_bp.delete("/banks/<int:bank_id>")
@require_admin
def api_delete_bank(bank_id):
    purge = request.args.get("purge") == "1"
    if purge:
        return jsonify({"status": "success", **catalog.purge_bank(bank_id)})
    return jsonify({"status": "success", **catalog.delete_bank(bank_id)})


@catalog_admin_bp.post("/banks/<int:bank_id>/restore")
@require_admin
def api_restore_bank(bank_id):
    return jsonify({"status": "success", **catalog.restore_bank(bank_id)})


@catalog_admin_bp.post("/banks/<int:bank_id>/visibility")
@require_admin
def api_bank_visibility(bank_id):
    body = _json_body()
    bank = catalog.set_bank_visible(bank_id, bool(body.get("visible", True)))
    return jsonify({"status": "success", "bank": bank})


# ── 題目 ──────────────────────────────────────────────
@catalog_admin_bp.get("/banks/<int:bank_id>/questions")
@require_admin
def api_list_questions(bank_id):
    result = catalog.list_questions_admin(
        bank_id,
        status=request.args.get("status", "all"),
        search=request.args.get("search", ""),
        domain=request.args.get("domain", ""),
        qtype=request.args.get("qtype", ""),
        page=request.args.get("page", 1),
        per_page=request.args.get("per_page", 50),
    )
    return jsonify({"status": "success", **result})


@catalog_admin_bp.post("/banks/<int:bank_id>/questions")
@require_admin
def api_create_question(bank_id):
    result = catalog.add_question(bank_id, _json_body())
    return jsonify({"status": "success", **result})


@catalog_admin_bp.get("/questions/<uid>")
@require_admin
def api_get_question(uid):
    return jsonify({"status": "success", **catalog.get_question_admin(uid)})


@catalog_admin_bp.put("/questions/<uid>")
@require_admin
def api_update_question(uid):
    result = catalog.update_question(uid, _json_body())
    return jsonify({"status": "success", **result})


@catalog_admin_bp.delete("/questions/<uid>")
@require_admin
def api_delete_question(uid):
    purge = request.args.get("purge") == "1"
    if purge:
        return jsonify({"status": "success", **catalog.purge_question(uid)})
    return jsonify({"status": "success", **catalog.delete_question(uid)})


@catalog_admin_bp.post("/questions/<uid>/restore")
@require_admin
def api_restore_question(uid):
    return jsonify({"status": "success", **catalog.restore_question(uid)})


@catalog_admin_bp.post("/questions/<uid>/visibility")
@require_admin
def api_question_visibility(uid):
    body = _json_body()
    result = catalog.set_question_hidden(uid, bool(body.get("hidden", True)))
    return jsonify({"status": "success", **result})


# ── 審計 ──────────────────────────────────────────────
@catalog_admin_bp.get("/audit")
@require_admin
def api_audit():
    limit = request.args.get("limit", 100)
    return jsonify({"audit": catalog.list_audit(limit=limit)})
