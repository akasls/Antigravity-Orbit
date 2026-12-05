/**
 * Antigravity Orbit - 现代桌面核心控制器 (v3.7.0)
 * 实时自动保存、Google OAuth 网页授权、Claude 与 Gemini 双列配额看板、
 * 后台自动定时刷新与无感切号。
 */

let appState = {
  config: {},
  status: {},
  account_pool: null,
  prompt: null,
  logs: "",
  activeTab: "accounts",
  usageDays: 1,
  usageModel: "all",
  usageStats: null,
  isSaving: false,
  isSyncingPool: false // 启动时直接渲染本地持久化状态，绝不伪装全量同步中
};

const refreshingAccountIds = new Set();

let oauthPollTimer = null;
let autoSaveTimer = null;
let autoRefreshTimer = null;
let isAppInitializing = true;
let hasInitializedApp = false;
let tabsBound = false;
let eventsBound = false;

// 嵌入式设置弹窗模式 (http://127.0.0.1:49222/ui?embedded=1) 自动挂载 HTTP API 桥接垫片
(function setupEmbeddedHttpBridge() {
  try {
    const params = new URLSearchParams(window.location.search || '');
    const isEmbedded = params.get('embedded') === '1';
    const initTheme = params.get('theme') || '';

    const applyThemeClass = (theme) => {
      if (!document.body) return;
      if (theme === 'dark') {
        document.body.classList.add('orbit-dark');
      } else {
        document.body.classList.remove('orbit-dark');
      }
    };

    if (isEmbedded) {
      const applyEmbedded = () => {
        if (document.body) {
          document.body.classList.add('orbit-embedded');
          applyThemeClass(initTheme);
          document.querySelectorAll('.orbit-embedded-title-swap').forEach((el) => {
            const t = el.getAttribute('data-embedded-title');
            if (t) el.textContent = t;
          });
        }
      };
      if (document.body) applyEmbedded();
      else document.addEventListener('DOMContentLoaded', applyEmbedded);
    }

    // 监听宿主 Antigravity 设置弹窗的标签页切换与主题同步消息
    window.addEventListener('message', (event) => {
      const msg = event && event.data;
      if (!msg || typeof msg !== 'object') return;
      if (msg.type === 'orbit-switch-tab' && msg.tab) {
        switchToTab(msg.tab);
      } else if (msg.type === 'orbit-theme') {
        applyThemeClass(msg.theme || 'light');
      }
    });

    // 当以本地 HTTP 服务加载 (无 pywebview 独立窗口) 时，自动提供透明的 window.pywebview.api HTTP 代理
    if (!window.pywebview && (window.location.protocol === 'http:' || window.location.protocol === 'https:')) {
      const apiProxy = new Proxy({}, {
        get(_target, prop) {
          if (typeof prop !== 'string' || prop === 'then') return undefined;
          return async (...args) => {
            const resp = await fetch(`/api/${encodeURIComponent(prop)}`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ args }),
            });
            const data = await resp.json();
            if (!resp.ok || data.ok === false) {
              throw new Error(data.error || `HTTP ${resp.status}`);
            }
            return data.result;
          };
        }
      });
      window.pywebview = { api: apiProxy, _isHttpBridge: true };
    }
  } catch (e) {}
})();

// 监听 pywebview 原生桥接就绪
window.addEventListener('pywebviewready', () => {
  initApp();
});

// 脱机降级或 HTTP 嵌入模式自动初始化 (严禁在 pywebview 桥接尚未注入的 0ms 抢跑渲染假数据或重复绑定事件)
document.addEventListener('DOMContentLoaded', () => {
  setupTabs();
  setupEvents();
  const params = new URLSearchParams(window.location.search || '');
  const targetTab = params.get('tab');

  if (window.pywebview && window.pywebview._isHttpBridge && !hasInitializedApp) {
    initApp().then(() => {
      if (targetTab) {
        switchToTab(targetTab);
      }
    });
    return;
  }

  setTimeout(() => {
    if (!window.pywebview && !hasInitializedApp) {
      renderMockData();
      isAppInitializing = false;
      try {
        if (targetTab) {
          switchToTab(targetTab);
        }
      } catch (e) {}
    }
  }, 600);
});

async function initApp() {
  if (hasInitializedApp) return;
  hasInitializedApp = true;
  setupTabs();
  setupEvents();
  await loadInitialData();
  startSmartQuotaScheduler();
}

/**
 * 侧边栏 5 大工作区分组切换
 */
function setupTabs() {
  if (tabsBound) return;
  tabsBound = true;
  const navItems = document.querySelectorAll('.nav-item');
  navItems.forEach(item => {
    item.addEventListener('click', () => {
      const targetTab = item.getAttribute('data-tab');
      if (!targetTab) return;
      switchToTab(targetTab);
    });
  });
}

function switchToTab(tabName) {
  appState.activeTab = tabName;

  // 1. 更新导航栏高亮
  const navItems = document.querySelectorAll('.nav-item');
  navItems.forEach(n => {
    if (n.getAttribute('data-tab') === tabName) {
      n.classList.add('active');
    } else {
      n.classList.remove('active');
    }
  });

  // 2. 控制页面显隐
  const panes = document.querySelectorAll('.tab-pane');
  panes.forEach(pane => {
    if (pane.id === `tab-${tabName}`) {
      pane.classList.add('active');
    } else {
      pane.classList.remove('active');
    }
  });

  // 3. 切换至账号池时读取最新本地状态 (不主动批量冲击 Google 接口)
  if (tabName === 'accounts') {
    silentRefreshPool();
  }

  // 3b. 切换至用量统计时懒加载按日趋势与模型分布（默认显示今日）
  if (tabName === 'usage') {
    loadUsageDashboard(appState.usageDays || 1, false);
  }

  // 4. 切换至性能汉化时分析存储与刷新客户端状态
  if (tabName === 'perf_localization') {
    loadStorageAnalysis();
    updatePerfStatus();
  }

  // 5. 切换至规则与提示词时确保编辑器内容与字数更新
  if (tabName === 'rules_prompts') {
    renderPromptEditor();
    renderCustomPrompts();
  }

  // 6. 切换至远程控制页时刷新公网隧道与安全审计状态
  if (tabName === 'remote_control') {
    refreshRemoteTunnelStatusUI();
    loadRemoteSecurityStatus();
  }

  // 7. 切换至第三方 API 独立页时加载服务商列表
  if (tabName === 'custom_api') {
    loadCustomApiProviders();
  }
}

/**
 * 获取初始全量数据并渲染
 */
async function loadInitialData() {
  if (!window.pywebview || !window.pywebview.api) return;

  try {
    const data = await window.pywebview.api.get_initial_data();
    if (data) {
      appState.config = data.config || {};
      appState.status = data.status || {};
      appState.account_pool = data.account_pool || { accounts: [], total: 0 };
      appState.prompt = data.prompt || {};
      appState.logs = data.logs || "";

      renderAll();

      // 初次载入完成，平滑关闭全屏骨架同步状态
      appState.isSyncingPool = false;
      renderAll();
      loadCustomApiProviders();
      isAppInitializing = false;
    }
  } catch (err) {
    appState.isSyncingPool = false;
    isAppInitializing = false;
    console.error("加载初始数据失败:", err);
    showToast("连接原生后端失败: " + err, "error");
  }
}

let smartQuotaTimer = null;
let isRefreshingQueue = false;
let lastActiveRefreshTime = Date.now();
let lastIdleAccountRefreshTime = Date.now();

/**
 * 智能分级错峰额度刷新调度器 (彻底杜绝 Google 接口并发风控与速率限制)
 * - 使用中账号：独立高频定时刷新 (默认 1 分钟)
 * - 闲置待命账号：独立低频定时刷新 (默认 15 分钟)
 * - 闲置账号之间强制错开至少 15 秒，每次严格仅刷新单个账号，绝不并发批量请求
 */
function startSmartQuotaScheduler() {
  if (smartQuotaTimer) clearInterval(smartQuotaTimer);
  lastActiveRefreshTime = Date.now();
  lastIdleAccountRefreshTime = Date.now();

  // 基础心跳监测，每 5 秒扫描一次配额过期状态
  smartQuotaTimer = setInterval(async () => {
    if (isRefreshingQueue || !window.pywebview || !window.pywebview.api) return;

    const custom = (appState.config && appState.config.customization) || {};
    const activeIntervalSec = parseInt(custom.quota_refresh_active_interval !== undefined 
      ? custom.quota_refresh_active_interval 
      : (custom.quota_refresh_interval || 60)) || 60;
    const idleIntervalSec = parseInt(custom.quota_refresh_idle_interval !== undefined 
      ? custom.quota_refresh_idle_interval 
      : 900) || 900;

    const activeIntervalMs = Math.max(15, activeIntervalSec) * 1000;
    const idleIntervalMs = Math.max(60, idleIntervalSec) * 1000;

    const accounts = (appState.account_pool && appState.account_pool.accounts) || [];
    if (!accounts.length) return;

    const now = Date.now();

    // 1. 优先度最高：检查「使用中」账号是否达到刷新时间
    const activeAcc = accounts.find(a => a.is_active);
    if (activeAcc) {
      const activeLastRefreshed = ((activeAcc.quota && activeAcc.quota.last_refreshed) || 0) * 1000;
      const needActiveRefresh = (now - lastActiveRefreshTime >= activeIntervalMs) && (now - activeLastRefreshed >= activeIntervalMs);

      if (needActiveRefresh) {
        isRefreshingQueue = true;
        lastActiveRefreshTime = now;
        try {
          refreshingAccountIds.add(activeAcc.id);
          renderAccountPool();
          const res = await window.pywebview.api.refresh_account_quota(activeAcc.id);
          if (res && res.data) {
            appState.account_pool = res.data;
          }
        } catch (e) {
          console.warn("[SmartQuota] 刷新活跃账号异常:", e);
        } finally {
          refreshingAccountIds.delete(activeAcc.id);
          isRefreshingQueue = false;
          renderAccountPool();
        }
        return; // 单次心跳仅处理单个账号刷新，避免接口争抢
      }
    }

    // 2. 检查「闲置待命」账号：错峰单个刷新
    // 强制安全间隔：两次闲置账号刷新之间至少相隔 15 秒，彻底消除 Google API 峰值
    if (now - lastIdleAccountRefreshTime < 15000) {
      return;
    }

    const idleAccounts = accounts.filter(a => !a.is_active);
    if (!idleAccounts.length) return;

    // 寻找已经超过 idleIntervalMs 且等待时间最久的一个闲置账号
    let targetIdleAcc = null;
    let oldestRefreshedTime = Infinity;

    for (const acc of idleAccounts) {
      const lastRefreshedSec = (acc.quota && acc.quota.last_refreshed) || 0;
      const lastRefreshedMs = lastRefreshedSec * 1000;
      if (now - lastRefreshedMs >= idleIntervalMs) {
        if (lastRefreshedMs < oldestRefreshedTime) {
          oldestRefreshedTime = lastRefreshedMs;
          targetIdleAcc = acc;
        }
      }
    }

    if (targetIdleAcc) {
      isRefreshingQueue = true;
      lastIdleAccountRefreshTime = now;
      try {
        refreshingAccountIds.add(targetIdleAcc.id);
        renderAccountPool();
        const res = await window.pywebview.api.refresh_account_quota(targetIdleAcc.id);
        if (res && res.data) {
          appState.account_pool = res.data;
        }
      } catch (e) {
        console.warn(`[SmartQuota] 分段刷新闲置账号 ${targetIdleAcc.email} 异常:`, e);
      } finally {
        refreshingAccountIds.delete(targetIdleAcc.id);
        isRefreshingQueue = false;
        renderAccountPool();
      }
    }
  }, 5000);
}

/**
 * 静默读取本地账号池数据 (读取本地缓存，不主动打扰 Google 接口)
 */
async function silentRefreshPool() {
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const res = await window.pywebview.api.get_account_pool();
    if (res && res.success && res.data) {
      appState.account_pool = res.data;
      renderAccountPool();
    }
  } catch (e) {
    // 静默容错
  }
}

/**
 * HTML 转义安全函数
 */
function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

/**
 * 全量渲染页面组件
 */
function renderAll() {
  try { renderAccountPool(); } catch (e) { console.error("renderAccountPool error:", e); }
  try { renderConfigForm(); } catch (e) { console.error("renderConfigForm error:", e); }
  try { renderSystemStatus(); } catch (e) { console.error("renderSystemStatus error:", e); }
  try { renderPromptEditor(); } catch (e) { console.error("renderPromptEditor error:", e); }
  try { renderCustomPrompts(); } catch (e) { console.error("renderCustomPrompts error:", e); }
}

function formatResetCountdown(isoStr, percent = 100) {
  if (!isoStr) {
    return percent >= 100 ? '充足' : '';
  }
  try {
    const target = new Date(isoStr).getTime();
    if (isNaN(target)) return percent >= 100 ? '充足' : '';
    const diff = target - Date.now();
    if (diff <= 0) return '已刷新';

    const totalMinutes = Math.floor(diff / 60000);
    const totalHours = Math.floor(totalMinutes / 60);
    const days = Math.floor(totalHours / 24);
    const hours = totalHours % 24;
    const mins = totalMinutes % 60;

    if (days > 0) {
      return `${days}天${hours}h`;
    }
    if (hours > 0) {
      return `${hours}h${mins}m`;
    }
    if (mins > 0) {
      return `${mins}m`;
    }
    return '即将重置';
  } catch (e) {
    return '';
  }
}

function formatExactDateTime(isoStr) {
  if (!isoStr) return '';
  try {
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    const m = pad(d.getMonth() + 1);
    const date = pad(d.getDate());
    const h = pad(d.getHours());
    const min = pad(d.getMinutes());
    return `${m}-${date} ${h}:${min}`;
  } catch (e) {
    return '';
  }
}

/**
 * 格式化精简套餐名称 (如 Google AI Pro -> Pro, Google AI Ultra -> Ultra, 免费版 -> Free)
 */
function formatTierShort(tierRaw) {
  if (!tierRaw) return 'Free';
  const s = String(tierRaw).trim();
  const lower = s.toLowerCase();
  if (lower.includes('ultra')) return 'Ultra';
  if (lower.includes('pro')) return 'Pro';
  if (lower.includes('free') || lower.includes('免费')) return 'Free';
  const cleaned = s.replace(/^Google\s*AI\s*/i, '').trim();
  return cleaned || 'Free';
}

/**
 * 计算账号健康与配额剩余综合得分用于自动排序 (高配额在前，失效/耗尽在后)
 */
function getAccountQuotaScore(acc) {
  if (!acc) return -1000;
  const q = acc.quota || {};
  const status = q.status || 'HEALTHY';

  if (status === 'EXPIRED' || status === 'FORBIDDEN') return -1000;
  if (status === 'ERROR') return -500;

  const c5h = (typeof q.claude_5h_percent === 'number') ? q.claude_5h_percent 
    : ((typeof q.five_hour_percent === 'number') ? q.five_hour_percent : 100);
  const cW = (typeof q.claude_weekly_percent === 'number') ? q.claude_weekly_percent 
    : ((typeof q.weekly_percent === 'number') ? q.weekly_percent : 100);
  const g5h = (typeof q.gemini_5h_percent === 'number') ? q.gemini_5h_percent 
    : ((typeof q.five_hour_percent === 'number') ? q.five_hour_percent : 100);
  const gW = (typeof q.gemini_weekly_percent === 'number') ? q.gemini_weekly_percent 
    : ((typeof q.weekly_percent === 'number') ? q.weekly_percent : 100);

  const minPct = Math.min(c5h, cW, g5h, gW);
  const avgPct = (c5h + cW + g5h + gW) / 4;

  let score = 0;
  if (status === 'EXHAUSTED' || minPct <= 0) {
    score = avgPct * 0.05;
  } else {
    // 综合木桶最低配额与平均可用配额
    score = (minPct * 0.7) + (avgPct * 0.3);
  }

  // 正在使用中的账号额外保留适当权重优先置前
  if (acc.is_active) {
    score += 5;
  }

  const tier = (q.tier_display || q.tier || '').toLowerCase();
  if (tier.includes('ultra')) score += 1;
  else if (tier.includes('pro')) score += 0.5;

  return score;
}

/**
 * 渲染账号池：支持 Claude 与 Gemini 5H / 周限 对比矩阵与配额自动智能排序
 */
