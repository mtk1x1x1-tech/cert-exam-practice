# 安全性能增強器 - 100%向後兼容，零風險優化
# 版本: 1.0.0
# 創建日期: 2025-01-20

import functools
import threading
import time
from collections import OrderedDict
from typing import Union, List, Dict, Optional

class SafePerformanceEnhancer:
    """
    安全的性能增強器
    - 不修改任何現有函數簽名
    - 不改變任何API回應格式
    - 提供完整回退機制
    - 可隨時禁用優化
    """
    
    def __init__(self):
        # 增強快取系統（與原BANK_CACHE並存）
        self.enhanced_cache = OrderedDict()
        self.metadata_cache = {}
        self.index_cache = {}
        # 移除 usage_cache - 不快取使用統計，確保選題準確性
        
        # 配置參數
        self.max_cache_size = 5
        self.cache_ttl = 300  # 5分鐘
        
        # 線程安全
        self.lock = threading.RLock()
        
        # 性能統計和控制
        self.stats = {
            'enhancement_enabled': True,
            'cache_hits': 0,
            'cache_misses': 0,
            'load_times': {},
            'error_count': 0,
            'fallback_count': 0,
            'start_time': time.time()
        }
        
        print("[INFO] 安全性能增強器初始化完成")
    
    def enhance_get_bank(self, original_get_bank_func):
        """
        增強原有get_bank函數
        完全向後兼容，任何錯誤都回退到原函數
        """
        
        @functools.wraps(original_get_bank_func)
        def enhanced_wrapper(bank_fname: str) -> Union[list, None]:
            # 檢查是否啟用增強功能
            if not self.stats['enhancement_enabled']:
                return original_get_bank_func(bank_fname)
            
            try:
                # 嘗試從增強快取獲取
                cached_result = self._get_from_enhanced_cache(bank_fname)
                if cached_result is not None:
                    self.stats['cache_hits'] += 1
                    print(f"[INFO] 快取命中: {bank_fname}")
                    return cached_result
                
                # 快取未命中，使用原函數載入
                self.stats['cache_misses'] += 1
                start_time = time.time()
                
                print(f"[INFO] 快取未命中，使用原函數載入: {bank_fname}")
                result = original_get_bank_func(bank_fname)
                
                load_time = time.time() - start_time
                self.stats['load_times'][bank_fname] = load_time
                
                # 如果載入成功，加入增強快取
                if result is not None:
                    self._add_to_enhanced_cache(bank_fname, result)
                    print(f"[INFO] 題庫載入完成並快取: {bank_fname}, 題數: {len(result)}, 耗時: {load_time:.2f}秒")
                
                return result
                
            except Exception as e:
                # 任何錯誤都記錄並回退到原函數
                self.stats['error_count'] += 1
                self.stats['fallback_count'] += 1
                print(f"[WARNING] 性能增強失敗，回退到原函數: {bank_fname}, 錯誤: {e}")
                
                # 如果錯誤頻繁，自動禁用增強功能
                if self.stats['error_count'] > 5:
                    self.stats['enhancement_enabled'] = False
                    print("[WARNING] 錯誤過多，自動禁用性能增強功能")
                
                return original_get_bank_func(bank_fname)
        
        return enhanced_wrapper
    
    def _get_from_enhanced_cache(self, bank_fname: str) -> Optional[list]:
        """從增強快取獲取數據"""
        with self.lock:
            if bank_fname in self.enhanced_cache:
                # 移到最後（LRU最近使用）
                self.enhanced_cache.move_to_end(bank_fname)
                return self.enhanced_cache[bank_fname]
            return None
    
    def _add_to_enhanced_cache(self, bank_fname: str, questions: list):
        """添加到增強快取"""
        with self.lock:
            try:
                # 管理快取大小（LRU策略）
                if len(self.enhanced_cache) >= self.max_cache_size:
                    oldest = next(iter(self.enhanced_cache))
                    removed = self.enhanced_cache.pop(oldest)
                    print(f"[INFO] LRU快取移除: {oldest} ({len(removed)}題)")
                
                # 直接快取引用以節省記憶體 (app.py 已在 hide_answer 等處負責拷貝)
                self.enhanced_cache[bank_fname] = questions
                
                # 同時創建索引以加速後續查找
                self._create_index_safe(bank_fname, questions)
                
                print(f"[INFO] 新增到增強快取: {bank_fname} ({len(questions)}題)")
                
            except Exception as e:
                print(f"[WARNING] 添加到快取失敗: {bank_fname}, 錯誤: {e}")
    
    def _create_index_safe(self, bank_fname: str, questions: list):
        """安全地創建題目索引"""
        try:
            if bank_fname in self.index_cache:
                return self.index_cache[bank_fname]
            
            start_time = time.time()
            
            index = {
                'by_id': {},
                'by_domain': {},
                'total_count': len(questions),
                'created_time': time.time()
            }
            
            # 建立索引
            for i, q in enumerate(questions):
                qid = str(q.get('題號', ''))
                domain = q.get('領域', 1)
                
                # 題號索引
                index['by_id'][qid] = i
                
                # 領域索引
                if domain not in index['by_domain']:
                    index['by_domain'][domain] = []
                index['by_domain'][domain].append(qid)
            
            self.index_cache[bank_fname] = index
            
            index_time = time.time() - start_time
            print(f"[INFO] 索引創建完成: {bank_fname}, 耗時: {index_time:.3f}秒")
            
            return index
            
        except Exception as e:
            print(f"[WARNING] 索引創建失敗: {bank_fname}, 錯誤: {e}")
            return {}
    
    def get_questions_by_ids_fast(self, bank_fname: str, qids: list) -> list:
        """使用索引快速獲取指定題目"""
        try:
            # 獲取快取的題庫
            questions = self._get_from_enhanced_cache(bank_fname)
            if questions is None:
                return []
            
            # 獲取索引
            index = self.index_cache.get(bank_fname, {})
            if not index:
                return []
            
            # 使用索引快速查找
            results = []
            for qid in qids:
                if qid in index['by_id']:
                    idx = index['by_id'][qid]
                    if idx < len(questions):
                        results.append(questions[idx])
            
            return results
            
        except Exception as e:
            print(f"[WARNING] 快速查找失敗: {e}")
            return []
    
    def get_performance_stats(self) -> dict:
        """獲取性能統計資訊"""
        total_requests = self.stats['cache_hits'] + self.stats['cache_misses']
        hit_rate = (self.stats['cache_hits'] / total_requests * 100) if total_requests > 0 else 0
        uptime = time.time() - self.stats['start_time']
        
        return {
            'enhancement_enabled': self.stats['enhancement_enabled'],
            'cache_hit_rate': f"{hit_rate:.1f}%",
            'cache_hits': self.stats['cache_hits'],
            'cache_misses': self.stats['cache_misses'],
            'total_requests': total_requests,
            'cached_banks': list(self.enhanced_cache.keys()),
            'cache_size': len(self.enhanced_cache),
            'max_cache_size': self.max_cache_size,
            'indexed_banks': list(self.index_cache.keys()),
            'error_count': self.stats['error_count'],
            'fallback_count': self.stats['fallback_count'],
            'uptime_seconds': uptime,
            'load_times': self.stats['load_times']
        }
    
    def disable_enhancement(self):
        """禁用性能增強，完全回退到原系統"""
        self.stats['enhancement_enabled'] = False
        print("[INFO] 性能增強已禁用，系統回退到原始狀態")
    
    def enable_enhancement(self):
        """重新啟用性能增強"""
        self.stats['enhancement_enabled'] = True
        self.stats['error_count'] = 0  # 重置錯誤計數
        print("[INFO] 性能增強已重新啟用")
    
    def clear_cache(self):
        """清除所有快取"""
        with self.lock:
            self.enhanced_cache.clear()
            self.index_cache.clear()
            # 移除 usage_cache 清除 - 不再使用使用統計快取
            print("[INFO] 所有增強快取已清除")
    
    def get_cache_info(self, bank_fname: str) -> dict:
        """獲取特定題庫的快取資訊"""
        with self.lock:
            info = {
                'in_cache': bank_fname in self.enhanced_cache,
                'has_index': bank_fname in self.index_cache,
                'question_count': 0,
                'cache_position': -1
            }
            
            if bank_fname in self.enhanced_cache:
                info['question_count'] = len(self.enhanced_cache[bank_fname])
                info['cache_position'] = list(self.enhanced_cache.keys()).index(bank_fname)
            
            return info


