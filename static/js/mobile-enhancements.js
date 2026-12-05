/* iPhone 14 Pro Max 移動端增強功能 */

class MobileEnhancer {
    constructor() {
        this.currentQuestionIndex = 0;
        this.totalQuestions = 0;
        this.isGridOpen = false;
        this.isNavMenuOpen = false;
        this.touchStartX = 0;
        this.touchStartY = 0;
        this.swipeThreshold = 50;
        this.isSwipeEnabled = true;
        
        this.init();
    }
    
    init() {
        // 檢測是否為移動設備
        if (this.isMobile()) {
            this.setupMobileLayout();
            this.setupSwipeGestures();
            this.setupBottomPanel();
            this.setupQuestionGrid();
            this.setupNavigationMenu();
            this.optimizeScenarioQuestions();
            this.setupVibrationFeedback();
            this.enhanceTouchExperience();
            this.observeQuestions();
        }
    }
    
    isMobile() {
        return window.innerWidth <= 430 || /iPhone|iPad|iPod|Android/i.test(navigator.userAgent);
    }
    
    setupMobileLayout() {
        // 添加移動端專用的 CSS 類
        document.body.classList.add('mobile-optimized');
        
        // 創建內容包裝器
        const existingWrapper = document.querySelector('.content-wrapper');
        if (!existingWrapper) {
            const contentWrapper = document.createElement('div');
            contentWrapper.className = 'content-wrapper';
            
            // 包裝現有內容（除了 script 和 style）
            const elementsToWrap = Array.from(document.body.children).filter(el => 
                el.tagName !== 'SCRIPT' && el.tagName !== 'STYLE'
            );
            
            elementsToWrap.forEach(el => contentWrapper.appendChild(el));
            document.body.appendChild(contentWrapper);
        }
        
        // 添加頂部安全區域和標題欄
        if (!document.querySelector('.mobile-header')) {
            this.createMobileHeader();
        }
        
        // 隱藏原有的桌面面板（但保留元素供後續使用）
        const desktopPanel = document.getElementById('panel');
        if (desktopPanel) {
            desktopPanel.style.display = 'none';
            // 確保面板內容正確初始化
            this.initializeDesktopPanel();
        }
    }
    
    createMobileHeader() {
        // 創建移動端頂部標題欄
        const mobileHeader = document.createElement('div');
        mobileHeader.className = 'mobile-header';
        mobileHeader.innerHTML = `
            <div class="mobile-header-content">
                <button class="mobile-header-nav-btn" id="mobile-header-menu-btn" title="導航選單">
                    ☰
                </button>
                <h1 class="mobile-header-title">Cert 練習題</h1>
                <div class="mobile-header-spacer"></div>
            </div>
        `;
        
        // 插入到頁面最頂部
        document.body.insertBefore(mobileHeader, document.body.firstChild);
        
        // 綁定頂部導航按鈕事件
        document.getElementById('mobile-header-menu-btn').addEventListener('click', () => this.toggleNavigationMenu());
        
        // 隱藏原有的 h1 標題
        const originalTitle = document.querySelector('h1');
        if (originalTitle && !originalTitle.classList.contains('mobile-header-title')) {
            originalTitle.style.display = 'none';
        }
    }
    
    setupBottomPanel() {
        // 檢查是否已存在
        if (document.querySelector('.mobile-bottom-panel')) return;
        
        // 創建底部面板
        const bottomPanel = document.createElement('div');
        bottomPanel.className = 'mobile-bottom-panel';
        bottomPanel.innerHTML = `
            <div class="mobile-panel-content">
                <div class="mobile-progress">
                    <div class="mobile-progress-bar">
                        <div class="mobile-progress-fill" style="width: 0%"></div>
                    </div>
                    <div class="mobile-progress-text">0 / 0</div>
                </div>
                <div class="mobile-nav-buttons">
                    <button class="mobile-nav-btn" id="mobile-menu-btn" title="導航選單">
                        ☰
                    </button>
                    <button class="mobile-nav-btn" id="mobile-prev-btn" title="上一題">
                        ←
                    </button>
                    <button class="mobile-nav-btn" id="mobile-grid-btn" title="題目總覽">
                        ⋮⋮
                    </button>
                    <button class="mobile-nav-btn" id="mobile-panel-btn" title="題目狀態">
                        📊
                    </button>
                    <button class="mobile-nav-btn" id="mobile-next-btn" title="下一題">
                        →
                    </button>
                </div>
            </div>
        `;
        
        document.body.appendChild(bottomPanel);
        
        // 綁定事件
        document.getElementById('mobile-menu-btn').addEventListener('click', () => this.toggleNavigationMenu());
        document.getElementById('mobile-prev-btn').addEventListener('click', () => this.previousQuestion());
        document.getElementById('mobile-next-btn').addEventListener('click', () => this.nextQuestion());
        document.getElementById('mobile-grid-btn').addEventListener('click', () => this.toggleQuestionGrid());
        document.getElementById('mobile-panel-btn').addEventListener('click', () => this.toggleDesktopPanel());
    }
    