function renderAccountPool() {
  const pool = appState.account_pool || { accounts: [], total: 0, healthy: 0, low_or_exhausted: 0 };
  const rawAccounts = pool.accounts || [];

  // 自动智能排序：当前使用中（活跃）账号始终排在第 1 位，其余高剩余配额账号排在前面，已耗尽/失效账号排在后面
  const accounts = [...rawAccounts].sort((a, b) => {
    if (a.is_active && !b.is_active) return -1;
    if (!a.is_active && b.is_active) return 1;
    const scoreA = getAccountQuotaScore(a);
    const scoreB = getAccountQuotaScore(b);
    if (scoreB !== scoreA) {
      return scoreB - scoreA;
    }
    return (b.added_at || 0) - (a.added_at || 0);
  });

  // 计算 Pro 账号数量
  const proCount = accounts.filter(acc => {
    const tier = (acc.quota && (acc.quota.tier_display || acc.quota.tier)) || '';
    return tier.toLowerCase().includes('pro');
  }).length;

  // 1. 更新顶部指标卡片 (>=40% 充足健康, <40% 紧张或耗尽)
  const totalEl = document.getElementById('metric-total-count');
  const proEl = document.getElementById('metric-pro-count');
  const healthyEl = document.getElementById('metric-healthy-count');
  const lowEl = document.getElementById('metric-low-count');

  const healthyCount = accounts.filter(acc => {
    const q = acc.quota || {};
    if (q.status === 'EXPIRED' || q.status === 'ERROR' || q.status === 'FORBIDDEN') return false;
    const c5h = (typeof q.claude_5h_percent === 'number') ? q.claude_5h_percent : ((typeof q.five_hour_percent === 'number') ? q.five_hour_percent : 100);
    const cW = (typeof q.claude_weekly_percent === 'number') ? q.claude_weekly_percent : ((typeof q.weekly_percent === 'number') ? q.weekly_percent : 100);
    const g5h = (typeof q.gemini_5h_percent === 'number') ? q.gemini_5h_percent : ((typeof q.five_hour_percent === 'number') ? q.five_hour_percent : 100);
    const gW = (typeof q.gemini_weekly_percent === 'number') ? q.gemini_weekly_percent : ((typeof q.weekly_percent === 'number') ? q.weekly_percent : 100);
    return Math.min(c5h, cW, g5h, gW) >= 40 && q.status !== 'EXHAUSTED';
  }).length;
  const lowCount = accounts.length - healthyCount;
  const abnormalCount = accounts.filter(acc => {
    const st = String((acc.quota || {}).status || 'HEALTHY').toUpperCase();
    return st === 'FORBIDDEN' || st === 'EXPIRED' || st === 'ERROR';
  }).length;
  const btnRefAbn = document.getElementById('btn-refresh-abnormal-quotas');
  if (btnRefAbn) {
    if (abnormalCount > 0) {
      btnRefAbn.style.display = 'inline-flex';
      btnRefAbn.textContent = `重检异常 (${abnormalCount})`;
    } else {
      btnRefAbn.style.display = 'none';
    }
  }

  if (totalEl) totalEl.textContent = accounts.length;
  if (proEl) proEl.textContent = proCount;
  if (healthyEl) healthyEl.textContent = healthyCount;
  if (lowEl) lowEl.textContent = lowCount;

  // 2. 渲染多账号卡片流 (支持搜索过滤 + 按 Claude 与 Gemini 5H/周限 双列矩阵展示)
  const container = document.getElementById('account-cards-container');
  if (!container) return;

  const searchInput = document.getElementById('account-search-input');
  const searchClearBtn = document.getElementById('btn-clear-account-search');
  const searchCountEl = document.getElementById('account-search-count');
  const searchQuery = (searchInput ? searchInput.value : '').trim().toLowerCase();
  if (searchClearBtn) searchClearBtn.style.display = searchQuery ? 'inline-block' : 'none';
  const activeFilter = appState.accountStatusFilter || 'all';

  const statusLabelMap = {
    HEALTHY: '正常 健康',
    LOW: '紧张 低额度',
    EXHAUSTED: '耗尽 429',
    FORBIDDEN: '受限 403 封禁 异常',
    EXPIRED: '已失效 401 过期 异常',
    ERROR: '异常 未同步',
  };

  const filteredAccounts = accounts.filter(acc => {
    const q = acc.quota || {};
    const st = String(q.status || 'HEALTHY').toUpperCase();
    if (activeFilter === 'usable') {
      if (st === 'FORBIDDEN' || st === 'EXPIRED' || st === 'ERROR' || st === 'EXHAUSTED') return false;
    } else if (activeFilter === 'abnormal') {
      if (st !== 'FORBIDDEN' && st !== 'EXPIRED' && st !== 'ERROR' && st !== 'EXHAUSTED') return false;
    }
    if (!searchQuery) return true;
    const hay = [
      acc.email || '',
      acc.name || '',
      q.tier_display || q.tier || '',
      st,
      statusLabelMap[st] || '',
      acc.is_active ? '使用中 当前 活跃' : '',
      (q.forbidden_info && q.forbidden_info.short_tag) || '',
      (q.forbidden_info && q.forbidden_info.title) || '',
      (q.forbidden_info && q.forbidden_info.reason_type) || '',
      q.error || '',
    ].join(' ').toLowerCase();
    return hay.includes(searchQuery);
  });

  if (searchCountEl) {
    searchCountEl.textContent = (searchQuery || activeFilter !== 'all')
      ? `显示 ${filteredAccounts.length} / ${accounts.length}`
      : '';
  }

  if (accounts.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
        </div>
        <div class="empty-title">暂无已导入账号</div>
        <div class="empty-desc">点击右上角【登录】快速授权，或【导入】粘贴凭据 / CPA 文件</div>
      </div>
    `;
    return;
  }

  if (filteredAccounts.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-title">未找到匹配「${escapeHtml(searchInput ? searchInput.value.trim() : '')}」的账号</div>
        <div class="empty-desc">尝试按邮箱前缀、Pro/Free 套餐或 正常/受限/耗尽 状态搜索</div>
        <button type="button" class="btn btn-secondary btn-sm" style="margin-top: 10px;" onclick="clearAccountSearch()">清空搜索</button>
      </div>
    `;
    return;
  }

  container.innerHTML = filteredAccounts.map(acc => {
    const q = acc.quota || {};

    // 解析 Claude 限额与重置倒计时
    const c5h = (typeof q.claude_5h_percent === 'number') ? q.claude_5h_percent 
      : ((typeof q.five_hour_percent === 'number') ? q.five_hour_percent : 100);
    const cW = (typeof q.claude_weekly_percent === 'number') ? q.claude_weekly_percent 
      : ((typeof q.weekly_percent === 'number') ? q.weekly_percent : 100);

    const c5hReset = formatResetCountdown(q.claude_5h_reset || q.five_hour_reset, c5h);
    const c5hTimeStr = formatExactDateTime(q.claude_5h_reset || q.five_hour_reset);
    const c5hExact = c5hTimeStr ? `下次重置: ${c5hTimeStr} (可用剩余: ${c5h}%)` : (c5h >= 100 ? '当前可用配额 100% 充足' : `当前可用配额: ${c5h}%`);

    const cWReset = formatResetCountdown(q.claude_weekly_reset || q.weekly_reset, cW);
    const cWTimeStr = formatExactDateTime(q.claude_weekly_reset || q.weekly_reset);
    const cWExact = cWTimeStr ? `下次重置: ${cWTimeStr} (可用剩余: ${cW}%)` : (cW >= 100 ? '当前可用配额 100% 充足' : `当前可用配额: ${cW}%`);

    // 解析 Gemini 限额与重置倒计时
    const g5h = (typeof q.gemini_5h_percent === 'number') ? q.gemini_5h_percent 
      : ((typeof q.five_hour_percent === 'number') ? q.five_hour_percent : 100);
    const gW = (typeof q.gemini_weekly_percent === 'number') ? q.gemini_weekly_percent 
      : ((typeof q.weekly_percent === 'number') ? q.weekly_percent : 100);

    const g5hReset = formatResetCountdown(q.gemini_5h_reset || q.five_hour_reset, g5h);
    const g5hTimeStr = formatExactDateTime(q.gemini_5h_reset || q.five_hour_reset);
    const g5hExact = g5hTimeStr ? `下次重置: ${g5hTimeStr} (可用剩余: ${g5h}%)` : (g5h >= 100 ? '当前可用配额 100% 充足' : `当前可用配额: ${g5h}%`);

    const gWReset = formatResetCountdown(q.gemini_weekly_reset || q.weekly_reset, gW);
    const gWTimeStr = formatExactDateTime(q.gemini_weekly_reset || q.weekly_reset);
    const gWExact = gWTimeStr ? `下次重置: ${gWTimeStr} (可用剩余: ${gW}%)` : (gW >= 100 ? '当前可用配额 100% 充足' : `当前可用配额: ${gW}%`);

    const tier = q.tier_display || q.tier || 'Google AI';
    const isPro = tier.toLowerCase().includes('pro');
    const isUltra = tier.toLowerCase().includes('ultra');
    const badgeClass = isPro ? 'badge-pro' : (isUltra ? 'badge-ultra' : 'badge-free');

    const fillC5h = getProgressColorClass(c5h);
    const fillCW = getProgressColorClass(cW);
    const fillG5h = getProgressColorClass(g5h);
    const fillGW = getProgressColorClass(gW);

    const fInfo = (q.status === 'FORBIDDEN' && q.forbidden_info && typeof q.forbidden_info === 'object') ? q.forbidden_info : null;
    const minPct = Math.min(c5h, cW, g5h, gW);
    let statusBadge = `<button class="status-tag status-tag-btn status-tag-healthy" onclick="showAccountStatusModal('${acc.id}')" title="点击查看账号健康状态与诊断详情">正常</button>`;
    if (appState.isSyncingPool || refreshingAccountIds.has(acc.id) || q.status === 'SYNCING') {
      statusBadge = '<span class="status-tag status-syncing">刷新中</span>';
    } else if (q.status === 'FORBIDDEN') {
      const fTag = escapeHtml((fInfo && fInfo.short_tag) || '受限');
      const fTagCls = (fInfo && fInfo.reason_type === 'VALIDATION_REQUIRED') ? 'status-tag-verify' : 'status-tag-forbidden';
      statusBadge = `<button class="status-tag status-tag-btn ${fTagCls}" onclick="showAccountStatusModal('${acc.id}')" title="点击查看受限原因与官方处理链接">${fTag}</button>`;
    } else if (q.status === 'EXPIRED') {
      statusBadge = `<button class="status-tag status-tag-btn status-tag-expired" onclick="showAccountStatusModal('${acc.id}')" title="点击查看失效原因与诊断详情">已失效</button>`;
    } else if (q.status === 'ERROR') {
      statusBadge = `<button class="status-tag status-tag-btn status-tag-error" onclick="showAccountStatusModal('${acc.id}')" title="点击查看异常原因与诊断详情">异常</button>`;
    } else if (minPct <= 0 || q.status === 'EXHAUSTED' || minPct < 15) {
      statusBadge = `<button class="status-tag status-tag-btn status-tag-exhausted" onclick="showAccountStatusModal('${acc.id}')" title="点击查看耗尽状态与诊断详情">耗尽</button>`;
    } else if (minPct < 40 || q.status === 'LOW') {
      statusBadge = `<button class="status-tag status-tag-btn status-tag-low" onclick="showAccountStatusModal('${acc.id}')" title="点击查看配额状态与诊断详情">紧张</button>`;
    }

    const isAbnormal = (q.status === 'FORBIDDEN' || q.status === 'EXPIRED' || q.status === 'ERROR');
    let anomalyPrefix = q.status === 'FORBIDDEN' ? '账号受限 (403)' : (q.status === 'EXPIRED' ? '授权已失效 (401)' : '状态异常');
    if (fInfo) {
      if (fInfo.reason_type === 'VALIDATION_REQUIRED') anomalyPrefix = '需安全验证 (403)';
      else if (fInfo.reason_type === 'TOS_VIOLATION') anomalyPrefix = '反重力已封禁 (403)';
      else if (fInfo.reason_type === 'REGION_RESTRICTED') anomalyPrefix = '地区受限 (403)';
      else if (fInfo.reason_type === 'WORKSPACE_RESTRICTED') anomalyPrefix = '资格受限 (403)';
    }
    const anomalyBrief = escapeHtml(
      (fInfo && fInfo.title)
        ? fInfo.title
        : ((q.error && String(q.error).trim())
            ? String(q.error).trim()
            : (q.status === 'FORBIDDEN' ? 'Google 拒绝访问，账号已被限制使用 Antigravity' : '点击查看详细报错原因'))
    );
    const anomalyBannerHtml = isAbnormal ? `
        <button type="button" class="account-anomaly-banner" onclick="showAccountStatusModal('${acc.id}')" title="点击查看完整异常原因与诊断详情">
          <span class="account-anomaly-tag">${anomalyPrefix}</span>
          <span class="account-anomaly-text">${anomalyBrief}</span>
          <span class="account-anomaly-more">详情 &rsaquo;</span>
        </button>
    ` : '';


    const avatarHtml = acc.avatar 
      ? `<img src="${acc.avatar}" alt="Avatar">`
      : (acc.email || "A").charAt(0).toUpperCase();

    return `
      <div class="account-card ${acc.is_active ? 'active' : ''}">
        <div class="account-card-header">
          <div class="account-card-user">
            <div class="account-card-avatar">${avatarHtml}</div>
            <div class="account-card-name-wrap">
              <div class="account-card-email" title="${acc.email}">${acc.email}</div>
              <div class="account-card-name">${acc.name || 'Antigravity 用户'}</div>
            </div>
          </div>
          <div class="account-card-badges">
            <span class="badge badge-plan ${badgeClass}">${formatTierShort(tier)}</span>
            ${statusBadge}
          </div>
        </div>

        <!-- Claude 与 Gemini 5H / 周限 对比矩阵 (含下次重置时间倒计时) -->
        <div class="account-quota-matrix">
          <!-- Claude 列 -->
          <div class="quota-matrix-col">
            <div class="quota-col-title" title="Claude 与 GPT 模型可用剩余配额">
              <span class="quota-brand-dot claude-dot"></span>
              <span>Claude 剩余</span>
            </div>
            <div class="quota-cell">
              <div class="quota-cell-top">
                <span class="quota-cell-label">5H</span>
                ${c5hReset ? `<span class="quota-cell-reset" title="${c5hExact}">${c5hReset}</span>` : ''}
              </div>
              <div class="quota-cell-bar-wrap" title="可用剩余: ${c5h}%">
                <div class="progress-track" style="height: 5px;">
                  <div class="progress-fill ${fillC5h}" style="width: ${c5h}%;"></div>
                </div>
                <span class="quota-cell-val">${c5h}%</span>
              </div>
            </div>
            <div class="quota-cell">
              <div class="quota-cell-top">
                <span class="quota-cell-label">周限</span>
                ${cWReset ? `<span class="quota-cell-reset" title="${cWExact}">${cWReset}</span>` : ''}
              </div>
              <div class="quota-cell-bar-wrap" title="可用剩余: ${cW}%">
                <div class="progress-track" style="height: 5px;">
                  <div class="progress-fill ${fillCW}" style="width: ${cW}%;"></div>
                </div>
                <span class="quota-cell-val">${cW}%</span>
              </div>
            </div>
          </div>

          <!-- 分隔中线 -->
          <div class="quota-matrix-divider"></div>

          <!-- Gemini 列 -->
          <div class="quota-matrix-col">
            <div class="quota-col-title" title="Gemini 官方模型可用剩余配额">
              <span class="quota-brand-dot gemini-dot"></span>
              <span>Gemini 剩余</span>
            </div>
            <div class="quota-cell">
              <div class="quota-cell-top">
                <span class="quota-cell-label">5H</span>
                ${g5hReset ? `<span class="quota-cell-reset" title="${g5hExact}">${g5hReset}</span>` : ''}
              </div>
              <div class="quota-cell-bar-wrap" title="可用剩余: ${g5h}%">
                <div class="progress-track" style="height: 5px;">
                  <div class="progress-fill ${fillG5h}" style="width: ${g5h}%;"></div>
                </div>
                <span class="quota-cell-val">${g5h}%</span>
              </div>
            </div>
            <div class="quota-cell">
              <div class="quota-cell-top">
                <span class="quota-cell-label">周限</span>
                ${gWReset ? `<span class="quota-cell-reset" title="${gWExact}">${gWReset}</span>` : ''}
              </div>
              <div class="quota-cell-bar-wrap" title="可用剩余: ${gW}%">
                <div class="progress-track" style="height: 5px;">
                  <div class="progress-fill ${fillGW}" style="width: ${gW}%;"></div>
                </div>
                <span class="quota-cell-val">${gW}%</span>
              </div>
            </div>
          </div>
        </div>

        ${anomalyBannerHtml}

        <div class="account-card-footer">
          <span style="font-size: 11px; color: var(--text-dim);">${acc.last_refreshed_text || '刚刚'}</span>
          <div class="account-card-actions">
            ${acc.is_active 
              ? `<span class="badge-status-active"><span class="status-dot-pulse"></span> 使用中</span>`
              : `<button class="btn-icon" title="免重启热切换至此账号" onclick="handleSwitchAccount('${acc.id}')">
                  <svg style="width: 14px; height: 14px;" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/></svg>
                </button>`
            }
            <button class="btn-icon" title="刷新该账号配额" onclick="handleRefreshSingleQuota('${acc.id}')">
              <svg style="width: 14px; height: 14px;" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/></svg>
            </button>
            <button class="btn-icon btn-icon-danger" title="移除账号" onclick="handleDeleteAccount('${acc.id}', '${acc.email}')">
              <svg style="width: 14px; height: 14px;" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
            </button>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

function getProgressColorClass(pct) {
  if (pct < 15) return 'fill-exhausted';
  if (pct < 40) return 'fill-warning';
  return 'fill-healthy';
}

/**
 * 渲染配置表单
 */
function renderConfigForm() {
  const cfg = appState.config || {};
  const custom = cfg.customization || {};
  const ch = cfg.channels || {};

  // 1. 性能汉化
  setCheckbox('custom-opt-gpu', Boolean(custom.opt_gpu || custom.enable_gpu_acceleration));
  setCheckbox('custom-opt-max-heap', Boolean(custom.opt_max_heap || custom.expand_v8_memory));
  setCheckbox('custom-opt-nosleep', Boolean(custom.opt_nosleep || custom.disable_background_throttling));
  setCheckbox('custom-opt-telemetry', Boolean(custom.opt_telemetry || custom.disable_telemetry));
  setCheckbox('custom-disable-auto-update', custom.disable_auto_update !== false);
  setSelect('custom-lang', custom.language || 'zh-CN');
  setCheckbox('custom-quota-badge', Boolean(custom.show_quota_badge));
  setCheckbox('custom-clean-ui', Boolean(custom.clean_ui || custom.hide_ide_buttons));
  setCheckbox('custom-clean-sidebar', custom.clean_sidebar_and_menu !== false);
  setCheckbox('custom-hide-feedback', Boolean(custom.hide_feedback_button));
  setCheckbox('custom-start-maximized', Boolean(custom.start_maximized));
  setCheckbox('custom-prune-skills', custom.prune_guide_skills !== false);

  // 2. 专属网络代理
  setCheckbox('custom-proxy-enabled', Boolean(custom.proxy_enabled));
  setSelect('custom-proxy-type', custom.proxy_type || 'socks5');
  setInput('custom-proxy-host', custom.proxy_host || '127.0.0.1');
  setInput('custom-proxy-port', custom.proxy_port || 10808);
  setInput('custom-proxy-bypass', custom.proxy_bypass || 'localhost, 127.0.0.1, *.local');

  // 3. 自愈与推送
  setCheckbox('custom-auto-retry', Boolean(cfg.auto_retry_on_error || custom.auto_retry_on_error));
  setInput('custom-max-retries', custom.max_retry_count || cfg.max_retry_count || 3);
  setCheckbox('custom-notify-quota', Boolean(cfg.notify_on_quota_exhausted || custom.notify_on_quota_exhausted));
  setCheckbox('custom-skip-notify-foreground', Boolean(custom.skip_notify_when_foreground));
  setCheckbox('custom-notify-hide-content', Boolean(custom.notify_hide_content));
  setInput('custom-notify-max-chars', custom.notify_max_summary_chars !== undefined ? custom.notify_max_summary_chars : 300);
  const rowMaxChars = document.getElementById('row-notify-max-chars');
  if (rowMaxChars) {
    rowMaxChars.style.display = custom.notify_hide_content ? 'none' : 'flex';
  }
  setCheckbox('custom-auto-switch-quota', custom.auto_switch_on_low_quota !== false);
  setSelect('custom-auto-switch-threshold', String(custom.low_quota_threshold_pct !== undefined ? custom.low_quota_threshold_pct : 10));
  const rowThresh = document.getElementById('row-auto-switch-threshold');
  if (rowThresh) {
    rowThresh.style.display = (custom.auto_switch_on_low_quota !== false) ? 'flex' : 'none';
  }

  const tg = ch.telegram || {};
  setCheckbox('tg-enabled', Boolean(tg.enabled));
  setInput('tg-bot-token', tg.bot_token || '');
  setInput('tg-chat-id', tg.chat_id || '');
  setInput('tg-proxy', tg.proxy || '');
  setCheckbox('tg-commands-enabled', Boolean(custom.tg_bot_commands_enabled));

  const fs = ch.feishu || {};
  setCheckbox('feishu-enabled', Boolean(fs.enabled));
  setInput('feishu-webhook', fs.webhook || fs.webhook_url || '');

  const wc = ch.wecom || {};
  setCheckbox('wecom-enabled', Boolean(wc.enabled));
  setInput('wecom-webhook', wc.webhook || wc.webhook_url || '');

  const bark = ch.bark || {};
  setCheckbox('bark-enabled', Boolean(bark.enabled));
  setInput('bark-server-url', bark.server_url || '');
  setInput('bark-device-key', bark.device_key || '');
  setInput('bark-sound', bark.sound || '');

  const dt = ch.dingtalk || {};
  setCheckbox('dingtalk-enabled', Boolean(dt.enabled));
  setInput('dingtalk-webhook', dt.webhook_url || dt.webhook || '');
  setInput('dingtalk-secret', dt.secret || '');

  const wh = ch.webhook || {};
  setCheckbox('webhook-enabled', Boolean(wh.enabled));
  setInput('webhook-url', wh.webhook_url || '');
  setInput('webhook-headers-json', wh.headers_json || '');

  // 4. 系统设置
  setCheckbox('custom-close-tray', Boolean(cfg.close_to_tray));
  setCheckbox('custom-orbit-auto-update', Boolean(custom.orbit_auto_update));
  // 动态同步版本号徽标与后台自动更新巡检状态
  const appVer = (appState.status && appState.status.app_version) || '';
  if (appVer) {
    document.querySelectorAll('.badge-version').forEach(el => { el.textContent = `v${appVer}`; });
  }
  const autoUpdSt = (appState.status && appState.status.auto_update_status) || null;
  const updDescEl = document.getElementById('orbit-update-status-desc');
  if (updDescEl && autoUpdSt && autoUpdSt.last_check_time && autoUpdSt.last_message) {
    updDescEl.textContent = `上次后台巡检 (${autoUpdSt.last_check_time})：${autoUpdSt.last_message}`;
  }
  const activeInterval = custom.quota_refresh_active_interval !== undefined 
    ? custom.quota_refresh_active_interval 
    : (custom.quota_refresh_interval || 60);
  const idleInterval = custom.quota_refresh_idle_interval !== undefined 
    ? custom.quota_refresh_idle_interval 
    : 900;
  setSelect('custom-quota-refresh-active', String(activeInterval));
  setSelect('custom-quota-refresh-idle', String(idleInterval));

  // 5. 远程网页控制
  setCheckbox('remote-access-enabled', Boolean(custom.remote_access_enabled));
  setInput('remote-access-password', custom.remote_access_password || '');
  setCheckbox('remote-allow-lan', Boolean(custom.remote_allow_lan));
  setInput('remote-custom-public-url', custom.remote_custom_public_url || '');
  refreshRemoteTunnelStatusUI();
  loadRemoteSecurityStatus();
  loadUsageDashboard(appState.usageDays || 1, false);
}

/**
 * 渲染系统状态与客户端检测
 */
function renderSystemStatus() {
  const st = appState.status || {};
  const appAutoCheck = document.getElementById('custom-app-autostart');
  if (appAutoCheck) {
    appAutoCheck.checked = Boolean(st.app_autostart);
  }
  if (st.app_version) {
    document.querySelectorAll('.badge-version').forEach(el => {
      el.textContent = 'v' + String(st.app_version).replace(/^v/i, '');
    });
  }
  updatePerfStatus();
}

function updatePerfStatus() {
  const st = appState.status || {};
  const dirEl = document.getElementById('perf-install-dir');
  const locEl = document.getElementById('perf-loc-status');
  const bakEl = document.getElementById('perf-backup-status');

  if (dirEl) dirEl.textContent = st.install_dir || "未探测到安装目录";
  if (locEl) {
    if (st.is_localized) {
      locEl.innerHTML = `<span class="badge-status-active"><span class="status-dot-pulse"></span> 已注入深度汉化 (${st.lang || 'zh-CN'})</span>`;
    } else {
      locEl.textContent = "官方未汉化原版 (点击【保存并重启】即可一键注入)";
    }
  }
  if (bakEl) {
    bakEl.textContent = st.has_backup ? "已就绪 (app.asar.bak 完整官方备份)" : "未生成备份 (首次应用汉化后自动生成)";
  }
}

/**
 * 懒加载磁盘占用分析
 */
async function loadStorageAnalysis() {
  if (!window.pywebview || !window.pywebview.api) return;

  const cacheEl = document.getElementById('storage-cache-val');
  const logsEl = document.getElementById('storage-logs-val');
  const totalEl = document.getElementById('storage-total-val');

  try {
    const res = await window.pywebview.api.get_storage_breakdown();
    if (res && res.success && res.data) {
      const d = res.data;
      if (cacheEl) cacheEl.textContent = d.chromium_cache_str || "0 MB";
      if (logsEl) logsEl.textContent = d.aux_temp_str || d.brain_temp_str || "0 MB";
      if (totalEl) totalEl.textContent = d.cleanable_total_str || "0 MB";
    }
  } catch (e) {
    console.warn("读取存储分析失败:", e);
  }
}

let activePromptScopePath = '';

function updatePromptScopeHeader() {
  const titleEl = document.getElementById('prompt-editor-title');
  const badgeEl = document.getElementById('prompt-file-badge-name');
  if (activePromptScopePath) {
    const parts = activePromptScopePath.replace(/\\/g, '/').split('/').filter(Boolean);
    const projName = parts.length ? parts[parts.length - 1] : activePromptScopePath;
    if (titleEl) titleEl.textContent = `项目专属提示词 (${projName}/AGENTS.md)`;
    if (badgeEl) badgeEl.textContent = `${projName}/AGENTS.md`;
  } else {
    if (titleEl) titleEl.textContent = '当前全局系统提示词 (~/.gemini/config/AGENTS.md)';
    if (badgeEl) badgeEl.textContent = 'AGENTS.md';
  }
}

async function loadPromptProjects() {
  const sel = document.getElementById('prompt-scope-select');
  if (!sel || !window.pywebview || !window.pywebview.api || !window.pywebview.api.get_prompt_projects) return;
  try {
    const res = await window.pywebview.api.get_prompt_projects();
    if (res && res.success && Array.isArray(res.projects)) {
      const currentVal = activePromptScopePath || '';
      const opts = ['<option value="">全局 (~/.gemini/config/AGENTS.md)</option>'];
      res.projects.forEach(p => {
        const tag = p.has_agents_md ? ' [已配置]' : '';
        opts.push(`<option value="${escapeHtml(p.path)}">项目: ${escapeHtml(p.name)}${tag}</option>`);
      });
      sel.innerHTML = opts.join('');
      sel.value = currentVal;
    }
  } catch (e) {
    console.warn('加载项目列表失败:', e);
  }
}

async function handlePromptScopeChange() {
  const sel = document.getElementById('prompt-scope-select');
  const textarea = document.getElementById('prompt-editor-content');
  if (!sel || !textarea) return;
  activePromptScopePath = sel.value || '';
  updatePromptScopeHeader();

  if (!activePromptScopePath) {
    const p = appState.prompt || {};
    textarea.value = typeof p.content === 'string' ? p.content : '';
    updatePromptStats();
    return;
  }

  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_project_prompt) return;
  try {
    const res = await window.pywebview.api.get_project_prompt(activePromptScopePath);
    if (res && res.success) {
      textarea.value = res.content || '';
      updatePromptStats();
    } else {
      showToast(res ? res.message : '读取项目提示词失败', 'error');
    }
  } catch (e) {
    showToast('读取项目提示词异常: ' + e, 'error');
  }
}

/**
 * 渲染系统提示词
 */
function renderPromptEditor() {
  const p = appState.prompt || {};
  const textarea = document.getElementById('prompt-editor-content');
  if (textarea && !activePromptScopePath && typeof p.content === 'string') {
    textarea.value = p.content;
    updatePromptStats();
  }
  updatePromptScopeHeader();
  loadPromptProjects();
}

function updatePromptStats() {
  const textarea = document.getElementById('prompt-editor-content');
  const charEl = document.getElementById('prompt-char-count');
  const lineEl = document.getElementById('prompt-line-count');
  if (!textarea) return;

  const val = textarea.value;
  if (charEl) charEl.textContent = `${val.length} 字符`;
  if (lineEl) lineEl.textContent = `${val.split('\n').length} 行`;
}

async function handleSavePrompt() {
  const textarea = document.getElementById('prompt-editor-content');
  if (!textarea) return;
  const content = textarea.value;
  if (!window.pywebview || !window.pywebview.api) {
    showToast("当前运行于演示模式，无法保存提示词", "warning");
    return;
  }
  try {
    let res;
    if (activePromptScopePath) {
      res = await window.pywebview.api.save_project_prompt(activePromptScopePath, content);
    } else {
      res = await window.pywebview.api.save_system_prompt(content);
    }
    if (res && res.success) {
      if (!activePromptScopePath && appState.prompt) appState.prompt.content = content;
      showToast(res.message || "系统提示词已保存生效！", "success");
      if (activePromptScopePath) loadPromptProjects();
    } else {
      showToast(res ? res.message : "保存提示词失败", "error");
    }
  } catch (e) {
    showToast("保存提示词异常: " + e, "error");
  }
}

async function handleRestorePrompt() {
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    let res;
    if (activePromptScopePath) {
      res = await window.pywebview.api.restore_project_prompt(activePromptScopePath);
    } else {
      res = await window.pywebview.api.restore_prompt_backup();
    }
    if (res && res.success) {
      const textarea = document.getElementById('prompt-editor-content');
      if (textarea) {
        textarea.value = res.content || '';
        updatePromptStats();
      }
      if (!activePromptScopePath && appState.prompt) appState.prompt.content = res.content || '';
      showToast(res.message || "已从备份成功还原系统提示词！", "success");
    } else {
      showToast(res ? res.message : "还原提示词失败", "error");
    }
  } catch (e) {
    showToast("还原提示词异常: " + e, "error");
  }
}

/**
 * 渲染用户自定义提示词库
 */
function renderCustomPrompts() {
  const container = document.getElementById('custom-prompts-container');
  if (!container) return;

  const templates = (appState.prompt && appState.prompt.templates) || [];
  if (!templates || templates.length === 0) {
    container.innerHTML = `
      <div class="custom-prompts-empty">
        暂无提示词模板，点击右上角【新增提示词】添加您的专属系统提示词
      </div>
    `;
    return;
  }

  container.innerHTML = templates.map(t => {
    const title = escapeHtml(t.title || '未命名提示词');
    const content = t.content || '';
    const snippet = escapeHtml(content.trim().slice(0, 90) + (content.length > 90 ? '...' : '')) || '（空提示词内容）';
    const time = escapeHtml(t.updated_at || '');

    return `
      <div class="custom-prompt-card">
        <div class="custom-prompt-card-header">
          <div class="custom-prompt-card-title" title="${title}">${title}</div>
          <div class="custom-prompt-card-actions">
            <button type="button" class="btn-icon-tag" onclick="editCustomPrompt('${t.id}')" title="编辑提示词" aria-label="编辑提示词">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
            </button>
            <button type="button" class="btn-icon-tag btn-icon-tag-danger" onclick="deleteCustomPrompt('${t.id}')" title="删除提示词" aria-label="删除提示词">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
            </button>
          </div>
        </div>
        <div class="custom-prompt-card-preview" title="${escapeHtml(content)}">${snippet}</div>
        <div class="custom-prompt-card-footer">
          <span class="custom-prompt-card-time">${time}</span>
          <button type="button" class="btn btn-accent-light btn-xs" onclick="applyCustomPrompt('${t.id}')" title="一键将此提示词写入反重力 AGENTS.md">一键应用</button>
        </div>
      </div>
    `;
  }).join('');
}

function openCustomPromptModal(templateId = null) {
  const modal = document.getElementById('modal-custom-prompt');
  const titleText = document.getElementById('modal-prompt-title-text');
  const idInput = document.getElementById('custom-prompt-id');
  const titleInput = document.getElementById('custom-prompt-title-input');
  const contentInput = document.getElementById('custom-prompt-content-input');
  if (!modal) return;

  if (templateId) {
    const templates = (appState.prompt && appState.prompt.templates) || [];
    const found = templates.find(t => t.id === templateId);
    if (found) {
      if (titleText) titleText.textContent = '编辑提示词';
      if (idInput) idInput.value = found.id;
      if (titleInput) titleInput.value = found.title || '';
      if (contentInput) contentInput.value = found.content || '';
    }
  } else {
    if (titleText) titleText.textContent = '新增提示词';
    if (idInput) idInput.value = '';
    if (titleInput) titleInput.value = '';
    if (contentInput) contentInput.value = '';
  }

  modal.classList.add('active');
  if (titleInput) titleInput.focus();
}

function closeCustomPromptModal() {
  const modal = document.getElementById('modal-custom-prompt');
  if (modal) modal.classList.remove('active');
}

async function handleSaveCustomPromptSubmit() {
  const idInput = document.getElementById('custom-prompt-id');
  const titleInput = document.getElementById('custom-prompt-title-input');
  const contentInput = document.getElementById('custom-prompt-content-input');
  
  const id = idInput ? idInput.value.trim() : '';
  const title = titleInput ? titleInput.value.trim() : '';
  const content = contentInput ? contentInput.value : '';

  if (!title) {
    showToast("请输入提示词标题", "warning");
    return;
  }

  if (!window.pywebview || !window.pywebview.api) {
    showToast("当前为演示模式，无法保存提示词", "warning");
    return;
  }

  try {
    const res = await window.pywebview.api.save_custom_prompt(title, content, id || null);
    if (res && res.success) {
      if (!appState.prompt) appState.prompt = {};
      if (!appState.prompt.templates) appState.prompt.templates = [];

      const savedTpl = res.template;
      if (id) {
        const idx = appState.prompt.templates.findIndex(t => t.id === id);
        if (idx >= 0) {
          appState.prompt.templates[idx] = savedTpl;
        } else {
          appState.prompt.templates.unshift(savedTpl);
        }
      } else {
        appState.prompt.templates.unshift(savedTpl);
      }

      renderCustomPrompts();
      closeCustomPromptModal();
      showToast(res.message || "提示词已成功保存！", "success");
    } else {
      showToast(res ? res.message : "保存提示词失败", "error");
    }
  } catch (e) {
    showToast("保存提示词异常: " + e, "error");
  }
}

async function editCustomPrompt(templateId) {
  openCustomPromptModal(templateId);
}

async function deleteCustomPrompt(templateId) {
  if (!confirm("确定要删除该提示词模板吗？此操作不可恢复。")) {
    return;
  }
  if (!window.pywebview || !window.pywebview.api) return;

  try {
    const res = await window.pywebview.api.delete_custom_prompt(templateId);
    if (res && res.success) {
      if (appState.prompt && appState.prompt.templates) {
        appState.prompt.templates = appState.prompt.templates.filter(t => t.id !== templateId);
      }
      renderCustomPrompts();
      showToast("提示词模板已删除", "info");
    } else {
      showToast(res ? res.message : "删除失败", "error");
    }
  } catch (e) {
    showToast("删除提示词异常: " + e, "error");
  }
}

async function applyCustomPrompt(templateId) {
  if (!window.pywebview || !window.pywebview.api) return;

  try {
    let res;
    if (activePromptScopePath) {
      res = await window.pywebview.api.apply_template_to_project(templateId, activePromptScopePath);
    } else {
      res = await window.pywebview.api.apply_custom_prompt(templateId);
    }
    if (res && res.success) {
      const textarea = document.getElementById('prompt-editor-content');
      if (textarea) {
        textarea.value = res.content || '';
        updatePromptStats();
      }
      if (!activePromptScopePath && appState.prompt) appState.prompt.content = res.content || '';
      showToast(res.message || "已成功应用提示词！", "success");
      if (activePromptScopePath) loadPromptProjects();
    } else {
      showToast(res ? res.message : "应用提示词失败", "error");
    }
  } catch (e) {
    showToast("应用提示词异常: " + e, "error");
  }
}

window.renderCustomPrompts = renderCustomPrompts;
window.openCustomPromptModal = openCustomPromptModal;
window.closeCustomPromptModal = closeCustomPromptModal;
window.editCustomPrompt = editCustomPrompt;
window.deleteCustomPrompt = deleteCustomPrompt;
window.applyCustomPrompt = applyCustomPrompt;


/**
 * 收集当前表单数据
 */
function gatherCurrentConfig(isExplicitPerf = false) {
  const cfg = JSON.parse(JSON.stringify(appState.config || {}));
  cfg.customization = cfg.customization || {};
  cfg.channels = cfg.channels || {};

  // 1. 性能汉化 (仅在明确保存性能页或当前处于性能汉化标签页时才从表单采集，杜绝其他页面自动保存时因 DOM 未处于活动状态或未就绪导致覆盖为 false)
  if (isExplicitPerf || appState.activeTab === 'perf_localization') {
    cfg.customization.opt_gpu = getCheckbox('custom-opt-gpu');
    cfg.customization.enable_gpu_acceleration = cfg.customization.opt_gpu;

    cfg.customization.opt_max_heap = getCheckbox('custom-opt-max-heap');
    cfg.customization.expand_v8_memory = cfg.customization.opt_max_heap;

    cfg.customization.opt_nosleep = getCheckbox('custom-opt-nosleep');
    cfg.customization.disable_background_throttling = cfg.customization.opt_nosleep;

    cfg.customization.opt_telemetry = getCheckbox('custom-opt-telemetry');
    cfg.customization.disable_telemetry = cfg.customization.opt_telemetry;

    const disableUpdateEl = document.getElementById('custom-disable-auto-update');
    if (disableUpdateEl) {
      cfg.customization.disable_auto_update = disableUpdateEl.checked;
    }

    cfg.customization.language = getSelect('custom-lang') || cfg.customization.language || 'zh-CN';
    cfg.customization.show_quota_badge = getCheckbox('custom-quota-badge');
    cfg.customization.clean_ui = getCheckbox('custom-clean-ui');
    cfg.customization.hide_ide_buttons = cfg.customization.clean_ui;
    cfg.customization.clean_sidebar_and_menu = getCheckbox('custom-clean-sidebar');
    cfg.customization.hide_feedback_button = getCheckbox('custom-hide-feedback');
    cfg.customization.start_maximized = getCheckbox('custom-start-maximized');
  }

  // Skills 裁剪开关
  const pruneEl = document.getElementById('custom-prune-skills');
  if (pruneEl) {
    cfg.customization.prune_guide_skills = pruneEl.checked;
  }

  // 2. 专属网络代理
  const proxyEnabledEl = document.getElementById('custom-proxy-enabled');
  if (proxyEnabledEl) {
    cfg.customization.proxy_enabled = proxyEnabledEl.checked;
    cfg.customization.proxy_type = getSelect('custom-proxy-type') || cfg.customization.proxy_type || 'socks5';
    cfg.customization.proxy_host = getInput('custom-proxy-host') || cfg.customization.proxy_host || '127.0.0.1';
    cfg.customization.proxy_port = parseInt(getInput('custom-proxy-port')) || cfg.customization.proxy_port || 10808;
    cfg.customization.proxy_bypass = getInput('custom-proxy-bypass') || cfg.customization.proxy_bypass || '';
    const pType = (cfg.customization.proxy_type || 'socks5').toLowerCase();
    cfg.customization.proxy_url = `${pType}://${cfg.customization.proxy_host}:${cfg.customization.proxy_port}`;
  }

  // 3. 自愈与推送 (仅在当前处于「自愈推送」标签页时从 DOM 采集，彻底杜绝在其他标签页操作时误将未激活表单覆盖到 channels)
  if (appState.activeTab === 'healing_notify') {
    cfg._allow_clear_channels = true;
    const autoRetryEl = document.getElementById('custom-auto-retry');
    if (autoRetryEl) {
      cfg.auto_retry_on_error = autoRetryEl.checked;
      cfg.customization.auto_retry_on_error = autoRetryEl.checked;
      const maxRetries = parseInt(getInput('custom-max-retries')) || cfg.max_retry_count || 3;
      cfg.max_retry_count = maxRetries;
      cfg.customization.max_retry_count = maxRetries;
      const notifyQuota = getCheckbox('custom-notify-quota');
      cfg.notify_on_quota_exhausted = notifyQuota;
      cfg.customization.notify_on_quota_exhausted = notifyQuota;
      cfg.customization.skip_notify_when_foreground = getCheckbox('custom-skip-notify-foreground');
      cfg.customization.notify_hide_content = getCheckbox('custom-notify-hide-content');
      const rawMaxChars = parseInt(getInput('custom-notify-max-chars'));
      cfg.customization.notify_max_summary_chars = isNaN(rawMaxChars) ? 300 : Math.max(0, rawMaxChars);
      cfg.customization.auto_switch_on_low_quota = getCheckbox('custom-auto-switch-quota');
      cfg.customization.low_quota_threshold_pct = parseInt(getSelect('custom-auto-switch-threshold')) || cfg.customization.low_quota_threshold_pct || 10;
    }

    const tgEl = document.getElementById('tg-enabled');
    if (tgEl) {
      cfg.channels.telegram = {
        enabled: tgEl.checked,
        bot_token: getInput('tg-bot-token'),
        chat_id: getInput('tg-chat-id'),
        proxy: getInput('tg-proxy')
      };
      cfg.customization.tg_bot_commands_enabled = getCheckbox('tg-commands-enabled');
    }

    const feishuEl = document.getElementById('feishu-enabled');
    if (feishuEl) {
      const fsUrl = getInput('feishu-webhook');
      cfg.channels.feishu = {
        enabled: feishuEl.checked,
        webhook: fsUrl,
        webhook_url: fsUrl
      };
    }

    const wecomEl = document.getElementById('wecom-enabled');
    if (wecomEl) {
      const wcUrl = getInput('wecom-webhook');
      cfg.channels.wecom = {
        enabled: wecomEl.checked,
        webhook: wcUrl,
        webhook_url: wcUrl
      };
    }

    const barkEl = document.getElementById('bark-enabled');
    if (barkEl) {
      cfg.channels.bark = {
        enabled: barkEl.checked,
        server_url: getInput('bark-server-url').trim(),
        device_key: getInput('bark-device-key').trim(),
        sound: getInput('bark-sound').trim(),
      };
    }

    const dtEl = document.getElementById('dingtalk-enabled');
    if (dtEl) {
      cfg.channels.dingtalk = {
        enabled: dtEl.checked,
        webhook_url: getInput('dingtalk-webhook').trim(),
        secret: getInput('dingtalk-secret').trim(),
      };
    }

    const whEl = document.getElementById('webhook-enabled');
    if (whEl) {
      cfg.channels.webhook = {
        enabled: whEl.checked,
        webhook_url: getInput('webhook-url').trim(),
        headers_json: getInput('webhook-headers-json').trim(),
      };
    }
  }

  // 4. 系统设置
  const closeTrayEl = document.getElementById('custom-close-tray');
  if (closeTrayEl) {
    cfg.close_to_tray = closeTrayEl.checked;
  }
  const orbitAutoUpdEl = document.getElementById('custom-orbit-auto-update');
  if (orbitAutoUpdEl) {
    cfg.customization.orbit_auto_update = orbitAutoUpdEl.checked;
  }
  const qActiveEl = document.getElementById('custom-quota-refresh-active');
  if (qActiveEl) {
    cfg.customization.quota_refresh_active_interval = parseInt(qActiveEl.value) || 60;
    cfg.customization.quota_refresh_interval = cfg.customization.quota_refresh_active_interval;
  }
  const qIdleEl = document.getElementById('custom-quota-refresh-idle');
  if (qIdleEl) {
    cfg.customization.quota_refresh_idle_interval = parseInt(qIdleEl.value) || 900;
  }

  // 5. 远程网页控制
  const remoteEnEl = document.getElementById('remote-access-enabled');
  if (remoteEnEl) {
    cfg.customization.remote_access_enabled = remoteEnEl.checked;
    cfg.customization.remote_access_password = getInput('remote-access-password').trim();
    cfg.customization.remote_allow_lan = getCheckbox('remote-allow-lan');
    cfg.customization.remote_custom_public_url = getInput('remote-custom-public-url').trim();
  }

  return cfg;
}

/**
 * 实时修改自动保存生效引擎 (仅代理服务、自愈推送、系统设置生效；性能汉化明确不实时生效)
 */
function triggerAutoSave(debounceMs = 0) {
  if (autoSaveTimer) clearTimeout(autoSaveTimer);
  if (debounceMs > 0) {
    autoSaveTimer = setTimeout(() => handleAutoSaveConfig(), debounceMs);
  } else {
    handleAutoSaveConfig();
  }
}

async function handleAutoSaveConfig() {
  if (isAppInitializing) {
    console.warn("应用正在初始化中，跳过自动保存以防配置覆盖");
    return;
  }
  try {
    const updatedCfg = gatherCurrentConfig();
    if (window.pywebview && window.pywebview.api) {
      const res = await window.pywebview.api.save_and_apply(updatedCfg);
      if (res && res.success) {
        appState.config = updatedCfg;
        showToast("配置已保存生效", "success");
      }
    }
  } catch (e) {
    console.error("自动保存失败:", e);
  }
}

/**
 * 事件挂载与实时监听
 */
function setupEvents() {
  if (eventsBound) return;
  eventsBound = true;
  // 1. 仅对代理服务、自愈推送、系统设置、Skills裁剪等项绑定实时自动保存 (性能汉化页面明确不实时生效！)
  const autoSaveChecks = [
    'custom-prune-skills',
    'custom-proxy-enabled', 'custom-proxy-type',
    'custom-auto-retry', 'custom-notify-quota', 'custom-skip-notify-foreground', 'custom-notify-hide-content',
    'custom-auto-switch-quota', 'custom-auto-switch-threshold',
    'tg-enabled', 'tg-commands-enabled', 'feishu-enabled', 'wecom-enabled', 'bark-enabled', 'dingtalk-enabled', 'webhook-enabled',
    'custom-close-tray', 'custom-orbit-auto-update', 'custom-quota-refresh-active', 'custom-quota-refresh-idle',
    'remote-access-enabled', 'remote-allow-lan'
  ];
  autoSaveChecks.forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener('change', () => {
        triggerAutoSave(0);
        if (id === 'custom-orbit-auto-update' && el.checked) {
          handleCheckOrbitUpdate(true);
        }
        if (id === 'custom-quota-refresh-active' || id === 'custom-quota-refresh-idle') {
          startSmartQuotaScheduler();
        }
        if (id === 'custom-auto-switch-quota') {
          const rowThresh = document.getElementById('row-auto-switch-threshold');
          if (rowThresh) {
            rowThresh.style.display = el.checked ? 'flex' : 'none';
          }
        }
        if (id === 'custom-notify-hide-content') {
          const rowMax = document.getElementById('row-notify-max-chars');
          if (rowMax) {
            rowMax.style.display = el.checked ? 'none' : 'flex';
          }
        }
      });
    }
  });

  const autoSaveTexts = [
    'custom-proxy-host', 'custom-proxy-port', 'custom-proxy-bypass', 'custom-max-retries', 'custom-notify-max-chars',
    'tg-bot-token', 'tg-chat-id', 'tg-proxy', 'feishu-webhook', 'wecom-webhook',
    'bark-server-url', 'bark-device-key', 'bark-sound', 'dingtalk-webhook', 'dingtalk-secret', 'webhook-url', 'webhook-headers-json',
    'remote-access-password'
  ];
  autoSaveTexts.forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener('change', () => triggerAutoSave(0));
      el.addEventListener('input', () => triggerAutoSave(600));
    }
  });

  // 2. 性能汉化页面专属操作按钮 (初始化、还原、保存并重启)
  const btnPerfSaveRestart = document.getElementById('btn-perf-save-restart');
  if (btnPerfSaveRestart) {
    btnPerfSaveRestart.addEventListener('click', handlePerfSaveAndRestart);
  }

  const btnPerfRestore = document.getElementById('btn-perf-restore');
  if (btnPerfRestore) {
    btnPerfRestore.addEventListener('click', handlePerfRestore);
  }

  const btnPerfInit = document.getElementById('btn-perf-init');
  if (btnPerfInit) {
    btnPerfInit.addEventListener('click', handleOpenInitModal);
  }

  const btnCloseInitModal = document.getElementById('btn-close-init-modal');
  const btnCancelInitModal = document.getElementById('btn-cancel-init-modal');
  const btnConfirmInit = document.getElementById('btn-confirm-init');
  if (btnCloseInitModal) btnCloseInitModal.addEventListener('click', handleCloseInitModal);
  if (btnCancelInitModal) btnCancelInitModal.addEventListener('click', handleCloseInitModal);
  if (btnConfirmInit) btnConfirmInit.addEventListener('click', handleExecuteInit);

  // 3. 专属代理保存按钮
  const btnSaveProxy = document.getElementById('btn-save-proxy');
  if (btnSaveProxy) {
    btnSaveProxy.addEventListener('click', handleSaveProxy);
  }

  // 4. 账号池工具栏按钮：搜索、登录、导入、导出、刷新
  const accSearchInput = document.getElementById('account-search-input');
  const accSearchClear = document.getElementById('btn-clear-account-search');
  if (accSearchInput) {
    accSearchInput.addEventListener('input', () => renderAccountPool());
  }
  if (accSearchClear) {
    accSearchClear.addEventListener('click', () => clearAccountSearch());
  }
  const filterPillsWrap = document.getElementById('account-filter-pills');
  if (filterPillsWrap) {
    filterPillsWrap.querySelectorAll('.filter-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        appState.accountStatusFilter = btn.getAttribute('data-filter') || 'all';
        filterPillsWrap.querySelectorAll('.filter-pill').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        renderAccountPool();
      });
    });
  }
  const btnOpenOAuthModal = document.getElementById('btn-open-oauth-modal');
  if (btnOpenOAuthModal) {
    btnOpenOAuthModal.addEventListener('click', handleOpenOAuthModal);
  }

  const btnOpenAddModal = document.getElementById('btn-open-add-modal');
  const modalAdd = document.getElementById('modal-add-account');
  const btnCloseModal = document.getElementById('btn-close-modal');
  const btnCancelModal = document.getElementById('btn-cancel-modal');
  const btnSubmitModal = document.getElementById('btn-submit-add-account');

  if (btnOpenAddModal && modalAdd) {
    btnOpenAddModal.addEventListener('click', () => {
      resetAddAccountModal();
      modalAdd.classList.add('active');
    });
  }
  if (btnCloseModal && modalAdd) {
    btnCloseModal.addEventListener('click', () => {
      resetAddAccountModal();
      modalAdd.classList.remove('active');
    });
  }
  if (btnCancelModal && modalAdd) {
    btnCancelModal.addEventListener('click', () => {
      resetAddAccountModal();
      modalAdd.classList.remove('active');
    });
  }
  if (btnSubmitModal) {
    btnSubmitModal.addEventListener('click', handleAddAccountSubmit);
  }

  const btnExportAccounts = document.getElementById('btn-export-accounts');
  if (btnExportAccounts) {
    btnExportAccounts.addEventListener('click', handleExportAccounts);
  }

  const btnCloseExportModal = document.getElementById('btn-close-export-modal');
  const btnCloseExportModal2 = document.getElementById('btn-close-export-modal2');
  const btnCopyExportJson = document.getElementById('btn-copy-export-json');
  const btnDownloadExportJson = document.getElementById('btn-download-export-json');
  if (btnCloseExportModal) btnCloseExportModal.addEventListener('click', handleCloseExportModal);
  if (btnCloseExportModal2) btnCloseExportModal2.addEventListener('click', handleCloseExportModal);
  if (btnCopyExportJson) btnCopyExportJson.addEventListener('click', handleCopyExportJson);
  if (btnDownloadExportJson) btnDownloadExportJson.addEventListener('click', handleDownloadExportJson);

  const btnRefreshAll = document.getElementById('btn-refresh-all-quotas');
  if (btnRefreshAll) {
    btnRefreshAll.addEventListener('click', handleRefreshAllQuotas);
  }
  const btnRefreshAbnormal = document.getElementById('btn-refresh-abnormal-quotas');
  if (btnRefreshAbnormal) {
    btnRefreshAbnormal.addEventListener('click', handleRefreshAbnormalQuotas);
  }

  // 5. Google OAuth 网页登录弹窗
  const btnCloseOAuthModal = document.getElementById('btn-close-oauth-modal');
  const btnCancelOAuthModal = document.getElementById('btn-cancel-oauth-modal');
  const btnStartOAuthBrowser = document.getElementById('btn-start-oauth-browser');
  const btnSubmitOAuthCode = document.getElementById('btn-submit-oauth-code');

  if (btnCloseOAuthModal) btnCloseOAuthModal.addEventListener('click', handleCloseOAuthModal);
  if (btnCancelOAuthModal) btnCancelOAuthModal.addEventListener('click', handleCloseOAuthModal);
  if (btnStartOAuthBrowser) btnStartOAuthBrowser.addEventListener('click', handleStartOAuthBrowser);
  if (btnSubmitOAuthCode) btnSubmitOAuthCode.addEventListener('click', handleSubmitOAuthCode);

  // 6. 代理探测与测试
  const btnDetectProxy = document.getElementById('btn-detect-proxy');
  if (btnDetectProxy) btnDetectProxy.addEventListener('click', handleDetectProxy);

  const btnTestProxy = document.getElementById('btn-test-proxy');
  if (btnTestProxy) btnTestProxy.addEventListener('click', handleTestProxy);

  // 7. 推送测试
  const btnTestTg = document.getElementById('btn-test-tg');
  if (btnTestTg) btnTestTg.addEventListener('click', () => handleTestPush('telegram'));

  const btnTestFeishu = document.getElementById('btn-test-feishu');
  if (btnTestFeishu) btnTestFeishu.addEventListener('click', () => handleTestPush('feishu'));

  const btnTestWecom = document.getElementById('btn-test-wecom');
  if (btnTestWecom) btnTestWecom.addEventListener('click', () => handleTestPush('wecom'));

  const btnTestBark = document.getElementById('btn-test-bark');
  if (btnTestBark) btnTestBark.addEventListener('click', () => handleTestPush('bark'));

  const btnTestDingtalk = document.getElementById('btn-test-dingtalk');
  if (btnTestDingtalk) btnTestDingtalk.addEventListener('click', () => handleTestPush('dingtalk'));

  const btnTestWebhook = document.getElementById('btn-test-webhook');
  if (btnTestWebhook) btnTestWebhook.addEventListener('click', () => handleTestPush('webhook'));

  const btnRevokeSessions = document.getElementById('btn-revoke-remote-sessions');
  if (btnRevokeSessions) btnRevokeSessions.addEventListener('click', handleRevokeRemoteSessions);

  const btnRestartDaemon = document.getElementById('btn-restart-orbit-daemon');
  if (btnRestartDaemon) btnRestartDaemon.addEventListener('click', handleRestartOrbitDaemon);

  // 8. 磁盘深度瘦身
  const btnClean = document.getElementById('btn-clean-storage');
  if (btnClean) btnClean.addEventListener('click', handleCleanStorage);

  // 9. 系统提示词 (输入实时自动保存 + 手动按钮保存)
  let promptAutoSaveTimer = null;
  const textareaPrompt = document.getElementById('prompt-editor-content');
  if (textareaPrompt) {
    textareaPrompt.addEventListener('input', () => {
      updatePromptStats();
      if (promptAutoSaveTimer) clearTimeout(promptAutoSaveTimer);
      promptAutoSaveTimer = setTimeout(async () => {
        const content = textareaPrompt.value;
        if (window.pywebview && window.pywebview.api) {
          const res = await window.pywebview.api.save_system_prompt(content);
          if (res && res.success) {
            if (appState.prompt) appState.prompt.content = content;
            showToast("系统提示词已自动保存生效", "success");
          }
        }
      }, 800);
    });
  }

  const btnSavePrompt = document.getElementById('btn-save-prompt');
  if (btnSavePrompt) btnSavePrompt.addEventListener('click', handleSavePrompt);

  const btnRestorePrompt = document.getElementById('btn-restore-prompt');
  if (btnRestorePrompt) btnRestorePrompt.addEventListener('click', handleRestorePrompt);

  // 9.1 自定义提示词库
  const btnAddCustomPrompt = document.getElementById('btn-add-custom-prompt');
  if (btnAddCustomPrompt) btnAddCustomPrompt.addEventListener('click', () => openCustomPromptModal());

  const btnClosePromptModal = document.getElementById('btn-close-prompt-modal');
  if (btnClosePromptModal) btnClosePromptModal.addEventListener('click', closeCustomPromptModal);

  const btnCancelPromptModal = document.getElementById('btn-cancel-prompt-modal');
  if (btnCancelPromptModal) btnCancelPromptModal.addEventListener('click', closeCustomPromptModal);

  const btnSubmitPromptModal = document.getElementById('btn-submit-prompt-modal');
  if (btnSubmitPromptModal) btnSubmitPromptModal.addEventListener('click', handleSaveCustomPromptSubmit);

  // 10. 系统设置：开机自启、打开配置目录、访问 GitHub
  const appAutoCheck = document.getElementById('custom-app-autostart');
  if (appAutoCheck) {
    appAutoCheck.addEventListener('change', async (e) => {
      if (!window.pywebview || !window.pywebview.api) return;
      const res = await window.pywebview.api.toggle_app_autostart(e.target.checked);
      showToast(res.message, res.success ? 'success' : 'error');
    });
  }

  const btnOpenConfigFolder = document.getElementById('btn-open-config-folder');
  if (btnOpenConfigFolder) {
    btnOpenConfigFolder.addEventListener('click', async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      await window.pywebview.api.open_config_dir();
    });
  }

  const btnOpenGithub = document.getElementById('btn-open-github');
  if (btnOpenGithub) {
    btnOpenGithub.addEventListener('click', () => {
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.open_external('https://github.com/akasls/Antigravity-Orbit');
      } else {
        window.open('https://github.com/akasls/Antigravity-Orbit', '_blank');
      }
    });
  }

  // 项目范围提示词切换
  const promptScopeSelect = document.getElementById('prompt-scope-select');
  if (promptScopeSelect) {
    promptScopeSelect.addEventListener('change', handlePromptScopeChange);
  }

  // Orbit 配置备份导出与导入
  const btnExportRedacted = document.getElementById('btn-export-backup-redacted');
  const btnExportFull = document.getElementById('btn-export-backup-full');
  const btnImportBackup = document.getElementById('btn-import-backup');
  const inputImportBackup = document.getElementById('input-import-orbit-backup');

  // 第三方模型 API 管理按钮
  const btnAddCustomProv = document.getElementById('btn-add-custom-provider');
  const btnSaveCustomProvs = document.getElementById('btn-save-custom-providers');
  if (btnAddCustomProv) {
    btnAddCustomProv.addEventListener('click', handleAddCustomProvider);
  }
  if (btnSaveCustomProvs) {
    btnSaveCustomProvs.addEventListener('click', handleSaveCustomProviders);
  }

  if (btnExportRedacted) {
    btnExportRedacted.addEventListener('click', () => handleExportOrbitBackup(false));
  }
  if (btnExportFull) {
    btnExportFull.addEventListener('click', () => handleExportOrbitBackup(true));
  }
  if (btnImportBackup && inputImportBackup) {
    btnImportBackup.addEventListener('click', () => {
      inputImportBackup.value = '';
      inputImportBackup.click();
    });
    inputImportBackup.addEventListener('change', handleImportOrbitBackupFile);
  }

  // 远程网页控制与 Cloudflare 隧道按钮
  const btnGenRemotePw = document.getElementById('btn-gen-remote-password');
  const btnStartTunnel = document.getElementById('btn-start-remote-tunnel');
  const btnStopTunnel = document.getElementById('btn-stop-remote-tunnel');
  const btnCopyRemoteUrl = document.getElementById('btn-copy-remote-url');

  if (btnGenRemotePw) {
    btnGenRemotePw.addEventListener('click', () => {
      const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789';
      let pw = '';
      for (let i = 0; i < 12; i++) pw += chars[Math.floor(Math.random() * chars.length)];
      setInput('remote-access-password', pw);
      triggerAutoSave(0);
      showToast('已生成 12 位随机远程访问密码并保存', 'success');
    });
  }
  if (btnStartTunnel) {
    btnStartTunnel.addEventListener('click', handleStartRemoteTunnel);
  }
  if (btnStopTunnel) {
    btnStopTunnel.addEventListener('click', handleStopRemoteTunnel);
  }
  if (btnCopyRemoteUrl) {
    btnCopyRemoteUrl.addEventListener('click', () => {
      const inputEl = document.getElementById('remote-tunnel-url-input');
      const val = (inputEl ? inputEl.value : '').trim();
      if (!val) {
        showToast('暂无可复制的远程链接', 'warning');
        return;
      }
      const fallbackCopy = () => {
        try {
          if (inputEl) {
            inputEl.focus();
            inputEl.select();
            inputEl.setSelectionRange(0, val.length);
          }
          const ok = document.execCommand('copy');
          if (ok) {
            showToast('远程访问链接已复制到剪贴板', 'success');
            return true;
          }
        } catch (_) {}
        const ta = document.createElement('textarea');
        ta.value = val;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        let ok2 = false;
        try { ok2 = document.execCommand('copy'); } catch (_) {}
        document.body.removeChild(ta);
        showToast(ok2 ? '远程访问链接已复制到剪贴板' : '复制失败，请手动选中复制', ok2 ? 'success' : 'warning');
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(val)
          .then(() => showToast('远程访问链接已复制到剪贴板', 'success'))
          .catch(() => fallbackCopy());
      } else {
        fallbackCopy();
      }
    });
  }
  const customPubUrlEl = document.getElementById('remote-custom-public-url');
  if (customPubUrlEl) {
    customPubUrlEl.addEventListener('change', async () => {
      await handleAutoSaveConfig();
      refreshRemoteTunnelStatusUI();
    });
  }
  const btnDomainGuide = document.getElementById('btn-toggle-custom-domain-guide');
  const boxDomainGuide = document.getElementById('custom-domain-guide-box');
  if (btnDomainGuide && boxDomainGuide) {
    btnDomainGuide.addEventListener('click', () => {
      const shown = boxDomainGuide.style.display !== 'none';
      boxDomainGuide.style.display = shown ? 'none' : 'flex';
      btnDomainGuide.textContent = shown ? '配置教程' : '收起教程';
    });
  }
  const btnCheckUpd = document.getElementById('btn-check-orbit-update');
  const btnApplyUpd = document.getElementById('btn-apply-orbit-update');
  if (btnCheckUpd) btnCheckUpd.addEventListener('click', () => handleCheckOrbitUpdate(false));
  if (btnApplyUpd) btnApplyUpd.addEventListener('click', handleApplyOrbitUpdate);

  const usagePillsWrap = document.getElementById('usage-period-pills');
  if (usagePillsWrap) {
    usagePillsWrap.querySelectorAll('.usage-seg-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const d = parseInt(btn.getAttribute('data-days'), 10) || 7;
        appState.usageDays = d;
        usagePillsWrap.querySelectorAll('.usage-seg-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        loadUsageDashboard(d, false);
      });
    });
  }
  const usageModelSel = document.getElementById('usage-model-filter');
  if (usageModelSel) {
    usageModelSel.addEventListener('change', () => {
      appState.usageModel = usageModelSel.value || 'all';
      renderUsageDashboard();
    });
  }
  const btnRefreshUsageDash = document.getElementById('btn-refresh-usage');
  if (btnRefreshUsageDash) {
    btnRefreshUsageDash.addEventListener('click', async () => {
      btnRefreshUsageDash.disabled = true;
      try {
        await loadUsageDashboard(appState.usageDays || 1, true);
        showToast('用量统计已刷新', 'success');
      } finally {
        btnRefreshUsageDash.disabled = false;
      }
    });
  }
}

