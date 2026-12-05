(() => {
  const READ_KEY = 'orbit_remote_read_mtimes_v1';
  const COLLAPSED_KEY = 'orbit_remote_collapsed_projects_v1';
  const MODEL_KEY = 'orbit_remote_model_v1';
  const THEME_KEY = 'orbit_remote_theme';
  const DRAFT_KEY = 'orbit_remote_drafts_v1';
  let readMtimes = {};
  let draftsMap = {};
  let initialCollapsed = [];
  let savedModelId = '';
  try { readMtimes = JSON.parse(localStorage.getItem(READ_KEY) || '{}') || {}; } catch (_) {}
  try { draftsMap = JSON.parse(localStorage.getItem(DRAFT_KEY) || '{}') || {}; } catch (_) {}
  try { savedModelId = String(localStorage.getItem(MODEL_KEY) || '').trim(); } catch (_) {}
  try {
    const parsedCol = JSON.parse(localStorage.getItem(COLLAPSED_KEY) || '[]');
    if (Array.isArray(parsedCol)) initialCollapsed = parsedCol.map(x => String(x || '').trim()).filter(Boolean);
  } catch (_) {}

  const state = {
    conversations: [],
    archivedConversations: [],
    archivedExpanded: false,
    archivedLoading: false,
    archivedLoaded: false,
    projects: [],
    models: [],
    customModels: [],
    customApprovalMode: 'ask',
    customThinkingEffort: (function () { try { return localStorage.getItem('orbit_custom_thinking_v1') || 'auto'; } catch (_) { return 'auto'; } })(),
    promptTemplates: [],
    slashFiltered: [],
    slashActiveIdx: 0,
    poolAccounts: [],
    selectedSwitchAccountId: '',
    selectedModel: savedModelId,
    selectedModelLabel: '',
    selectedProjectId: '',
    selectedProjectName: '默认项目',
    pendingAttachments: [],
    pendingPrompt: null,
    contextConvId: '',
    collapsedProjects: new Set(initialCollapsed),
    lastToggleProjTs: {},
    readBaselineSeeded: false,
    convSearchQuery: '',
    isNewChatMode: false,
    activeConvId: '',
    activeConvTitle: '',
    maxStep: -1,
    earliestStep: null,
    hasMore: false,
    isRunning: false,
    runningStatusText: '思考中...',
    taskProgress: null,
    progressCollapsed: false,
    progressTickTimer: null,
    loadedMessages: [],
    queuedMessages: [],
    artifactCount: 0,
    artifactsList: [],
    activeArtifact: null,
    finishedUnseenTitle: false,
    notifAsked: false,
    unseenScrollCount: 0,
    isAppVisible: false,
    isAgOffline: false,
    netFailCount: 0,
    isOffline: false,
    pollConvTimer: null,
    pollMsgTimer: null,
    pollOverviewTimer: null,
    agOfflineTimer: null,
    deferredPwaPrompt: null,
    lanChecked: false,
  };

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function saveReadMtimes() {
    try { localStorage.setItem(READ_KEY, JSON.stringify(readMtimes)); } catch (_) {}
  }

  function saveCollapsedProjects() {
    try { localStorage.setItem(COLLAPSED_KEY, JSON.stringify(Array.from(state.collapsedProjects))); } catch (_) {}
  }

  function syncRemoteUiState(payload) {
    if (!payload || typeof payload !== 'object') return;
    api('/api/remote/ui_state', {
      method: 'POST',
      body: JSON.stringify(payload),
    }).catch(() => {});
  }

  function markConvRead(convId, mtime, syncRemote = true) {
    if (!convId) return;
    const prev = Number(readMtimes[convId] || 0);
    const numMt = Number(mtime || 0);
    const val = Math.max(prev, numMt > 0 ? numMt : Math.floor(Date.now() / 1000));
    if (val > prev) {
      readMtimes[convId] = val;
      saveReadMtimes();
      if (syncRemote) {
        syncRemoteUiState({ action: 'mark_read', conv_id: convId, mtime: val });
      }
    }
  }

  function formatRelTime(mtimeSec, updatedIso) {
    let ts = Number(mtimeSec || 0);
    if (!ts && updatedIso) {
      const parsed = Date.parse(updatedIso);
      if (!isNaN(parsed)) ts = Math.floor(parsed / 1000);
    }
    if (!ts) return '';
    const diff = Math.max(0, Math.floor(Date.now() / 1000) - ts);
    if (diff < 60) return '刚刚';
    if (diff < 3600) return `${Math.floor(diff / 60)}m`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
    if (diff < 86400 * 30) return `${Math.floor(diff / 86400)}d`;
    return `${Math.floor(diff / (86400 * 30))}mo`;
  }

  function renderMarkdown(raw) {
    const text = String(raw || '').trim();
    if (!text) return '';
    const codeBlocks = [];
    let safe = esc(text);
    safe = safe.replace(/```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = codeBlocks.length;
      const cleanCode = code.replace(/\n$/, '');
      const langLabel = lang || 'code';
      codeBlocks.push(
        `<pre><div class="code-block-head"><span>${langLabel}</span><button type="button" class="code-copy-btn" data-copy-code="1">复制</button></div><code>${cleanCode}</code></pre>`
      );
      return `@@CODEBLOCK_${idx}@@`;
    });

    const formatInline = (s) => s
      .replace(/!\[([^\]]*)\]\((\/api\/remote\/brain_asset\?[^)\s]+)\)/g, (_, alt, url) => `<figure class="md-img-wrap"><img class="md-inline-img" src="${url}" alt="${alt || '图片'}" loading="lazy"></figure>`)
      .replace(/`([^`\n]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/(^|[\s(>])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');

    const lines = safe.split('\n');
    const out = [];
    let inUl = false;
    let inQuote = false;
    const closeOpenBlocks = () => {
      if (inUl) { out.push('</ul>'); inUl = false; }
      if (inQuote) { out.push('</blockquote>'); inQuote = false; }
    };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (/^@@CODEBLOCK_(\d+)@@$/.test(trimmed)) {
        closeOpenBlocks();
        const idx = parseInt(trimmed.match(/^@@CODEBLOCK_(\d+)@@$/)[1], 10);
        out.push(codeBlocks[idx] || '');
        i++;
        continue;
      }

      // 分隔线 --- / *** / ___
      if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        closeOpenBlocks();
        out.push('<hr class="md-hr">');
        i++;
        continue;
      }

      // 引用块 > ...（esc() 已将 > 转义为 &gt;）
      if (/^&gt;\s?/.test(trimmed)) {
        if (inUl) { out.push('</ul>'); inUl = false; }
        if (!inQuote) { out.push('<blockquote class="md-quote">'); inQuote = true; }
        const qBody = trimmed.replace(/^&gt;\s?/, '');
        if (qBody) out.push(`<p>${formatInline(qBody)}</p>`);
        i++;
        continue;
      } else if (inQuote) {
        out.push('</blockquote>');
        inQuote = false;
      }

      // Markdown 表格识别（包裹横向滚动容器以适配移动端）
      if (trimmed.includes('|') && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1].trim())) {
        closeOpenBlocks();
        const parseRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => formatInline(c.trim()));
        const headers = parseRow(trimmed);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim() !== '') {
          bodyRows.push(parseRow(lines[i]));
          i++;
        }
        const thead = `<thead><tr>${headers.map(h => `<th>${h}</th>`).join('')}</tr></thead>`;
        const tbody = `<tbody>${bodyRows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody>`;
        out.push(`<div class="md-table-wrap"><table>${thead}${tbody}</table></div>`);
        continue;
      }

      if (/^#{1,4}\s+/.test(trimmed)) {
        closeOpenBlocks();
        out.push(`<h3>${formatInline(trimmed.replace(/^#{1,4}\s+/, ''))}</h3>`);
        i++;
        continue;
      }
      // 任务清单 - [x] / - [ ]
      const taskMatch = trimmed.match(/^[-*•]\s+\[([ xX])\]\s+(.+)$/);
      if (taskMatch) {
        if (!inUl) { out.push('<ul>'); inUl = true; }
        const checked = taskMatch[1].toLowerCase() === 'x';
        out.push(`<li class="md-task ${checked ? 'done' : 'todo'}"><span class="md-task-box">${checked ? '✓' : ''}</span><span>${formatInline(taskMatch[2])}</span></li>`);
        i++;
        continue;
      }
      if (/^[-*•]\s+/.test(trimmed)) {
        if (!inUl) { out.push('<ul>'); inUl = true; }
        out.push(`<li>${formatInline(trimmed.replace(/^[-*•]\s+/, ''))}</li>`);
        i++;
        continue;
      }
      if (inUl) { out.push('</ul>'); inUl = false; }
      if (trimmed) out.push(`<p>${formatInline(line)}</p>`);
      i++;
    }
    closeOpenBlocks();
    return out.join('').replace(/@@CODEBLOCK_(\d+)@@/g, (_, idx) => codeBlocks[parseInt(idx, 10)] || '');
  }

  function copyPlainText(txt, onDone) {
    if (!txt) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(onDone).catch(() => {
        const ta = document.createElement('textarea');
        ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        try { document.execCommand('copy'); } catch (_) {}
        document.body.removeChild(ta);
        onDone();
      });
    } else {
      const ta = document.createElement('textarea');
      ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); } catch (_) {}
      document.body.removeChild(ta);
      onDone();
    }
  }

  function bindCodeCopyButtons(container) {
    if (!container) return;
    container.querySelectorAll('.code-copy-btn').forEach(btn => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', () => {
        const pre = btn.closest('pre');
        const codeEl = pre ? pre.querySelector('code') : null;
        const txt = codeEl ? codeEl.textContent : '';
        copyPlainText(txt, () => {
          btn.textContent = '已复制';
          setTimeout(() => { btn.textContent = '复制'; }, 1600);
        });
      });
    });
  }

  function getDraftKey() {
    return (state.isNewChatMode || !state.activeConvId) ? '__new__' : state.activeConvId;
  }

  function saveDraft(text) {
    const k = getDraftKey();
    const val = String(text || '');
    if (val) draftsMap[k] = val;
    else delete draftsMap[k];
    try { localStorage.setItem(DRAFT_KEY, JSON.stringify(draftsMap)); } catch (_) {}
  }

  function restoreDraftForActive() {
    const input = $('composer-input');
    if (!input) return;
    const saved = draftsMap[getDraftKey()] || '';
    input.value = saved;
    autoResizeComposer();
  }

  function toast(msg, type = 'ok') {
    const box = $('toast-box');
    if (!box) return;
    const el = document.createElement('div');
    el.className = `toast-item ${type}`;
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3000);
  }

  function setOfflineState(offline, msg) {
    state.isOffline = Boolean(offline);
    const bar = $('offline-banner');
    const txt = $('offline-banner-text');
    if (txt && msg) txt.textContent = msg;
    if (bar) bar.style.display = state.isOffline ? 'flex' : 'none';
  }

  async function api(url, opts = {}) {
    let resp;
    try {
      resp = await fetch(url, {
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
        ...opts,
      });
    } catch (err) {
      state.netFailCount += 1;
      if (state.isAppVisible && (state.netFailCount >= 2 || navigator.onLine === false)) {
        setOfflineState(true, navigator.onLine === false ? '当前网络已离线，恢复连接后将自动同步...' : '与本机 Orbit 服务连接中断，正在自动重连...');
      }
      throw err;
    }
    if (resp.status === 401) {
      showLogin('会话已过期，请重新输入访问密码');
      throw new Error('Unauthorized');
    }
    if (state.netFailCount > 0 || state.isOffline) {
      state.netFailCount = 0;
      setOfflineState(false);
    }
    return resp.json();
  }

  function clearTimers() {
    if (state.pollConvTimer) clearInterval(state.pollConvTimer);
    if (state.pollMsgTimer) clearInterval(state.pollMsgTimer);
    if (state.pollOverviewTimer) clearInterval(state.pollOverviewTimer);
    if (state.progressTickTimer) clearInterval(state.progressTickTimer);
    state.pollConvTimer = state.pollMsgTimer = state.pollOverviewTimer = state.progressTickTimer = null;
  }

  function clearAgOfflineTimer() {
    if (state.agOfflineTimer) {
      clearInterval(state.agOfflineTimer);
      state.agOfflineTimer = null;
    }
  }

  function startTimers() {
    clearTimers();
    if (!state.isAppVisible || document.hidden) return;
    state.pollMsgTimer = setInterval(() => {
      if (!document.hidden && !state.isNewChatMode && state.activeConvId) {
        fetchMessages(state.activeConvId, 'incremental');
      }
    }, 2200);
    state.pollConvTimer = setInterval(() => {
      if (!document.hidden) refreshConversations(false);
    }, 5000);
    state.pollOverviewTimer = setInterval(() => {
      if (!document.hidden) refreshOverview();
    }, 8000);
    state.progressTickTimer = setInterval(() => {
      if (!document.hidden && state.isRunning && state.taskProgress) {
        tickTaskProgressClock();
      }
    }, 1000);
  }

  function refreshAllActive() {
    if (!state.isAppVisible) return;
    refreshOverview();
    refreshConversations(false);
    if (!state.isNewChatMode && state.activeConvId) {
      fetchMessages(state.activeConvId, 'incremental');
    }
  }

  function showAgOffline(subMsg, isAuthenticated = false) {
    state.isAppVisible = false;
    state.isAgOffline = true;
    clearTimers();
    setOfflineState(false);
    state.readBaselineSeeded = false;
    $('app-view').style.display = 'none';
    $('login-view').style.display = 'none';
    const offView = $('offline-ag-view');
    if (offView) offView.style.display = 'flex';
    const sub = $('ag-offline-subtitle');
    if (sub) {
      sub.textContent = subMsg || '当前电脑上的 Antigravity 客户端未运行，请先在本机启动反重力后再访问远程控制台。';
    }
    const launchBtn = $('btn-launch-ag');
    const recheckBtn = $('btn-recheck-ag');
    if (launchBtn) {
      launchBtn.style.display = isAuthenticated ? 'block' : 'none';
    }
    if (recheckBtn) {
      recheckBtn.className = isAuthenticated ? 'btn-secondary btn-block' : 'btn-primary btn-block';
    }
    document.title = '反重力未启动 · Antigravity Orbit';
    if (!state.agOfflineTimer) {
      state.agOfflineTimer = setInterval(() => {
        if (!document.hidden && state.isAgOffline) {
          checkAuth();
        }
      }, 4000);
    }
  }

  function showLogin(subMsg) {
    state.isAppVisible = false;
    state.isAgOffline = false;
    clearTimers();
    clearAgOfflineTimer();
    setOfflineState(false);
    state.readBaselineSeeded = false;
    const offView = $('offline-ag-view');
    if (offView) offView.style.display = 'none';
    $('app-view').style.display = 'none';
    $('login-view').style.display = 'flex';
    if (subMsg) $('login-subtitle').textContent = subMsg;
    document.title = 'Antigravity Orbit';
    $('login-password').focus();
  }

  function showApp() {
    state.isAppVisible = true;
    state.isAgOffline = false;
    clearAgOfflineTimer();
    const offView = $('offline-ag-view');
    if (offView) offView.style.display = 'none';
    $('login-view').style.display = 'none';
    $('app-view').style.display = 'flex';
    refreshOverview();
    loadModels();
    loadProjects();
    loadPromptTemplates();
    refreshConversations(true);
    startTimers();
  }

  function closeDrawer() {
    $('sidebar').classList.remove('open');
    $('drawer-backdrop').classList.remove('open');
  }

  function closeAllDropdowns() {
    document.querySelectorAll('.custom-dropdown.open').forEach(d => {
      d.classList.remove('open');
      const btn = d.querySelector('.dropdown-trigger');
      if (btn) btn.setAttribute('aria-expanded', 'false');
    });
  }

  function syncComposerButtons(isRunning) {
    const btnSend = $('btn-send');
    const btnStop = $('btn-stop');
    const input = $('composer-input');
    const showStop = !state.isNewChatMode && isRunning;
    if (btnStop) btnStop.style.display = showStop ? 'inline-flex' : 'none';
    if (btnSend) {
      btnSend.style.display = 'inline-flex';
      btnSend.title = showStop ? '任务进行中：点击加入排队队列' : '发送';
      btnSend.setAttribute('aria-label', showStop ? '加入排队发送' : '发送');
      btnSend.classList.toggle('is-queued', showStop);
    }
    if (input) {
      input.placeholder = showStop
        ? '任务进行中，输入消息将自动排队发送...'
        : '输入消息...（输入 / 快捷选择提示词模板）';
    }
  }

  function renderQueuedPanel() {
    const panel = $('queued-panel');
    if (!panel) return;
    const list = (!state.isNewChatMode && Array.isArray(state.queuedMessages)) ? state.queuedMessages : [];
    if (!list.length) {
      panel.style.display = 'none';
      panel.innerHTML = '';
      return;
    }
    const canFlush = list.some(it => it && (it.source === 'ls' || !state.isRunning));
    panel.style.display = 'block';
    panel.innerHTML = `
      <div class="queued-head">
        <span class="queued-head-title"><span class="queued-head-dot"></span><span>已排队 (${list.length})</span></span>
        ${canFlush ? '<button type="button" class="queued-flush-btn" id="btn-flush-queued" title="立即触发发送排队消息">立即发送</button>' : ''}
      </div>
      <div class="queued-list">
        ${list.map((it, idx) => `
          <div class="queued-item">
            <span class="queued-item-idx">#${idx + 1}</span>
            <span class="queued-item-text" title="${esc(it.text || '')}">${esc(it.text || '')}</span>
            <button type="button" class="queued-del-btn" data-del-qid="${esc(it.id || '')}" data-del-step="${it.step_index != null ? esc(it.step_index) : -1}" title="取消此排队消息" aria-label="取消排队">&times;</button>
          </div>
        `).join('')}
      </div>
    `;
    const btnFlush = $('btn-flush-queued');
    if (btnFlush) {
      btnFlush.addEventListener('click', async () => {
        if (!state.activeConvId) return;
        btnFlush.disabled = true;
        try {
          const res = await api('/api/remote/queue/send_all', {
            method: 'POST',
            body: JSON.stringify({ conv_id: state.activeConvId }),
          });
          if (res && Array.isArray(res.queued_messages)) {
            state.queuedMessages = res.queued_messages;
            renderQueuedPanel();
          }
          toast((res && res.message) || '已处理排队消息', res && res.success ? 'ok' : 'err');
          setTimeout(() => {
            if (state.activeConvId) fetchMessages(state.activeConvId, 'incremental');
          }, 400);
        } catch (e) {
          toast('触发发送失败: ' + e.message, 'err');
        } finally {
          btnFlush.disabled = false;
        }
      });
    }
    panel.querySelectorAll('.queued-del-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        if (!state.activeConvId) return;
        const qid = btn.getAttribute('data-del-qid') || '';
        const stepIdx = parseInt(btn.getAttribute('data-del-step') || '-1', 10);
        try {
          const res = await api('/api/remote/queue/delete', {
            method: 'POST',
            body: JSON.stringify({
              conv_id: state.activeConvId,
              queue_id: qid,
              step_index: stepIdx,
            }),
          });
          if (res && Array.isArray(res.queued_messages)) {
            state.queuedMessages = res.queued_messages;
            renderQueuedPanel();
          }
          toast((res && res.message) || '已取消排队', res && res.success ? 'ok' : 'err');
        } catch (e) {
          toast('取消排队失败: ' + e.message, 'err');
        }
      });
    });
  }

  async function checkAuth(forceRefresh = false) {
    try {
      const stUrl = forceRefresh ? '/api/remote/auth_status?refresh=1' : '/api/remote/auth_status';
      const st = await fetch(stUrl, { credentials: 'same-origin' }).then(r => r.json());
      if (st && st.antigravity_running === false) {
        showAgOffline(undefined, Boolean(st.authenticated));
        return;
      }
      if (!st.enabled) { showLogin('请先在本机 Orbit 设置中开启「远程网页控制」'); return; }
      if (!st.configured) { showLogin('请先在本机 Orbit 设置中设置远程访问密码'); return; }
      if (st.authenticated) showApp();
      else showLogin();
    } catch (_) {
      showLogin('无法连接本机 Orbit 服务');
    }
  }

  function isCustomModel(mid) {
    return String(mid || '').startsWith('custom::');
  }
  function isCustomConv(cid) {
    return String(cid || '').startsWith('custom_');
  }

  function getThinkingEffortShortLabel(eff) {
    const map = { auto: '默认', off: '关', low: '低', medium: '中', high: '高' };
    return map[eff] || '默认';
  }

  // 自定义模型下拉渲染（分区展示：反重力原生模型 + Orbit 第三方独立引擎模型 + 思考程度快捷档位）
  function renderModelDropdown() {
    const menu = $('model-dropdown-menu');
    const lbl = $('model-dropdown-label');
    if (lbl) {
      const baseLbl = state.selectedModelLabel || '选择模型';
      lbl.textContent = isCustomModel(state.selectedModel) && state.customThinkingEffort && state.customThinkingEffort !== 'auto'
        ? `${baseLbl} · 思考:${getThinkingEffortShortLabel(state.customThinkingEffort)}`
        : baseLbl;
    }
    if (!menu) return;
    let html = state.models.map(m => {
      const sel = m.id === state.selectedModel;
      return `
        <button type="button" class="dropdown-item ${sel ? 'selected' : ''}" data-model-id="${esc(m.id)}">
          <span>${esc(m.label)}</span>
          ${sel ? '<span class="dropdown-check">✓</span>' : ''}
        </button>
      `;
    }).join('');
    if (Array.isArray(state.customModels) && state.customModels.length > 0) {
      const curEff = state.customThinkingEffort || 'auto';
      const levels = [
        ['auto', '默认'],
        ['off', '关'],
        ['low', '低'],
        ['medium', '中'],
        ['high', '高'],
      ];
      html += `<div class="dropdown-group-label" style="padding:6px 10px 4px;font-size:11px;color:var(--text-muted);border-top:1px solid var(--border);margin-top:4px;">第三方模型 (独立引擎 · 零Google凭证)</div>`;
      html += `<div class="dropdown-thinking-bar" style="display:flex;align-items:center;gap:4px;padding:3px 10px 7px;font-size:11px;color:var(--text-muted);">
        <span style="flex-shrink:0;">思考:</span>
        ${levels.map(([k, lb]) => {
          const act = curEff === k;
          return `<button type="button" class="custom-think-pill" data-think="${k}" style="flex:1;padding:2px 5px;border-radius:6px;font-size:11px;cursor:pointer;border:1px solid ${act ? '#10b981' : 'var(--border)'};background:${act ? 'rgba(16,185,129,0.16)' : 'transparent'};color:${act ? '#10b981' : 'var(--text-secondary)'};font-weight:${act ? '600' : '400'};">${lb}</button>`;
        }).join('')}
      </div>`;
      html += state.customModels.map(m => {
        const sel = m.id === state.selectedModel;
        return `
          <button type="button" class="dropdown-item ${sel ? 'selected' : ''}" data-model-id="${esc(m.id)}">
            <span>${esc(m.display_label || m.label)} <small style="opacity:.65;">[${esc(m.protocol_tag || 'API')}]</small></span>
            ${sel ? '<span class="dropdown-check">✓</span>' : ''}
          </button>
        `;
      }).join('');
    }
    menu.innerHTML = html;
    menu.querySelectorAll('.custom-think-pill').forEach(pBtn => {
      pBtn.addEventListener('click', async (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const eff = pBtn.getAttribute('data-think') || 'auto';
        state.customThinkingEffort = eff;
        try { localStorage.setItem('orbit_custom_thinking_v1', eff); } catch (_) {}
        renderModelDropdown();
        if (isCustomConv(state.activeConvId)) {
          try {
            await api('/api/remote/custom/settings', {
              method: 'POST',
              body: JSON.stringify({ conv_id: state.activeConvId, thinking_effort: eff }),
            });
          } catch (_) {}
        }
        toast(`第三方模型思考程度：${getThinkingEffortShortLabel(eff)}`);
      });
    });
    menu.querySelectorAll('.dropdown-item').forEach(btn => {
      btn.addEventListener('click', async () => {
        const mid = btn.getAttribute('data-model-id');
        if (isCustomModel(mid)) {
          const foundC = (state.customModels || []).find(x => x.id === mid);
          state.selectedModel = mid;
          state.selectedModelLabel = foundC ? (foundC.display_label || foundC.label) : mid;
          try { localStorage.setItem(MODEL_KEY, state.selectedModel || ''); } catch (_) {}
          renderModelDropdown();
          closeAllDropdowns();
          if (isCustomConv(state.activeConvId)) {
            try {
              await api('/api/remote/custom/settings', {
                method: 'POST',
                body: JSON.stringify({ conv_id: state.activeConvId, model_id: mid }),
              });
            } catch (_) {}
          } else if (state.activeConvId && !state.isNewChatMode) {
            enterNewChatMode();
          }
          toast(`已切换至第三方独立模型：${state.selectedModelLabel}`);
          return;
        }
        const found = state.models.find(x => x.id === mid);
        state.selectedModel = mid;
        state.selectedModelLabel = found ? found.label : mid;
        try { localStorage.setItem(MODEL_KEY, state.selectedModel || ''); } catch (_) {}
        renderModelDropdown();
        closeAllDropdowns();
        if (isCustomConv(state.activeConvId)) {
          enterNewChatMode();
        }
        try {
          const res = await api('/api/remote/switch_model', {
            method: 'POST',
            body: JSON.stringify({ id: state.selectedModel, label: state.selectedModelLabel }),
          });
          toast((res && res.message) || `已切换模型：${state.selectedModelLabel}`);
        } catch (_) {}
      });
    });
  }

  function renderProjectDropdown() {
    const menu = $('project-dropdown-menu');
    const lbl = $('project-dropdown-label');
    if (lbl) lbl.textContent = state.selectedProjectName || '默认项目';
    if (!menu) return;
    const list = [{ id: '', name: '默认项目' }, ...state.projects];
    menu.innerHTML = list.map(p => {
      const sel = p.id === state.selectedProjectId;
      return `
        <button type="button" class="dropdown-item ${sel ? 'selected' : ''}" data-proj-id="${esc(p.id)}" data-proj-name="${esc(p.name)}">
          <span>${esc(p.name)}</span>
          ${sel ? '<span class="dropdown-check">✓</span>' : ''}
        </button>
      `;
    }).join('');
    menu.querySelectorAll('.dropdown-item').forEach(btn => {
      btn.addEventListener('click', () => {
        state.selectedProjectId = btn.getAttribute('data-proj-id') || '';
        state.selectedProjectName = btn.getAttribute('data-proj-name') || '默认项目';
        renderProjectDropdown();
        closeAllDropdowns();
      });
    });
  }

  async function loadModels() {
    try {
      const res = await api('/api/remote/models');
      if (!res || !res.success || !Array.isArray(res.models)) return;
      state.models = res.models;
      state.customModels = Array.isArray(res.custom_models) ? res.custom_models : [];
      state.customApprovalMode = res.command_approval_mode || 'ask';
      if (!state.customThinkingEffort && res.thinking_effort) {
        state.customThinkingEffort = res.thinking_effort;
      }
      const allModels = [...state.models, ...state.customModels];
      const preferred = (state.selectedModel && allModels.some(m => m.id === state.selectedModel))
        ? state.selectedModel
        : (res.default_model_id && state.models.some(m => m.id === res.default_model_id)
          ? res.default_model_id
          : (state.models[0] ? state.models[0].id : ''));
      if (preferred) {
        state.selectedModel = preferred;
        const found = allModels.find(m => m.id === preferred);
        state.selectedModelLabel = found ? (found.display_label || found.label) : preferred;
      }
      renderModelDropdown();
    } catch (_) {}
  }

  async function loadProjects() {
    try {
      const res = await api('/api/remote/projects');
      if (!res || !res.success || !Array.isArray(res.projects)) return;
      state.projects = res.projects;
      renderProjectDropdown();
    } catch (_) {}
  }

  async function loadPromptTemplates() {
    try {
      const res = await api('/api/remote/prompts');
      if (res && res.success && Array.isArray(res.templates)) {
        state.promptTemplates = res.templates;
      }
    } catch (_) {}
  }

  // 公网访问时自动探测同局域网是否直连可达
  function maybeProbeLan(tunnelInfo) {
    if (state.lanChecked || !tunnelInfo || !tunnelInfo.lan_url) return;
    state.lanChecked = true;
    const host = window.location.hostname;
    if (host === '127.0.0.1' || host === 'localhost' || host.startsWith('192.168.') || host.startsWith('10.') || host.startsWith('100.')) {
      return;
    }
    const lanBase = tunnelInfo.lan_url.replace(/\/remote\/?$/, '');
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 900);
    fetch(`${lanBase}/api/remote/auth_status`, { mode: 'no-cors', signal: ctrl.signal })
      .then(() => {
        clearTimeout(timer);
        const banner = $('lan-switch-banner');
        const btn = $('btn-switch-lan');
        if (banner && btn) {
          banner.style.display = 'flex';
          btn.onclick = () => {
            const q = state.activeConvId ? `?conv=${encodeURIComponent(state.activeConvId)}` : '';
            window.location.href = `${tunnelInfo.lan_url.replace(/\/$/, '')}/${q}`;
          };
        }
      })
      .catch(() => clearTimeout(timer));
  }

  function renderTopbarQuotaPill(acc) {
    const quotaPill = $('topbar-quota-pill');
    const quotaText = $('topbar-quota-text');
    if (!quotaPill || !quotaText) return;
    if (!acc) {
      quotaText.innerHTML = `<span class="tqp-empty">切换账号</span><svg class="tqp-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="6 9 12 15 18 9"/></svg>`;
      quotaPill.title = '点击查看账号池与切换账号';
      quotaPill.style.display = 'inline-flex';
      return;
    }
    const tierRaw = String(acc.tier || 'Free').trim();
    const tierLow = tierRaw.toLowerCase();
    const tierCls = tierLow.includes('ultra') ? 'ultra' : (tierLow.includes('pro') ? 'pro' : '');
    const cPct = Math.max(0, Math.min(100, Math.round(Number(acc.claude_5h_percent ?? 0))));
    const gPct = Math.max(0, Math.min(100, Math.round(Number(acc.gemini_5h_percent ?? 0))));
    const levelOf = (p) => (p <= 20 ? 'low' : (p < 50 ? 'warn' : 'ok'));
    quotaText.innerHTML = `
      <span class="tqp-tier ${tierCls}">${esc(tierRaw)}</span>
      <span class="tqp-metrics">
        <span class="tqp-metric ${levelOf(cPct)}">
          <span class="tqp-lbl tqp-lbl-full">Claude</span>
          <span class="tqp-lbl tqp-lbl-short">C</span>
          <span class="tqp-bar"><span class="tqp-bar-fill" style="width:${cPct}%"></span></span>
          <span class="tqp-val">${cPct}%</span>
        </span>
        <span class="tqp-sep" aria-hidden="true"></span>
        <span class="tqp-metric ${levelOf(gPct)}">
          <span class="tqp-lbl tqp-lbl-full">Gemini</span>
          <span class="tqp-lbl tqp-lbl-short">G</span>
          <span class="tqp-bar"><span class="tqp-bar-fill" style="width:${gPct}%"></span></span>
          <span class="tqp-val">${gPct}%</span>
        </span>
      </span>
      <svg class="tqp-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>
    `;
    quotaPill.title = `${acc.email || ''} (${tierRaw}) · Claude ${cPct}% / Gemini ${gPct}% · 点击切换账号`;
    quotaPill.style.display = 'inline-flex';
  }

  async function refreshOverview() {
    try {
      const ov = await api('/api/remote/overview');
      if (!ov || !ov.success) return;
      if (ov.antigravity_running === false) {
        showAgOffline(undefined, true);
        return;
      }
      const acc = ov.active_account;
      if (acc) {
        $('acc-email').textContent = acc.email || '未登录';
        $('acc-email').title = acc.email || '';
      } else {
        $('acc-email').textContent = '无活跃账号';
      }
      renderTopbarQuotaPill(acc);
      maybeProbeLan(ov.tunnel);
    } catch (_) {}
  }

  async function refreshConversations(autoSelect) {
    try {
      const reqStartedAt = Date.now();
      const res = await api('/api/remote/conversations');
      if (!res || !res.success) return;
      const nativeConvs = res.conversations || [];
      let customConvs = [];
      try {
        const cRes = await api('/api/remote/custom/sessions');
        if (cRes && cRes.success && Array.isArray(cRes.sessions)) {
          customConvs = cRes.sessions.map(s => ({
            id: s.id,
            title: s.title || '第三方模型任务',
            project_name: `第三方模型 · ${s.workspace_name || '通用对话'}`,
            is_running: Boolean(s.is_running),
            mtime: Math.floor(Number(s.updated_at || 0)),
            is_custom: true,
            model_id: s.model_id || '',
            model_label: s.model_label || '',
            workspace_path: s.workspace_path || '',
          }));
        }
      } catch (_) {}
      state.conversations = [...customConvs, ...nativeConvs];

      // 1. 合并服务端跨端已读时间戳，并在每次新打开远程页时自动基线标已读所有当前非运行中的存量对话
      if (res.read_mtimes && typeof res.read_mtimes === 'object') {
        let localMerged = false;
        for (const [cid, svMt] of Object.entries(res.read_mtimes)) {
          const n = Number(svMt || 0);
          if (n > Number(readMtimes[cid] || 0)) {
            readMtimes[cid] = n;
            localMerged = true;
          }
        }
        if (localMerged) saveReadMtimes();
      }
      if (!state.readBaselineSeeded) {
        state.readBaselineSeeded = true;
        const batchSync = {};
        let seededAny = false;
        for (const c of state.conversations) {
          if (!c || !c.id || c.is_running) continue;
          const mt = Number(c.mtime || 0);
          if (mt > Number(readMtimes[c.id] || 0)) {
            readMtimes[c.id] = mt;
            batchSync[c.id] = mt;
            seededAny = true;
          }
        }
        if (seededAny) {
          saveReadMtimes();
          syncRemoteUiState({ action: 'mark_read_batch', read_mtimes: batchSync });
        }
      }

      // 2. 同步桌面端/服务端项目列表展开与收缩状态（规避点击并发竞态回弹）
      if (Array.isArray(res.collapsed_projects)) {
        const serverSet = new Set(res.collapsed_projects.map(x => String(x || '').trim()).filter(Boolean));
        const nextSet = new Set(serverSet);
        for (const [pname, toggleTs] of Object.entries(state.lastToggleProjTs)) {
          if (toggleTs > reqStartedAt - 300) {
            if (state.collapsedProjects.has(pname)) nextSet.add(pname);
            else nextSet.delete(pname);
          }
        }
        state.collapsedProjects = nextSet;
        saveCollapsedProjects();
      }

      // 若当前正打开某会话，刷新其已读时间戳
      if (state.activeConvId) {
        const cur = state.conversations.find(c => c.id === state.activeConvId);
        if (cur && !cur.is_running && cur.mtime) {
          markConvRead(cur.id, cur.mtime);
        }
      }

      renderConvList();
      if (autoSelect && !state.isNewChatMode && !state.activeConvId && state.conversations.length > 0) {
        const params = new URLSearchParams(window.location.search);
        const deepConvId = params.get('conv');
        const target = (deepConvId && state.conversations.find(c => c.id === deepConvId)) || state.conversations[0];
        selectConversation(target);
      }
    } catch (_) {}
  }

  async function loadArchivedConversations() {
    if (state.archivedLoading) return;
    state.archivedLoading = true;
    renderConvList();
    try {
      const res = await api('/api/remote/conversations?archived=1');
      if (res && res.success) {
        state.archivedConversations = res.conversations || [];
        state.archivedLoaded = true;
      }
    } catch (_) {
    } finally {
      state.archivedLoading = false;
      renderConvList();
    }
  }

  function renderConvList() {
    const box = $('conv-list');
    const q = (state.convSearchQuery || '').trim().toLowerCase();
    const filtered = q
      ? state.conversations.filter(c =>
          String(c.title || '').toLowerCase().includes(q)
          || String(c.project_name || '').toLowerCase().includes(q)
        )
      : state.conversations;

    const parts = [];
    if (!filtered.length) {
      parts.push(`<div class="empty-hint">${q ? '未找到匹配的对话' : '暂无进行中的对话'}</div>`);
    } else {
      const groupMap = new Map();
      for (const c of filtered) {
        const proj = (c.project_name || '默认工程').trim();
        if (!groupMap.has(proj)) groupMap.set(proj, []);
        groupMap.get(proj).push(c);
      }

      for (const [projName, items] of groupMap.entries()) {
        const collapsed = !q && state.collapsedProjects.has(projName);
        parts.push(`
          <div class="project-group ${collapsed ? 'collapsed' : ''}">
            <button type="button" class="project-group-header" data-toggle-proj="${esc(projName)}">
              <svg class="project-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"/></svg>
              <svg class="project-folder-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
              <span class="project-name" title="${esc(projName)}">${esc(projName)}</span>
            </button>
            <div class="project-group-items">
              ${items.map(c => {
                const isAct = (!state.isNewChatMode && c.id === state.activeConvId);
                const lastRead = Number(readMtimes[c.id] || 0);
                const isUnreadDone = !c.is_running && !isAct && Number(c.mtime || 0) > lastRead;
                const dotCls = c.is_running ? 'running' : (isUnreadDone ? 'unread' : '');
                const relTime = formatRelTime(c.mtime, c.updated_at);
                return `
                  <div class="conv-item ${isAct ? 'active' : ''}" data-id="${esc(c.id)}" role="button" tabindex="0">
                    <span class="conv-dot ${dotCls}"></span>
                    <span class="conv-title" title="${esc(c.title)}">${esc(c.title)}</span>
                    ${relTime ? `<span class="conv-time">${esc(relTime)}</span>` : ''}
                    <button type="button" class="conv-more-btn" data-more-id="${esc(c.id)}" title="更多操作" aria-label="更多操作">···</button>
                  </div>
                `;
              }).join('')}
            </div>
          </div>
        `);
      }
    }

    // 底部极简「已归档对话」折叠入口（支持查看与一键恢复）
    const archFiltered = q
      ? state.archivedConversations.filter(c =>
          String(c.title || '').toLowerCase().includes(q)
          || String(c.project_name || '').toLowerCase().includes(q)
        )
      : state.archivedConversations;
    const archCountStr = state.archivedLoaded ? ` (${archFiltered.length})` : '';
    let archInner = '';
    if (state.archivedExpanded) {
      if (state.archivedLoading && !state.archivedLoaded) {
        archInner = '<div class="archived-empty">加载中...</div>';
      } else if (!archFiltered.length) {
        archInner = '<div class="archived-empty">暂无已归档对话</div>';
      } else {
        archInner = archFiltered.map(c => {
          const isAct = (!state.isNewChatMode && c.id === state.activeConvId);
          const relTime = formatRelTime(c.mtime, c.updated_at);
          return `
            <div class="conv-item is-archived ${isAct ? 'active' : ''}" data-id="${esc(c.id)}" data-archived="1" role="button" tabindex="0">
              <span class="conv-title" title="${esc(c.title)}">${esc(c.title)}</span>
              ${relTime ? `<span class="conv-time">${esc(relTime)}</span>` : ''}
              <button type="button" class="conv-more-btn" data-more-id="${esc(c.id)}" data-more-archived="1" title="更多操作" aria-label="更多操作">···</button>
            </div>
          `;
        }).join('');
      }
    }
    parts.push(`
      <div class="archived-section ${state.archivedExpanded ? '' : 'collapsed'}">
        <button type="button" class="archived-toggle" id="btn-toggle-archived">
          <svg class="project-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"/></svg>
          <span>已归档对话${archCountStr}</span>
        </button>
        <div class="archived-items">${archInner}</div>
      </div>
    `);

    box.innerHTML = parts.join('');

    const btnArch = $('btn-toggle-archived');
    if (btnArch) {
      btnArch.addEventListener('click', () => {
        state.archivedExpanded = !state.archivedExpanded;
        if (state.archivedExpanded) loadArchivedConversations();
        else renderConvList();
      });
    }

    box.querySelectorAll('[data-toggle-proj]').forEach(btn => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-toggle-proj');
        if (!p) return;
        if (state.collapsedProjects.has(p)) state.collapsedProjects.delete(p);
        else state.collapsedProjects.add(p);
        const nowCollapsed = state.collapsedProjects.has(p);
        state.lastToggleProjTs[p] = Date.now();
        saveCollapsedProjects();
        renderConvList();
        syncRemoteUiState({
          action: 'toggle_project',
          project_name: p,
          collapsed: nowCollapsed,
        });
      });
    });

    box.querySelectorAll('.conv-item').forEach(btn => {
      btn.addEventListener('click', (e) => {
        if (e.target && e.target.closest('.conv-more-btn')) return;
        const cid = btn.dataset.id;
        const found = state.conversations.find(x => x.id === cid) || state.archivedConversations.find(x => x.id === cid);
        if (found) selectConversation(found);
        closeDrawer();
      });
    });

    box.querySelectorAll('.conv-more-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const cid = btn.getAttribute('data-more-id');
        const isArchItem = btn.getAttribute('data-more-archived') === '1';
        const menu = $('conv-context-menu');
        if (!menu || !cid) return;
        state.contextConvId = cid;
        const archItemBtn = menu.querySelector('[data-ctx="archive"]');
        if (archItemBtn) {
          archItemBtn.textContent = isArchItem ? '恢复对话' : '归档对话';
          archItemBtn.dataset.isArchived = isArchItem ? '1' : '0';
        }
        const r = btn.getBoundingClientRect();
        menu.style.top = `${Math.min(window.innerHeight - 130, r.bottom + 4)}px`;
        menu.style.left = `${Math.min(window.innerWidth - 150, Math.max(8, r.left - 80))}px`;
        menu.style.display = 'block';
      });
    });
  }

  // 渲染对话左侧快速历史跳转条
  function renderHistoryRail() {
    const rail = $('history-rail');
    if (!rail) return;
    if (state.isNewChatMode) {
      rail.innerHTML = '';
      return;
    }
    const userMsgs = state.loadedMessages.filter(m => m.role === 'user');
    if (userMsgs.length <= 1) {
      rail.innerHTML = '';
      return;
    }
    rail.innerHTML = userMsgs.map((m, idx) => {
      const preview = (m.text || '').replace(/\s+/g, ' ').slice(0, 42);
      return `
        <button type="button" class="rail-node" data-jump-step="${m.step}" aria-label="跳转到第 ${idx + 1} 条提问">
          <span class="rail-tooltip">${esc(preview)}</span>
        </button>
      `;
    }).join('');
    rail.querySelectorAll('.rail-node').forEach(btn => {
      btn.addEventListener('click', () => {
        const step = btn.getAttribute('data-jump-step');
        const target = document.getElementById(`msg-step-${step}`);
        if (target) {
          target.scrollIntoView({ behavior: 'smooth', block: 'start' });
          rail.querySelectorAll('.rail-node').forEach(n => n.classList.remove('active'));
          btn.classList.add('active');
        }
      });
    });
  }

  function enterNewChatMode() {
    state.isNewChatMode = true;
    state.activeConvId = '';
    state.activeConvTitle = '';
    state.isRunning = false;
    state.runningStatusText = '思考中...';
    state.taskProgress = null;
    state.loadedMessages = [];
    state.queuedMessages = [];
    state.unseenScrollCount = 0;
    state.finishedUnseenTitle = false;
    updateArtifactsButton(0);
    updateDocumentTitle();
    renderQueuedPanel();
    updateScrollBottomBtn();
    $('active-conv-title').textContent = '新建对话';
    const projWrap = $('project-dropdown');
    if (projWrap) projWrap.style.display = 'inline-block';

    $('messages-inner').innerHTML = `
      <div class="new-chat-welcome">
        <h2>有什么可以帮你的？</h2>
        <p>选择模型与项目，输入指令或上传附件即可发起新对话</p>
      </div>
    `;
    renderHistoryRail();
    syncComposerButtons(false);
    renderConvList();
    restoreDraftForActive();
    closeDrawer();
    $('composer-input').focus();
  }

  function updateScrollBottomBtn() {
    const btn = $('btn-scroll-bottom');
    const lbl = $('scroll-bottom-label');
    const pane = $('messages-pane');
    if (!btn || !pane) return;
    if (state.isNewChatMode || !state.activeConvId) {
      btn.style.display = 'none';
      state.unseenScrollCount = 0;
      return;
    }
    if (state.autoScrollingUntil && Date.now() < state.autoScrollingUntil) {
      btn.style.display = 'none';
      return;
    }
    const distFromBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight;
    if (distFromBottom > 140) {
      btn.style.display = 'inline-flex';
      if (state.unseenScrollCount > 0) {
        btn.classList.add('has-new');
        if (lbl) lbl.textContent = `${state.unseenScrollCount} 条新消息`;
      } else {
        btn.classList.remove('has-new');
        if (lbl) lbl.textContent = '回到底部';
      }
    } else {
      btn.style.display = 'none';
      state.unseenScrollCount = 0;
    }
  }

  function formatWorkDuration(startedTs) {
    if (!startedTs) return '执行中';
    const sec = Math.max(0, Math.floor(Date.now() / 1000) - Number(startedTs));
    if (sec < 60) return `已工作 ${sec} 秒`;
    const mins = Math.floor(sec / 60);
    const remS = sec % 60;
    if (mins < 60) return `已工作 ${mins} 分 ${remS} 秒`;
    const hrs = Math.floor(mins / 60);
    return `已工作 ${hrs} 小时 ${mins % 60} 分`;
  }

  function formatHeartbeat(lastTs) {
    if (!lastTs) return '运行中';
    const sec = Math.max(0, Math.floor(Date.now() / 1000) - Number(lastTs));
    if (sec < 8) return '刚刚活跃';
    if (sec < 60) return `${sec} 秒前活跃`;
    const mins = Math.floor(sec / 60);
    if (mins < 60) return `${mins} 分钟前活跃`;
    return `${Math.floor(mins / 60)} 小时前`;
  }

  function tickTaskProgressClock() {
    const tp = state.taskProgress;
    if (!tp) return;
    const elEl = document.getElementById('tp-elapsed');
    if (elEl && tp.started_ts) elEl.textContent = formatWorkDuration(tp.started_ts);
    const hbEl = document.getElementById('tp-heartbeat');
    if (hbEl && tp.last_activity_ts) hbEl.textContent = formatHeartbeat(tp.last_activity_ts);
  }

  function updateRunningIndicator(isRunning, statusText, taskProgress) {
    const inner = $('messages-inner');
    if (!inner || state.isNewChatMode) return;
    if (statusText) state.runningStatusText = statusText;
    if (taskProgress !== undefined) state.taskProgress = taskProgress;
    const labelText = state.runningStatusText || '思考中...';
    const old = document.getElementById('live-running-indicator');
    if (!isRunning) {
      if (old) old.remove();
      syncComposerButtons(false);
      return;
    }

    const tp = state.taskProgress || null;
    const steps = (tp && Array.isArray(tp.steps)) ? tp.steps : [];
    const actions = (tp && Array.isArray(tp.recent_actions)) ? tp.recent_actions : [];
    const hasRichDetails = Boolean(tp && (steps.length > 0 || actions.length > 0 || tp.turn_steps > 0 || tp.started_ts > 0));

    let el = old;
    if (!el) {
      el = document.createElement('div');
      el.id = 'live-running-indicator';
    }

    if (!hasRichDetails) {
      delete el.dataset.tpSig;
      el.className = 'running-indicator';
      el.innerHTML = `<span class="running-dot"></span><span class="running-status-text">${esc(labelText)}</span>`;
      inner.appendChild(el);
      syncComposerButtons(true);
      return;
    }

    const doneSteps = Number(tp.done_steps || 0);
    const totalSteps = Number(tp.total_steps || steps.length || 0);
    const turnSteps = Number(tp.turn_steps || 0);
    const pillText = totalSteps > 0
      ? `${doneSteps}/${totalSteps} 步`
      : (turnSteps > 0 ? `已执行 ${turnSteps} 步` : '进行中');
    const pct = totalSteps > 0 ? Math.min(100, Math.round((doneSteps / totalSteps) * 100)) : 0;
    const curAction = String(tp.current_action || '').trim();
    const showActionTag = curAction && !labelText.includes(curAction);
    const hasBody = steps.length > 0 || actions.length > 0;
    const runningSubagents = Number(tp.running_subagents || 0);
    const subagentRoles = Array.isArray(tp.subagent_roles) ? tp.subagent_roles : [];
    const sig = JSON.stringify({
      labelText,
      curAction,
      doneSteps,
      totalSteps,
      turnSteps,
      steps,
      actions: actions.slice(-4),
      runningSubagents,
      subagentRoles,
    });

    if (el.dataset.tpSig === sig && el.classList.contains('task-progress-card')) {
      el.classList.toggle('collapsed', Boolean(state.progressCollapsed));
      if (inner.lastElementChild !== el) inner.appendChild(el);
      tickTaskProgressClock();
      syncComposerButtons(true);
      return;
    }

    el.dataset.tpSig = sig;
    el.className = `running-indicator task-progress-card ${state.progressCollapsed ? 'collapsed' : ''}`;
    el.innerHTML = `
      <button type="button" class="tp-header" id="btn-toggle-task-progress">
        <div class="tp-header-left">
          <span class="running-dot"></span>
          <span class="tp-elapsed" id="tp-elapsed">${esc(formatWorkDuration(tp.started_ts))}</span>
          <span class="tp-pill">${esc(pillText)}</span>
        </div>
        <div class="tp-header-right">
          <span id="tp-heartbeat">${esc(formatHeartbeat(tp.last_activity_ts))}</span>
          ${hasBody ? '<svg class="tp-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="6 9 12 15 18 9"/></svg>' : ''}
        </div>
      </button>
      <div class="tp-focus-line">
        <span class="running-status-text">${esc(labelText)}</span>
        ${showActionTag ? `<span class="tp-action-tag" title="${esc(curAction)}">${esc(curAction)}</span>` : ''}
      </div>
      ${(runningSubagents > 0 || subagentRoles.length > 0) ? `
        <div class="tp-subagent-bar">
          ${runningSubagents > 0 ? `<span class="tp-subagent-chip">⚡ 子代理运行中 (${runningSubagents})</span>` : ''}
          ${subagentRoles.slice(-2).map(r => `<span class="tp-subagent-chip">子代理：${esc(r)}</span>`).join('')}
        </div>
      ` : ''}
      ${totalSteps > 0 ? `<div class="tp-bar-track"><div class="tp-bar-fill" style="width:${pct}%"></div></div>` : ''}
      ${hasBody ? `
        <div class="tp-body">
          ${steps.length > 0 ? `
            <div class="tp-steps">
              ${steps.map(st => {
                const stCls = ['done', 'in_progress', 'pending', 'failed', 'skipped'].includes(st.status) ? st.status : 'pending';
                const ico = stCls === 'done' ? '✓' : (stCls === 'failed' ? '✕' : (stCls === 'skipped' ? '–' : (stCls === 'in_progress' ? '' : '○')));
                return `<div class="tp-step-row ${stCls}"><span class="tp-step-ico">${ico}</span><span>${esc(st.title)}</span></div>`;
              }).join('')}
            </div>
          ` : ''}
          ${actions.length > 0 ? `
            <div class="tp-actions">
              <div class="tp-actions-title">最近操作${turnSteps > 0 ? ` · 本轮共 ${turnSteps} 步` : ''}</div>
              ${actions.slice(-4).map(a => `
                <div class="tp-action-row">
                  <span class="tp-action-lbl" title="${esc(a.label)}">· ${esc(a.label)}</span>
                  ${a.ts ? `<span class="tp-action-ts">${esc(formatRelTime(a.ts, ''))}</span>` : ''}
                </div>
              `).join('')}
            </div>
          ` : ''}
        </div>
      ` : ''}
    `;

    const toggleBtn = el.querySelector('#btn-toggle-task-progress');
    if (toggleBtn && hasBody) {
      toggleBtn.addEventListener('click', () => {
        state.progressCollapsed = !state.progressCollapsed;
        el.classList.toggle('collapsed', state.progressCollapsed);
      });
    }
    inner.appendChild(el);
    syncComposerButtons(true);
  }

  function openImageLightbox(src, alt) {
    const lb = $('modal-image-lightbox');
    const img = $('lightbox-img');
    const cap = $('lightbox-caption');
    if (!lb || !img || !src) return;
    img.src = src;
    img.alt = alt || '图片预览';
    if (cap) cap.textContent = alt && alt !== '图片' && alt !== '附件图片' ? alt : '';
    lb.classList.add('active');
  }

  function closeImageLightbox() {
    const lb = $('modal-image-lightbox');
    if (lb) lb.classList.remove('active');
  }

  function updateDocumentTitle() {
    const baseTitle = state.activeConvTitle || 'Antigravity Orbit';
    if (state.isNewChatMode || !state.activeConvId) {
      document.title = 'Antigravity Orbit';
      return;
    }
    if (state.pendingPrompt) {
      document.title = `❗ 待确认 · ${baseTitle}`;
      return;
    }
    if (state.isRunning) {
      const tp = state.taskProgress;
      if (tp && Number(tp.total_steps) > 0) {
        document.title = `[${Number(tp.done_steps || 0)}/${Number(tp.total_steps)}] ${baseTitle}`;
      } else {
        document.title = `⏳ ${baseTitle}`;
      }
      return;
    }
    if (state.finishedUnseenTitle) {
      document.title = `✓ 已完成 · ${baseTitle}`;
      return;
    }
    document.title = `${baseTitle} · Antigravity`;
  }

  function maybeNotifyBrowser(title, body, convId) {
    try {
      if (!document.hidden) return;
      if (!('Notification' in window) || Notification.permission !== 'granted') return;
      const n = new Notification(title, {
        body: String(body || '').slice(0, 120),
        icon: '/remote/icon.svg',
        tag: `orbit-${convId || 'task'}`,
      });
      n.onclick = () => {
        window.focus();
        if (convId && convId !== state.activeConvId) {
          const found = state.conversations.find(c => c.id === convId);
          if (found) selectConversation(found);
        }
        n.close();
      };
    } catch (_) {}
  }

  function updateArtifactsButton(count) {
    state.artifactCount = Math.max(0, Number(count || 0));
    const btn = $('btn-remote-artifacts');
    const badge = $('artifacts-count-badge');
    if (!btn) return;
    if (state.isNewChatMode || !state.activeConvId || state.artifactCount <= 0) {
      btn.style.display = 'none';
      return;
    }
    btn.style.display = 'inline-flex';
    if (badge) badge.textContent = state.artifactCount > 9 ? '9+' : String(state.artifactCount);
  }

  function createMessageNode(m) {
    const row = document.createElement('div');
    row.className = `msg-row ${m.role}`;
    row.id = `msg-step-${m.step}`;
    const bubble = document.createElement('div');
    bubble.className = 'msg-bubble';
    if (m.role === 'assistant') {
      bubble.innerHTML = renderMarkdown(m.text);
      bindCodeCopyButtons(bubble);
    } else if (m.role === 'user') {
      const rawTxt = String(m.text || '');
      const imgRe = /!\[([^\]]*)\]\((\/api\/remote\/brain_asset\?[^)\s]+)\)/g;
      const imgs = [];
      const cleanTxt = rawTxt.replace(imgRe, (_, alt, url) => {
        imgs.push({ alt: alt || '附件图片', url });
        return '';
      }).trim();
      if (cleanTxt) {
        const span = document.createElement('div');
        span.textContent = cleanTxt;
        bubble.appendChild(span);
      }
      if (imgs.length) {
        const wrap = document.createElement('div');
        wrap.className = 'msg-user-imgs';
        imgs.forEach(it => {
          const im = document.createElement('img');
          im.className = 'md-inline-img';
          im.src = it.url;
          im.alt = it.alt;
          im.loading = 'lazy';
          wrap.appendChild(im);
        });
        bubble.appendChild(wrap);
      }
    } else {
      bubble.textContent = m.text || '';
    }
    row.appendChild(bubble);
    if (m.role === 'assistant' && m.text) {
      const actions = document.createElement('div');
      actions.className = 'msg-actions';
      const copyBtn = document.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'msg-copy-btn';
      copyBtn.title = '复制整段回复';
      copyBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg><span>复制</span>';
      copyBtn.addEventListener('click', () => {
        copyPlainText(m.text, () => {
          const span = copyBtn.querySelector('span');
          if (span) span.textContent = '已复制';
          setTimeout(() => { if (span) span.textContent = '复制'; }, 1600);
        });
      });
      actions.appendChild(copyBtn);
      row.appendChild(actions);
    }
    return row;
  }

  function renderPendingPromptCard(promptObj) {
    const inner = $('messages-inner');
    if (!inner) return;
    const old = document.getElementById('live-pending-prompt');
    if (old) old.remove();
    if (!promptObj || state.isNewChatMode) return;
    const card = document.createElement('div');
    card.id = 'live-pending-prompt';
    card.className = 'pending-prompt-card';
    const opts = Array.isArray(promptObj.options) ? promptObj.options : [];
    card.innerHTML = `
      <div class="pending-prompt-q">${esc(promptObj.question || '等待确认')}</div>
      <div class="pending-prompt-opts">
        ${opts.map(o => `<button type="button" class="pending-opt-btn" data-opt="${esc(o)}">${esc(o)}</button>`).join('')}
      </div>
    `;
    card.querySelectorAll('.pending-opt-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const val = btn.getAttribute('data-opt') || '';
        if (!val) return;
        $('composer-input').value = val;
        sendPrompt({ preventDefault: () => {} });
      });
    });
    inner.appendChild(card);
  }

  function selectConversation(conv) {
    state.isNewChatMode = false;
    state.activeConvId = conv.id;
    state.activeConvTitle = conv.title;
    state.maxStep = -1;
    state.earliestStep = null;
    state.hasMore = false;
    state.loadedMessages = [];
    state.queuedMessages = [];
    state.unseenScrollCount = 0;
    state.isRunning = Boolean(conv.is_running);
    state.runningStatusText = '思考中...';
    state.taskProgress = null;
    state.progressCollapsed = false;
    state.finishedUnseenTitle = false;
    updateArtifactsButton(0);
    updateDocumentTitle();
    renderQueuedPanel();
    updateScrollBottomBtn();
    syncComposerButtons(state.isRunning);

    markConvRead(conv.id, conv.mtime);
    if (isCustomConv(conv.id)) {
      if (conv.model_id) {
        state.selectedModel = conv.model_id;
        const foundC = (state.customModels || []).find(x => x.id === conv.model_id);
        state.selectedModelLabel = foundC ? (foundC.display_label || foundC.label) : (conv.model_label || conv.model_id);
        renderModelDropdown();
      }
    } else if (isCustomModel(state.selectedModel) && state.models.length) {
      state.selectedModel = state.models[0].id;
      state.selectedModelLabel = state.models[0].label;
      renderModelDropdown();
    }
    $('active-conv-title').textContent = conv.title;
    const projWrap = $('project-dropdown');
    if (projWrap) projWrap.style.display = 'none';

    $('messages-inner').innerHTML = '<div class="empty-hint">加载中...</div>';
    renderHistoryRail();
    renderConvList();
    restoreDraftForActive();
    fetchMessages(conv.id, 'reset');
  }

  function renderLoadMoreButton() {
    const inner = $('messages-inner');
    if (!inner) return;
    const old = document.getElementById('btn-load-more-msgs');
    if (old) old.remove();
    if (state.hasMore && state.earliestStep !== null) {
      const btn = document.createElement('button');
      btn.id = 'btn-load-more-msgs';
      btn.type = 'button';
      btn.className = 'load-more-btn';
      btn.textContent = '加载更早的消息';
      btn.addEventListener('click', () => fetchMessages(state.activeConvId, 'older'));
      inner.insertBefore(btn, inner.firstChild);
    }
  }

  async function fetchMessages(convId, mode = 'incremental') {
    if (isCustomConv(convId)) {
      try {
        const afterStep = mode === 'incremental' ? state.maxStep : -1;
        const res = await api(`/api/remote/custom/messages?conv_id=${encodeURIComponent(convId)}&after_step=${afterStep}`);
        if (!res || !res.success || state.isNewChatMode || convId !== state.activeConvId) return;
        const pane = $('messages-pane');
        const inner = $('messages-inner');
        const atBottom = (pane.scrollHeight - pane.scrollTop - pane.clientHeight) < 90;
        const incoming = (res.messages || []).map(m => ({
          step: m.step_index,
          role: m.role === 'tool' ? 'assistant' : m.role,
          text: m.role === 'tool'
            ? `**🔧 工具调用：\`${m.tool_name || 'tool'}\`**\n\`\`\`\n${String(m.text || '').slice(0, 1800)}\n\`\`\``
            : (m.reasoning ? `> 💭 思考过程：\n> ${String(m.reasoning).replace(/\n/g, '\n> ')}\n\n${m.text || ''}` : (m.text || '')),
        }));
        if (mode === 'reset') {
          inner.innerHTML = '';
          state.loadedMessages = incoming;
          if (!incoming.length && !res.is_running) {
            inner.innerHTML = '<div class="empty-hint">暂无消息</div>';
          } else {
            incoming.forEach(m => inner.appendChild(createMessageNode(m)));
          }
        } else if (incoming.length) {
          const emptyEl = inner.querySelector('.empty-hint');
          if (emptyEl) emptyEl.remove();
          incoming.forEach(m => {
            if (!state.loadedMessages.some(x => x.step === m.step)) {
              state.loadedMessages.push(m);
              inner.appendChild(createMessageNode(m));
            }
          });
        }
        if (typeof res.max_step === 'number' && res.max_step > state.maxStep) {
          state.maxStep = res.max_step;
        }
        state.isRunning = Boolean(res.is_running);
        const oldDraft = document.getElementById('custom-remote-stream-draft');
        if (oldDraft) oldDraft.remove();
        if (res.streaming_draft && (res.streaming_draft.text || res.streaming_draft.reasoning)) {
          const dr = res.streaming_draft;
          const draftText = dr.reasoning
            ? `> 💭 实时思考中...\n> ${String(dr.reasoning).replace(/\n/g, '\n> ')}\n\n${dr.text || ''}`
            : (dr.text || '');
          const dNode = createMessageNode({ step: 999999, role: 'assistant', text: draftText });
          dNode.id = 'custom-remote-stream-draft';
          inner.appendChild(dNode);
        }
        const oldAp = document.getElementById('custom-remote-approval-card');
        if (oldAp) oldAp.remove();
        if (res.pending_approval) {
          const ap = res.pending_approval;
          const card = document.createElement('div');
          card.id = 'custom-remote-approval-card';
          card.style.cssText = 'border:1px solid rgba(245,158,11,0.45);background:rgba(245,158,11,0.1);border-radius:12px;padding:12px 14px;margin:8px 0;';
          card.innerHTML = `
            <div style="font-weight:600;color:#b45309;font-size:13px;margin-bottom:6px;">⚠ 第三方模型请求执行终端命令</div>
            <pre style="margin:0 0 10px;padding:8px;border-radius:6px;background:var(--bg-card);font-size:12px;overflow-x:auto;">${esc(ap.command || '')}</pre>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button type="button" class="btn-primary-sm" data-dec="approve" style="padding:5px 11px;border-radius:7px;cursor:pointer;">批准执行</button>
              <button type="button" class="btn-ghost-sm" data-dec="approve_all" style="padding:5px 11px;border-radius:7px;cursor:pointer;">本会话自动放行</button>
              <button type="button" class="btn-ghost-sm" data-dec="reject" style="padding:5px 11px;border-radius:7px;color:#dc2626;cursor:pointer;">拒绝</button>
            </div>
          `;
          card.querySelectorAll('button[data-dec]').forEach(b => {
            b.addEventListener('click', async () => {
              const dec = b.getAttribute('data-dec');
              await api('/api/remote/custom/approve', {
                method: 'POST',
                body: JSON.stringify({ conv_id: convId, approval_id: ap.id, decision: dec }),
              });
              toast(dec === 'reject' ? '已拒绝执行命令' : '已批准执行命令');
              setTimeout(() => fetchMessages(convId, 'incremental'), 400);
            });
          });
          inner.appendChild(card);
        }
        updateRunningIndicator(state.isRunning, res.pending_approval ? '等待您审批终端命令...' : '第三方模型执行中...');
        if (atBottom || mode === 'reset') pane.scrollTop = pane.scrollHeight;
      } catch (_) {}
      return;
    }
    try {
      let url = `/api/remote/messages?conv_id=${encodeURIComponent(convId)}&limit=24`;
      if (mode === 'incremental') {
        url += `&after_step=${state.maxStep}`;
      } else if (mode === 'older' && state.earliestStep !== null) {
        url += `&after_step=-1&before_step=${state.earliestStep}`;
      } else {
        url += `&after_step=-1`;
      }

      const res = await api(url);
      if (!res || !res.success || state.isNewChatMode || convId !== state.activeConvId) return;

      const pane = $('messages-pane');
      const inner = $('messages-inner');
      const msgs = (res.messages || []).filter(m => m.role === 'user' || m.role === 'assistant' || m.role === 'error');
      const atBottom = (pane.scrollHeight - pane.scrollTop - pane.clientHeight) < 90;

      if (mode === 'reset') {
        inner.innerHTML = '';
        state.loadedMessages = msgs;
        state.hasMore = Boolean(res.has_more);
        state.earliestStep = res.earliest_step ?? (msgs.length ? msgs[0].step : null);
        if (!msgs.length && !res.is_running) {
          inner.innerHTML = '<div class="empty-hint">暂无消息</div>';
        } else {
          renderLoadMoreButton();
          msgs.forEach(m => inner.appendChild(createMessageNode(m)));
        }
      } else if (mode === 'older') {
        const prevHeight = pane.scrollHeight;
        state.hasMore = Boolean(res.has_more);
        if (msgs.length) {
          state.earliestStep = res.earliest_step ?? msgs[0].step;
          state.loadedMessages = [...msgs, ...state.loadedMessages];
          const oldBtn = document.getElementById('btn-load-more-msgs');
          if (oldBtn) oldBtn.remove();
          const firstChild = inner.firstChild;
          msgs.forEach(m => inner.insertBefore(createMessageNode(m), firstChild));
        }
        renderLoadMoreButton();
        pane.scrollTop = pane.scrollHeight - prevHeight;
      } else if (msgs.length) {
        const emptyEl = inner.querySelector('.empty-hint');
        if (emptyEl) emptyEl.remove();
        let addedCnt = 0;
        msgs.forEach(m => {
          if (!state.loadedMessages.some(x => x.step === m.step)) {
            state.loadedMessages.push(m);
            inner.appendChild(createMessageNode(m));
            addedCnt += 1;
          }
        });
        if (addedCnt > 0 && !atBottom) {
          state.unseenScrollCount += addedCnt;
        }
      }

      const wasRunning = Boolean(state.isRunning);
      const hadPending = Boolean(state.pendingPrompt);

      state.isRunning = Boolean(res.is_running);
      state.runningStatusText = (res.running_status_text && String(res.running_status_text).trim()) || '思考中...';
      state.taskProgress = (res.is_running && res.task_progress) ? res.task_progress : null;
      state.pendingPrompt = res.pending_prompt || null;
      if (Array.isArray(res.queued_messages)) {
        state.queuedMessages = res.queued_messages;
      }
      if (typeof res.artifact_count === 'number') {
        updateArtifactsButton(res.artifact_count);
      }
      updateRunningIndicator(state.isRunning, state.runningStatusText, state.taskProgress);
      renderQueuedPanel();
      renderPendingPromptCard(state.pendingPrompt);
      renderHistoryRail();

      if (mode === 'incremental') {
        if (wasRunning && !state.isRunning) {
          if (document.hidden) state.finishedUnseenTitle = true;
          maybeNotifyBrowser(`✓ 任务已完成 · ${state.activeConvTitle || 'Antigravity'}`, '点击查看最新结果', convId);
        } else if (!hadPending && state.pendingPrompt) {
          maybeNotifyBrowser(`❗ 等待确认 · ${state.activeConvTitle || 'Antigravity'}`, state.pendingPrompt.question || '需要您确认后继续', convId);
        }
      }
      updateDocumentTitle();

      if (mode === 'reset' || (mode === 'incremental' && atBottom && (msgs.length || state.isRunning || state.pendingPrompt))) {
        pane.scrollTop = pane.scrollHeight;
        state.unseenScrollCount = 0;
      }
      updateScrollBottomBtn();

      if (typeof res.max_step === 'number' && res.max_step > state.maxStep) {
        state.maxStep = res.max_step;
      }
      if (!state.isRunning) {
        const curConv = state.conversations.find(c => c.id === convId);
        markConvRead(convId, (curConv && curConv.mtime) ? curConv.mtime : Math.floor(Date.now() / 1000));
      }
    } catch (_) {}
  }

  function renderAttachments() {
    const bar = $('attachments-bar');
    if (!bar) return;
    if (!state.pendingAttachments.length) {
      bar.style.display = 'none';
      bar.innerHTML = '';
      return;
    }
    bar.style.display = 'flex';
    bar.innerHTML = state.pendingAttachments.map((a, idx) => `
      <span class="att-chip" title="${esc(a.name)}">
        <span class="att-chip-name">${esc(a.name)}</span>
        <button type="button" class="att-chip-del" data-rm-att="${idx}" aria-label="移除">&times;</button>
      </span>
    `).join('');
    bar.querySelectorAll('[data-rm-att]').forEach(btn => {
      btn.addEventListener('click', () => {
        const idx = parseInt(btn.getAttribute('data-rm-att'), 10);
        state.pendingAttachments.splice(idx, 1);
        renderAttachments();
      });
    });
  }

  async function uploadFilesList(files) {
    if (!files || !files.length) return;
    for (const file of files) {
      if (file.size > 15 * 1024 * 1024) {
        toast(`${file.name || '文件'} 超过 15MB 限制`, 'err');
        continue;
      }
      const ext = (file.type && file.type.includes('/')) ? file.type.split('/')[1].replace('jpeg', 'jpg') : 'png';
      const fileName = (file.name && file.name.trim()) ? file.name : `screenshot-${Date.now()}.${ext}`;
      try {
        const b64 = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ''));
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        const res = await api('/api/remote/upload', {
          method: 'POST',
          body: JSON.stringify({
            filename: fileName,
            content_b64: b64,
            mime_type: file.type || '',
          }),
        });
        if (res && res.success) {
          state.pendingAttachments.push({ name: res.name, saved_path: res.saved_path });
          renderAttachments();
          toast(`已上传 ${res.name}`);
        } else {
          toast((res && res.message) || `上传 ${fileName} 失败`, 'err');
        }
      } catch (_) {
        toast(`上传 ${fileName} 异常`, 'err');
      }
    }
  }

  async function handleFileSelect(ev) {
    const files = Array.from((ev.target && ev.target.files) || []);
    if (!files.length) return;
    await uploadFilesList(files);
    ev.target.value = '';
  }

  async function sendPrompt(e) {
    e.preventDefault();
    const input = $('composer-input');
    const text = (input.value || '').trim();
    if (!text && !state.pendingAttachments.length) return;
    if (!state.notifAsked && 'Notification' in window && Notification.permission === 'default') {
      state.notifAsked = true;
      try { Notification.requestPermission().catch(() => {}); } catch (_) {}
    }

    const btn = $('btn-send');
    btn.disabled = true;
    const atts = [...state.pendingAttachments];

    try {
      // 独立第三方模型链路：完全走 /api/remote/custom/send，绝不触碰反重力原生接口
      if (isCustomModel(state.selectedModel) || isCustomConv(state.activeConvId)) {
        const useConvId = isCustomConv(state.activeConvId) && !state.isNewChatMode ? state.activeConvId : '';
        const projObj = (state.projects || []).find(p => p.id === state.selectedProjectId || p.name === state.selectedProjectName);
        const wsPath = (projObj && projObj.path) ? projObj.path : '';
        const res = await api('/api/remote/custom/send', {
          method: 'POST',
          body: JSON.stringify({
            text,
            conv_id: useConvId,
            model_id: isCustomModel(state.selectedModel) ? state.selectedModel : '',
            workspace_path: wsPath,
            command_approval_mode: state.customApprovalMode || 'ask',
            thinking_effort: state.customThinkingEffort || 'auto',
          }),
        });
        if (res && res.success && res.conv_id) {
          saveDraft('');
          input.value = '';
          autoResizeComposer();
          state.pendingAttachments = [];
          renderAttachments();
          toast(useConvId ? '已发送至第三方模型' : '已发起第三方模型新对话');
          if (!useConvId) {
            await refreshConversations(false);
            const created = state.conversations.find(c => c.id === res.conv_id) || {
              id: res.conv_id,
              title: text.slice(0, 36),
              project_name: `第三方模型 · ${state.selectedProjectName || '通用对话'}`,
              is_running: true,
              mtime: Math.floor(Date.now() / 1000),
              is_custom: true,
            };
            selectConversation(created);
          } else {
            state.isRunning = true;
            updateRunningIndicator(true, '第三方模型执行中...');
            setTimeout(() => fetchMessages(res.conv_id, 'incremental'), 500);
          }
        } else {
          toast((res && res.message) || '第三方模型发送失败', 'err');
        }
        return;
      }

      if (state.isNewChatMode || !state.activeConvId) {
        const res = await api('/api/remote/new_chat', {
          method: 'POST',
          body: JSON.stringify({
            prompt: text,
            project_id: state.selectedProjectId,
            model: state.selectedModel,
            attachments: atts,
          }),
        });
        if (res && res.success && res.conversation_id) {
          saveDraft('');
          input.value = '';
          autoResizeComposer();
          state.pendingAttachments = [];
          renderAttachments();
          toast('已发起新对话');
          await refreshConversations(false);
          const created = state.conversations.find(c => c.id === res.conversation_id) || {
            id: res.conversation_id,
            title: res.title || '新对话',
            project_name: state.selectedProjectName || '默认工程',
            is_running: true,
            mtime: Math.floor(Date.now() / 1000),
          };
          selectConversation(created);
        } else {
          toast((res && res.message) || '创建新对话失败', 'err');
        }
      } else {
        const res = await api('/api/remote/send', {
          method: 'POST',
          body: JSON.stringify({
            text,
            conv_id: state.activeConvId,
            conv_title: state.activeConvTitle,
            model: state.selectedModel,
            attachments: atts,
          }),
        });
        if (res && res.success) {
          saveDraft('');
          input.value = '';
          autoResizeComposer();
          state.pendingAttachments = [];
          renderAttachments();
          if (Array.isArray(res.queued_messages)) {
            state.queuedMessages = res.queued_messages;
            renderQueuedPanel();
          }
          state.isRunning = true;
          updateRunningIndicator(true);
          toast(res.message || (res.queued ? '已加入排队队列' : '已发送'));
          setTimeout(() => {
            if (state.activeConvId) fetchMessages(state.activeConvId, 'incremental');
          }, res.queued ? 350 : 900);
        } else {
          toast((res && res.message) || '发送失败', 'err');
        }
      }
    } catch (err) {
      toast('发送异常: ' + err.message, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function triggerStop() {
    try {
      if (isCustomConv(state.activeConvId)) {
        const res = await api('/api/remote/custom/stop', {
          method: 'POST',
          body: JSON.stringify({ conv_id: state.activeConvId }),
        });
        toast((res && res.message) || '已停止第三方模型任务');
        setTimeout(() => {
          if (state.activeConvId) fetchMessages(state.activeConvId, 'incremental');
        }, 500);
        return;
      }
      const res = await api('/api/remote/action', {
        method: 'POST',
        body: JSON.stringify({ action: 'stop', conv_id: state.activeConvId }),
      });
      toast((res && res.message) || (res.success ? '已停止' : '停止失败'), res && res.success ? 'ok' : 'err');
      setTimeout(() => {
        if (state.activeConvId) fetchMessages(state.activeConvId, 'incremental');
      }, 700);
    } catch (_) {
      toast('停止操作异常', 'err');
    }
  }

  // 事件绑定
  $('login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const pw = $('login-password').value;
    $('login-error').textContent = '';
    $('btn-login-submit').disabled = true;
    try {
      const res = await fetch('/api/remote/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pw }),
      }).then(r => r.json());
      if (res && res.success) {
        $('login-password').value = '';
        if (res.antigravity_running === false) {
          showAgOffline(undefined, true);
        } else {
          showApp();
        }
      } else {
        $('login-error').textContent = (res && res.message) || '密码错误';
      }
    } catch (_) {
      $('login-error').textContent = '网络请求失败';
    } finally {
      $('btn-login-submit').disabled = false;
    }
  });

  $('composer-form').addEventListener('submit', sendPrompt);
  const composerInput = $('composer-input');
  function autoResizeComposer() {
    if (!composerInput) return;
    composerInput.style.height = 'auto';
    composerInput.style.height = `${Math.min(160, Math.max(36, composerInput.scrollHeight))}px`;
  }
  function renderSlashMenuItems() {
    const menu = $('slash-menu');
    if (!menu) return;
    if (!state.slashFiltered.length) {
      menu.style.display = 'none';
      return;
    }
    menu.innerHTML = state.slashFiltered.map((t, idx) => `
      <button type="button" class="slash-item ${idx === state.slashActiveIdx ? 'active' : ''}" data-tpl-id="${esc(t.id)}" data-idx="${idx}">
        <span class="slash-item-title">${esc(t.title)}</span>
        <span class="slash-item-desc">${esc((t.content || '').replace(/\s+/g, ' ').slice(0, 60))}</span>
      </button>
    `).join('');
    menu.style.display = 'block';
    menu.querySelectorAll('.slash-item').forEach(btn => {
      btn.addEventListener('click', () => {
        const idx = parseInt(btn.getAttribute('data-idx') || '0', 10);
        applySlashTemplate(state.slashFiltered[idx]);
      });
    });
  }

  function applySlashTemplate(tpl) {
    const menu = $('slash-menu');
    if (tpl && composerInput) {
      composerInput.value = tpl.content || tpl.title;
      saveDraft(composerInput.value);
      autoResizeComposer();
      composerInput.focus();
    }
    state.slashFiltered = [];
    if (menu) menu.style.display = 'none';
  }

  function updateSlashMenu() {
    const menu = $('slash-menu');
    if (!menu || !composerInput) return;
    const val = composerInput.value || '';
    if (!val.startsWith('/') || val.includes('\n')) {
      state.slashFiltered = [];
      menu.style.display = 'none';
      return;
    }
    const q = val.slice(1).trim().toLowerCase();
    state.slashFiltered = (state.promptTemplates || []).filter(t => {
      if (!t || !t.title) return false;
      return !q || t.title.toLowerCase().includes(q) || (t.content || '').toLowerCase().includes(q);
    }).slice(0, 8);
    state.slashActiveIdx = 0;
    renderSlashMenuItems();
  }

  composerInput.addEventListener('input', () => {
    saveDraft(composerInput.value);
    autoResizeComposer();
    updateSlashMenu();
  });

  composerInput.addEventListener('keydown', (e) => {
    const menu = $('slash-menu');
    const menuOpen = menu && menu.style.display === 'block' && state.slashFiltered.length > 0;
    if (menuOpen) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        state.slashActiveIdx = (state.slashActiveIdx + 1) % state.slashFiltered.length;
        renderSlashMenuItems();
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        state.slashActiveIdx = (state.slashActiveIdx - 1 + state.slashFiltered.length) % state.slashFiltered.length;
        renderSlashMenuItems();
        return;
      }
      if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !e.isComposing)) {
        e.preventDefault();
        applySlashTemplate(state.slashFiltered[state.slashActiveIdx]);
        return;
      }
    }
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      sendPrompt(e);
      return;
    }
    // 桌面端 Enter 直接发送，Shift+Enter 换行（移动端保持 Enter 换行避免误触）
    const isDesktop = window.innerWidth > 768;
    if (isDesktop && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !menuOpen) {
      e.preventDefault();
      sendPrompt(e);
      return;
    }
    if (e.key === 'Escape') {
      state.slashFiltered = [];
      if (menu) menu.style.display = 'none';
    }
  });
  // 支持在输入框直接粘贴剪贴板截图/文件自动上传为附件
  composerInput.addEventListener('paste', (e) => {
    const cd = e.clipboardData;
    if (!cd || !cd.items) return;
    const files = [];
    for (const item of Array.from(cd.items)) {
      if (item.kind === 'file') {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length) {
      if (!cd.getData('text/plain')) e.preventDefault();
      uploadFilesList(files);
    }
  });
  // 支持拖拽图片或文件到输入框直接上传
  const composerCard = $('composer-form');
  if (composerCard) {
    composerCard.addEventListener('dragover', (e) => {
      e.preventDefault();
      composerCard.classList.add('drag-over');
    });
    composerCard.addEventListener('dragleave', () => composerCard.classList.remove('drag-over'));
    composerCard.addEventListener('drop', (e) => {
      e.preventDefault();
      composerCard.classList.remove('drag-over');
      const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
      if (files.length) uploadFilesList(files);
    });
  }

  async function exportConvMarkdown(cid) {
    if (!cid) return;
    try {
      const res = await api(`/api/remote/export_markdown?conv_id=${encodeURIComponent(cid)}`);
      if (!res || !res.success || !res.markdown) {
        toast((res && res.message) || '导出失败', 'err');
        return;
      }
      const blob = new Blob([res.markdown], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = res.filename || 'conversation.md';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast(`已导出 ${a.download}`);
    } catch (e) {
      toast('导出异常: ' + e.message, 'err');
    }
  }
  // 会话上下文菜单（重命名 / 导出 Markdown / 归档 / 恢复 / 删除）
  const ctxMenu = $('conv-context-menu');
  if (ctxMenu) {
    ctxMenu.querySelectorAll('.ctx-item').forEach(btn => {
      btn.addEventListener('click', async () => {
        const act = btn.getAttribute('data-ctx');
        const cid = state.contextConvId;
        ctxMenu.style.display = 'none';
        if (!cid) return;
        const found = state.conversations.find(x => x.id === cid) || state.archivedConversations.find(x => x.id === cid);
        if (act === 'export') {
          exportConvMarkdown(cid);
          return;
        }
        if (act === 'rename') {
          const newTitle = prompt('输入新的对话名称：', found ? found.title : '');
          if (!newTitle || !newTitle.trim()) return;
          const res = isCustomConv(cid)
            ? await api('/api/remote/custom/settings', {
                method: 'POST',
                body: JSON.stringify({ conv_id: cid, title: newTitle.trim() }),
              })
            : await api('/api/remote/update_conversation', {
                method: 'POST',
                body: JSON.stringify({ conv_id: cid, title: newTitle.trim() }),
              });
          toast((res && res.message) || '已重命名', res && res.success ? 'ok' : 'err');
          if (res && res.success && cid === state.activeConvId) {
            $('active-conv-title').textContent = newTitle.trim();
          }
          refreshConversations(false);
          if (state.archivedLoaded) loadArchivedConversations();
        } else if (act === 'archive') {
          if (isCustomConv(cid)) {
            toast('第三方独立会话不支持归档，可直接删除', 'info');
            return;
          }
          const isCurrentlyArchived = btn.dataset.isArchived === '1';
          const res = await api('/api/remote/update_conversation', {
            method: 'POST',
            body: JSON.stringify({ conv_id: cid, archived: !isCurrentlyArchived }),
          });
          toast((res && res.message) || (isCurrentlyArchived ? '已恢复对话' : '已归档'), res && res.success ? 'ok' : 'err');
          if (!isCurrentlyArchived && cid === state.activeConvId) {
            state.activeConvId = '';
            enterNewChatMode();
          }
          refreshConversations(false);
          if (state.archivedLoaded || state.archivedExpanded) loadArchivedConversations();
        } else if (act === 'delete') {
          if (!confirm(`确定要永久删除对话「${found ? found.title : cid}」吗？此操作不可恢复。`)) return;
          const res = isCustomConv(cid)
            ? await api('/api/remote/custom/delete', {
                method: 'POST',
                body: JSON.stringify({ conv_id: cid }),
              })
            : await api('/api/remote/delete_conversation', {
                method: 'POST',
                body: JSON.stringify({ conv_id: cid }),
              });
          toast((res && res.message) || '已删除', res && res.success ? 'ok' : 'err');
          if (cid === state.activeConvId) {
            state.activeConvId = '';
            enterNewChatMode();
          }
          refreshConversations(false);
          if (state.archivedLoaded || state.archivedExpanded) loadArchivedConversations();
        }
      });
    });
  }
  document.addEventListener('click', () => {
    if (ctxMenu) ctxMenu.style.display = 'none';
  });

  $('btn-upload-file').addEventListener('click', () => $('input-remote-file').click());
  $('input-remote-file').addEventListener('change', handleFileSelect);

  // 自定义下拉开关
  function bindDropdown(wrapperId, btnId) {
    const wrap = $(wrapperId);
    const btn = $(btnId);
    if (!wrap || !btn) return;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const wasOpen = wrap.classList.contains('open');
      closeAllDropdowns();
      if (!wasOpen) {
        wrap.classList.add('open');
        btn.setAttribute('aria-expanded', 'true');
      }
    });
  }
  bindDropdown('model-dropdown', 'model-dropdown-btn');
  bindDropdown('project-dropdown', 'project-dropdown-btn');
  document.addEventListener('click', closeAllDropdowns);

  $('btn-stop').addEventListener('click', triggerStop);
  $('btn-new-chat').addEventListener('click', enterNewChatMode);

  // 侧边栏对话实时搜索
  const convSearchEl = $('remote-conv-search');
  const convSearchClear = $('btn-clear-conv-search');
  if (convSearchEl) {
    convSearchEl.addEventListener('input', () => {
      state.convSearchQuery = convSearchEl.value || '';
      if (convSearchClear) convSearchClear.style.display = state.convSearchQuery ? 'inline-flex' : 'none';
      renderConvList();
    });
  }
  if (convSearchClear && convSearchEl) {
    convSearchClear.addEventListener('click', () => {
      convSearchEl.value = '';
      state.convSearchQuery = '';
      convSearchClear.style.display = 'none';
      renderConvList();
      convSearchEl.focus();
    });
  }

  // 主题切换（默认亮色，持久化至 localStorage）
  function applyTheme(theme) {
    const t = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', t);
    try { localStorage.setItem(THEME_KEY, t); } catch (_) {}
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', t === 'dark' ? '#0f1117' : '#ffffff');
    const moon = $('icon-theme-moon');
    const sun = $('icon-theme-sun');
    if (moon) moon.style.display = t === 'dark' ? 'none' : 'block';
    if (sun) sun.style.display = t === 'dark' ? 'block' : 'none';
  }
  (function initTheme() {
    let saved = 'light';
    try { saved = localStorage.getItem(THEME_KEY) || 'light'; } catch (_) {}
    applyTheme(saved);
  })();
  if ($('btn-toggle-theme')) {
    $('btn-toggle-theme').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
      applyTheme(cur === 'dark' ? 'light' : 'dark');
    });
  }

  // 切换账号弹窗：拉取账号池，支持选择指定账号或自动切至最优备用账号（同步 403 精细标签与验证/申诉链接）
  function getAccountStatusLabel(acc) {
    if (acc.is_active) return { text: '当前', cls: 'active' };
    const fInfo = acc.forbidden_info && typeof acc.forbidden_info === 'object' ? acc.forbidden_info : null;
    if (fInfo) {
      const isVerify = fInfo.reason_type === 'VALIDATION_REQUIRED';
      return { text: fInfo.short_tag || (isVerify ? '待验证' : '受限'), cls: isVerify ? 'warn' : 'err' };
    }
    if (acc.error || String(acc.status || '').toUpperCase() === 'FORBIDDEN') return { text: '受限', cls: 'err' };
    const st = String(acc.status || '').toLowerCase();
    if (st === 'exhausted' || (acc.claude_5h_percent === 0 && acc.gemini_5h_percent === 0)) {
      return { text: '耗尽', cls: 'err' };
    }
    if (st === 'warning' || st === 'low') return { text: '紧张', cls: 'warn' };
    return { text: '可用', cls: 'ok' };
  }

  function renderAccountPicker() {
    const listEl = $('remote-account-picker-list');
    if (!listEl) return;
    const autoSelected = !state.selectedSwitchAccountId;
    const parts = [
      `
        <button type="button" class="picker-item ${autoSelected ? 'selected' : ''}" data-pick-acc="">
          <div class="picker-main">
            <div class="picker-title-row">
              <span class="picker-email">自动选择最优备用账号</span>
            </div>
            <div class="picker-meta">按账号池剩余额度与健康状态自动热切换</div>
          </div>
          <span class="picker-badge ok">推荐</span>
        </button>
      `
    ];
    for (const acc of state.poolAccounts) {
      const st = getAccountStatusLabel(acc);
      const fInfo = acc.forbidden_info && typeof acc.forbidden_info === 'object' ? acc.forbidden_info : null;
      const isSelected = state.selectedSwitchAccountId === acc.id;
      const disabledAttr = acc.is_active ? 'disabled' : '';
      const metaText = fInfo && fInfo.title
        ? `${acc.tier || 'Free'} · ${fInfo.title}`
        : (acc.error
            ? `${acc.tier || 'Free'} · ${acc.error}`
            : `${acc.tier || 'Free'} · C ${acc.claude_5h_percent}% · G ${acc.gemini_5h_percent}%`);
      const copyUrl = fInfo && fInfo.action_url ? String(fInfo.action_url).trim() : '';
      const copyBtnLabel = fInfo && fInfo.reason_type === 'VALIDATION_REQUIRED' ? '复制验证链接' : '复制申诉链接';
      parts.push(`
        <div class="picker-item ${isSelected ? 'selected' : ''} ${acc.is_active ? 'disabled' : ''}" role="button" tabindex="${acc.is_active ? '-1' : '0'}" data-pick-acc="${esc(acc.id)}" ${disabledAttr}>
          <div class="picker-main">
            <div class="picker-title-row">
              <span class="picker-email" title="${esc(acc.email)}">${esc(acc.email)}</span>
            </div>
            <div class="picker-meta" title="${esc(metaText)}">${esc(metaText)}</div>
          </div>
          <div class="picker-right-col">
            <span class="picker-badge ${st.cls}">${esc(st.text)}</span>
            ${copyUrl ? `<button type="button" class="picker-copy-link" data-copy-url="${esc(copyUrl)}">${copyBtnLabel}</button>` : ''}
          </div>
        </div>
      `);
    }
    listEl.innerHTML = parts.join('');
    listEl.querySelectorAll('.picker-copy-link').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const url = btn.getAttribute('data-copy-url') || '';
        if (url) copyPlainText(url, () => toast('处理链接已复制到剪贴板', 'ok'));
      });
    });
    listEl.querySelectorAll('.picker-item:not(.disabled):not(:disabled)').forEach(item => {
      item.addEventListener('click', () => {
        state.selectedSwitchAccountId = item.getAttribute('data-pick-acc') || '';
        renderAccountPicker();
      });
    });
  }

  async function openAccountSwitchModal() {
    const modal = $('modal-confirm-switch');
    if (!modal) {
      if (confirm('确定要无感热切换至下一个健康备用账号吗？')) executeAccountSwitch('');
      return;
    }
    state.selectedSwitchAccountId = '';
    const listEl = $('remote-account-picker-list');
    if (listEl) listEl.innerHTML = '<div class="picker-empty">正在读取账号池...</div>';
    modal.classList.add('active');
    try {
      const res = await api('/api/remote/accounts');
      state.poolAccounts = (res && res.success && Array.isArray(res.accounts)) ? res.accounts : [];
    } catch (_) {
      state.poolAccounts = [];
    }
    renderAccountPicker();
  }

  async function executeAccountSwitch(targetAccountId) {
    const pill = $('topbar-quota-pill');
    if (pill) pill.classList.add('is-switching');
    const targetAcc = targetAccountId ? state.poolAccounts.find(a => a.id === targetAccountId) : null;
    toast(targetAcc ? `正在切换至 ${targetAcc.email}...` : '正在切换账号...', 'ok');
    try {
      const payload = targetAccountId ? { account_id: targetAccountId } : {};
      const res = await api('/api/remote/switch_account', { method: 'POST', body: JSON.stringify(payload) });
      if (res && res.success) {
        toast(res.email ? `切换账号成功：${res.email}` : (res.message || '切换账号成功'), 'ok');
        await refreshOverview();
      } else {
        toast((res && res.message) || '切换账号失败：无可用健康备用账号', 'err');
      }
    } catch (e) {
      toast('切换账号异常: ' + e.message, 'err');
    } finally {
      if (pill) pill.classList.remove('is-switching');
    }
  }

  // 点击右上角额度组件打开账号选择确认弹窗，经确认后执行无感热切号
  if ($('topbar-quota-pill')) {
    $('topbar-quota-pill').addEventListener('click', openAccountSwitchModal);
  }
  if ($('modal-confirm-switch')) {
    $('modal-confirm-switch').addEventListener('click', (e) => {
      if (e.target === $('modal-confirm-switch')) $('modal-confirm-switch').classList.remove('active');
    });
  }
  if ($('btn-cancel-switch')) {
    $('btn-cancel-switch').addEventListener('click', () => $('modal-confirm-switch').classList.remove('active'));
  }
  if ($('btn-confirm-switch')) {
    $('btn-confirm-switch').addEventListener('click', () => {
      $('modal-confirm-switch').classList.remove('active');
      executeAccountSwitch(state.selectedSwitchAccountId);
    });
  }

  let remoteUsageDays = 1;
  async function loadAndShowRemoteUsage(days) {
    remoteUsageDays = days || 1;
    const modal = $('modal-remote-usage');
    const kpiBox = $('remote-usage-kpis');
    const chartBox = $('remote-usage-chart');
    const modelsBox = $('remote-usage-models');
    if (modal) modal.classList.add('active');
    if (kpiBox) kpiBox.innerHTML = '<div class="picker-empty" style="grid-column:1/-1;">加载统计中...</div>';
    try {
      const res = await api(`/api/remote/usage_stats?days=${remoteUsageDays}`);
      if (!res || !res.success) throw new Error((res && res.error) || '加载失败');
      const isToday = Number(res.days || remoteUsageDays) === 1;
      const t = res.today || {};
      const p = isToday ? t : (res.period || {});
      if (kpiBox) {
        kpiBox.innerHTML = `
          <div class="remote-kpi"><div class="remote-kpi-val">${t.turns || 0} 轮</div><div class="remote-kpi-lbl">今日 (${t.input_str || '0'} / ${t.output_str || '0'})</div></div>
          <div class="remote-kpi"><div class="remote-kpi-val">${p.input_str || '0'}</div><div class="remote-kpi-lbl">${isToday ? '今日总输入' : `近 ${res.days || 7} 天总输入`}</div></div>
          <div class="remote-kpi"><div class="remote-kpi-val">${p.output_str || '0'}</div><div class="remote-kpi-lbl">总输出 · ${p.turns || 0} 轮 (${p.duration_str || '0s'})</div></div>
          <div class="remote-kpi"><div class="remote-kpi-val">${p.cache_hit_pct || 0}%</div><div class="remote-kpi-lbl">缓存命中率 (今日 ${t.cache_hit_pct || 0}%)</div></div>
        `;
      }
      const daily = isToday && Array.isArray(res.today_hourly) ? res.today_hourly : (Array.isArray(res.daily) ? res.daily : []);
      if (chartBox) {
        const hasAny = daily.some(d => ((d.input_tokens || 0) + (d.output_tokens || 0)) > 0);
        if (!daily.length || (isToday && !hasAny)) {
          chartBox.innerHTML = `<div class="picker-empty">${isToday ? '今日暂无消耗数据' : '暂无按日数据'}</div>`;
        } else {
          const maxT = Math.max(1, ...daily.map(d => Math.max(Number(d.new_input_tokens || 0), Number(d.cache_read_tokens || 0), Number(d.output_tokens || 0))));
          const W = 440, H = 96, padX = 14, step = daily.length > 1 ? (W - padX * 2) / (daily.length - 1) : 0;
          const ptsNew = [], ptsCache = [], ptsOut = [];
          let lbls = '';
          let dots = '';
          daily.forEach((d, i) => {
            const cx = daily.length > 1 ? (padX + i * step) : W / 2;
            const yN = H - 16 - (Number(d.new_input_tokens || 0) / maxT) * (H - 26);
            const yC = H - 16 - (Number(d.cache_read_tokens || 0) / maxT) * (H - 26);
            const yO = H - 16 - (Number(d.output_tokens || 0) / maxT) * (H - 26);
            ptsNew.push(`${cx.toFixed(1)},${yN.toFixed(1)}`);
            ptsCache.push(`${cx.toFixed(1)},${yC.toFixed(1)}`);
            ptsOut.push(`${cx.toFixed(1)},${yO.toFixed(1)}`);
            const tot = (d.input_tokens || 0) + (d.output_tokens || 0);
            if (tot > 0 || daily.length <= 8) {
              const tip = `${d.date || ''}: ${d.turns || 0} 轮 / 输入 ${d.input_str || '0'} / 输出 ${d.output_str || '0'} / 命中 ${d.cache_hit_pct || 0}%`;
              dots += `<circle cx="${cx.toFixed(1)}" cy="${yN.toFixed(1)}" r="2.2" fill="#3b82f6"><title>${esc(tip)}</title></circle>`;
              dots += `<circle cx="${cx.toFixed(1)}" cy="${yC.toFixed(1)}" r="2.2" fill="#8b5cf6"><title>${esc(tip)}</title></circle>`;
              dots += `<circle cx="${cx.toFixed(1)}" cy="${yO.toFixed(1)}" r="2.2" fill="#f59e0b"><title>${esc(tip)}</title></circle>`;
            }
            if (i === 0 || i === daily.length - 1 || (!isToday && daily.length <= 8) || i % (isToday ? 6 : Math.ceil(daily.length / 5)) === 0) {
              lbls += `<text x="${cx.toFixed(1)}" y="${H - 3}" text-anchor="middle" font-size="9" fill="currentColor" opacity="0.6">${esc(d.label || '')}</text>`;
            }
          });
          const mk = (pts, col) => pts.length >= 2 ? `<polyline fill="none" stroke="${col}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" points="${pts.join(' ')}" />` : '';
          chartBox.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px;display:block;color:var(--text);">${mk(ptsCache, '#8b5cf6')}${mk(ptsNew, '#3b82f6')}${mk(ptsOut, '#f59e0b')}${dots}${lbls}</svg>`;
        }
      }
      const models = isToday && Array.isArray(res.today_models) ? res.today_models : (Array.isArray(res.models) ? res.models : []);
      if (modelsBox) {
        modelsBox.innerHTML = models.length
          ? models.map(m => `<div class="remote-model-item"><div class="remote-model-top"><span>${esc(m.model)}</span><span>${m.turns || 0} 轮</span></div><div class="remote-model-sub">输入 ${m.input_str || '0'} (命中 ${m.cache_hit_pct || 0}%) · 输出 ${m.output_str || '0'} · ${m.duration_str || '0s'}</div></div>`).join('')
          : '<div class="picker-empty">暂无模型消耗明细</div>';
      }
    } catch (e) {
      if (kpiBox) kpiBox.innerHTML = `<div class="picker-empty" style="grid-column:1/-1;">${esc(e.message || '加载失败')}</div>`;
    }
  }
  if ($('btn-remote-usage')) {
    $('btn-remote-usage').addEventListener('click', () => loadAndShowRemoteUsage(remoteUsageDays));
  }
  if ($('btn-close-remote-usage')) {
    $('btn-close-remote-usage').addEventListener('click', () => $('modal-remote-usage').classList.remove('active'));
  }
  if ($('modal-remote-usage')) {
    $('modal-remote-usage').addEventListener('click', (e) => {
      if (e.target === $('modal-remote-usage')) $('modal-remote-usage').classList.remove('active');
    });
  }
  if ($('remote-usage-pills')) {
    $('remote-usage-pills').querySelectorAll('.usage-pill').forEach(b => {
      b.addEventListener('click', () => {
        const d = parseInt(b.getAttribute('data-days'), 10) || 7;
        $('remote-usage-pills').querySelectorAll('.usage-pill').forEach(x => x.classList.remove('active'));
        b.classList.add('active');
        loadAndShowRemoteUsage(d);
      });
    });
  }

  // 交付件弹窗逻辑（列出当前会话的 .md 交付件并支持预览 / 复制 / 下载）
  async function loadArtifactContent(relPath) {
    const preview = $('artifacts-preview');
    if (!preview || !state.activeConvId || !relPath) return;
    preview.innerHTML = '<div class="picker-empty">读取交付件中...</div>';
    try {
      const res = await api(`/api/remote/artifact_content?conv_id=${encodeURIComponent(state.activeConvId)}&rel=${encodeURIComponent(relPath)}`);
      if (!res || !res.success) {
        state.activeArtifact = null;
        preview.innerHTML = `<div class="picker-empty">${esc((res && res.message) || '读取失败')}</div>`;
        return;
      }
      state.activeArtifact = { name: res.name || 'artifact.md', rel_path: res.rel_path || relPath, content: res.content || '' };
      preview.innerHTML = renderMarkdown(state.activeArtifact.content);
      bindCodeCopyButtons(preview);
      preview.scrollTop = 0;
    } catch (e) {
      state.activeArtifact = null;
      preview.innerHTML = `<div class="picker-empty">${esc(e.message || '读取异常')}</div>`;
    }
  }

  async function openArtifactsModal() {
    if (!state.activeConvId || state.isNewChatMode) return;
    const modal = $('modal-remote-artifacts');
    const tabs = $('artifacts-tabs');
    const preview = $('artifacts-preview');
    if (!modal || !tabs || !preview) return;
    modal.classList.add('active');
    tabs.innerHTML = '';
    preview.innerHTML = '<div class="picker-empty">加载交付件列表...</div>';
    state.activeArtifact = null;
    try {
      const res = await api(`/api/remote/artifacts?conv_id=${encodeURIComponent(state.activeConvId)}`);
      const list = (res && res.success && Array.isArray(res.artifacts)) ? res.artifacts : [];
      state.artifactsList = list;
      updateArtifactsButton(list.length);
      if (!list.length) {
        preview.innerHTML = '<div class="picker-empty">当前会话暂无 Markdown 交付件</div>';
        return;
      }
      tabs.innerHTML = list.map((it, idx) => `
        <button type="button" class="art-tab-btn ${idx === 0 ? 'active' : ''}" data-art-rel="${esc(it.rel_path)}" title="${esc(it.rel_path)}">${esc(it.title || it.name)}</button>
      `).join('');
      tabs.querySelectorAll('.art-tab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          tabs.querySelectorAll('.art-tab-btn').forEach(x => x.classList.remove('active'));
          btn.classList.add('active');
          loadArtifactContent(btn.getAttribute('data-art-rel') || '');
        });
      });
      await loadArtifactContent(list[0].rel_path);
    } catch (e) {
      preview.innerHTML = `<div class="picker-empty">${esc(e.message || '加载失败')}</div>`;
    }
  }

  if ($('btn-remote-artifacts')) {
    $('btn-remote-artifacts').addEventListener('click', openArtifactsModal);
  }
  if ($('btn-close-artifacts')) {
    $('btn-close-artifacts').addEventListener('click', () => $('modal-remote-artifacts').classList.remove('active'));
  }
  if ($('modal-remote-artifacts')) {
    $('modal-remote-artifacts').addEventListener('click', (e) => {
      if (e.target === $('modal-remote-artifacts')) $('modal-remote-artifacts').classList.remove('active');
    });
  }
  if ($('btn-copy-artifact')) {
    $('btn-copy-artifact').addEventListener('click', () => {
      if (!state.activeArtifact || !state.activeArtifact.content) return;
      copyPlainText(state.activeArtifact.content, () => toast('已复制交付件正文', 'ok'));
    });
  }
  if ($('btn-download-artifact')) {
    $('btn-download-artifact').addEventListener('click', () => {
      if (!state.activeArtifact || !state.activeArtifact.content) return;
      const blob = new Blob([state.activeArtifact.content], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = state.activeArtifact.name || 'artifact.md';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast(`已下载 ${a.download}`, 'ok');
    });
  }

  // 图片内联点击放大灯箱
  const handleInlineImgClick = (e) => {
    const img = e.target && e.target.closest ? e.target.closest('img.md-inline-img') : null;
    if (img && img.src) {
      openImageLightbox(img.src, img.alt || '');
    }
  };
  if ($('messages-inner')) $('messages-inner').addEventListener('click', handleInlineImgClick);
  if ($('artifacts-preview')) $('artifacts-preview').addEventListener('click', handleInlineImgClick);
  if ($('btn-close-lightbox')) $('btn-close-lightbox').addEventListener('click', closeImageLightbox);
  if ($('modal-image-lightbox')) {
    $('modal-image-lightbox').addEventListener('click', (e) => {
      if (e.target === $('modal-image-lightbox')) closeImageLightbox();
    });
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeImageLightbox();
      if ($('modal-remote-artifacts')) $('modal-remote-artifacts').classList.remove('active');
    }
  });

  $('btn-logout').addEventListener('click', async () => {
    await fetch('/api/remote/logout', { method: 'POST', credentials: 'same-origin' });
    showLogin('已退出 Antigravity Orbit 远程控制台');
  });

  $('btn-open-drawer').addEventListener('click', () => {
    $('sidebar').classList.add('open');
    $('drawer-backdrop').classList.add('open');
  });
  $('drawer-backdrop').addEventListener('click', closeDrawer);
  if ($('btn-dismiss-lan')) {
    $('btn-dismiss-lan').addEventListener('click', () => { $('lan-switch-banner').style.display = 'none'; });
  }
  if ($('btn-retry-conn')) {
    $('btn-retry-conn').addEventListener('click', () => refreshAllActive());
  }
  if ($('messages-pane')) {
    $('messages-pane').addEventListener('scroll', updateScrollBottomBtn, { passive: true });
  }
  if ($('btn-scroll-bottom')) {
    $('btn-scroll-bottom').addEventListener('click', () => {
      const pane = $('messages-pane');
      state.unseenScrollCount = 0;
      state.autoScrollingUntil = Date.now() + 900;
      $('btn-scroll-bottom').style.display = 'none';
      if (pane) pane.scrollTo({ top: pane.scrollHeight, behavior: 'smooth' });
    });
  }

  if ($('btn-launch-ag')) {
    $('btn-launch-ag').addEventListener('click', async () => {
      const btn = $('btn-launch-ag');
      const statusTxt = $('ag-offline-status-text');
      btn.disabled = true;
      btn.textContent = '正在启动反重力...';
      try {
        const res = await api('/api/remote/launch_antigravity', { method: 'POST', body: '{}' });
        if (res && res.success) {
          toast(res.message || '已触发启动 Antigravity', 'ok');
          if (statusTxt) statusTxt.textContent = '已触发本机启动 Antigravity，正在等待上线…';
          setTimeout(() => checkAuth(true), 2200);
        } else {
          toast((res && res.message) || '远程启动失败', 'err');
        }
      } catch (e) {
        toast('远程启动异常: ' + e.message, 'err');
      } finally {
        btn.disabled = false;
        btn.textContent = '远程启动反重力';
      }
    });
  }
  if ($('btn-recheck-ag')) {
    $('btn-recheck-ag').addEventListener('click', async () => {
      const btn = $('btn-recheck-ag');
      btn.disabled = true;
      btn.textContent = '检测中...';
      try {
        await checkAuth(true);
      } finally {
        btn.disabled = false;
        btn.textContent = '立即重新检测';
      }
    });
  }

  // 页面切后台/息屏暂停轮询省电省流，切回前台立即补偿刷新并复位标题完成徽标
  document.addEventListener('visibilitychange', () => {
    if (state.isAgOffline) {
      if (!document.hidden) checkAuth();
      return;
    }
    if (!state.isAppVisible) return;
    if (document.hidden) {
      clearTimers();
    } else {
      state.finishedUnseenTitle = false;
      updateDocumentTitle();
      refreshAllActive();
      startTimers();
    }
  });
  window.addEventListener('focus', () => {
    if (state.finishedUnseenTitle) {
      state.finishedUnseenTitle = false;
      updateDocumentTitle();
    }
  });
  window.addEventListener('offline', () => {
    if (state.isAppVisible) setOfflineState(true, '当前网络已离线，恢复连接后将自动同步...');
  });
  window.addEventListener('online', () => {
    if (state.isAppVisible) {
      setOfflineState(false);
      refreshAllActive();
    }
  });

  // 注册 PWA Service Worker（浏览器原生支持添加到主屏幕，无需页面额外占位按钮）
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/remote/sw.js', { scope: '/remote/' }).catch(() => {});
  }

  checkAuth();
})();