    setupQuestionGrid() {
        // 檢查是否已存在
        if (document.querySelector('.mobile-question-grid')) return;
        
        // 創建題目網格面板
        const questionGrid = document.createElement('div');
        questionGrid.className = 'mobile-question-grid';
        questionGrid.innerHTML = `
            <div class="mobile-grid-header">
                <h3>題目總覽</h3>
                <button class="mobile-nav-btn" id="mobile-grid-close">×</button>
            </div>
            <div class="mobile-grid-content" id="mobile-grid-content">
                <!-- 題目網格將在這裡動態生成 -->
            </div>
        `;
        
        document.body.appendChild(questionGrid);
        
        // 綁定關閉事件
        document.getElementById('mobile-grid-close').addEventListener('click', () => this.toggleQuestionGrid());
        
        // 點擊背景關閉
        questionGrid.addEventListener('click', (e) => {
            if (e.target === questionGrid) {
                this.toggleQuestionGrid();
            }
        });
    }
    
    setupNavigationMenu() {
        // 檢查是否已存在
        if (document.querySelector('.mobile-navigation-menu')) return;
        
        // 創建導航選單面板
        const navMenu = document.createElement('div');
        navMenu.className = 'mobile-navigation-menu';
        navMenu.innerHTML = `
            <div class="mobile-nav-header">
                <h3>導航選單</h3>
                <button class="mobile-nav-btn" id="mobile-nav-close">×</button>
            </div>
            <div class="mobile-nav-content">
                <div class="nav-section">
                    <h4>題目功能</h4>
                    <button class="nav-menu-item" id="nav-question-grid">
                        <span class="nav-icon">⋮⋮</span>
                        <span class="nav-text">題目總覽</span>
                    </button>
                    <button class="nav-menu-item" id="nav-question-panel">
                        <span class="nav-icon">📊</span>
                        <span class="nav-text">題目狀態</span>
                    </button>
                </div>
                
                <div class="nav-section">
                    <h4>統計管理</h4>
                    <button class="nav-menu-item" id="nav-reset-usage">
                        <span class="nav-icon">🔄</span>
                        <span class="nav-text">重設作答統計</span>
                    </button>
                    <button class="nav-menu-item" id="nav-reset-wrong">
                        <span class="nav-icon">❌</span>
                        <span class="nav-text">重設錯題清單</span>
                    </button>
                </div>
                
                <div class="nav-section">
                    <h4>外觀設定</h4>
                    <button class="nav-menu-item" id="nav-toggle-theme">
                        <span class="nav-icon">🌓</span>
                        <span class="nav-text">切換深色/淺色模式</span>
                    </button>
                </div>
                
                <div class="nav-section">
                    <h4>系統資訊</h4>
                    <div class="nav-info-item">
                        <span class="nav-icon">📱</span>
                        <span class="nav-text">iPhone 14 Pro Max 優化版</span>
                    </div>
                    <div class="nav-info-item">
                        <span class="nav-icon">⚡</span>
                        <span class="nav-text">性能增強模式</span>
                    </div>
                </div>
            </div>
        `;
        
        document.body.appendChild(navMenu);
        
        // 綁定事件
        document.getElementById('mobile-nav-close').addEventListener('click', () => this.toggleNavigationMenu());
        document.getElementById('nav-question-grid').addEventListener('click', () => {
            this.toggleNavigationMenu();
            this.toggleQuestionGrid();
        });
        document.getElementById('nav-question-panel').addEventListener('click', () => {
            this.toggleNavigationMenu();
            this.toggleDesktopPanel();
        });
        document.getElementById('nav-reset-usage').addEventListener('click', () => this.resetUsageStats());
        document.getElementById('nav-reset-wrong').addEventListener('click', () => this.resetWrongStats());
        document.getElementById('nav-toggle-theme').addEventListener('click', () => this.toggleTheme());
        
        // 點擊背景關閉
        navMenu.addEventListener('click', (e) => {
            if (e.target === navMenu) {
                this.toggleNavigationMenu();
            }
        });
    }
    