function buildUsageTrendSvg(series, isHourly = false) {
  const list = Array.isArray(series) ? series : [];
  if (!list.length) {
    return `<div class="usage-empty-tip">${isHourly ? '今日暂无本地 Token 消耗记录' : '选定周期内暂无本地 Token 消耗记录'}</div>`;
  }
  const hasAny = list.some(d => ((d.input_tokens || 0) + (d.output_tokens || 0)) > 0);
  if (!hasAny && isHourly) {
    return '<div class="usage-empty-tip">今日暂无本地 Token 消耗记录</div>';
  }
  const W = 640, H = 196, padL = 40, padR = 36, padT = 16, padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const maxTok = Math.max(
    1,
    ...list.map(d => Math.max(
      Number(d.new_input_tokens || 0),
      Number(d.cache_read_tokens || 0),
      Number(d.output_tokens || 0)
    ))
  );
  const fmtCompact = (n) => {
    n = Number(n || 0);
    if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M';
    if (n >= 1000) return (n / 1000).toFixed(1) + 'K';
    return String(Math.round(n));
  };
  const stepX = list.length > 1 ? plotW / (list.length - 1) : plotW;
  const labelStride = isHourly ? 4 : (list.length > 14 ? Math.ceil(list.length / 7) : (list.length > 8 ? 2 : 1));

  let gridSvg = '';
  for (let g = 0; g <= 2; g++) {
    const gy = padT + (plotH * g) / 2;
    const val = Math.round(maxTok * (1 - g / 2));
    gridSvg += `<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="var(--border-subtle)" stroke-dasharray="${g === 2 ? 'none' : '3 3'}" />`;
    gridSvg += `<text x="${padL - 6}" y="${gy + 3}" text-anchor="end" font-size="9.5" fill="var(--text-dim)">${fmtCompact(val)}</text>`;
  }

  const ptsNew = [];
  const ptsCache = [];
  const ptsOut = [];
  const ptsHit = [];
  let labelsSvg = '';
  let dotsSvg = '';

  list.forEach((d, idx) => {
    const cx = list.length > 1 ? (padL + stepX * idx) : (padL + plotW / 2);
    const newIn = Number(d.new_input_tokens || 0);
    const cacheIn = Number(d.cache_read_tokens || 0);
    const outTok = Number(d.output_tokens || 0);
    const hitPct = Math.max(0, Math.min(100, Number(d.cache_hit_pct || 0)));

    const yNew = padT + plotH - (newIn / maxTok) * plotH;
    const yCache = padT + plotH - (cacheIn / maxTok) * plotH;
    const yOut = padT + plotH - (outTok / maxTok) * plotH;
    const yHit = padT + plotH - (hitPct / 100) * plotH;

    ptsNew.push(`${cx.toFixed(1)},${yNew.toFixed(1)}`);
    ptsCache.push(`${cx.toFixed(1)},${yCache.toFixed(1)}`);
    ptsOut.push(`${cx.toFixed(1)},${yOut.toFixed(1)}`);
    ptsHit.push(`${cx.toFixed(1)},${yHit.toFixed(1)}`);

    const tip = `${d.date || d.label}: ${d.turns || 0} 轮 · 新输入 ${d.new_input_str || fmtCompact(newIn)} · 缓存 ${d.cache_str || fmtCompact(cacheIn)} · 输出 ${d.output_str || fmtCompact(outTok)} · 命中率 ${hitPct}%`;
    const total = newIn + cacheIn + outTok;
    if (total > 0 || list.length <= 10) {
      dotsSvg += `<circle cx="${cx.toFixed(1)}" cy="${yNew.toFixed(1)}" r="2.8" fill="var(--bg-card)" stroke="#3b82f6" stroke-width="1.7"><title>${escapeHtml(tip)}</title></circle>`;
      dotsSvg += `<circle cx="${cx.toFixed(1)}" cy="${yCache.toFixed(1)}" r="2.8" fill="var(--bg-card)" stroke="#8b5cf6" stroke-width="1.7"><title>${escapeHtml(tip)}</title></circle>`;
      dotsSvg += `<circle cx="${cx.toFixed(1)}" cy="${yOut.toFixed(1)}" r="2.8" fill="var(--bg-card)" stroke="#f59e0b" stroke-width="1.7"><title>${escapeHtml(tip)}</title></circle>`;
      dotsSvg += `<circle cx="${cx.toFixed(1)}" cy="${yHit.toFixed(1)}" r="2.6" fill="var(--bg-card)" stroke="#10b981" stroke-width="1.7"><title>${escapeHtml(tip)}</title></circle>`;
    }
    if (idx % labelStride === 0 || idx === list.length - 1) {
      labelsSvg += `<text x="${cx.toFixed(1)}" y="${H - 7}" text-anchor="middle" font-size="9.5" fill="var(--text-dim)">${escapeHtml(d.label || '')}</text>`;
    }
  });

  const makeLine = (pts, color, dashed = false) => pts.length >= 2
    ? `<polyline fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"${dashed ? ' stroke-dasharray="4 3"' : ''} points="${pts.join(' ')}" />`
    : '';

  const linesSvg =
    makeLine(ptsCache, '#8b5cf6') +
    makeLine(ptsNew, '#3b82f6') +
    makeLine(ptsOut, '#f59e0b') +
    makeLine(ptsHit, '#10b981', true);

  const rightAxis = `<text x="${W - padR + 5}" y="${padT + 4}" font-size="9" fill="#10b981">100%</text>`
    + `<text x="${W - padR + 5}" y="${padT + plotH}" font-size="9" fill="#10b981">0%</text>`;

  return `<svg class="usage-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${gridSvg}${linesSvg}${dotsSvg}${labelsSvg}${rightAxis}</svg>`;
}

