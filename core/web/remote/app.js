(() => {
  const READ_KEY = 'orbit_remote_read_mtimes_v1';
  let readMtimes = {};
  try { readMtimes = JSON.parse(localStorage.getItem(READ_KEY) || '{}') || {}; } catch (_) {}

  const state = {
    conversations: [],
    projects: [],
    models: [],
    selectedModel: '',
    selectedModelLabel: '',
    selectedProjectId: '',
    selectedProjectName: '默认项目',
    pendingAttachments: [],
    collapsedProjects: new Set(),
    isNewChatMode: false,
    activeConvId: '',
    activeConvTitle: '',
    maxStep: -1,
    earliestStep: null,
    hasMore: false,
    isRunning: false,
    loadedMessages: [],
    pollConvTimer: null,
    pollMsgTimer: null,
    pollOverviewTimer: null,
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

  function markConvRead(convId, mtime) {
    if (!convId) return;
    const val = Math.max(Number(mtime || 0), Math.floor(Date.now() / 1000));
    readMtimes[convId] = val;
    saveReadMtimes();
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
    safe = safe.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, _lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(`<pre><code>${code.replace(/\n$/, '')}</code></pre>`);
      return `@@CODEBLOCK_${idx}@@`;
    });
    safe = safe.replace(/`([^`\n]+)`/g, '<code>$1</code>');
    safe = safe.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');

    const lines = safe.split('\n');
    const out = [];
    let inUl = false;
    for (const line of lines) {
      const trimmed = line.trim();
      if (/^@@CODEBLOCK_(\d+)@@$/.test(trimmed)) {
        if (inUl) { out.push('</ul>'); inUl = false; }
        const idx = parseInt(trimmed.match(/^@@CODEBLOCK_(\d+)@@$/)[1], 10);
        out.push(codeBlocks[idx] || '');
        continue;
      }
      if (/^#{1,3}\s+/.test(trimmed)) {
        if (inUl) { out.push('</ul>'); inUl = false; }
        out.push(`<h3>${trimmed.replace(/^#{1,3}\s+/, '')}</h3>`);
        continue;
      }
      if (/^[-*•]\s+/.test(trimmed)) {
        if (!inUl) { out.push('<ul>'); inUl = true; }
        out.push(`<li>${trimmed.replace(/^[-*•]\s+/, '')}</li>`);
        continue;
      }
      if (inUl) { out.push('</ul>'); inUl = false; }
      if (trimmed) out.push(`<p>${line}</p>`);
    }
    if (inUl) out.push('</ul>');
    return out.join('').replace(/@@CODEBLOCK_(\d+)@@/g, (_, i) => codeBlocks[parseInt(i, 10)] || '');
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

  async function api(url, opts = {}) {
    const resp = await fetch(url, {
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      ...opts,
    });
    if (resp.status === 401) {
      showLogin('会话已过期，请重新输入访问密码');
      throw new Error('Unauthorized');
    }
    return resp.json();
  }

  function clearTimers() {
    if (state.pollConvTimer) clearInterval(state.pollConvTimer);
    if (state.pollMsgTimer) clearInterval(state.pollMsgTimer);
    if (state.pollOverviewTimer) clearInterval(state.pollOverviewTimer);
    state.pollConvTimer = state.pollMsgTimer = state.pollOverviewTimer = null;
  }

  function showLogin(subMsg) {
    clearTimers();
    $('app-view').style.display = 'none';
    $('login-view').style.display = 'flex';
    if (subMsg) $('login-subtitle').textContent = subMsg;
    $('login-password').focus();
  }

  function showApp() {
    $('login-view').style.display = 'none';
    $('app-view').style.display = 'flex';
    refreshOverview();
    loadModels();
    loadProjects();
    refreshConversations(true);
    clearTimers();
    state.pollMsgTimer = setInterval(() => {
      if (!state.isNewChatMode && state.activeConvId) {
        fetchMessages(state.activeConvId, 'incremental');
      }
    }, 2200);
    state.pollConvTimer = setInterval(() => refreshConversations(false), 5000);
    state.pollOverviewTimer = setInterval(() => refreshOverview(), 15000);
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
    const showStop = !state.isNewChatMode && isRunning;
    if (btnStop) btnStop.style.display = showStop ? 'inline-flex' : 'none';
    if (btnSend) btnSend.style.display = showStop ? 'none' : 'inline-flex';
  }

  async function checkAuth() {
    try {
      const st = await fetch('/api/remote/auth_status', { credentials: 'same-origin' }).then(r => r.json());
      if (!st.enabled) { showLogin('请先在本机 Orbit 设置中开启「远程网页控制」'); return; }
      if (!st.configured) { showLogin('请先在本机 Orbit 设置中设置远程访问密码'); return; }
      if (st.authenticated) showApp();
      else showLogin();
    } catch (_) {
      showLogin('无法连接本机 Orbit 服务');
    }
  }

  // 自定义模型下拉渲染
  function renderModelDropdown() {
    const menu = $('model-dropdown-menu');
    const lbl = $('model-dropdown-label');
    if (lbl) lbl.textContent = state.selectedModelLabel || '选择模型';
    if (!menu) return;
    menu.innerHTML = state.models.map(m => {
      const sel = m.id === state.selectedModel;
      return `
        <button type="button" class="dropdown-item ${sel ? 'selected' : ''}" data-model-id="${esc(m.id)}">
          <span>${esc(m.label)}</span>
          ${sel ? '<span class="dropdown-check">✓</span>' : ''}
        </button>
      `;
    }).join('');
    menu.querySelectorAll('.dropdown-item').forEach(btn => {
      btn.addEventListener('click', async () => {
        const mid = btn.getAttribute('data-model-id');
        const found = state.models.find(x => x.id === mid);
        state.selectedModel = mid;
        state.selectedModelLabel = found ? found.label : mid;
        renderModelDropdown();
        closeAllDropdowns();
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
      const preferred = (state.selectedModel && state.models.some(m => m.id === state.selectedModel))
        ? state.selectedModel
        : (res.default_model_id && state.models.some(m => m.id === res.default_model_id)
          ? res.default_model_id
          : (state.models[0] ? state.models[0].id : ''));
      if (preferred) {
        state.selectedModel = preferred;
        const found = state.models.find(m => m.id === preferred);
        state.selectedModelLabel = found ? found.label : preferred;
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

  async function refreshOverview() {
    try {
      const ov = await api('/api/remote/overview');
      if (!ov || !ov.success) return;
      const acc = ov.active_account;
      if (acc) {
        $('acc-email').textContent = acc.email || '未登录';
        $('acc-quota-text').textContent = `${acc.tier || 'Free'} · C ${acc.claude_5h_percent}% / G ${acc.gemini_5h_percent}%`;
      } else {
        $('acc-email').textContent = '无活跃账号';
        $('acc-quota-text').textContent = `账号池 ${ov.total_accounts}`;
      }
      maybeProbeLan(ov.tunnel);
    } catch (_) {}
  }

  async function refreshConversations(autoSelect) {
    try {
      const res = await api('/api/remote/conversations');
      if (!res || !res.success) return;
      state.conversations = res.conversations || [];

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

  function renderConvList() {
    const box = $('conv-list');
    if (!state.conversations.length) {
      box.innerHTML = '<div class="empty-hint">暂无进行中的对话</div>';
      return;
    }

    const groupMap = new Map();
    for (const c of state.conversations) {
      const proj = (c.project_name || '默认工程').trim();
      if (!groupMap.has(proj)) groupMap.set(proj, []);
      groupMap.get(proj).push(c);
    }

    const parts = [];
    for (const [projName, items] of groupMap.entries()) {
      const collapsed = state.collapsedProjects.has(projName);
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
                <button type="button" class="conv-item ${isAct ? 'active' : ''}" data-id="${esc(c.id)}">
                  <span class="conv-dot ${dotCls}"></span>
                  <span class="conv-title" title="${esc(c.title)}">${esc(c.title)}</span>
                  ${relTime ? `<span class="conv-time">${esc(relTime)}</span>` : ''}
                </button>
              `;
            }).join('')}
          </div>
        </div>
      `);
    }
    box.innerHTML = parts.join('');

    box.querySelectorAll('[data-toggle-proj]').forEach(btn => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-toggle-proj');
        if (state.collapsedProjects.has(p)) state.collapsedProjects.delete(p);
        else state.collapsedProjects.add(p);
        renderConvList();
      });
    });

    box.querySelectorAll('.conv-item').forEach(btn => {
      btn.addEventListener('click', () => {
        const found = state.conversations.find(x => x.id === btn.dataset.id);
        if (found) selectConversation(found);
        closeDrawer();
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
    state.loadedMessages = [];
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
    closeDrawer();
    $('composer-input').focus();
  }

  function updateRunningIndicator(isRunning) {
    const inner = $('messages-inner');
    if (!inner || state.isNewChatMode) return;
    const old = document.getElementById('live-running-indicator');
    if (isRunning) {
      if (!old) {
        const el = document.createElement('div');
        el.id = 'live-running-indicator';
        el.className = 'running-indicator';
        el.innerHTML = '<span class="running-dot"></span><span>思考中...</span>';
        inner.appendChild(el);
      } else {
        inner.appendChild(old);
      }
    } else if (old) {
      old.remove();
    }
    syncComposerButtons(isRunning);
  }

  function createMessageNode(m) {
    const row = document.createElement('div');
    row.className = `msg-row ${m.role}`;
    row.id = `msg-step-${m.step}`;
    const bubble = document.createElement('div');
    bubble.className = 'msg-bubble';
    if (m.role === 'assistant') {
      bubble.innerHTML = renderMarkdown(m.text);
    } else {
      bubble.textContent = m.text || '';
    }
    row.appendChild(bubble);
    return row;
  }

  function selectConversation(conv) {
    state.isNewChatMode = false;
    state.activeConvId = conv.id;
    state.activeConvTitle = conv.title;
    state.maxStep = -1;
    state.earliestStep = null;
    state.hasMore = false;
    state.loadedMessages = [];
    state.isRunning = Boolean(conv.is_running);

    markConvRead(conv.id, conv.mtime);
    $('active-conv-title').textContent = conv.title;
    const projWrap = $('project-dropdown');
    if (projWrap) projWrap.style.display = 'none';

    $('messages-inner').innerHTML = '<div class="empty-hint">加载中...</div>';
    renderHistoryRail();
    renderConvList();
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
        msgs.forEach(m => {
          if (!state.loadedMessages.some(x => x.step === m.step)) {
            state.loadedMessages.push(m);
            inner.appendChild(createMessageNode(m));
          }
        });
      }

      state.isRunning = Boolean(res.is_running);
      updateRunningIndicator(state.isRunning);
      renderHistoryRail();

      if (mode === 'reset' || (mode === 'incremental' && msgs.length && atBottom)) {
        pane.scrollTop = pane.scrollHeight;
      }

      if (typeof res.max_step === 'number' && res.max_step > state.maxStep) {
        state.maxStep = res.max_step;
      }
      if (!state.isRunning) {
        markConvRead(convId, Math.floor(Date.now() / 1000));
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

  async function handleFileSelect(ev) {
    const files = Array.from((ev.target && ev.target.files) || []);
    if (!files.length) return;
    for (const file of files) {
      if (file.size > 15 * 1024 * 1024) {
        toast(`${file.name} 超过 15MB 限制`, 'err');
        continue;
      }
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
            filename: file.name,
            content_b64: b64,
            mime_type: file.type || '',
          }),
        });
        if (res && res.success) {
          state.pendingAttachments.push({ name: res.name, saved_path: res.saved_path });
          renderAttachments();
          toast(`已上传 ${res.name}`);
        } else {
          toast((res && res.message) || `上传 ${file.name} 失败`, 'err');
        }
      } catch (_) {
        toast(`上传 ${file.name} 异常`, 'err');
      }
    }
    ev.target.value = '';
  }

  async function sendPrompt(e) {
    e.preventDefault();
    const input = $('composer-input');
    const text = (input.value || '').trim();
    if (!text && !state.pendingAttachments.length) return;

    const btn = $('btn-send');
    btn.disabled = true;
    const atts = [...state.pendingAttachments];

    try {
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
          input.value = '';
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
          input.value = '';
          state.pendingAttachments = [];
          renderAttachments();
          state.isRunning = true;
          updateRunningIndicator(true);
          toast('已发送');
          setTimeout(() => {
            if (state.activeConvId) fetchMessages(state.activeConvId, 'incremental');
          }, 900);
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
        showApp();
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
  $('composer-input').addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') sendPrompt(e);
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
  if ($('btn-new-chat-mobile')) $('btn-new-chat-mobile').addEventListener('click', enterNewChatMode);

  // 切换账号：清晰展示切换中状态与结果反馈
  $('btn-switch-acc').addEventListener('click', async () => {
    const btn = $('btn-switch-acc');
    const lbl = $('switch-acc-label');
    if (btn) btn.disabled = true;
    if (lbl) lbl.textContent = '切换中...';
    toast('正在无感热切换至健康备用账号...', 'ok');
    try {
      const res = await api('/api/remote/switch_account', { method: 'POST', body: '{}' });
      if (res && res.success) {
        toast(res.email ? `切换成功：已切换至 ${res.email}` : (res.message || '账号切换成功'), 'ok');
        await refreshOverview();
      } else {
        toast((res && res.message) || '切换账号失败：无可用健康备用账号', 'err');
      }
    } catch (e) {
      toast('切换账号异常: ' + e.message, 'err');
    } finally {
      if (btn) btn.disabled = false;
      if (lbl) lbl.textContent = '切号';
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

  // PWA Service Worker 注册与桌面安装引导
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/remote/sw.js', { scope: '/remote/' }).catch(() => {});
  }
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    state.deferredPwaPrompt = e;
    const btn = $('btn-install-pwa');
    if (btn) btn.style.display = 'flex';
  });
  if ($('btn-install-pwa')) {
    $('btn-install-pwa').addEventListener('click', async () => {
      if (!state.deferredPwaPrompt) return;
      state.deferredPwaPrompt.prompt();
      await state.deferredPwaPrompt.userChoice;
      state.deferredPwaPrompt = null;
      $('btn-install-pwa').style.display = 'none';
    });
  }

  checkAuth();
})();