    setupSwipeGestures() {
        let startX, startY, startTime;
        
        document.addEventListener('touchstart', (e) => {
            if (!this.isSwipeEnabled || this.isGridOpen) return;
            
            const touch = e.touches[0];
            startX = touch.clientX;
            startY = touch.clientY;
            startTime = Date.now();
            
            this.touchStartX = startX;
            this.touchStartY = startY;
        }, { passive: true });
        
        document.addEventListener('touchmove', (e) => {
            if (!this.isSwipeEnabled || this.isGridOpen) return;
            
            const touch = e.touches[0];
            const deltaX = touch.clientX - startX;
            const deltaY = touch.clientY - startY;
            
            // 顯示滑動指示器
            if (Math.abs(deltaX) > 20 && Math.abs(deltaX) > Math.abs(deltaY)) {
                this.showSwipeIndicator(deltaX > 0 ? 'left' : 'right');
            }
        }, { passive: true });
        
        document.addEventListener('touchend', (e) => {
            if (!this.isSwipeEnabled || this.isGridOpen) return;
            
            const touch = e.changedTouches[0];
            const endX = touch.clientX;
            const endY = touch.clientY;
            const endTime = Date.now();
            
            const deltaX = endX - startX;
            const deltaY = endY - startY;
            const deltaTime = endTime - startTime;
            
            // 隱藏滑動指示器
            this.hideSwipeIndicators();
            
            // 檢查是否為有效滑動
            if (Math.abs(deltaX) > this.swipeThreshold && 
                Math.abs(deltaX) > Math.abs(deltaY) && 
                deltaTime < 300) {
                
                if (deltaX > 0) {
                    // 向右滑動 - 上一題
                    this.previousQuestion();
                    this.vibrate(50);
                } else {
                    // 向左滑動 - 下一題
                    this.nextQuestion();
                    this.vibrate(50);
                }
            }
        }, { passive: true });
    }
    
    showSwipeIndicator(direction) {
        // 移除現有指示器
        this.hideSwipeIndicators();
        
        const indicator = document.createElement('div');
        indicator.className = `swipe-indicator ${direction}`;
        indicator.innerHTML = direction === 'left' ? '←' : '→';
        
        document.body.appendChild(indicator);
        
        setTimeout(() => {
            indicator.classList.add('show');
        }, 10);
    }
    
    hideSwipeIndicators() {
        const indicators = document.querySelectorAll('.swipe-indicator');
        indicators.forEach(indicator => {
            indicator.remove();
        });
    }
    
    optimizeScenarioQuestions() {
        // 為情境題添加摺疊功能
        const scenarioHeaders = document.querySelectorAll('.scenario-group-header');
        
        scenarioHeaders.forEach(header => {
            const description = header.querySelector('.scenario-description');
            if (description && description.scrollHeight > 200) {
                // 檢查是否已經處理過
                if (header.querySelector('.scenario-collapsible')) return;
                
                // 添加摺疊功能
                const collapsibleDiv = document.createElement('div');
                collapsibleDiv.className = 'scenario-collapsible';
                
                // 包裝描述內容
                description.parentNode.insertBefore(collapsibleDiv, description);
                collapsibleDiv.appendChild(description);
                
                // 添加展開按鈕
                const expandBtn = document.createElement('div');
                expandBtn.className = 'scenario-expand-btn';
                expandBtn.innerHTML = '點擊展開完整情境 ↓';
                collapsibleDiv.appendChild(expandBtn);
                
                // 綁定點擊事件
                expandBtn.addEventListener('click', () => {
                    collapsibleDiv.classList.toggle('expanded');
                    expandBtn.innerHTML = collapsibleDiv.classList.contains('expanded') 
                        ? '點擊收起 ↑' 
                        : '點擊展開完整情境 ↓';
                    this.vibrate(30);
                });
            }
        });
    }
    
    setupVibrationFeedback() {
        // 為按鈕添加震動回饋
        document.addEventListener('click', (e) => {
            if (e.target.matches('.option-btn, .mobile-nav-btn, .action-btn, .mark-btn')) {
                this.vibrate(30);
            }
        });
        
        // 為選項選擇添加震動回饋
        document.addEventListener('change', (e) => {
            if (e.target.matches('input[type="checkbox"], input[type="radio"]')) {
                this.vibrate(50);
            }
        });
    }
    