function renderUsageDashboard() {
  const data = appState.usageStats;
  if (!data) return;
  const daysNum = Number(data.days || appState.usageDays || 1);
  const isToday = daysNum === 1;
  const t = data.today || {};
  const p = isToday ? t : (data.period || {});
  const models = isToday && Array.isArray(data.today_models)
    ? data.today_models
    : (Array.isArray(data.models) ? data.models : []);
  const selectedModel = appState.usageModel || 'all';

  const selEl = document.getElementById('usage-model-filter');
  if (selEl) {
    const prev = selEl.value || selectedModel;
    const opts = ['<option value="all">全部模型</option>'].concat(
      models.map(m => `<option value="${escapeHtml(m.model)}">${escapeHtml(m.model)} (${m.turns || 0} 轮)</option>`)
    );
    selEl.innerHTML = opts.join('');
    selEl.value = models.some(m => m.model === prev) ? prev : 'all';
    appState.usageModel = selEl.value;
  }

  const activeFilter = appState.usageModel || 'all';
  const focusModel = activeFilter !== 'all' ? models.find(m => m.model === activeFilter) : null;
  const shown = focusModel || p;

  const setTxt = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
  setTxt('usage-m-period-tag', isToday ? 'TODAY' : `${daysNum}D`);
  setTxt('usage-m-input-label', isToday ? '今日总输入' : `近 ${daysNum} 天总输入`);
  setTxt('usage-m-output-label', isToday ? '今日总输出' : `近 ${daysNum} 天总输出`);
  setTxt('usage-chart-title', isToday ? '今日 24 小时 Token 消耗趋势与缓存命中率' : '每日 Token 消耗趋势与缓存命中率');
  setTxt('usage-models-title', isToday ? '今日按模型消耗分布' : '按模型消耗分布');

  setTxt('usage-m-today-val', `${t.turns || 0} 轮`);
  setTxt('usage-m-today-sub', `输入 ${t.input_str || '0'} · 输出 ${t.output_str || '0'} · ${t.duration_str || '0s'}`);
  setTxt('usage-m-input-val', shown.input_str || '0');
  setTxt('usage-m-input-sub', `新输入 ${shown.new_input_str || '0'} · 缓存 ${shown.cache_str || '0'}`);
  setTxt('usage-m-output-val', shown.output_str || '0');
  setTxt('usage-m-output-sub', `累计 ${shown.turns || 0} 轮 · 耗时 ${shown.duration_str || '0s'}`);
  const hitVal = Math.max(0, Math.min(100, Number(shown.cache_hit_pct || 0)));
  setTxt('usage-m-hit-val', `${hitVal}%`);
  setTxt('usage-m-hit-sub', focusModel ? `已筛选模型: ${focusModel.model}` : `今日命中率 ${t.cache_hit_pct || 0}%`);
  const hitBar = document.getElementById('usage-m-hit-bar');
  if (hitBar) hitBar.style.width = `${hitVal}%`;

  const chartBox = document.getElementById('usage-daily-chart');
  if (chartBox) {
    const series = isToday && Array.isArray(data.today_hourly) ? data.today_hourly : (data.daily || []);
    chartBox.innerHTML = buildUsageTrendSvg(series, isToday);
  }

  const listBox = document.getElementById('usage-models-list');
  const countEl = document.getElementById('usage-models-count');
  const filteredModels = focusModel ? [focusModel] : models;
  if (countEl) countEl.textContent = `${filteredModels.length} 个模型`;
  if (listBox) {
    if (!filteredModels.length) {
      listBox.innerHTML = `<div class="usage-empty-tip">${isToday ? '今日暂无模型消耗记录' : '暂无模型消耗记录'}</div>`;
    } else {
      const grandTot = Math.max(1, models.reduce((acc, m) => acc + (m.input_tokens || 0) + (m.output_tokens || 0), 0));
      const maxM = Math.max(1, ...models.map(m => (m.input_tokens || 0) + (m.output_tokens || 0)));
      listBox.innerHTML = filteredModels.map(m => {
        const tot = (m.input_tokens || 0) + (m.output_tokens || 0);
        const sharePct = Math.max(1, Math.round((tot / grandTot) * 100));
        const barPct = Math.max(2, Math.round((tot / maxM) * 100));
        const safeTot = Math.max(1, tot);
        const wNew = ((Number(m.new_input_tokens || 0) / safeTot) * barPct).toFixed(2);
        const wCache = ((Number(m.cache_read_tokens || 0) / safeTot) * barPct).toFixed(2);
        const wOut = ((Number(m.output_tokens || 0) / safeTot) * barPct).toFixed(2);
        return `
          <div class="usage-model-row">
            <div class="usage-model-top">
              <div class="usage-model-title-wrap">
                <span class="usage-model-name">${escapeHtml(m.model)}</span>
                <span class="usage-model-share">${sharePct}%</span>
              </div>
              <span class="usage-model-meta">${m.turns || 0} 轮 · 输入 ${m.input_str || '0'} (命中 ${m.cache_hit_pct || 0}%) · 输出 ${m.output_str || '0'} · ${m.duration_str || '0s'}</span>
            </div>
            <div class="usage-model-bar-track">
              <div class="usage-model-seg-new" style="width: ${wNew}%;"></div>
              <div class="usage-model-seg-cache" style="width: ${wCache}%;"></div>
              <div class="usage-model-seg-out" style="width: ${wOut}%;"></div>
            </div>
          </div>
        `;
      }).join('');
    }
  }
}