class SafeQuestionPicker:
    """
    安全的選題優化器
    優化資料庫查詢性能，但保持完全向後兼容
    """
    
    def __init__(self):
        # 移除 usage_cache - 不快取使用統計，確保每次都從資料庫獲取最新數據
        self.optimization_enabled = True
        self.stats = {
            'optimized_picks': 0,
            'fallback_picks': 0,
            'db_queries': 0
        }
    
    def enhance_rr_pick_single_domain(self, original_func):
        """增強選題函數，保持完全兼容"""
        
        @functools.wraps(original_func)
        def enhanced_wrapper(ids, n):
            if not self.optimization_enabled:
                self.stats['fallback_picks'] += 1
                return original_func(ids, n)
            
            try:
                # 嘗試優化版本
                result = self._optimized_pick(ids, n, original_func)
                self.stats['optimized_picks'] += 1
                return result
                
            except Exception as e:
                # 任何錯誤都回退到原函數
                print(f"[WARNING] 選題優化失敗，回退到原函數: {e}")
                self.stats['fallback_picks'] += 1
                
                # 錯誤過多時禁用優化
                if self.stats['fallback_picks'] > 10:
                    self.optimization_enabled = False
                    print("[WARNING] 選題優化錯誤過多，已自動禁用")
                
                return original_func(ids, n)
        
        return enhanced_wrapper
    
    def _optimized_pick(self, ids, n, fallback_func):
        """優化的選題邏輯"""
        if not ids or n <= 0:
            return []
        
        start_time = time.time()
        qids = [str(qid) for qid in ids]
        
        print(f"[DEBUG] 優化選題開始: {len(qids)}題 -> {n}題")
        
        # 嘗試批量查詢使用統計
        usage_dict = self._get_usage_batch_safe(qids)
        
        if usage_dict is None:
            # 批量查詢失敗，回退到原函數
            print("[DEBUG] 批量查詢失敗，回退到原函數")
            return fallback_func(ids, n)
        
        # 按使用次數排序，優先選擇較少使用的
        sorted_qids = sorted(qids, key=lambda x: usage_dict.get(x, 0))
        selected = sorted_qids[:n]
        
        # 批量更新使用統計
        if selected:
            self._update_usage_batch_safe(selected)
        
        pick_time = time.time() - start_time
        print(f"[DEBUG] 優化選題完成: {len(selected)}題, 耗時: {pick_time:.3f}秒")
        
        return selected
    
    def _get_usage_batch_safe(self, qids: list) -> Optional[dict]:
        """安全的批量查詢使用統計 - 直接從資料庫查詢，不使用快取"""
        try:
            # 直接查詢資料庫，確保獲取最新的使用統計
            self.stats['db_queries'] += 1
            placeholders = ",".join("?" * len(qids))
            
            # 使用 app.get_db() 確保執行緒安全
            from app import get_db
            with get_db() as conn:
                cur = conn.cursor()
                cur.execute(f"SELECT qid, cnt FROM usage WHERE qid IN ({placeholders})", 
                          tuple(qids))
                db_results = dict(cur.fetchall())
            
            # 為所有題目建立結果字典，未找到的題目使用次數為0
            results = {}
            for qid in qids:
                results[qid] = db_results.get(qid, 0)
            
            print(f"[DEBUG] 直接資料庫查詢完成: {len(qids)}題")
            return results
            
        except Exception as e:
            print(f"[WARNING] 批量查詢失敗: {e}")
            return None
    
    def _update_usage_batch_safe(self, qids: list):
        """安全的批量更新使用統計 - 直接更新資料庫，不使用快取"""
        try:
            if not qids:
                return
            
            # 使用 app.get_db() 確保執行緒安全
            from app import get_db
            with get_db() as conn:
                cur = conn.cursor()
                cur.executemany("UPDATE usage SET cnt = cnt + 1 WHERE qid = ?", 
                              [(q,) for q in qids])
                conn.commit()
            
            print(f"[DEBUG] 批量更新完成: {len(qids)}題")
            
        except Exception as e:
            print(f"[WARNING] 批量更新失敗: {e}")
            # 更新失敗不影響選題結果
    
    def get_picker_stats(self) -> dict:
        """獲取選題器統計資訊"""
        total_picks = self.stats['optimized_picks'] + self.stats['fallback_picks']
        optimization_rate = (self.stats['optimized_picks'] / total_picks * 100) if total_picks > 0 else 0
        
        return {
            'optimization_enabled': self.optimization_enabled,
            'optimization_rate': f"{optimization_rate:.1f}%",
            'optimized_picks': self.stats['optimized_picks'],
            'fallback_picks': self.stats['fallback_picks'],
            'total_picks': total_picks,
            'db_queries': self.stats['db_queries']
            # 移除 cache_hits 和 cached_usage_count - 不再使用快取
        }
    
    def clear_usage_cache(self):
        """清除使用統計快取 - 已移除快取功能"""
        print("[INFO] 使用統計快取功能已移除，無需清除")


# 創建全局實例
print("[INFO] 初始化安全性能增強器...")
performance_enhancer = SafePerformanceEnhancer()
safe_picker = SafeQuestionPicker()

print("[INFO] 性能增強器載入完成，等待整合到主系統...")