    vibrate(duration = 50) {
        if ('vibrate' in navigator) {
            navigator.vibrate(duration);
        }
    }
    
    updateProgress() {
        const questions = document.querySelectorAll('.question-card');
        this.totalQuestions = questions.length;
        
        // 更新進度條
        const progressFill = document.querySelector('.mobile-progress-fill');
        const progressText = document.querySelector('.mobile-progress-text');
        
        if (progressFill && progressText) {
            const progress = this.totalQuestions > 0 ? 
                ((this.currentQuestionIndex + 1) / this.totalQuestions) * 100 : 0;
            
            progressFill.style.width = `${progress}%`;
            progressText.textContent = `${this.currentQuestionIndex + 1} / ${this.totalQuestions}`;
        }
        
        // 更新導航按鈕狀態
        const prevBtn = document.getElementById('mobile-prev-btn');
        const nextBtn = document.getElementById('mobile-next-btn');
        
        if (prevBtn) {
            prevBtn.disabled = this.currentQuestionIndex === 0;
            prevBtn.style.opacity = this.currentQuestionIndex === 0 ? '0.5' : '1';
        }
        
        if (nextBtn) {
            nextBtn.disabled = this.currentQuestionIndex >= this.totalQuestions - 1;
            nextBtn.style.opacity = this.currentQuestionIndex >= this.totalQuestions - 1 ? '0.5' : '1';
        }
    }
    
    updateQuestionGrid() {
        const gridContent = document.getElementById('mobile-grid-content');
        if (!gridContent) return;
        
        const questions = document.querySelectorAll('.question-card');
        gridContent.innerHTML = '';
        
        questions.forEach((question, index) => {
            const qLink = document.createElement('div');
            qLink.className = 'mobile-q-link';
            qLink.textContent = index + 1;
            
            // 添加狀態類
            const isAnswered = question.querySelector('.option-btn.selected');
            const isMarked = question.classList.contains('marked');
            
            if (isAnswered) {
                qLink.classList.add('q-state-answered');
            } else if (isMarked) {
                qLink.classList.add('q-state-marked');
            } else {
                qLink.classList.add('q-state-unanswered');
            }
            
            // 當前題目高亮
            if (index === this.currentQuestionIndex) {
                qLink.style.border = '2px solid #3b82f6';
            }
            
            // 點擊跳轉
            qLink.addEventListener('click', () => {
                this.goToQuestion(index);
                this.toggleQuestionGrid();
                this.vibrate(30);
            });
            
            gridContent.appendChild(qLink);
        });
    }
    
    previousQuestion() {
        if (this.currentQuestionIndex > 0) {
            this.goToQuestion(this.currentQuestionIndex - 1);
        }
    }
    
    nextQuestion() {
        if (this.currentQuestionIndex < this.totalQuestions - 1) {
            this.goToQuestion(this.currentQuestionIndex + 1);
        }
    }
    
    goToQuestion(index) {
        const questions = document.querySelectorAll('.question-card');
        if (index >= 0 && index < questions.length) {
            this.currentQuestionIndex = index;
            
            // 滾動到指定題目
            questions[index].scrollIntoView({
                behavior: 'smooth',
                block: 'start'
            });
            
            // 更新進度
            this.updateProgress();
            this.updateQuestionGrid();
        }
    }
    
    toggleQuestionGrid() {
        const grid = document.querySelector('.mobile-question-grid');
        if (grid) {
            this.isGridOpen = !this.isGridOpen;
            grid.classList.toggle('open', this.isGridOpen);
            
            // 禁用/啟用滑動手勢
            this.isSwipeEnabled = !this.isGridOpen;
            
            // 更新網格內容
            if (this.isGridOpen) {
                this.updateQuestionGrid();
            }
            
            this.vibrate(50);
        }
    }
    