async function loadUsageDashboard(days = 7, forceRefresh = false) {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_usage_stats) return;
  try {
    const res = await window.pywebview.api.get_usage_stats(days, Boolean(forceRefresh));
    if (!res || !res.success) return;
    appState.usageStats = res;
    renderUsageDashboard();
  } catch (_) {}
}

async function loadRemoteSecurityStatus() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_remote_security_status) return;
  try {
    const res = await window.pywebview.api.get_remote_security_status();
    const el = document.getElementById('remote-security-summary');
    if (!el || !res || !res.success) return;
    const events = Array.isArray(res.events) ? res.events : [];
    if (!events.length) {
      el.textContent = '暂无近期远程登录审计记录（连续输错 5 次密码将触发 60 秒锁定与桌面提醒）';
      return;
    }
    const latest = events[0];
    el.textContent = `最近记录：[${latest.time}] ${latest.client} - ${latest.detail}（共 ${events.length} 条近期记录）`;
  } catch (_) {}
}

async function handleRevokeRemoteSessions() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.revoke_remote_sessions) return;
  try {
    const res = await window.pywebview.api.revoke_remote_sessions();
    showToast((res && res.message) || '操作完成', res && res.success ? 'success' : 'error');
    loadRemoteSecurityStatus();
  } catch (e) {
    showToast('下线操作异常: ' + e, 'error');
  }
}

async function handleRestartOrbitDaemon() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.restart_orbit_daemon) return;
  const btn = document.getElementById('btn-restart-orbit-daemon');
  if (btn) { btn.disabled = true; btn.textContent = '重启中...'; }
  try {
    await handleAutoSaveConfig();
    const res = await window.pywebview.api.restart_orbit_daemon();
    showToast((res && res.message) || '正在重启服务...', res && res.success ? 'success' : 'error');
    setTimeout(() => {
      refreshRemoteTunnelStatusUI();
      if (btn) { btn.disabled = false; btn.textContent = '重启服务'; }
    }, 2600);
  } catch (e) {
    showToast('重启服务异常: ' + e, 'error');
    if (btn) { btn.disabled = false; btn.textContent = '重启服务'; }
  }
}

async function handleCheckOrbitUpdate(autoApplyIfFound = false) {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.check_orbit_update) return;
  const btn = document.getElementById('btn-check-orbit-update');
  const btnApply = document.getElementById('btn-apply-orbit-update');
  const descEl = document.getElementById('orbit-update-status-desc');
  if (btn) { btn.disabled = true; btn.textContent = '检查中...'; }
  try {
    const res = await window.pywebview.api.check_orbit_update();
    if (res && res.success) {
      if (descEl) descEl.textContent = res.message || '检查完成';
      if (btnApply) btnApply.style.display = res.has_update ? 'inline-flex' : 'none';
      if (autoApplyIfFound === true && res.has_update) {
        await handleApplyOrbitUpdate();
        return;
      }
      if (autoApplyIfFound !== true) {
        showToast(res.message || '检查更新完成', res.has_update ? 'info' : 'success');
      }
    } else {
      const errMsg = (res && res.message) || '检查更新失败';
      if (descEl) descEl.textContent = errMsg;
      if (autoApplyIfFound !== true) {
        showToast(errMsg, 'error');
      }
    }
  } catch (e) {
    if (autoApplyIfFound !== true) {
      showToast('检查更新异常: ' + e, 'error');
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '检查更新'; }
  }
}

async function handleApplyOrbitUpdate() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.apply_orbit_update) return;
  const btnApply = document.getElementById('btn-apply-orbit-update');
  const descEl = document.getElementById('orbit-update-status-desc');
  if (btnApply) { btnApply.disabled = true; btnApply.textContent = '正在拉取更新...'; }
  try {
    const res = await window.pywebview.api.apply_orbit_update();
    if (res && res.success) {
      if (descEl) descEl.textContent = res.message || '更新完成';
      showToast(res.message || '更新完成', 'success');
      if (res.updated) {
        if (btnApply) btnApply.style.display = 'none';
        setTimeout(() => { try { window.location.reload(); } catch (_) {} }, 2800);
      }
    } else {
      showToast((res && res.message) || '在线更新失败', 'error');
    }
  } catch (e) {
    showToast('在线更新异常: ' + e, 'error');
  } finally {
    if (btnApply) { btnApply.disabled = false; btnApply.textContent = '立即在线更新'; }
  }
}

async function refreshRemoteTunnelStatusUI() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_remote_tunnel_status) return;
  try {
    const res = await window.pywebview.api.get_remote_tunnel_status();
    if (!res || !res.success) return;
    const descEl = document.getElementById('remote-tunnel-status-desc');
    const urlRow = document.getElementById('remote-tunnel-url-row');
    const urlInput = document.getElementById('remote-tunnel-url-input');
    const btnStart = document.getElementById('btn-start-remote-tunnel');
    const btnStop = document.getElementById('btn-stop-remote-tunnel');
    const qrWrap = document.getElementById('remote-tunnel-qr-wrap');
    const qrSvgBox = document.getElementById('remote-tunnel-qr-svg');
    const qrHint = document.getElementById('remote-tunnel-qr-hint');

    if (res.custom_public_url) {
      if (descEl) {
        descEl.textContent = res.running
          ? '已优先使用自定义固定公网地址（下方 Cloudflare 隧道同步运行中）'
          : '已启用自定义固定公网地址（推送通知与二维码将永久使用此链接）';
      }
      if (urlRow) urlRow.style.display = 'flex';
      if (urlInput) urlInput.value = res.custom_public_url;
      if (btnStart) btnStart.style.display = res.running ? 'none' : 'inline-flex';
      if (btnStop) btnStop.style.display = res.running ? 'inline-flex' : 'none';
    } else if (res.running && res.remote_url) {
      if (descEl) descEl.textContent = '公网 HTTPS 隧道独立常驻运行中（Orbit 重启不换地址，掉线自动重连）';
      if (urlRow) urlRow.style.display = 'flex';
      if (urlInput) urlInput.value = res.remote_url;
      if (btnStart) btnStart.style.display = 'none';
      if (btnStop) btnStop.style.display = 'inline-flex';
    } else {
      const lanHint = res.lan_url ? ` · 局域网地址：${res.lan_url}` : '';
      if (descEl) descEl.textContent = `未启动（本机测试地址：${res.local_url || 'http://127.0.0.1:49222/remote'}${lanHint}）`;
      if (urlRow) urlRow.style.display = 'none';
      if (btnStart) btnStart.style.display = 'inline-flex';
      if (btnStop) btnStop.style.display = 'none';
    }

    if (qrWrap && qrSvgBox) {
      if (res.qr_svg) {
        qrSvgBox.innerHTML = res.qr_svg;
        qrWrap.style.display = 'flex';
        if (qrHint && res.qr_target_url) {
          qrHint.textContent = `扫码直达：${res.qr_target_url}`;
        }
      } else {
        qrWrap.style.display = 'none';
        qrSvgBox.innerHTML = '';
      }
    }
  } catch (_) {}
}

async function handleStartRemoteTunnel() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.start_remote_tunnel) return;
  const btn = document.getElementById('btn-start-remote-tunnel');
  if (btn) { btn.disabled = true; btn.textContent = '正在建立隧道...'; }
  showToast('正在启动 Cloudflare 公网隧道（首次需自动下载约 35MB 官方组件）...', 'info');
  try {
    // 先确保当前页面开关与密码已落盘
    await handleAutoSaveConfig();
    const res = await window.pywebview.api.start_remote_tunnel();
    if (res && res.success) {
      showToast(res.message || '公网隧道已启动！', 'success');
      refreshRemoteTunnelStatusUI();
    } else {
      showToast((res && res.message) || '启动公网隧道失败', 'error');
    }
  } catch (e) {
    showToast('启动隧道异常: ' + e, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '启动公网隧道'; }
  }
}

async function handleStopRemoteTunnel() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.stop_remote_tunnel) return;
  try {
    const res = await window.pywebview.api.stop_remote_tunnel();
    showToast((res && res.message) || '公网隧道已停止', 'info');
    refreshRemoteTunnelStatusUI();
  } catch (e) {
    showToast('停止隧道异常: ' + e, 'error');
  }
}

async function handleExportOrbitBackup(includeSecrets) {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.export_orbit_backup) {
    showToast("当前环境不支持配置导出", "warning");
    return;
  }
  try {
    const res = await window.pywebview.api.export_orbit_backup(Boolean(includeSecrets));
    if (res && res.success && res.content) {
      const blob = new Blob([res.content], { type: 'application/json;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = res.filename || 'orbit-backup.json';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast(includeSecrets ? "完整配置备份已导出" : "脱敏配置备份已导出（已隐藏敏感密钥）", "success");
    } else {
      showToast(res ? res.message : "导出配置备份失败", "error");
    }
  } catch (e) {
    showToast("导出配置备份异常: " + e, "error");
  }
}

async function handleImportOrbitBackupFile(ev) {
  const file = ev && ev.target && ev.target.files ? ev.target.files[0] : null;
  if (!file) return;
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.import_orbit_backup) {
    showToast("当前环境不支持配置导入", "warning");
    return;
  }
  try {
    const text = await file.text();
    const res = await window.pywebview.api.import_orbit_backup(text);
    if (res && res.success) {
      if (res.config) appState.config = res.config;
      if (!appState.prompt) appState.prompt = {};
      if (Array.isArray(res.templates)) appState.prompt.templates = res.templates;
      if (typeof res.global_agents_md === 'string') appState.prompt.content = res.global_agents_md;
      renderAll();
      showToast(res.message || "配置备份已导入并生效！", "success");
    } else {
      showToast(res ? res.message : "导入配置备份失败", "error");
    }
  } catch (e) {
    showToast("导入配置备份异常: " + e, "error");
  }
}

// -------------------------------------------------------------
// 网络代理探测与连通性测试
// -------------------------------------------------------------

async function handleDetectProxy() {
  if (!window.pywebview || !window.pywebview.api) return;
  const label = document.getElementById('proxy-test-result');
  if (label) {
    label.style.color = '#3b82f6';
    label.innerText = '正在智能扫描本机代理端口 (10808/7890/7897/10809)...';
  }
  showToast('正在探测本机可用代理端口...', 'info');

  try {
    const res = await window.pywebview.api.detect_local_proxy();
    if (res && res.detected) {
      setInput('custom-proxy-host', res.host || '127.0.0.1');
      setInput('custom-proxy-port', res.port || 10808);
      setSelect('custom-proxy-type', res.type || 'socks5');
      setCheckbox('custom-proxy-enabled', true);

      if (label) {
        label.style.color = '#10b981';
        label.innerText = `✓ ${res.message}`;
      }
      showToast(res.message, 'success');
      triggerAutoSave(0);
    } else {
      if (label) {
        label.style.color = '#ef4444';
        label.innerText = `✕ ${res.message || '未检测到正在运行的代理'}`;
      }
      showToast(res.message || '未扫描到可用代理', 'warning');
    }
  } catch (e) {
    if (label) {
      label.style.color = '#ef4444';
      label.innerText = `✕ 探测失败: ${e}`;
    }
    showToast('探测失败: ' + e, 'error');
  }
}

async function handleTestProxy() {
  if (!window.pywebview || !window.pywebview.api) return;
  const host = getInput('custom-proxy-host') || '127.0.0.1';
  const port = parseInt(getInput('custom-proxy-port')) || 10808;
  const type = getSelect('custom-proxy-type') || 'socks5';
  const label = document.getElementById('proxy-test-result');

  if (label) {
    label.style.color = '#3b82f6';
    label.innerText = `正在测试 ${type.toUpperCase()} ${host}:${port} 连通性并握手 Google...`;
  }

  try {
    const res = await window.pywebview.api.test_proxy(host, port, type);
    if (label) {
      label.style.color = res.success ? '#10b981' : '#ef4444';
      label.innerText = res.success ? `✓ ${res.message}` : `✕ ${res.message}`;
    }
    showToast(res.message, res.success ? 'success' : 'error');
  } catch (e) {
    if (label) {
      label.style.color = '#ef4444';
      label.innerText = `✕ 测试异常: ${e}`;
    }
    showToast('测试异常: ' + e, 'error');
  }
}

async function handleTestPush(channel) {
  if (!window.pywebview || !window.pywebview.api) return;
  let params = {};
  if (channel === 'telegram') {
    params = {
      bot_token: getInput('tg-bot-token'),
      chat_id: getInput('tg-chat-id'),
      proxy: getInput('tg-proxy')
    };
  } else if (channel === 'feishu') {
    params = { webhook_url: getInput('feishu-webhook') };
  } else if (channel === 'wecom') {
    params = { webhook_url: getInput('wecom-webhook') };
  } else if (channel === 'bark') {
    params = {
      server_url: getInput('bark-server-url'),
      device_key: getInput('bark-device-key'),
      sound: getInput('bark-sound'),
    };
  } else if (channel === 'dingtalk') {
    params = {
      webhook_url: getInput('dingtalk-webhook'),
      secret: getInput('dingtalk-secret'),
    };
  } else if (channel === 'webhook') {
    params = {
      webhook_url: getInput('webhook-url'),
      headers_json: getInput('webhook-headers-json'),
    };
  }

  showToast(`正在发送 ${channel} 测试通知...`, 'info');
  try {
    const res = await window.pywebview.api.test_notifier(channel, params);
    showToast(res.message, res.success ? 'success' : 'error');
  } catch (e) {
    showToast(`测试异常: ${e}`, 'error');
  }
}

// -------------------------------------------------------------
// Google OAuth 网页登录流程控制器
// -------------------------------------------------------------

function handleOpenOAuthModal() {
  const modal = document.getElementById('modal-oauth-login');
  const statusBox = document.getElementById('oauth-status-text');
  const codeInput = document.getElementById('input-oauth-code');
  const nameInput = document.getElementById('input-oauth-name');
  const urlBox = document.getElementById('oauth-auth-url-box');
  if (codeInput) codeInput.value = '';
  if (nameInput) nameInput.value = '';
  if (urlBox) urlBox.value = '';
  if (statusBox) {
    statusBox.className = 'oauth-status-box';
    statusBox.innerHTML = '正在生成 Google 授权链接并启动本地回调监听...';
  }
  setOAuthSubmitProgress('hidden', '', 0);
  if (modal) modal.classList.add('active');
  // 打开弹窗时自动生成授权链接并启动本地回调监听，不自动打开浏览器
  handleStartOAuthBrowser();
}

function handleCloseOAuthModal() {
  const modal = document.getElementById('modal-oauth-login');
  if (modal) modal.classList.remove('active');
  setOAuthSubmitProgress('hidden', '', 0);
  if (oauthPollTimer) {
    clearInterval(oauthPollTimer);
    oauthPollTimer = null;
  }
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.cancel_oauth_login();
  }
}

function handleCopyOAuthUrl() {
  const urlBox = document.getElementById('oauth-auth-url-box');
  const url = (urlBox ? urlBox.value : '').trim();
  if (!url) {
    showToast("授权链接尚未生成，请点击「刷新链接」", "warning");
    return;
  }
  navigator.clipboard.writeText(url).then(() => {
    showToast("Google 授权链接已复制到剪贴板，请在浏览器打开登录", "success");
  }).catch(() => {
    urlBox.select();
    document.execCommand('copy');
    showToast("Google 授权链接已复制", "success");
  });
}

async function handleStartOAuthBrowser() {
  if (!window.pywebview || !window.pywebview.api) {
    showToast("当前运行于演示模式，无法生成授权链接", "warning");
    return;
  }

  const statusBox = document.getElementById('oauth-status-text');
  const urlBox = document.getElementById('oauth-auth-url-box');
  if (statusBox) {
    statusBox.className = 'oauth-status-box active';
    statusBox.innerHTML = '<span class="status-dot-pulse"></span> 正在生成授权链接...';
  }

  try {
    const res = await window.pywebview.api.start_oauth_login(false);
    if (res && res.success) {
      if (urlBox) urlBox.value = res.auth_url || '';
      if (statusBox) {
        statusBox.className = 'oauth-status-box active';
        statusBox.innerHTML = '<span class="status-dot-pulse"></span> 链接已就绪，请复制后自行打开浏览器登录，完成后将自动回调绑定 (127.0.0.1:51121)...';
      }
      if (oauthPollTimer) clearInterval(oauthPollTimer);
      oauthPollTimer = setInterval(pollOAuthStatus, 1200);
    } else {
      if (statusBox) {
        statusBox.className = 'oauth-status-box';
        statusBox.innerHTML = `✕ 生成授权链接失败: ${res ? res.message : '未知错误'}`;
      }
      showToast(res ? res.message : "生成授权链接失败", "error");
    }
  } catch (e) {
    showToast("生成授权链接异常: " + e, "error");
  }
}

let isCheckingOAuth = false;

window.clearAccountSearch = function() {
  const input = document.getElementById('account-search-input');
  if (input) input.value = '';
  appState.accountStatusFilter = 'all';
  const wrap = document.getElementById('account-filter-pills');
  if (wrap) {
    wrap.querySelectorAll('.filter-pill').forEach(b => b.classList.toggle('active', b.getAttribute('data-filter') === 'all'));
  }
  renderAccountPool();
};

