(() => {
  const state = {
    conversations: [],
    collapsedProjects: new Set(),
    activeConvId: '',
    activeConvTitle: '',
    activeConvProj: '',
    maxStep: -1,
    isRunning: false,
    pollTimer: null,
  };

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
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
    setTimeout(() => el.remove(), 2800);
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

  function showLogin(subMsg) {
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
    $('app-view').style.display = 'none';
    $('login-view').style.display = 'flex';
    if (subMsg) $('login-subtitle').textContent = subMsg;
    $('login-password').focus();
  }

  function showApp() {
    $('login-view').style.display = 'none';
    $('app-view').style.display = 'flex';
    refreshOverview();
    refreshConversations(true);
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(() => {
      refreshOverview();
      refreshConversations(false);
      if (state.activeConvId) fetchMessages(state.activeConvId, false);
    }, 3000);
  }

  function closeDrawer() {
    $('sidebar').classList.remove('open');
    $('drawer-backdrop').classList.remove('open');
  }

  function syncComposerButtons(isRunning) {
    const btnSend = $('btn-send');
    const btnStop = $('btn-stop');
    if (btnStop) btnStop.style.display = isRunning ? 'inline-flex' : 'none';
    if (btnSend) btnSend.style.display = isRunning ? 'none' : 'inline-flex';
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
    } catch (_) {}
  }

  async function refreshConversations(autoSelect) {
    try {
      const res = await api('/api/remote/conversations');
      if (!res || !res.success) return;
      state.conversations = res.conversations || [];
      renderConvList();
      if (autoSelect && !state.activeConvId && state.conversations.length > 0) {
        selectConversation(state.conversations[0]);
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
            ${items.map(c => `
              <button type="button" class="conv-item ${c.id === state.activeConvId ? 'active' : ''}" data-id="${esc(c.id)}">
                <span class="conv-dot ${c.is_running ? 'running' : ''}"></span>
                <span class="conv-title" title="${esc(c.title)}">${esc(c.title)}</span>
              </button>
            `).join('')}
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

  function updateRunningIndicator(isRunning) {
    const inner = $('messages-inner');
    if (!inner) return;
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

  function selectConversation(conv) {
    state.activeConvId = conv.id;
    state.activeConvTitle = conv.title;
    state.activeConvProj = conv.project_name || '';
    state.maxStep = -1;
    state.isRunning = Boolean(conv.is_running);

    $('active-conv-title').textContent = conv.title;
    const projEl = $('active-conv-proj');
    if (projEl) {
      projEl.textContent = state.activeConvProj;
      projEl.style.display = state.activeConvProj ? 'inline-block' : 'none';
    }
    const cBadge = $('composer-proj-badge');
    if (cBadge) cBadge.textContent = state.activeConvProj || 'Antigravity';

    $('messages-inner').innerHTML = '<div class="empty-hint">加载中...</div>';
    renderConvList();
    fetchMessages(conv.id, true);
  }

  async function fetchMessages(convId, reset) {
    try {
      const after = reset ? -1 : state.maxStep;
      const res = await api(`/api/remote/messages?conv_id=${encodeURIComponent(convId)}&after_step=${after}`);
      if (!res || !res.success || convId !== state.activeConvId) return;
      const pane = $('messages-pane');
      const inner = $('messages-inner');
      const msgs = (res.messages || []).filter(m => m.role === 'user' || m.role === 'assistant' || m.role === 'error');
      const atBottom = (pane.scrollHeight - pane.scrollTop - pane.clientHeight) < 90;

      if (reset) {
        inner.innerHTML = '';
        if (!msgs.length && !res.is_running) {
          inner.innerHTML = '<div class="empty-hint">暂无消息</div>';
        }
      }

      if (msgs.length) {
        const emptyEl = inner.querySelector('.empty-hint');
        if (emptyEl) emptyEl.remove();
        msgs.forEach(m => {
          const row = document.createElement('div');
          row.className = `msg-row ${m.role}`;
          const bubble = document.createElement('div');
          bubble.className = 'msg-bubble';
          if (m.role === 'assistant') {
            bubble.innerHTML = renderMarkdown(m.text);
          } else {
            bubble.textContent = m.text || '';
          }
          row.appendChild(bubble);
          inner.appendChild(row);
        });
      }

      state.isRunning = Boolean(res.is_running);
      updateRunningIndicator(state.isRunning);
      if (reset || (msgs.length && atBottom)) {
        pane.scrollTop = pane.scrollHeight;
      }

      if (typeof res.max_step === 'number' && res.max_step > state.maxStep) {
        state.maxStep = res.max_step;
      }
    } catch (_) {}
  }

  async function sendPrompt(e) {
    e.preventDefault();
    const input = $('composer-input');
    const text = (input.value || '').trim();
    if (!text) return;
    const btn = $('btn-send');
    btn.disabled = true;
    try {
      const res = await api('/api/remote/send', {
        method: 'POST',
        body: JSON.stringify({ text, conv_title: state.activeConvTitle }),
      });
      if (res && res.success) {
        input.value = '';
        toast('已发送');
        setTimeout(() => {
          if (state.activeConvId) fetchMessages(state.activeConvId, false);
        }, 1200);
      } else {
        toast((res && res.message) || '发送失败', 'err');
      }
    } catch (err) {
      toast('发送异常: ' + err.message, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function triggerAction(action) {
    try {
      const res = await api('/api/remote/action', {
        method: 'POST',
        body: JSON.stringify({ action }),
      });
      toast((res && res.message) || (res.success ? '已执行' : '操作失败'), res && res.success ? 'ok' : 'err');
      setTimeout(() => {
        if (state.activeConvId) fetchMessages(state.activeConvId, false);
      }, 900);
    } catch (_) {
      toast('操作异常', 'err');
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

  $('btn-stop').addEventListener('click', () => triggerAction('stop'));
  $('btn-new-chat').addEventListener('click', () => { triggerAction('new_chat'); closeDrawer(); });
  $('btn-manual-refresh').addEventListener('click', () => {
    refreshOverview();
    refreshConversations(false);
    if (state.activeConvId) fetchMessages(state.activeConvId, false);
    toast('已刷新');
  });
  $('btn-switch-acc').addEventListener('click', async () => {
    try {
      const res = await api('/api/remote/switch_account', { method: 'POST', body: '{}' });
      toast((res && res.message) || '切号完成', res && res.success ? 'ok' : 'err');
      refreshOverview();
    } catch (_) {}
  });
  $('btn-logout').addEventListener('click', async () => {
    await fetch('/api/remote/logout', { method: 'POST', credentials: 'same-origin' });
    showLogin('已退出登录');
  });
  $('btn-open-drawer').addEventListener('click', () => {
    $('sidebar').classList.add('open');
    $('drawer-backdrop').classList.add('open');
  });
  $('drawer-backdrop').addEventListener('click', closeDrawer);

  checkAuth();
})();