    toggleDesktopPanel() {
        // 切換桌面版題目狀態面板的顯示/隱藏
        const desktopPanel = document.getElementById('panel');
        if (desktopPanel) {
            const isCurrentlyHidden = desktopPanel.style.display === 'none' || 
                                    window.getComputedStyle(desktopPanel).display === 'none';
            
            if (isCurrentlyHidden) {
                // 顯示面板
                desktopPanel.style.display = 'block';
                desktopPanel.style.position = 'fixed';
                desktopPanel.style.top = '10px';
                desktopPanel.style.right = '10px';
                desktopPanel.style.width = '200px';
                desktopPanel.style.height = '60vh';
                desktopPanel.style.zIndex = '9999';
                desktopPanel.style.background = 'var(--panel-bg)';
                desktopPanel.style.border = '1px solid var(--panel-border)';
                desktopPanel.style.borderRadius = '8px';
                desktopPanel.style.padding = '8px';
                desktopPanel.style.overflow = 'auto';
                desktopPanel.style.boxShadow = '0 4px 12px rgba(0,0,0,0.3)';
                
                // 更新按鈕圖示
                const panelBtn = document.getElementById('mobile-panel-btn');
                if (panelBtn) {
                    panelBtn.innerHTML = '✖️';
                    panelBtn.title = '關閉題目狀態';
                }
                
                console.log('[INFO] 題目狀態面板已開啟');
            } else {
                // 隱藏面板
                desktopPanel.style.display = 'none';
                
                // 更新按鈕圖示
                const panelBtn = document.getElementById('mobile-panel-btn');
                if (panelBtn) {
                    panelBtn.innerHTML = '📊';
                    panelBtn.title = '題目狀態';
                }
                
                console.log('[INFO] 題目狀態面板已關閉');
            }
            
            this.vibrate(50);
        } else {
            console.log('[WARNING] 找不到題目狀態面板元素');
        }
    }
    
    toggleNavigationMenu() {
        const navMenu = document.querySelector('.mobile-navigation-menu');
        if (navMenu) {
            this.isNavMenuOpen = !this.isNavMenuOpen;
            navMenu.classList.toggle('open', this.isNavMenuOpen);
            
            // 禁用/啟用滑動手勢
            this.isSwipeEnabled = !this.isNavMenuOpen;
            
            this.vibrate(50);
        }
    }
    
    resetUsageStats() {
        if (confirm('確定要重設所有作答統計嗎？此操作無法復原。')) {
            // 調用現有的重設功能
            fetch('/reset_usage', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                body: `token=${encodeURIComponent('resetme')}`
            })
            .then(response => response.json())
            .then(data => {
                alert('作答統計已重設！');
                this.updateProgress();
                this.updateQuestionGrid();
                this.updateDesktopPanel();
            })
            .catch(error => {
                console.error('重設失敗:', error);
                alert('重設失敗，請稍後再試。');
            });
            
            this.toggleNavigationMenu();
            this.vibrate(100);
        }
    }
    
    resetWrongStats() {
        if (confirm('確定要重設所有錯題清單嗎？此操作無法復原。')) {
            // 調用現有的重設功能
            fetch('/reset_wrong', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                body: `token=${encodeURIComponent('resetme')}`
            })
            .then(response => response.json())
            .then(data => {
                alert('錯題清單已重設！');
                this.updateProgress();
                this.updateQuestionGrid();
                this.updateDesktopPanel();
            })
            .catch(error => {
                console.error('重設失敗:', error);
                alert('重設失敗，請稍後再試。');
            });
            
            this.toggleNavigationMenu();
            this.vibrate(100);
        }
    }
    
    toggleTheme() {
        // 切換深色/淺色模式
        const body = document.body;
        const isDark = body.classList.contains('dark');
        
        if (isDark) {
            body.classList.remove('dark');
            localStorage.setItem('theme', 'light');
        } else {
            body.classList.add('dark');
            localStorage.setItem('theme', 'dark');
        }
        
        // 更新選單中的主題指示
        const themeBtn = document.getElementById('nav-toggle-theme');
        if (themeBtn) {
            const newText = isDark ? '切換至深色模式' : '切換至淺色模式';
            themeBtn.querySelector('.nav-text').textContent = newText;
        }
        
        this.toggleNavigationMenu();
        this.vibrate(50);
        
        console.log(`[INFO] 主題已切換為: ${isDark ? '淺色' : '深色'}模式`);
    }
    
    initializeDesktopPanel() {
        // 確保桌面面板有正確的內容結構
        const desktopPanel = document.getElementById('panel');
        if (desktopPanel && !desktopPanel.querySelector('h3')) {
            // 如果面板內容為空，創建基本結構
            desktopPanel.innerHTML = `
                <h3>題目狀態</h3>
                <div id="panel-content">
                    <!-- 題目狀態將在這裡動態生成 -->
                </div>
            `;
        }
        
        // 初始化面板內容
        this.updateDesktopPanel();
    }
    
    updateDesktopPanel() {
        // 更新桌面版題目狀態面板的內容
        const panelContent = document.getElementById('panel-content');
        if (!panelContent) return;
        
        const questions = document.querySelectorAll('.question-card');
        if (questions.length === 0) {
            panelContent.innerHTML = '<p style="text-align:center;color:#666;">尚未載入題目</p>';
            return;
        }
        
        let html = '';
        questions.forEach((question, index) => {
            const qNum = index + 1;
            const isAnswered = question.querySelector('.option-btn.selected');
            const isMarked = question.classList.contains('marked');
            
            let statusClass = 'q-state-unanswered';
            if (isAnswered) {
                statusClass = 'q-state-answered';
            } else if (isMarked) {
                statusClass = 'q-state-marked';
            }
            
            html += `<span class="q-link ${statusClass}" data-question-index="${index}" style="
                display: inline-block;
                width: 32px;
                height: 32px;
                margin: 2px;
                text-align: center;
                line-height: 32px;
                border-radius: 4px;
                cursor: pointer;
                font-size: 12px;
                font-weight: 600;
                transition: all 0.2s ease;
                border: 1px solid var(--card-border);
            ">${qNum}</span>`;
        });
        
        panelContent.innerHTML = html;
        
        // 綁定點擊事件
        panelContent.querySelectorAll('.q-link').forEach(link => {
            link.addEventListener('click', (e) => {
                const questionIndex = parseInt(e.target.dataset.questionIndex);
                this.goToQuestion(questionIndex);
                this.vibrate(30);
            });
        });
    }
    
    // 監聽題目變化
    observeQuestions() {
        const observer = new MutationObserver(() => {
            setTimeout(() => {
                this.updateProgress();
                this.updateQuestionGrid();
                this.updateDesktopPanel();
                this.optimizeScenarioQuestions();
            }, 100);
        });
        
        observer.observe(document.body, {
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ['class']
        });
        
        // 同時更新桌面面板
        this.updateDesktopPanel();
    }
    
    // 優化觸控體驗
    enhanceTouchExperience() {
        // 防止雙擊縮放
        document.addEventListener('touchstart', (e) => {
            if (e.touches.length > 1) {
                e.preventDefault();
            }
        });
        
        let lastTouchEnd = 0;
        document.addEventListener('touchend', (e) => {
            const now = (new Date()).getTime();
            if (now - lastTouchEnd <= 300) {
                e.preventDefault();
            }
            lastTouchEnd = now;
        }, false);
        
        // 優化滾動性能
        document.addEventListener('touchmove', (e) => {
            // 允許正常滾動
        }, { passive: true });
    }
}