async function pollOAuthStatus() {
  if (!window.pywebview || !window.pywebview.api || isCheckingOAuth) return;
  isCheckingOAuth = true;
  try {
    const res = await window.pywebview.api.check_oauth_status();
    if (res && res.status === 'processing') {
      const statusBox = document.getElementById('oauth-status-text');
      if (statusBox) {
        statusBox.className = 'oauth-status-box active';
        statusBox.innerHTML = '<span class="status-dot-pulse"></span> ' + escapeHtml(res.message || '已收到授权回调，正在换取凭据...');
      }
      return;
    }
    if (res && res.status === 'completed') {
      if (oauthPollTimer) {
        clearInterval(oauthPollTimer);
        oauthPollTimer = null;
      }
      const statusBox = document.getElementById('oauth-status-text');
      if (statusBox) {
        statusBox.className = 'oauth-status-box success';
        statusBox.innerHTML = '✓ 授权成功！已成功绑定 Google 账号';
      }
      showToast(res.message || "账号绑定成功！", "success");
      setTimeout(() => {
        handleCloseOAuthModal();
      }, 1000);
      const data = await window.pywebview.api.get_account_pool();
      if (data && data.success) {
        appState.account_pool = data.data;
      } else if (data && data.accounts) {
        appState.account_pool = data;
      }
      renderAccountPool();
    } else if (res && res.status === 'error') {
      if (oauthPollTimer) {
        clearInterval(oauthPollTimer);
        oauthPollTimer = null;
      }
      const statusBox = document.getElementById('oauth-status-text');
      if (statusBox) {
        statusBox.className = 'oauth-status-box';
        statusBox.innerHTML = `✕ 授权失败: ${res.message}`;
      }
      showToast(res.message, "error");
    }
  } catch (e) {
    // 轮询异常静默
  } finally {
    isCheckingOAuth = false;
  }
}

function setOAuthSubmitProgress(stateKind, title, pct, detail = '') {
  const box = document.getElementById('oauth-submit-progress-box');
  const txt = document.getElementById('oauth-submit-progress-text');
  const fill = document.getElementById('oauth-submit-progress-fill');
  const barWrap = document.getElementById('oauth-submit-progress-bar-wrap');
  const det = document.getElementById('oauth-submit-progress-detail');
  if (!box) return;
  if (stateKind === 'hidden') {
    box.style.display = 'none';
    return;
  }
  box.style.display = 'block';
  if (txt) txt.textContent = title || '';
  if (fill) {
    fill.style.width = `${Math.max(0, Math.min(100, Number(pct || 0)))}%`;
    fill.style.background = stateKind === 'success' ? '#10b981' : (stateKind === 'error' ? '#ef4444' : '#3b82f6');
  }
  if (barWrap) barWrap.style.display = 'block';
  if (stateKind === 'success') {
    box.style.borderColor = 'rgba(16, 185, 129, 0.45)';
    box.style.background = 'rgba(16, 185, 129, 0.10)';
    if (txt) txt.style.color = '#059669';
  } else if (stateKind === 'error') {
    box.style.borderColor = 'rgba(239, 68, 68, 0.45)';
    box.style.background = 'rgba(239, 68, 68, 0.08)';
    if (txt) txt.style.color = '#dc2626';
  } else {
    box.style.borderColor = 'rgba(59, 130, 246, 0.35)';
    box.style.background = 'rgba(59, 130, 246, 0.07)';
    if (txt) txt.style.color = 'var(--text-main)';
  }
  if (det) {
    if (detail) {
      det.style.display = 'block';
      det.textContent = detail;
      det.style.color = stateKind === 'error' ? '#dc2626' : 'var(--text-secondary)';
    } else {
      det.style.display = 'none';
      det.textContent = '';
    }
  }
}

function setPoolProgressBanner(stateKind, text, done, total, detail = '') {
  const banner = document.getElementById('pool-progress-banner');
  const txtEl = document.getElementById('pool-progress-text');
  const cntEl = document.getElementById('pool-progress-count');
  const fillEl = document.getElementById('pool-progress-fill');
  const detEl = document.getElementById('pool-progress-detail');
  const closeBtn = document.getElementById('btn-close-pool-progress');
  if (!banner) return;
  if (stateKind === 'hidden') {
    banner.style.display = 'none';
    return;
  }
  banner.style.display = 'block';
  const pct = total > 0 ? Math.round((done / total) * 100) : (stateKind === 'running' ? 20 : 100);
  if (txtEl) txtEl.textContent = text || '';
  if (cntEl) cntEl.textContent = total > 0 ? `${done}/${total} (${pct}%)` : '';
  if (fillEl) {
    fillEl.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    fillEl.style.background = stateKind === 'error' ? '#ef4444' : (stateKind === 'warning' ? '#f59e0b' : (stateKind === 'running' ? '#3b82f6' : '#10b981'));
  }
  if (stateKind === 'success') {
    banner.style.borderColor = 'rgba(16, 185, 129, 0.45)';
  } else if (stateKind === 'error') {
    banner.style.borderColor = 'rgba(239, 68, 68, 0.45)';
  } else if (stateKind === 'warning') {
    banner.style.borderColor = 'rgba(245, 158, 11, 0.45)';
  } else {
    banner.style.borderColor = 'rgba(59, 130, 246, 0.35)';
  }
  if (detEl) {
    if (detail) {
      detEl.style.display = 'block';
      detEl.textContent = detail;
    } else {
      detEl.style.display = 'none';
      detEl.textContent = '';
    }
  }
  if (closeBtn) {
    closeBtn.style.display = stateKind === 'running' ? 'none' : 'inline-block';
    closeBtn.onclick = () => { banner.style.display = 'none'; };
  }
}

async function handleSubmitOAuthCode() {
  const codeInput = document.getElementById('input-oauth-code');
  const nameInput = document.getElementById('input-oauth-name');
  const btn = document.getElementById('btn-submit-oauth-code');
  const code = (codeInput ? codeInput.value : '').trim();
  const name = (nameInput ? nameInput.value : '').trim();
  if (!code) {
    setOAuthSubmitProgress('error', '请先粘贴授权码或回调链接', 100, '请从浏览器登录成功后的地址栏复制完整 URL 或 code=... 参数再提交。');
    showToast("请粘贴浏览器重定向网址或 code 授权码", "warning");
    return;
  }
  if (!window.pywebview || !window.pywebview.api) return;

  // 暂停后台自动轮询，防止并发消费同一个一次性 OAuth 授权码
  if (oauthPollTimer) {
    clearInterval(oauthPollTimer);
    oauthPollTimer = null;
  }

  const origBtnTxt = btn ? btn.textContent : '确认提交授权';
  if (btn) {
    btn.disabled = true;
    btn.textContent = '验证导入中...';
  }
  setOAuthSubmitProgress('running', '步骤 1/2：正在用授权码向 Google 换取凭据...', 35, '请稍候，正在校验账号邮箱并同步初始配额...');

  let stageTimer = setTimeout(() => {
    setOAuthSubmitProgress('running', '步骤 2/2：正在拉取账号套餐与配额信息...', 72, '如网络较慢请稍等几秒，请勿重复点击提交。');
  }, 1200);

  try {
    const res = await window.pywebview.api.submit_oauth_code(code, name);
    clearTimeout(stageTimer);
    if (res && res.success) {
      const acc = res.account || null;
      const accLabel = acc && acc.email
        ? `${acc.email}${acc.tier ? ` [${acc.tier}]` : ''}`
        : '';
      const okTitle = accLabel ? `✓ 登录成功：${accLabel}` : '✓ 授权登录成功';
      setOAuthSubmitProgress('success', okTitle, 100, (res.message || '账号已成功加入账号池并刷新配额') + '（即将自动关闭弹窗）');
      showToast(accLabel ? `登录成功：${accLabel}` : (res.message || '登录成功'), "success");

      if (res.data) {
        appState.account_pool = res.data;
      } else {
        const data = await window.pywebview.api.get_account_pool();
        if (data && data.success && data.data) appState.account_pool = data.data;
        else if (data && data.accounts) appState.account_pool = data;
      }
      renderAccountPool();
      if (codeInput) codeInput.value = '';
      if (nameInput) nameInput.value = '';
      setTimeout(() => {
        setOAuthSubmitProgress('hidden', '', 0);
        handleCloseOAuthModal();
      }, 1300);
    } else {
      const errMsg = (res && res.message) || '授权码无效或已过期，请刷新链接后重新登录获取';
      setOAuthSubmitProgress('error', '✕ 授权登录失败', 100, errMsg);
      showToast(errMsg, "error");
    }
  } catch (e) {
    clearTimeout(stageTimer);
    const errTxt = `提交请求异常：${e}`;
    setOAuthSubmitProgress('error', '✕ 授权提交异常', 100, errTxt);
    showToast(errTxt, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origBtnTxt;
    }
  }
}

// -------------------------------------------------------------
// 核心业务处理函数
// -------------------------------------------------------------

async function handleRestoreEnglish() {
  if (!confirm("确定要恢复 Antigravity 官方英文原版备份吗？\n这将撤销所有汉化与定制。")) return;
  if (!window.pywebview || !window.pywebview.api) return;

  const res = await window.pywebview.api.restore_english();
  showToast(res.message, res.success ? "success" : "error");
}

async function handleRestartApp() {
  if (!window.pywebview || !window.pywebview.api) return;
  const res = await window.pywebview.api.restart_antigravity();
  showToast(res.message, res.success ? "success" : "error");
}

async function handleRefreshAbnormalQuotas() {
  if (!window.pywebview || !window.pywebview.api) return;
  const btn = document.getElementById('btn-refresh-abnormal-quotas');
  const allAccounts = (appState.account_pool && Array.isArray(appState.account_pool.accounts))
    ? appState.account_pool.accounts
    : [];
  const targets = allAccounts.filter(acc => {
    const q = acc.quota || {};
    const st = String(q.status || acc.status || '').toUpperCase();
    return ['FORBIDDEN', 'RESTRICTED', 'EXPIRED', 'ERROR'].includes(st) || Boolean(q.error);
  });

  if (!targets.length) {
    setPoolProgressBanner('success', '当前没有受限或异常账号，无需重检', 1, 1);
    showToast("当前没有异常账号，无需重检", "info");
    return;
  }

  const origBtnTxt = btn ? btn.textContent : '重检异常';
  if (btn) { btn.disabled = true; btn.classList.add('loading'); btn.textContent = `重检中 0/${targets.length}`; }

  let recovered = 0;
  let needVerify = 0;
  let bannedOrRestricted = 0;
  let failedOrExpired = 0;

  try {
    for (let i = 0; i < targets.length; i++) {
      const acc = targets[i];
      const email = acc.email || acc.name || acc.id;
      setPoolProgressBanner('running', `正在重检异常账号：${email}`, i, targets.length, `已完成 ${i} / ${targets.length} 个`);
      if (btn) btn.textContent = `重检中 ${i + 1}/${targets.length}`;
      try {
        const res = await window.pywebview.api.refresh_account_quota(acc.id);
        if (res && res.data) {
          appState.account_pool = res.data;
          renderAccountPool();
        }
        const q = (res && res.quota) || {};
        const st = String(q.status || '').toUpperCase();
        const fi = q.forbidden_info || {};
        if (res && res.success && !['FORBIDDEN', 'RESTRICTED', 'EXPIRED', 'ERROR'].includes(st) && !q.error) {
          recovered++;
        } else if (st === 'FORBIDDEN' || st === 'RESTRICTED') {
          if (fi.reason_type === 'VALIDATION_REQUIRED') needVerify++;
          else bannedOrRestricted++;
        } else {
          failedOrExpired++;
        }
      } catch (_) {
        failedOrExpired++;
      }
      if (i < targets.length - 1) {
        await new Promise(r => setTimeout(r, 250));
      }
    }

    const parts = [];
    if (recovered > 0) parts.push(`恢复可用 ${recovered} 个`);
    if (needVerify > 0) parts.push(`待验证 ${needVerify} 个`);
    if (bannedOrRestricted > 0) parts.push(`已封禁/受限 ${bannedOrRestricted} 个`);
    if (failedOrExpired > 0) parts.push(`失效/检测失败 ${failedOrExpired} 个`);
    const summaryDetail = parts.join(' · ') || '全部检测结束';
    const finalKind = recovered > 0 ? 'success' : (failedOrExpired === targets.length ? 'error' : 'warning');
    const finalTitle = `✓ 异常账号重检完成（共 ${targets.length} 个）`;
    setPoolProgressBanner(finalKind, finalTitle, targets.length, targets.length, summaryDetail);
    showToast(`${finalTitle}：${summaryDetail}`, finalKind === 'error' ? 'error' : 'success');
  } catch (e) {
    setPoolProgressBanner('error', '✕ 重检异常账号中断', 0, targets.length, String(e));
    showToast("重检异常账号失败: " + e, "error");
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove('loading'); btn.textContent = origBtnTxt; }
    renderAccountPool();
  }
}

async function handleRefreshAllQuotas() {
  if (!window.pywebview || !window.pywebview.api) return;
  const btn = document.getElementById('btn-refresh-all-quotas');
  const allAccounts = (appState.account_pool && Array.isArray(appState.account_pool.accounts))
    ? appState.account_pool.accounts
    : [];
  if (!allAccounts.length) {
    showToast("当前账号池为空", "info");
    return;
  }

  if (btn) { btn.disabled = true; btn.classList.add('loading'); }
  let okCount = 0;
  let abnCount = 0;
  try {
    for (let i = 0; i < allAccounts.length; i++) {
      const acc = allAccounts[i];
      const email = acc.email || acc.name || acc.id;
      setPoolProgressBanner('running', `正在刷新账号配额：${email}`, i, allAccounts.length, `进度 ${i} / ${allAccounts.length}`);
      try {
        const res = await window.pywebview.api.refresh_account_quota(acc.id);
        if (res && res.data) {
          appState.account_pool = res.data;
          renderAccountPool();
        }
        const q = (res && res.quota) || {};
        const st = String(q.status || '').toUpperCase();
        if (res && res.success && !['FORBIDDEN', 'RESTRICTED', 'EXPIRED', 'ERROR'].includes(st) && !q.error) {
          okCount++;
        } else {
          abnCount++;
        }
      } catch (_) {
        abnCount++;
      }
      if (i < allAccounts.length - 1) {
        await new Promise(r => setTimeout(r, 200));
      }
    }
    const detail = `正常可用 ${okCount} 个 · 受限/异常 ${abnCount} 个`;
    setPoolProgressBanner('success', `✓ 全部配额刷新完成（共 ${allAccounts.length} 个）`, allAccounts.length, allAccounts.length, detail);
    showToast(`刷新完成：${detail}`, "success");
  } catch (e) {
    setPoolProgressBanner('error', '✕ 批量刷新中断', 0, allAccounts.length, String(e));
    showToast("刷新失败: " + e, "error");
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove('loading'); }
    renderAccountPool();
  }
}

async function handleRefreshSingleQuota(accountId) {
  if (!window.pywebview || !window.pywebview.api) return;
  showToast("正在更新该账号配额...", "warning");
  refreshingAccountIds.add(accountId);
  renderAccountPool();

  try {
    const res = await window.pywebview.api.refresh_account_quota(accountId);
    showToast(res.message, res.success ? "success" : "error");
    if (res && res.success) {
      const data = await window.pywebview.api.get_account_pool();
      if (data && data.success) {
        appState.account_pool = data.data;
      } else if (data && data.accounts) {
        appState.account_pool = data;
      }
    }
  } catch (e) {
    showToast("刷新异常: " + e, "error");
  } finally {
    refreshingAccountIds.delete(accountId);
    renderAccountPool();
  }
}

async function handleSwitchAccount(accountId) {
  if (!window.pywebview || !window.pywebview.api) return;
  showToast("正在无感热切换账号...", "info");
  const res = await window.pywebview.api.switch_account(accountId, false);
  const activeEmail = res && res.data && Array.isArray(res.data.accounts)
    ? ((res.data.accounts.find(a => a.is_active) || {}).email || '')
    : '';
  showToast(res && res.success && activeEmail ? `切换账号成功：${activeEmail}` : (res.message || "切换完成"), res.success ? "success" : "error");
  if (res.success) {
    if (res.data) {
      appState.account_pool = res.data;
    } else {
      const data = await window.pywebview.api.get_account_pool();
      if (data && data.success) {
        appState.account_pool = data.data;
      } else if (data && data.accounts) {
        appState.account_pool = data;
      }
    }
    renderAccountPool();
  }
}

async function handleAutoSwitchNow() {
  if (!window.pywebview || !window.pywebview.api) return;
  showToast("正在自动切换至最优健康账号...", "info");
  const thresh = parseInt(getSelect('custom-auto-switch-threshold')) || 10;
  const res = await window.pywebview.api.auto_switch_account(thresh, true);
  showToast(res && res.success && res.switched_account ? `切换账号成功：${res.switched_account}` : (res.message || "切换完成"), res.success ? "success" : "warning");
  if (res.success && res.data) {
    appState.account_pool = res.data;
    renderAccountPool();
  }
}

async function handleDeleteAccount(accountId, email) {
  if (!confirm(`确定要从账号池中移除账号 ${email} 吗？`)) return;
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const res = await window.pywebview.api.delete_account(accountId);
    showToast((res && res.message) || "操作完成", (res && res.success) ? "success" : "error");
    if (res && res.success) {
      if (res.data && Array.isArray(res.data.accounts)) {
        appState.account_pool = res.data;
      } else {
        const data = await window.pywebview.api.get_account_pool();
        if (data && data.success && data.data && Array.isArray(data.data.accounts)) {
          appState.account_pool = data.data;
        } else if (data && Array.isArray(data.accounts)) {
          appState.account_pool = data;
        }
      }
      renderAccountPool();
    }
  } catch (e) {
    showToast("删除账号异常: " + e, "error");
  }
}

// -------------------------------------------------------------
// 账号状态与受限诊断详情模态框控制器
// -------------------------------------------------------------
let currentDiagnosingAccountId = null;

window.showAccountStatusModal = function(accountId) {
  const accounts = (appState.account_pool && appState.account_pool.accounts) || [];
  const acc = accounts.find(a => a.id === accountId);
  if (!acc) {
    showToast("未找到该账号信息", "warning");
    return;
  }
  currentDiagnosingAccountId = accountId;

  const modal = document.getElementById('modal-account-status-reason');
  if (!modal) return;

  const emailEl = document.getElementById('diag-account-email');
  const nameEl = document.getElementById('diag-account-name');
  const avatarEl = document.getElementById('diag-account-avatar');
  const tierEl = document.getElementById('diag-account-tier');
  const statusBadgeEl = document.getElementById('diag-status-badge');
  const statusDescEl = document.getElementById('diag-status-desc');
  const errorTextEl = document.getElementById('diag-error-text');
  const actionBoxEl = document.getElementById('diag-action-box');
  const actionLabelEl = document.getElementById('diag-action-label');
  const actionUrlEl = document.getElementById('diag-action-url-text');

  const q = acc.quota || {};
  const status = q.status || 'HEALTHY';
  const tier = q.tier_display || q.tier || 'Google AI Free';

  if (emailEl) emailEl.textContent = acc.email || '未知邮箱';
  if (nameEl) nameEl.textContent = acc.name || 'Antigravity 用户';
  if (tierEl) tierEl.textContent = formatTierShort(tier);

  if (avatarEl) {
    avatarEl.innerHTML = acc.avatar 
      ? `<img src="${acc.avatar}" alt="Avatar">`
      : (acc.email || "A").charAt(0).toUpperCase();
  }

  // 状态识别与精细原因分类
  let badgeHtml = '';
  let statusTitle = '';
  let statusSummary = '';
  let descToneCls = '';
  let actionUrl = '';
  let actionLabel = '';

  const rawErr = q.error ? String(q.error).trim() : '';
  const fInfo = (status === 'FORBIDDEN' && q.forbidden_info && typeof q.forbidden_info === 'object') ? q.forbidden_info : null;

  if (status === 'FORBIDDEN') {
    const rType = (fInfo && fInfo.reason_type) || '';
    if (rType === 'VALIDATION_REQUIRED') {
      badgeHtml = '<span class="status-tag status-tag-verify">需安全验证 (403)</span>';
      descToneCls = 'diag-warn';
    } else if (rType === 'TOS_VIOLATION') {
      badgeHtml = '<span class="status-tag status-tag-forbidden">反重力已封禁 (403)</span>';
      descToneCls = 'diag-danger';
    } else if (rType === 'REGION_RESTRICTED') {
      badgeHtml = '<span class="status-tag status-tag-forbidden">地区受限 (403)</span>';
      descToneCls = 'diag-warn';
    } else if (rType === 'WORKSPACE_RESTRICTED') {
      badgeHtml = '<span class="status-tag status-tag-forbidden">资格受限 (403)</span>';
      descToneCls = 'diag-warn';
    } else {
      badgeHtml = '<span class="status-tag status-tag-forbidden">受限 (403 Forbidden)</span>';
      descToneCls = 'diag-danger';
    }
    statusTitle = (fInfo && fInfo.title) || 'Google 官方接口拒绝访问 (403 Forbidden)';
    statusSummary = (fInfo && fInfo.summary) || 'Google 官方接口拒绝访问 (403 Forbidden)。该账号当前受安全风控或权限策略拦截。';
    actionUrl = (fInfo && fInfo.action_url) ? String(fInfo.action_url).trim() : '';
    actionLabel = (fInfo && fInfo.action_label) || '官方处理链接';
  } else if (status === 'EXPIRED') {
    badgeHtml = '<span class="status-tag status-tag-expired">授权失效 (401 Unauthorized)</span>';
    statusSummary = 'Google OAuth 登录凭据 (Refresh Token) 已过期或已被 Google 服务端撤销，请重新 OAuth 登录或更新 Token。';
  } else if (status === 'ERROR') {
    badgeHtml = '<span class="status-tag status-tag-error">同步异常 / 网络通信受阻</span>';
    statusSummary = '本地客户端与 Google 官方服务器通信失败，未成功获取最新额度，请检查代理节点状态。';
  } else if (status === 'EXHAUSTED') {
    badgeHtml = '<span class="status-tag status-tag-exhausted">配额耗尽 (429 Rate Limit)</span>';
    statusSummary = '该账号当前周期内的模型调用配额已用尽 (HTTP 429 Too Many Requests)，等待周期重置或切换备用账号即可。';
  } else if (status === 'LOW') {
    badgeHtml = '<span class="status-tag status-tag-low">配额紧张 (低于 40%)</span>';
    statusSummary = '当前账号可用配额偏低，建议开启自动热切换或准备备用账号。';
  } else {
    badgeHtml = '<span class="status-tag status-tag-healthy">正常健康 (Healthy)</span>';
    statusSummary = '账号授权与配额状态完全正常，随时可供反重力客户端调用。';
  }

  if (statusBadgeEl) statusBadgeEl.innerHTML = badgeHtml;
  if (statusDescEl) {
    statusDescEl.className = `account-diag-summary-text ${descToneCls}`.trim();
    if (statusTitle) {
      statusDescEl.innerHTML = `<div class="account-diag-summary-title">${escapeHtml(statusTitle)}</div><div class="account-diag-summary-body">${escapeHtml(statusSummary)}</div>`;
    } else {
      statusDescEl.textContent = statusSummary;
    }
  }
  if (actionBoxEl && actionLabelEl && actionUrlEl) {
    if (actionUrl) {
      actionLabelEl.textContent = actionLabel;
      actionUrlEl.textContent = actionUrl;
      actionBoxEl.style.display = 'block';
    } else {
      actionUrlEl.textContent = '';
      actionBoxEl.style.display = 'none';
    }
  }
  if (errorTextEl) {
    const codePrefix = (fInfo && fInfo.reason_code) ? `[${fInfo.reason_code}] ` : '';
    const detailTxt = rawErr || (status === 'FORBIDDEN' ? 'Google API 拒绝访问 (HTTP 403 Forbidden)：无访问权限或账号受限' : '无详细报错信息 (状态正常)');
    errorTextEl.textContent = codePrefix && !detailTxt.includes(codePrefix.trim()) ? `${codePrefix}${detailTxt}` : detailTxt;
  }

  modal.classList.add('active');
};

