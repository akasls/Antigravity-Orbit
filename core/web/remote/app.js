(() => {
  const state = {
    conversations: [],
    activeConvId: '',
    activeConvTitle: '',
    maxStep: -1,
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

  function toast(msg, type = 'ok') {
    const box = $('toast-box');
    if (!box) return;
    const el = document.createElement('div');
    el.className = `toast-item ${type}`;
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3200);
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
    }, 2800);
  }

  function closeDrawer() {
    $('sidebar').classList.remove('open');
    $('drawer-backdrop').classList.remove('open');
  }

  async function checkAuth() {
    try {
      const st = await fetch('/api/remote/auth_status', { credentials: 'same-origin' }).then(r => r.json());
      if (!st.enabled) {
        showLogin('本机尚未在 Orbit 设置中开启「远程网页控制」开关');
        return;
      }
      if (!st.configured) {
        showLogin('请先在本机 Orbit 设置中配置远程访问密码');
        return;
      }
      if (st.authenticated) showApp();
      else showLogin();
    } catch (e) {
      showLogin('无法连接 Orbit 服务');
    }
  }

  async function refreshOverview() {
    try {
      const ov = await api('/api/remote/overview');
      if (!ov || !ov.success) return;
      const acc = ov.active_account;
      if (acc) {
        $('acc-email').textContent = acc.email || '未知账号';
        $('acc-tier').textContent = acc.tier || 'Free';
        $('acc-quota-text').textContent = `C:${acc.claude_5h_percent}% / G:${acc.gemini_5h_percent}% · 备用 ${ov.healthy_backups}`;
      } else {
        $('acc-email').textContent = '无活跃账号';
        $('acc-quota-text').textContent = `账号池 ${ov.total_accounts}`;
      }
      const pill = $('ag-status-pill');
      if (ov.antigravity_running && ov.cdp_ready) {
        pill.textContent = `反重力已连接 · ${ov.running_tasks} 运行中`;
        pill.className = 'status-pill ok';
      } else if (ov.antigravity_running) {
        pill.textContent = '反重力运行中 (只读)';
        pill.className = 'status-pill warn';
      } else {
        pill.textContent = '反重力未启动';
        pill.className = 'status-pill';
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
      box.innerHTML = '<div class="empty-hint">暂无会话记录</div>';
      return;
    }
    box.innerHTML = state.conversations.map(c => `
      <button type="button" class="conv-item ${c.id === state.activeConvId ? 'active' : ''}" data-id="${esc(c.id)}">
        <div class="conv-item-top">
          <span class="conv-dot ${c.is_running ? 'running' : ''}"></span>
          <span class="conv-title">${esc(c.title)}</span>
        </div>
        <div class="conv-proj">${esc(c.project_name)} · ${c.is_running ? '运行中' : '空闲'}</div>
      </button>
    `).join('');
    box.querySelectorAll('.conv-item').forEach(btn => {
      btn.addEventListener('click', () => {
        const found = state.conversations.find(x => x.id === btn.dataset.id);
        if (found) selectConversation(found);
        closeDrawer();
      });
    });
  }

  function selectConversation(conv) {
    state.activeConvId = conv.id;
    state.activeConvTitle = conv.title;
    state.maxStep = -1;
    $('active-conv-title').textContent = conv.title;
    $('active-conv-sub').textContent = `${conv.project_name} · ${conv.is_running ? '运行中' : '空闲'}`;
    $('messages-pane').innerHTML = '<div class="empty-hint">加载对话记录中...</div>';
    renderConvList();
    fetchMessages(conv.id, true);
  }

  async function fetchMessages(convId, reset) {
    try {
      const after = reset ? -1 : state.maxStep;
      const res = await api(`/api/remote/messages?conv_id=${encodeURIComponent(convId)}&after_step=${after}`);
      if (!res || !res.success || convId !== state.activeConvId) return;
      const pane = $('messages-pane');
      const msgs = res.messages || [];
      if (reset) pane.innerHTML = '';
      if (reset && !msgs.length) {
        pane.innerHTML = '<div class="empty-hint">该会话暂无可显示的消息</div>';
      } else if (msgs.length) {
        const atBottom = (pane.scrollHeight - pane.scrollTop - pane.clientHeight) < 80;
        msgs.forEach(m => {
          const card = document.createElement('div');
          card.className = `msg-card ${m.role}`;
          const roleLabel = m.role === 'user' ? '你' : (m.role === 'assistant' ? 'Antigravity' : (m.role === 'error' ? '错误' : '工具执行'));
          let html = `<div class="msg-meta"><span>${roleLabel}</span><span>#${m.step}</span></div>`;
          if (m.tools && m.tools.length) {
            html += '<div>' + m.tools.map(t => `<span class="tool-chip">${esc(t.name)}${t.hint ? ': ' + esc(t.hint) : ''}</span>`).join('') + '</div>';
          }
          if (m.text) {
            html += `<div>${esc(m.text)}</div>`;
          }
          card.innerHTML = html;
          pane.appendChild(card);
        });
        if (reset || atBottom) pane.scrollTop = pane.scrollHeight;
      }
      if (typeof res.max_step === 'number' && res.max_step > state.maxStep) {
        state.maxStep = res.max_step;
      }
      const found = state.conversations.find(x => x.id === convId);
      const proj = found ? found.project_name : '';
      $('active-conv-sub').textContent = `${proj} · ${res.is_running ? '运行中...' : '空闲'}`;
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
        toast(res.message || '已发送');
        setTimeout(() => {
          if (state.activeConvId) fetchMessages(state.activeConvId, false);
          refreshOverview();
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
      toast((res && res.message) || (res.success ? '操作已执行' : '未找到对应按钮'), res && res.success ? 'ok' : 'err');
      setTimeout(() => {
        if (state.activeConvId) fetchMessages(state.activeConvId, false);
        refreshOverview();
      }, 900);
    } catch (e) {
      toast('操作异常', 'err');
    }
  }

  async function loadScreenshot() {
    $('modal-screenshot').classList.add('active');
    $('shot-img').style.display = 'none';
    $('shot-status').style.display = 'block';
    $('shot-status').textContent = '正在抓取 Antigravity 画面...';
    try {
      const res = await api('/api/remote/screenshot');
      if (res && res.success && res.data_url) {
        $('shot-img').src = res.data_url;
        $('shot-img').style.display = 'block';
        $('shot-status').style.display = 'none';
      } else {
        $('shot-status').textContent = (res && res.message) || '抓取失败';
      }
    } catch (e) {
      $('shot-status').textContent = '抓取异常';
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
        $('login-error').textContent = (res && res.message) || '登录失败';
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

  document.querySelectorAll('.qa-btn').forEach(btn => {
    btn.addEventListener('click', () => triggerAction(btn.dataset.action));
  });
  $('btn-new-chat').addEventListener('click', () => { triggerAction('new_chat'); closeDrawer(); });
  $('btn-refresh-convs').addEventListener('click', () => refreshConversations(false));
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
    showLogin('已安全退出登录');
  });
  $('btn-open-drawer').addEventListener('click', () => {
    $('sidebar').classList.add('open');
    $('drawer-backdrop').classList.add('open');
  });
  $('drawer-backdrop').addEventListener('click', closeDrawer);
  $('btn-screenshot').addEventListener('click', loadScreenshot);
  $('btn-reload-shot').addEventListener('click', loadScreenshot);
  $('btn-close-shot').addEventListener('click', () => $('modal-screenshot').classList.remove('active'));

  checkAuth();
})();
