#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
選題演算法模組 — Round-Robin 選題、比例分配、情境題組偵測
"""
import os, json, random, threading
from collections import defaultdict, Counter

QUESTION_DIR = os.getenv("QUESTION_DIR", "./question_banks")
_stats_lock = threading.Lock()

# ═══════════════════════════════════════════════════════════
# 統計檔案輔助
# ═══════════════════════════════════════════════════════════

def get_stats_file(bank_fname: str) -> str:
    if not bank_fname:
        return ""
    return os.path.join(QUESTION_DIR, bank_fname + ".stats.json")

def load_stats(bank_fname: str) -> dict:
    stats_file = get_stats_file(bank_fname)
    if not stats_file or not os.path.exists(stats_file):
        return {}
    try:
        with open(stats_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] 載入統計檔失敗 {stats_file}: {e}")
    return {}

def save_stats(bank_fname: str, stats: dict):
    stats_file = get_stats_file(bank_fname)
    if not stats_file:
        return
    tmp_file = stats_file + ".tmp"
    try:
        with open(tmp_file, 'w', encoding='utf-8') as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, stats_file)
    except Exception as e:
        print(f"[ERROR] 儲存統計檔失敗 {stats_file}: {e}")

# ═══════════════════════════════════════════════════════════
# 使用統計查詢
# ═══════════════════════════════════════════════════════════

def get_question_usage_stats(qids, bank_name=None):
    if not qids or not bank_name:
        return {}
    stats_data = load_stats(bank_name)
    return {qid: stats_data.get(qid, {}).get("cnt", 0) for qid in qids}

# ═══════════════════════════════════════════════════════════
# 單領域 Round-Robin 選題
# ═══════════════════════════════════════════════════════════

def rr_pick_single_domain(ids, n, bank_name=None):
    if not ids or n <= 0:
        return []
    unique_ids = list(dict.fromkeys(ids))
    if len(unique_ids) != len(ids):
        ids = unique_ids
    usage_stats = get_question_usage_stats(ids, bank_name)
    usage_layers = defaultdict(list)
    for qid in ids:
        usage_count = usage_stats.get(qid, 0)
        usage_layers[usage_count].append(qid)
    selected = []
    selected_set = set()
    for usage_count in sorted(usage_layers.keys()):
        if len(selected) >= n:
            break
        layer_questions = [q for q in usage_layers[usage_count] if q not in selected_set]
        random.shuffle(layer_questions)
        needed = n - len(selected)
        take = min(needed, len(layer_questions))
        layer_selected = layer_questions[:take]
        for qid in layer_selected:
            if qid not in selected_set:
                selected.append(qid)
                selected_set.add(qid)
    if selected and bank_name:
        with _stats_lock:
            stats_data = load_stats(bank_name)
            for qid in selected:
                record = stats_data.get(qid, {"cnt": 0, "wrong": 0})
                record["cnt"] = record.get("cnt", 0) + 1
                stats_data[qid] = record
            save_stats(bank_name, stats_data)
    if len(selected) != len(set(selected)):
        selected = list(dict.fromkeys(selected))
    return selected[:n]

# ═══════════════════════════════════════════════════════════
# 按比例選題
# ═══════════════════════════════════════════════════════════

def rr_pick_proportional(ids, n, questions_data, ratios, is_simulation_mode=False, db_cursor=None, db_conn=None, bank_name=None):
    if not ids or n <= 0 or not ratios:
        return []
    domain_groups = defaultdict(list)
    qid_to_question = {}
    for qid in ids:
        question = next((q for q in questions_data if str(q.get("題號")) == qid), None)
        if question:
            domain = str(question.get("領域", "1"))
            domain_groups[domain].append(qid)
            qid_to_question[qid] = question
    selected = []
    selected_set = set()
    domain_allocations = {}
    for domain, percentage in ratios.items():
        domain_allocations[domain] = round(n * (percentage / 100.0))
    current_total = sum(domain_allocations.values())
    diff = n - current_total
    if diff != 0:
        if ratios:
            domain_to_adjust = max(ratios, key=ratios.get)
            domain_allocations[domain_to_adjust] += diff
    for domain, count in domain_allocations.items():
        if count <= 0:
            continue
        domain_qids = [qid for qid in domain_groups.get(domain, []) if qid not in selected_set]
        if not domain_qids:
            continue
        if is_simulation_mode:
            random.shuffle(domain_qids)
            picked_for_domain = domain_qids[:count]
        else:
            picked_for_domain = rr_pick_single_domain(domain_qids, count, bank_name)
        for qid in picked_for_domain:
            if qid not in selected_set:
                selected.append(qid)
                selected_set.add(qid)
    if len(selected) < n:
        remaining_needed = n - len(selected)
        remaining_qids = [qid for qid in ids if qid not in selected_set]
        if remaining_qids:
            if is_simulation_mode:
                random.shuffle(remaining_qids)
                additional_picks = remaining_qids[:remaining_needed]
            else:
                additional_picks = rr_pick_single_domain(remaining_qids, remaining_needed, bank_name)
            selected.extend(additional_picks)
    random.shuffle(selected)
    if not is_simulation_mode:
        if selected and db_cursor and db_conn:
            db_cursor.executemany("UPDATE usage SET cnt = cnt + 1 WHERE qid = ?", [(q,) for q in selected])
            db_conn.commit()
    return selected[:n]

# ═══════════════════════════════════════════════════════════
# 情境題組偵測與擴展
# ═══════════════════════════════════════════════════════════

def detect_scenario_groups(questions):
    import re
    scenario_groups = defaultdict(list)
    for question in questions:
        qid = str(question.get("題號", ""))
        scenario_content = question.get("情境", "")
        if scenario_content and scenario_content.strip():
            match = re.match(r'(.+-)(\d+)$', qid)
            if match:
                prefix = match.group(1)
                number = int(match.group(2))
                scenario_groups[prefix].append((number, question))
    final_groups = {}
    for prefix, questions_list in scenario_groups.items():
        if len(questions_list) < 3:
            continue
        questions_list.sort(key=lambda x: x[0])
        current_group = []
        current_start = None
        for i, (number, question) in enumerate(questions_list):
            if current_start is None:
                current_start = number
                current_group = [question]
            elif number == questions_list[i-1][0] + 1:
                current_group.append(question)
            else:
                if len(current_group) >= 3:
                    group_key = f"{prefix}{current_start}-{questions_list[i-1][0]}"
                    final_groups[group_key] = current_group
                current_start = number
                current_group = [question]
        if len(current_group) >= 3:
            group_key = f"{prefix}{current_start}-{questions_list[-1][0]}"
            final_groups[group_key] = current_group
    return final_groups

def expand_scenario_questions(selected_qids, all_questions):
    scenario_groups = detect_scenario_groups(all_questions)
    qid_to_group = {}
    for group_key, group_questions in scenario_groups.items():
        for question in group_questions:
            qid = str(question.get("題號"))
            qid_to_group[qid] = group_key
    expanded_qids = []
    added_groups = set()
    for qid in selected_qids:
        if qid in qid_to_group:
            group_key = qid_to_group[qid]
            if group_key not in added_groups:
                group_questions = scenario_groups[group_key]
                for q in group_questions:
                    expanded_qids.append(str(q.get("題號")))
                added_groups.add(group_key)
        else:
            expanded_qids.append(qid)
    return expanded_qids

# ═══════════════════════════════════════════════════════════
# 主選題函式
# ═══════════════════════════════════════════════════════════

def rr_pick(ids, n, questions_data=None, ratios=None, is_simulation_mode=False, db_cursor=None, db_conn=None, bank_name=None):
    if not ids or n <= 0:
        return []
    unique_ids = list(dict.fromkeys(ids))
    if len(unique_ids) != len(ids):
        ids = unique_ids
    if questions_data:
        if ratios:
            selected = rr_pick_proportional(ids, n, questions_data, ratios, is_simulation_mode, db_cursor, db_conn, bank_name)
        else:
            domains = set()
            for qid in ids:
                question = next((q for q in questions_data if str(q.get("題號")) == qid), None)
                if question:
                    domains.add(str(question.get("領域", "1")))
            if len(domains) > 1:
                num_domains = len(domains)
                equal_ratios = {domain: 100.0 / num_domains for domain in domains}
                selected = rr_pick_proportional(ids, n, questions_data, equal_ratios, is_simulation_mode, db_cursor, db_conn, bank_name)
            else:
                if is_simulation_mode:
                    random.shuffle(ids)
                    selected = ids[:n]
                else:
                    selected = rr_pick_single_domain(ids, n, bank_name)
        expanded_selected = expand_scenario_questions(selected, questions_data)
        result = expanded_selected
    else:
        if is_simulation_mode:
            random.shuffle(ids)
            result = ids[:n]
        else:
            result = rr_pick_single_domain(ids, n, bank_name)
    if len(result) != len(set(result)):
        result = list(dict.fromkeys(result))
    return result