window.handleCopyDiagnosticActionUrl = function() {
  const urlEl = document.getElementById('diag-action-url-text');
  const txt = urlEl ? urlEl.textContent.trim() : '';
  if (!txt) return;
  navigator.clipboard.writeText(txt).then(() => {
    showToast("处理链接已复制到剪贴板", "success");
  }).catch(() => {
    showToast("复制失败，请手动选中上方链接复制", "error");
  });
};

window.handleCloseAccountStatusModal = function() {
  const modal = document.getElementById('modal-account-status-reason');
  if (modal) modal.classList.remove('active');
  currentDiagnosingAccountId = null;
};

window.handleCopyDiagnosticRawError = function() {
  const errorTextEl = document.getElementById('diag-error-text');
  const txt = errorTextEl ? errorTextEl.textContent : '';
  if (!txt) return;
  navigator.clipboard.writeText(txt).then(() => {
    showToast("接口报错已复制到剪贴板", "success");
  }).catch(() => {
    showToast("复制失败", "error");
  });
};

window.handleRecheckDiagnosingAccount = async function() {
  if (!currentDiagnosingAccountId) return;
  const accId = currentDiagnosingAccountId;
  showToast("正在重新检测该账号...", "info");
  await handleRefreshSingleQuota(accId);
  window.showAccountStatusModal(accId);
};

function resetAddAccountModal() {
  const tokenEl = document.getElementById('input-account-token');
  const nameEl = document.getElementById('input-account-name');
  const btnSubmit = document.getElementById('btn-submit-add-account');
  const btnCancel = document.getElementById('btn-cancel-modal');
  const btnClose = document.getElementById('btn-close-modal');
  const progressBox = document.getElementById('import-progress-box');
  const progressBar = document.getElementById('import-progress-bar');
  const progressStatus = document.getElementById('import-progress-status');
  const progressCount = document.getElementById('import-progress-count');
  const progressLog = document.getElementById('import-progress-log');

  if (tokenEl) {
    tokenEl.value = '';
    tokenEl.disabled = false;
  }
  if (nameEl) {
    nameEl.value = '';
    nameEl.disabled = false;
  }
  if (btnSubmit) {
    btnSubmit.disabled = false;
    btnSubmit.classList.remove('loading');
    btnSubmit.textContent = '验证并导入';
  }
  if (btnCancel) {
    btnCancel.disabled = false;
    btnCancel.textContent = '取消';
  }
  if (btnClose) btnClose.disabled = false;
  if (progressBox) progressBox.style.display = 'none';
  if (progressBar) {
    progressBar.style.width = '0%';
    progressBar.className = 'progress-fill';
  }
  if (progressStatus) progressStatus.innerHTML = '<span class="status-dot-pulse"></span> 正在校验中...';
  if (progressCount) progressCount.textContent = '0 / 0';
  if (progressLog) progressLog.innerHTML = '';
}

function parseImportItems(rawText) {
  const text = (rawText || '').trim();
  if (!text) return [];

  // 1. 优先尝试解析 JSON 格式
  if (text.startsWith('[') || text.startsWith('{')) {
    try {
      const parsed = JSON.parse(text);
      if (Array.isArray(parsed)) {
        return parsed.map(item => typeof item === 'string' ? item : JSON.stringify(item));
      }
      if (parsed && Array.isArray(parsed.accounts)) {
        return parsed.accounts.map(item => typeof item === 'string' ? item : JSON.stringify(item));
      }
      return [text];
    } catch (_) {}
  }

  // 2. 多行文本模式 (一行一条 Token)
  const lines = text.split(/\r?\n/).map(l => l.trim()).filter(Boolean);
  if (lines.length > 1) {
    return lines;
  }

  return [text];
}

async function handleAddAccountSubmit() {
  const tokenInput = (document.getElementById('input-account-token').value || '').trim();
  const customName = (document.getElementById('input-account-name').value || '').trim();

  if (!tokenInput) {
    showToast("请输入 refresh_token 或凭据 JSON", "warning");
    return;
  }

  const items = parseImportItems(tokenInput);
  if (!items.length) {
    showToast("未检测到有效账号数据", "warning");
    return;
  }

  const tokenEl = document.getElementById('input-account-token');
  const nameEl = document.getElementById('input-account-name');
  const btnSubmit = document.getElementById('btn-submit-add-account');
  const btnCancel = document.getElementById('btn-cancel-modal');
  const btnClose = document.getElementById('btn-close-modal');
  const progressBox = document.getElementById('import-progress-box');
  const progressBar = document.getElementById('import-progress-bar');
  const progressStatus = document.getElementById('import-progress-status');
  const progressCount = document.getElementById('import-progress-count');
  const progressLog = document.getElementById('import-progress-log');

  if (!window.pywebview || !window.pywebview.api) {
    showToast("当前环境不支持导入", "warning");
    return;
  }

  // 1. 立即锁定表单与按钮，给用户最强明确反馈
  if (tokenEl) tokenEl.disabled = true;
  if (nameEl) nameEl.disabled = true;
  if (btnCancel) btnCancel.disabled = true;
  if (btnClose) btnClose.disabled = true;
  if (btnSubmit) {
    btnSubmit.disabled = true;
    btnSubmit.classList.add('loading');
    btnSubmit.textContent = items.length > 1 ? '正在批量导入...' : '正在验证导入...';
  }

  // 2. 立即展开导入进度指示面板
  if (progressBox) progressBox.style.display = 'flex';
  if (progressLog) progressLog.innerHTML = '';

  const total = items.length;
  let successCount = 0;
  let failCount = 0;

  for (let i = 0; i < total; i++) {
    const item = items[i];
    const itemNum = i + 1;

    // 智能提取可读账号摘要
    let hint = `账号 #${itemNum}`;
    try {
      if (item.startsWith('{')) {
        const obj = JSON.parse(item);
        if (obj.email) hint = obj.email;
        else if (obj.name) hint = obj.name;
      }
    } catch (_) {}

    if (hint === `账号 #${itemNum}` && item.length > 20) {
      hint = item.slice(0, 10) + '...' + item.slice(-6);
    }

    // 实时更新当前正在处理的账号
    if (progressStatus) {
      progressStatus.innerHTML = `<span class="status-dot-pulse"></span> 正在导入 (${itemNum}/${total}): <strong>${escapeHtml(hint)}</strong>`;
    }
    if (progressCount) {
      progressCount.textContent = `${itemNum} / ${total}`;
    }
    if (progressBar) {
      const pct = Math.round(((itemNum - 0.5) / total) * 100);
      progressBar.style.width = `${pct}%`;
    }

    try {
      const itemCustomName = total === 1 ? (customName || null) : null;
      const res = await window.pywebview.api.add_account(item, itemCustomName);

      if (res && res.success) {
        successCount++;
        if (res.data) appState.account_pool = res.data;
        if (progressLog) {
          const logItem = document.createElement('div');
          logItem.className = 'import-log-item success';
          logItem.innerHTML = `<span style="color:#10b981; font-weight:600;">✓ [${itemNum}/${total}]</span> ${escapeHtml(res.message || hint + ' 导入成功')}`;
          progressLog.appendChild(logItem);
          progressLog.scrollTop = progressLog.scrollHeight;
        }
      } else {
        failCount++;
        if (progressLog) {
          const logItem = document.createElement('div');
          logItem.className = 'import-log-item error';
          logItem.innerHTML = `<span style="color:#ef4444; font-weight:600;">✕ [${itemNum}/${total}]</span> ${escapeHtml((res && res.message) || hint + ' 导入失败')}`;
          progressLog.appendChild(logItem);
          progressLog.scrollTop = progressLog.scrollHeight;
        }
      }
    } catch (e) {
      failCount++;
      if (progressLog) {
        const logItem = document.createElement('div');
        logItem.className = 'import-log-item error';
        logItem.innerHTML = `<span style="color:#ef4444; font-weight:600;">✕ [${itemNum}/${total}]</span> 网络异常: ${escapeHtml(String(e))}`;
        progressLog.appendChild(logItem);
        progressLog.scrollTop = progressLog.scrollHeight;
      }
    }

    if (progressBar) {
      const pct = Math.round((itemNum / total) * 100);
      progressBar.style.width = `${pct}%`;
    }

    if (total > 1 && i < total - 1) {
      await new Promise(r => setTimeout(r, 180));
    }
  }

  // 3. 刷新最新账号池
  try {
    const data = await window.pywebview.api.get_account_pool();
    if (data && data.success && data.data) {
      appState.account_pool = data.data;
    }
    renderAccountPool();
  } catch (_) {}

  if (progressBar) progressBar.style.width = '100%';
  if (progressCount) progressCount.textContent = `${total} / ${total}`;

  // 4. 完成结果展示
  if (failCount === 0) {
    if (progressStatus) {
      progressStatus.innerHTML = `<span style="color:#10b981; font-weight:600;">✓ 全部导入成功！共 ${successCount} 个账号</span>`;
    }
    showToast(`成功批量导入 ${successCount} 个账号！`, 'success');
    if (btnSubmit) {
      btnSubmit.classList.remove('loading');
      btnSubmit.textContent = '完成';
    }
    setTimeout(() => {
      document.getElementById('modal-add-account').classList.remove('active');
      resetAddAccountModal();
    }, 1200);
  } else {
    if (progressStatus) {
      progressStatus.innerHTML = `<span style="color:#f59e0b; font-weight:600;">导入完成：成功 ${successCount} 个，失败 ${failCount} 个</span>`;
    }
    showToast(`导入完成：成功 ${successCount} 个，失败 ${failCount} 个`, failCount === total ? 'error' : 'warning');
    if (btnSubmit) {
      btnSubmit.disabled = false;
      btnSubmit.classList.remove('loading');
      btnSubmit.textContent = '重新导入';
    }
    if (btnCancel) {
      btnCancel.disabled = false;
      btnCancel.textContent = '关闭';
    }
    if (btnClose) btnClose.disabled = false;
    if (tokenEl) tokenEl.disabled = false;
    if (nameEl) nameEl.disabled = false;
  }
}

async function handlePerfSaveAndRestart() {
  if (!window.pywebview || !window.pywebview.api) {
    showToast("当前环境不支持保存重启", "warning");
    return;
  }
  const btn = document.getElementById('btn-perf-save-restart');
  if (btn) btn.classList.add('loading');
  showToast("正在保存补丁配置并重启 Antigravity...", "warning");
  try {
    const cfg = gatherCurrentConfig(true);
    const res = await window.pywebview.api.save_and_restart(cfg);
    showToast(res.message, res.success ? "success" : "error");
    const data = await window.pywebview.api.get_initial_data();
    if (data && data.status) {
      appState.status = data.status;
      renderSystemStatus();
    }
  } catch (e) {
    showToast("保存重启异常: " + e, "error");
  } finally {
    if (btn) btn.classList.remove('loading');
  }
}

async function handlePerfRestore() {
  if (!confirm("确定要恢复 Antigravity 官方英文原版备份吗？\n这将撤销所有汉化与定制。")) return;
  if (!window.pywebview || !window.pywebview.api) return;

  const btn = document.getElementById('btn-perf-restore');
  if (btn) btn.classList.add('loading');
  showToast("正在还原官方原生英文备份...", "warning");
  try {
    const res = await window.pywebview.api.restore_english();
    showToast(res.message, res.success ? "success" : "error");
    const data = await window.pywebview.api.get_initial_data();
    if (data && data.status) {
      appState.status = data.status;
      renderSystemStatus();
    }
  } catch (e) {
    showToast("还原失败: " + e, "error");
  } finally {
    if (btn) btn.classList.remove('loading');
  }
}

function handleOpenInitModal() {
  const modal = document.getElementById('modal-confirm-init');
  if (modal) modal.classList.add('active');
}

function handleCloseInitModal() {
  const modal = document.getElementById('modal-confirm-init');
  if (modal) modal.classList.remove('active');
}

async function handleExecuteInit() {
  handleCloseInitModal();
  if (!window.pywebview || !window.pywebview.api) return;

  const btn = document.getElementById('btn-perf-init');
  if (btn) btn.classList.add('loading');
  showToast("正在彻底初始化 Antigravity 客户端...", "warning");
  try {
    const res = await window.pywebview.api.reset_antigravity_full();
    showToast(res.message, res.success ? "success" : "error");
    const data = await window.pywebview.api.get_initial_data();
    if (data) {
      appState.config = data.config;
      appState.status = data.status;
      renderConfigForm();
      renderSystemStatus();
    }
  } catch (e) {
    showToast("初始化异常: " + e, "error");
  } finally {
    if (btn) btn.classList.remove('loading');
  }
}

function handleSaveProxy() {
  triggerAutoSave(0);
  showToast("代理服务配置已即时保存生效", "success");
}

let currentExportFormat = 'cockpit';
let currentExportFiles = null;

async function handleImportCpaFiles(inputEl) {
  const files = Array.from((inputEl && inputEl.files) || []).filter(f => f && f.name && f.name.toLowerCase().endsWith('.json'));
  if (inputEl) inputEl.value = '';
  if (files.length === 0) {
    showToast("未在所选路径中找到 .json 账号文件", "warning");
    return;
  }

  const collected = [];
  let skipped = 0;
  for (const file of files) {
    try {
      const txt = await file.text();
      const parsed = JSON.parse(txt);
      if (Array.isArray(parsed)) {
        for (const item of parsed) {
          if (item && typeof item === 'object' && (item.refresh_token || item.access_token || (item.token && item.token.refresh_token))) {
            collected.push(item);
          }
        }
      } else if (parsed && typeof parsed === 'object') {
        if (Array.isArray(parsed.accounts)) {
          for (const item of parsed.accounts) {
            if (item && typeof item === 'object') collected.push(item);
          }
        } else if (parsed.refresh_token || parsed.access_token || (parsed.token && parsed.token.refresh_token)) {
          collected.push(parsed);
        } else {
          skipped++;
        }
      }
    } catch (e) {
      skipped++;
    }
  }

  if (collected.length === 0) {
    showToast("所选 JSON 文件中未包含有效的 CPA/凭据数据", "error");
    return;
  }

  const textarea = document.getElementById('input-account-token');
  if (textarea) {
    textarea.value = JSON.stringify(collected.length === 1 ? collected[0] : collected, null, 2);
  }
  showToast(`已读取 ${collected.length} 个 CPA 账号凭据${skipped ? `（跳过 ${skipped} 个无效文件）` : ''}，请点击「验证并导入」`, "success");
}

function _updateExportDownloadButtonLabel() {
  const dlBtn = document.getElementById('btn-download-export-json');
  if (!dlBtn) return;
  if (currentExportFormat === 'cpa') {
    const fileKeys = currentExportFiles ? Object.keys(currentExportFiles) : [];
    dlBtn.textContent = fileKeys.length === 1 ? '下载 CPA 文件 (.json)' : '下载 CPA 文件包 (.zip)';
  } else {
    dlBtn.textContent = '下载 JSON 文件';
  }
}

async function switchExportFormat(fmt) {
  currentExportFormat = fmt;
  const btnCockpit = document.getElementById('btn-export-fmt-cockpit');
  const btnCpa = document.getElementById('btn-export-fmt-cpa');
  const btnFull = document.getElementById('btn-export-fmt-full');
  if (btnCockpit) btnCockpit.className = fmt === 'cockpit' ? 'btn btn-xs btn-primary' : 'btn btn-xs btn-secondary';
  if (btnCpa) btnCpa.className = fmt === 'cpa' ? 'btn btn-xs btn-primary' : 'btn btn-xs btn-secondary';
  if (btnFull) btnFull.className = fmt === 'full' ? 'btn btn-xs btn-primary' : 'btn btn-xs btn-secondary';
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const res = await window.pywebview.api.export_accounts_data(fmt);
    if (res && res.success) {
      currentExportFiles = res.files || null;
      const textarea = document.getElementById('export-accounts-json');
      if (textarea) textarea.value = res.json_str || '';
      _updateExportDownloadButtonLabel();
      showToast(res.message, "success");
    }
  } catch (e) {
    console.error(e);
  }
}

async function handleExportAccounts() {
  if (!window.pywebview || !window.pywebview.api) {
    showToast("当前环境不支持导出", "warning");
    return;
  }
  try {
    const res = await window.pywebview.api.export_accounts_data(currentExportFormat);
    if (res && res.success) {
      currentExportFiles = res.files || null;
      const textarea = document.getElementById('export-accounts-json');
      if (textarea) textarea.value = res.json_str || '';
      _updateExportDownloadButtonLabel();
      const modal = document.getElementById('modal-export-accounts');
      if (modal) modal.classList.add('active');
      showToast(res.message, "success");
    } else {
      showToast(res ? res.message : "导出账号失败", "error");
    }
  } catch (e) {
    showToast("导出异常: " + e, "error");
  }
}

function handleCloseExportModal() {
  const modal = document.getElementById('modal-export-accounts');
  if (modal) modal.classList.remove('active');
}

function handleCopyExportJson() {
  const textarea = document.getElementById('export-accounts-json');
  if (!textarea || !textarea.value) {
    showToast("无账号数据可复制", "warning");
    return;
  }
  navigator.clipboard.writeText(textarea.value).then(() => {
    showToast("账号凭据 JSON 已成功复制到剪贴板！", "success");
  }).catch(() => {
    textarea.select();
    document.execCommand('copy');
    showToast("账号凭据已复制", "success");
  });
}