// 初始化移動端增強功能
document.addEventListener('DOMContentLoaded', () => {
    window.mobileEnhancer = new MobileEnhancer();
    
    // 監聽視窗大小變化
    window.addEventListener('resize', () => {
        if (window.mobileEnhancer && window.mobileEnhancer.isMobile()) {
            window.mobileEnhancer.updateProgress();
            window.mobileEnhancer.updateQuestionGrid();
        }
    });
    
    // 監聽方向變化
    window.addEventListener('orientationchange', () => {
        setTimeout(() => {
            if (window.mobileEnhancer && window.mobileEnhancer.isMobile()) {
                window.mobileEnhancer.updateProgress();
                window.mobileEnhancer.updateQuestionGrid();
            }
        }, 100);
    });
});

// 與現有功能整合
if (typeof window !== 'undefined') {
    // 監聽題目載入完成事件
    document.addEventListener('questionsLoaded', () => {
        if (window.mobileEnhancer && window.mobileEnhancer.isMobile()) {
            setTimeout(() => {
                window.mobileEnhancer.updateProgress();
                window.mobileEnhancer.updateQuestionGrid();
                window.mobileEnhancer.updateDesktopPanel();
                window.mobileEnhancer.optimizeScenarioQuestions();
            }, 200);
        }
    });
    
    // 監聽選項變化事件
    document.addEventListener('change', (e) => {
        if (e.target.matches('.option-btn input, input[type="checkbox"], input[type="radio"]')) {
            if (window.mobileEnhancer && window.mobileEnhancer.isMobile()) {
                setTimeout(() => {
                    window.mobileEnhancer.updateDesktopPanel();
                    window.mobileEnhancer.updateQuestionGrid();
                }, 50);
            }
        }
    });
    
    // 監聽標記按鈕點擊
    document.addEventListener('click', (e) => {
        if (e.target.matches('.mark-btn')) {
            if (window.mobileEnhancer && window.mobileEnhancer.isMobile()) {
                setTimeout(() => {
                    window.mobileEnhancer.updateDesktopPanel();
                    window.mobileEnhancer.updateQuestionGrid();
                }, 50);
            }
        }
    });
}