function handleDownloadExportJson() {
  const textarea = document.getElementById('export-accounts-json');
  const text = (textarea ? textarea.value : '').trim();
  if (!text) {
    showToast("无数据可导出", "warning");
    return;
  }
  try {
    if (currentExportFormat === 'cpa') {
      const fileKeys = currentExportFiles ? Object.keys(currentExportFiles) : [];
      if (fileKeys.length === 1) {
        const fname = fileKeys[0];
        const content = currentExportFiles[fname];
        const blob = new Blob([content], { type: "application/json;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
        showToast(`已下载 CPA 文件: ${fname}`, "success");
        return;
      }
      // 多账号时通过本地守护服务直接下载标准 CPA 结构压缩包 (每个账号一个 antigravity-<email>.json)
      const a = document.createElement("a");
      a.href = `${window.location.origin}/export/cpa.zip`;
      a.download = `antigravity_cpa_accounts_${new Date().toISOString().slice(0, 10)}.zip`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      showToast(`已下载 CPA 文件包 (${fileKeys.length} 个 antigravity-*.json)`, "success");
      return;
    }

    const blob = new Blob([text], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const filename = currentExportFormat === 'cockpit'
      ? `cockpit_accounts_${new Date().toISOString().slice(0, 10)}.json`
      : `antigravity_accounts_backup_${new Date().toISOString().slice(0, 10)}.json`;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast(`已下载 ${currentExportFormat === 'cockpit' ? 'Cockpit 格式' : '完整备份'} 文件`, "success");
  } catch (e) {
    showToast("下载文件失败: " + e, "error");
  }
}



async function handleCleanStorage() {
  if (!confirm("确定要执行磁盘安全深度清理吗？\n将清除冗余死缓存并紧凑数据库碎片，不影响任何代码与配置。")) return;
  if (!window.pywebview || !window.pywebview.api) return;

  showToast("正在深度整理磁盘碎片...", "warning");
  const res = await window.pywebview.api.clean_storage();
  showToast(res.message, res.success ? "success" : "error");
  if (res && res.data) {
    const d = res.data;
    const cacheEl = document.getElementById('storage-cache-val');
    const logsEl = document.getElementById('storage-logs-val');
    const totalEl = document.getElementById('storage-total-val');
    if (cacheEl) cacheEl.textContent = d.chromium_cache_str || "0 MB";
    if (logsEl) logsEl.textContent = d.aux_temp_str || d.brain_temp_str || "0 MB";
    if (totalEl) totalEl.textContent = d.cleanable_total_str || "0 MB";
  } else {
    loadStorageAnalysis();
  }
}

// -------------------------------------------------------------
// 通用 UI 辅助函数
// -------------------------------------------------------------

function showToast(msg, type = "success") {
  const container = document.getElementById('toast-container');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = `toast toast-${type}`;
  
  let icon = '✓';
  if (type === 'error') icon = '✕';
  if (type === 'warning') icon = '⚡';

  toast.innerHTML = `<span style="font-weight:700;">${icon}</span> <span>${msg}</span>`;
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateX(20px)';
    setTimeout(() => toast.remove(), 250);
  }, 2800);
}

function setCheckbox(id, val) {
  const el = document.getElementById(id);
  if (el) el.checked = Boolean(val);
}
function getCheckbox(id) {
  const el = document.getElementById(id);
  return el ? el.checked : false;
}

function setInput(id, val) {
  const el = document.getElementById(id);
  if (el) el.value = val !== undefined ? val : '';
}
function getInput(id) {
  const el = document.getElementById(id);
  return el ? el.value : '';
}

function setSelect(id, val) {
  const el = document.getElementById(id);
  if (el && val) el.value = val;
}
function getSelect(id) {
  const el = document.getElementById(id);
  return el ? el.value : '';
}

function renderMockData() {
  appState.status = {
    installed: true,
    install_dir: "C:\\Users\\User\\AppData\\Local\\Programs\\Antigravity",
    is_localized: true,
    lang: "zh-CN",
    daemon_running: true,
    daemon_pid: 14208,
    daemon_port: 49222,
    daemon_autostart: true,
    app_autostart: true,
    storage: { cleanable_total_str: "1.2 GB" }
  };
  appState.config = {
    customization: {
      language: "zh-CN",
      show_quota_badge: true,
      quota_refresh_interval: 60,
      quota_refresh_active_interval: 60,
      quota_refresh_idle_interval: 900,
      enable_gpu_acceleration: true,
      disable_background_throttling: true,
      expand_v8_memory: true,
      disable_telemetry: true,
      hide_ide_buttons: true,
      clean_sidebar_and_menu: true,
      proxy_enabled: true,
      proxy_host: "127.0.0.1",
      proxy_port: 10808,
      proxy_type: "socks5",
      proxy_url: "socks5://127.0.0.1:10808",
      disable_auto_update: true,
      enable_smooth_scrolling: true,
      compact_ui_mode: false,
      prune_guide_skills: true,
      auto_retry_on_error: true,
      max_retry_count: 3,
      notify_on_quota_exhausted: true,
      notify_on_max_retry_failed: true,
      start_maximized: true
    },
    channels: {
      telegram: { enabled: true, bot_token: "••••••••••••", chat_id: "••••••••", proxy: "http://127.0.0.1:10808" },
      feishu: { enabled: true, webhook_url: "https://open.feishu.cn/open-apis/bot/v2/hook/••••" },
      wecom: { enabled: false, webhook_url: "" }
    }
  };
  appState.prompt = {
    content: "# 系统全局规则 (AGENTS.md)\n\n你是一位资深架构师与全栈技术专家。在回答问题或执行代码变更时，请严格遵守以下工程规范：\n1. 优先使用类型安全的现代语法；\n2. 保持代码精炼，杜绝废话；\n3. 每一个关键变更均需附带验证用例。",
    templates: [
      { id: "t1", title: "🛡️ 网络安全与底层系统工程", content: "专注于底层协议、API Hooking、免杀逆向分析与安全仿真。" },
      { id: "t2", title: "💻 资深全栈工程师与架构专家", content: "注重设计模式、高可用架构、边界防护与类型安全。" },
      { id: "t3", title: "⚡ 极简极速代码助手", content: "杜绝废话和长篇客套，直接输出高精度代码与改动。" }
    ]
  };
  appState.account_pool = {
    total: 2,
    healthy: 2,
    low_or_exhausted: 0,
    accounts: [{
      id: "demo-1",
      email: "primary.workspace@gmail.com",
      name: "主工作区 (Primary)",
      is_active: true,
      last_refreshed_text: "刚刚",
      quota: {
        subscription_tier: "PRO",
        tier_display: "Google AI Pro",
        claude_5h_percent: 100,
        claude_weekly_percent: 94,
        gemini_5h_percent: 100,
        gemini_weekly_percent: 88,
        claude_5h_reset: "4小时 35分钟",
        claude_weekly_reset: "5天 18小时",
        gemini_5h_reset: "3小时 12分钟",
        gemini_weekly_reset: "6天 2小时",
        models: {
          "claude-3-5-sonnet": { displayName: "Claude 3.5 Sonnet", percent: 100, resetTime: "4h 35m" },
          "gemini-2.5-pro": { displayName: "Gemini 2.5 Pro", percent: 100, resetTime: "3h 12m" },
          "gemini-2.5-flash": { displayName: "Gemini 2.5 Flash", percent: 100, resetTime: "实时" }
        }
      }
    }, {
      id: "demo-2",
      email: "orbit.backup@gmail.com",
      name: "备用账号 (Backup Pool)",
      is_active: false,
      last_refreshed_text: "15分钟前",
      quota: {
        subscription_tier: "PRO",
        tier_display: "Google AI Pro",
        claude_5h_percent: 82,
        claude_weekly_percent: 75,
        gemini_5h_percent: 90,
        gemini_weekly_percent: 80,
        claude_5h_reset: "2小时 10分钟",
        claude_weekly_reset: "4天 10小时",
        gemini_5h_reset: "1小时 45分钟",
        gemini_weekly_reset: "5天 6小时"
      }
    }]
  };
  appState.usageStats = {
    days: 7,
    today: { turns: 4, input_tokens: 18500, new_input_tokens: 3200, cache_read_tokens: 15300, output_tokens: 2100, cache_hit_pct: 83, duration_sec: 95, input_str: "18.5K", new_input_str: "3.2K", cache_str: "15.3K", output_str: "2.1K", duration_str: "1m35s" },
    period: { turns: 16, input_tokens: 92000, new_input_tokens: 14000, cache_read_tokens: 78000, output_tokens: 11200, cache_hit_pct: 85, duration_sec: 420, input_str: "92.0K", new_input_str: "14.0K", cache_str: "78.0K", output_str: "11.2K", duration_str: "7m00s" },
    daily: [
      { date: "2026-12-01", label: "12-01", turns: 12, input_tokens: 73500, new_input_tokens: 10800, cache_read_tokens: 62700, output_tokens: 9100, cache_hit_pct: 85, input_str: "73.5K", new_input_str: "10.8K", cache_str: "62.7K", output_str: "9.1K" },
      { date: "2026-12-02", label: "12-02", turns: 4, input_tokens: 18500, new_input_tokens: 3200, cache_read_tokens: 15300, output_tokens: 2100, cache_hit_pct: 83, input_str: "18.5K", new_input_str: "3.2K", cache_str: "15.3K", output_str: "2.1K" }
    ],
    today_hourly: [
      { date: "2026-12-02 10:00", label: "10:00", turns: 2, input_tokens: 9200, new_input_tokens: 1600, cache_read_tokens: 7600, output_tokens: 1050, cache_hit_pct: 83, input_str: "9.2K", new_input_str: "1.6K", cache_str: "7.6K", output_str: "1.1K" },
      { date: "2026-12-02 11:00", label: "11:00", turns: 2, input_tokens: 9300, new_input_tokens: 1600, cache_read_tokens: 7700, output_tokens: 1050, cache_hit_pct: 83, input_str: "9.3K", new_input_str: "1.6K", cache_str: "7.7K", output_str: "1.1K" }
    ],
    models: [
      { model: "gemini-4-neon-high", turns: 12, input_tokens: 68000, new_input_tokens: 10000, cache_read_tokens: 58000, output_tokens: 8400, cache_hit_pct: 85, input_str: "68.0K", output_str: "8.4K", duration_str: "5m10s" },
      { model: "claude-3.7-sonnet", turns: 4, input_tokens: 24000, new_input_tokens: 4000, cache_read_tokens: 20000, output_tokens: 2800, cache_hit_pct: 83, input_str: "24.0K", output_str: "2.8K", duration_str: "1m50s" }
    ],
    today_models: [
      { model: "gemini-4-neon-high", turns: 4, input_tokens: 18500, new_input_tokens: 3200, cache_read_tokens: 15300, output_tokens: 2100, cache_hit_pct: 83, input_str: "18.5K", output_str: "2.1K", duration_str: "1m35s" }
    ]
  };
  renderAll();
  renderUsageDashboard();
}

// =========================================================================
// 第三方模型 API（独立开发引擎）管理逻辑
// =========================================================================
let customProvidersState = [];

async function loadCustomApiProviders() {
  if (!window.pywebview || !window.pywebview.api || typeof window.pywebview.api.get_custom_api_providers !== 'function') {
    return;
  }
  try {
    const res = await window.pywebview.api.get_custom_api_providers();
    if (res && res.success) {
      customProvidersState = Array.isArray(res.providers) ? res.providers.map(p => ({ ...p, api_key: '' })) : [];
      const sel = document.getElementById('custom-agent-approval-mode');
      if (sel && res.command_approval_mode) {
        sel.value = res.command_approval_mode === 'auto' ? 'auto' : 'ask';
      }
      const selThink = document.getElementById('custom-agent-thinking-effort');
      if (selThink && res.thinking_effort) {
        selThink.value = res.thinking_effort;
      }
      renderCustomApiProviders();
    }
  } catch (err) {
    console.error('加载第三方 API 配置失败:', err);
  }
}

function handleAddCustomProvider() {
  customProvidersState = collectCustomProvidersFromDom();
  customProvidersState.push({
    id: 'prov_' + Math.random().toString(36).slice(2, 10),
    name: '',
    protocol: 'openai',
    base_url: '',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    models: [],
    enabled: true,
    proxy: ''
  });
  renderCustomApiProviders();
}

function collectCustomProvidersFromDom() {
  const listEl = document.getElementById('custom-api-providers-list');
  if (!listEl) return customProvidersState;
  const cards = listEl.querySelectorAll('.custom-provider-item');
  const out = [];
  cards.forEach((card, idx) => {
    const base = customProvidersState[idx] || {};
    const name = (card.querySelector('.cp-name')?.value || '').trim();
    const protocol = (card.querySelector('.cp-protocol')?.value || 'openai').trim();
    const base_url = (card.querySelector('.cp-url')?.value || '').trim();
    const api_key_in = (card.querySelector('.cp-key')?.value || '').trim();
    const modelsRaw = (card.querySelector('.cp-models')?.value || '').trim();
    const proxy = (card.querySelector('.cp-proxy')?.value || '').trim();
    const enabled = Boolean(card.querySelector('.cp-enabled')?.checked);
    const models = modelsRaw.split(/[\r\n,;]+/).map(s => s.trim()).filter(Boolean);
    out.push({
      id: base.id || ('prov_' + Math.random().toString(36).slice(2, 10)),
      name: name || '第三方 API',
      protocol: protocol === 'anthropic' ? 'anthropic' : 'openai',
      base_url,
      api_key: api_key_in || (base.has_api_key ? '__KEEP__' : ''),
      has_api_key: Boolean(api_key_in || base.has_api_key),
      api_key_masked: base.api_key_masked || '',
      models,
      enabled,
      proxy
    });
  });
  return out;
}

function renderCustomApiProviders() {
  const listEl = document.getElementById('custom-api-providers-list');
  if (!listEl) return;
  if (!customProvidersState.length) {
    listEl.innerHTML = '<div style="font-size: 12.5px; color: var(--text-muted); padding: 12px; text-align: center; border: 1px dashed var(--border-color); border-radius: 8px;">暂未配置第三方 API 服务商，点击右上角「+ 添加服务商」开始接入（支持 OpenAI 兼容 / Anthropic 原生协议）</div>';
    return;
  }

  const esc = (s) => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  listEl.innerHTML = customProvidersState.map((p, idx) => {
    const modelsText = Array.isArray(p.models) ? p.models.join(', ') : String(p.models || '');
    const keyPlaceholder = p.has_api_key
      ? `已保存 (${p.api_key_masked || '***'})，留空保持不变`
      : (p.protocol === 'anthropic' ? 'sk-ant-...' : 'sk-...');
    return `
      <div class="custom-provider-item" data-idx="${idx}" style="border: 1px solid var(--border-color); border-radius: 10px; padding: 12px; background: var(--bg-card, transparent); display: flex; flex-direction: column; gap: 8px;">
        <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;">
          <div style="display: flex; align-items: center; gap: 8px; flex: 1; min-width: 220px;">
            <label class="switch" style="transform: scale(0.88);">
              <input type="checkbox" class="cp-enabled" ${p.enabled !== false ? 'checked' : ''}>
              <span class="slider"></span>
            </label>
            <input type="text" class="input-clean cp-name" value="${esc(p.name)}" placeholder="服务商名称 (如 DeepSeek / Claude)" style="max-width: 170px;">
            <select class="select-clean cp-protocol" style="max-width: 175px;">
              <option value="openai" ${p.protocol !== 'anthropic' ? 'selected' : ''}>OpenAI 兼容协议</option>
              <option value="anthropic" ${p.protocol === 'anthropic' ? 'selected' : ''}>Anthropic 原生协议</option>
            </select>
          </div>
          <div style="display: flex; gap: 6px; flex-wrap: wrap;">
            <button type="button" class="btn btn-secondary btn-sm cp-btn-fetch">获取模型</button>
            <button type="button" class="btn btn-secondary btn-sm cp-btn-test">测试连接</button>
            <button type="button" class="btn btn-secondary btn-sm cp-btn-del" style="color: #dc2626;">删除</button>
          </div>
        </div>
        <div class="form-grid-2">
          <input type="text" class="input-clean cp-url" value="${esc(p.base_url)}" placeholder="Base URL (例如: https://api.deepseek.com/v1)">
          <div style="display: flex; gap: 6px; align-items: center;">
            <input type="password" class="input-clean cp-key" value="${esc(p.api_key && p.api_key !== '__KEEP__' ? p.api_key : '')}" placeholder="${esc(keyPlaceholder)}" autocomplete="new-password" style="flex: 1;">
            <button type="button" class="btn btn-secondary btn-sm cp-btn-eye" style="padding: 4px 8px; flex-shrink: 0;" title="显示或隐藏 API Key">显示</button>
          </div>
        </div>
        <div class="form-grid-2">
          <input type="text" class="input-clean cp-models" value="${esc(modelsText)}" placeholder="模型列表，逗号分隔（也可点上方「获取模型」自动拉取勾选）">
          <input type="text" class="input-clean cp-proxy" value="${esc(p.proxy)}" placeholder="专属代理 (可选，如 http://127.0.0.1:10808，本机地址自动直连)">
        </div>
        <div class="cp-fetched-picker" style="display: none; border-top: 1px dashed var(--border-color); padding-top: 8px; margin-top: 2px;"></div>
      </div>
    `;
  }).join('');

  listEl.querySelectorAll('.custom-provider-item').forEach((card, idx) => {
    const btnFetch = card.querySelector('.cp-btn-fetch');
    const btnDel = card.querySelector('.cp-btn-del');
    const btnTest = card.querySelector('.cp-btn-test');
    const pickerEl = card.querySelector('.cp-fetched-picker');
    const modelsInput = card.querySelector('.cp-models');

    const parseCurrentModels = () =>
      (modelsInput?.value || '').split(/[\r\n,;]+/).map(s => s.trim()).filter(Boolean);

    const renderFetchedPicker = (fetchedModels, filterText = '') => {
      if (!pickerEl) return;
      const q = String(filterText || '').trim().toLowerCase();
      const selectedSet = new Set(parseCurrentModels());
      const filtered = q ? fetchedModels.filter(m => m.toLowerCase().includes(q)) : fetchedModels;
      pickerEl.style.display = 'block';
      pickerEl.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
          <input type="text" class="input-clean cp-picker-search" value="${esc(filterText)}" placeholder="搜索已获取的模型 (共 ${fetchedModels.length} 个，已选 ${selectedSet.size} 个)..." style="flex:1;min-width:180px;padding:4px 8px;font-size:12px;">
          <div style="display:flex;gap:6px;">
            <button type="button" class="btn btn-secondary btn-sm cp-pick-all">全选筛选</button>
            <button type="button" class="btn btn-secondary btn-sm cp-pick-clear">清空</button>
            <button type="button" class="btn btn-secondary btn-sm cp-pick-close">收起</button>
          </div>
        </div>
        <div class="cp-picker-grid" style="display:flex;flex-wrap:wrap;gap:6px;max-height:170px;overflow-y:auto;padding:2px 0;">
          ${filtered.slice(0, 150).map(m => {
            const active = selectedSet.has(m);
            return `<button type="button" class="cp-model-chip" data-mid="${esc(m)}" style="font-size:11.5px;padding:3px 9px;border-radius:999px;cursor:pointer;border:1px solid ${active ? '#10b981' : 'var(--border-color)'};background:${active ? 'rgba(16,185,129,0.14)' : 'transparent'};color:${active ? '#059669' : 'var(--text-secondary)'};">${active ? '✓ ' : '+ '}${esc(m)}</button>`;
          }).join('')}
          ${filtered.length > 150 ? `<div style="width:100%;font-size:11px;color:var(--text-muted);">仅展示前 150 个结果，请输入关键词缩小筛选范围</div>` : ''}
        </div>
      `;
      const searchIn = pickerEl.querySelector('.cp-picker-search');
      if (searchIn) {
        searchIn.focus();
        searchIn.setSelectionRange(searchIn.value.length, searchIn.value.length);
        searchIn.addEventListener('input', () => renderFetchedPicker(fetchedModels, searchIn.value));
      }
      pickerEl.querySelectorAll('.cp-model-chip').forEach(chip => {
        chip.addEventListener('click', () => {
          const mid = chip.getAttribute('data-mid');
          const cur = parseCurrentModels();
          const pos = cur.indexOf(mid);
          if (pos >= 0) cur.splice(pos, 1);
          else cur.push(mid);
          if (modelsInput) modelsInput.value = cur.join(', ');
          renderFetchedPicker(fetchedModels, searchIn ? searchIn.value : '');
        });
      });
      pickerEl.querySelector('.cp-pick-all')?.addEventListener('click', () => {
        const cur = new Set(parseCurrentModels());
        filtered.slice(0, 50).forEach(m => cur.add(m));
        if (modelsInput) modelsInput.value = Array.from(cur).join(', ');
        renderFetchedPicker(fetchedModels, searchIn ? searchIn.value : '');
      });
      pickerEl.querySelector('.cp-pick-clear')?.addEventListener('click', () => {
        if (modelsInput) modelsInput.value = '';
        renderFetchedPicker(fetchedModels, searchIn ? searchIn.value : '');
      });
      pickerEl.querySelector('.cp-pick-close')?.addEventListener('click', () => {
        pickerEl.style.display = 'none';
      });
    };

    if (btnFetch) {
      btnFetch.addEventListener('click', async () => {
        if (!window.pywebview?.api?.fetch_custom_api_models) return;
        const snapshot = collectCustomProvidersFromDom();
        customProvidersState = snapshot;
        const item = snapshot[idx];
        if (!item) return;
        const origTxt = btnFetch.textContent;
        btnFetch.disabled = true;
        btnFetch.textContent = '拉取中...';
        try {
          const res = await window.pywebview.api.fetch_custom_api_models(item);
          if (res && res.success && Array.isArray(res.models) && res.models.length) {
            showToast(res.message || `已获取 ${res.models.length} 个模型`, 'success');
            renderFetchedPicker(res.models, '');
          } else {
            showToast((res && res.message) || '未能获取到模型列表', 'error');
          }
        } catch (err) {
          showToast('获取模型列表异常: ' + err, 'error');
        } finally {
          btnFetch.disabled = false;
          btnFetch.textContent = origTxt;
        }
      });
    }
    const btnEye = card.querySelector('.cp-btn-eye');
    const keyInput = card.querySelector('.cp-key');
    if (btnEye && keyInput) {
      btnEye.addEventListener('click', () => {
        const show = keyInput.type === 'password';
        keyInput.type = show ? 'text' : 'password';
        btnEye.textContent = show ? '隐藏' : '显示';
      });
    }
    if (btnDel) {
      btnDel.addEventListener('click', () => {
        const provName = (card.querySelector('.cp-name')?.value || '').trim() || '该第三方服务商';
        if (!confirm(`确定删除服务商「${provName}」吗？（删除后需点击右上角「保存配置」生效）`)) return;
        customProvidersState = collectCustomProvidersFromDom();
        customProvidersState.splice(idx, 1);
        renderCustomApiProviders();
      });
    }
    if (btnTest) {
      btnTest.addEventListener('click', async () => {
        const snapshot = collectCustomProvidersFromDom();
        customProvidersState = snapshot;
        const item = snapshot[idx];
        if (!item) return;
        const origTxt = btnTest.textContent;
        btnTest.disabled = true;
        btnTest.textContent = '测试中...';
        try {
          const res = await window.pywebview.api.test_custom_api_provider(item);
          if (res && res.success) {
            showToast(res.message || '连接测试成功', 'success');
          } else {
            showToast((res && res.message) || '连接测试失败', 'error');
          }
        } catch (err) {
          showToast('测试请求异常: ' + err, 'error');
        } finally {
          btnTest.disabled = false;
          btnTest.textContent = origTxt;
        }
      });
    }
  });
}

async function handleSaveCustomProviders() {
  if (!window.pywebview || !window.pywebview.api || typeof window.pywebview.api.save_custom_api_providers !== 'function') {
    return;
  }
  const list = collectCustomProvidersFromDom();
  const mode = (document.getElementById('custom-agent-approval-mode')?.value || 'ask') === 'auto' ? 'auto' : 'ask';
  const effort = document.getElementById('custom-agent-thinking-effort')?.value || 'auto';
  try {
    const res = await window.pywebview.api.save_custom_api_providers(list, mode, effort);
    if (res && res.success) {
      customProvidersState = Array.isArray(res.providers) ? res.providers.map(p => ({ ...p, api_key: '' })) : [];
      renderCustomApiProviders();
      showToast(res.message || '已保存第三方模型 API 配置', 'success');
    } else {
      showToast((res && res.message) || '保存失败', 'error');
    }
  } catch (err) {
    showToast('保存第三方 API 配置异常: ' + err, 'error');
  }
}
