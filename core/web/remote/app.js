(() => {
  const state = {
    conversations: [],
    projects: [],
    models: [],
    selectedModel: '',
    selectedModelLabel: '',
    pendingAttachments: [],
    collapsedProjects: new Set(),
    isNewChatMode: false,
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
    loadModels();
    loadProjects();
    refreshConversations(true);
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(() => {
      refreshOverview();
      refreshConversations(false);
      if (!state.isNewChatMode && state.activeConvId) {
        fetchMessages(state.activeConvId, false);
      }
    }, 3000);
  }

  function closeDrawer() {
    $('sidebar').classList.remove('open');
    $('drawer-backdrop').classList.remove('open');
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

  async function loadModels() {
    try {
      const res = await api('/api/remote/models');
      if (!res || !res.success || !Array.isArray(res.models)) return;
      state.models = res.models;
      const sel = $('remote-model-select');
      if (!sel) return;
      sel.innerHTML = state.models.map(m => {
        return `<option value="${esc(m.id)}">${esc(m.label)}</option>`;
      }).join('');
      const preferred = (state.selectedModel && state.models.some(m => m.id === state.selectedModel))
        ? state.selectedModel
        : (res.default_model_id && state.models.some(m => m.id === res.default_model_id)
          ? res.default_model_id
          : (state.models[0] ? state.models[0].id : ''));
      if (preferred) {
        sel.value = preferred;
        state.selectedModel = preferred;
        const found = state.models.find(m => m.id === preferred);
        state.selectedModelLabel = found ? found.label : preferred;
      }
    } catch (_) {}
  }

  async function loadProjects() {
    try {
      const res = await api('/api/remote/projects');
      if (!res || !res.success || !Array.isArray(res.projects)) return;
      state.projects = res.projects;
      const sel = $('new-chat-project-select');
      if (!sel) return;
      const opts = ['<option value="">默认项目</option>'];
      state.projects.forEach(p => {
        opts.push(`<option value="${esc(p.id)}">${esc(p.name)}</option>`);
      });
      sel.innerHTML = opts.join('');
    } catch (_) {}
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
      if (autoSelect && !state.isNewChatMode && !state.activeConvId && state.conversations.length > 0) {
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
              <button type="button" class="conv-item ${(!state.isNewChatMode && c.id === state.activeConvId) ? 'active' : ''}" data-id="${esc(c.id)}">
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

  function enterNewChatMode() {
    state.isNewChatMode = true;
    state.activeConvId = '';
    state.activeConvTitle = '';
    state.isRunning = false;
    $('active-conv-title').textContent = '新建对话';
    const projEl = $('active-conv-proj');
    if (projEl) projEl.style.display = 'none';
    const projSel = $('new-chat-project-select');
    if (projSel) projSel.style.display = 'inline-block';

    $('messages-inner').innerHTML = `
      <div class="new-chat-welcome">
        <h2>有什么可以帮你的？</h2>
        <p>选择模型与项目，输入指令或上传附件即可直接发起新对话</p>
      </div>
    `;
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

  function selectConversation(conv) {
    state.isNewChatMode = false;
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
    const projSel = $('new-chat-project-select');
    if (projSel) projSel.style.display = 'none';

    $('messages-inner').innerHTML = '<div class="empty-hint">加载中...</div>';
    renderConvList();
    fetchMessages(conv.id, true);
  }

  async function fetchMessages(convId, reset) {
    try {
      const after = reset ? -1 : state.maxStep;
      const res = await api(`/api/remote/messages?conv_id=${encodeURIComponent(convId)}&after_step=${after}`);
      if (!res || !res.success || state.isNewChatMode || convId !== state.activeConvId) return;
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
      } catch (e) {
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
        const projSel = $('new-chat-project-select');
        const projectId = projSel ? projSel.value : '';
        const res = await api('/api/remote/new_chat', {
          method: 'POST',
          body: JSON.stringify({
            prompt: text,
            project_id: projectId,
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
            project_name: projSel && projSel.selectedIndex > 0 ? projSel.options[projSel.selectedIndex].text : '默认工程',
            is_running: true,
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
            conv_title: state.activeConvTitle,
            attachments: atts,
          }),
        });
        if (res && res.success) {
          input.value = '';
          state.pendingAttachments = [];
          renderAttachments();
          toast('已发送');
          setTimeout(() => {
            if (state.activeConvId) fetchMessages(state.activeConvId, false);
          }, 1200);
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

  $('btn-upload-file').addEventListener('click', () => $('input-remote-file').click());
  $('input-remote-file').addEventListener('change', handleFileSelect);

  $('remote-model-select').addEventListener('change', async (e) => {
    const sel = e.target;
    state.selectedModel = sel.value;
    state.selectedModelLabel = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : sel.value;
    try {
      const res = await api('/api/remote/switch_model', {
        method: 'POST',
        body: JSON.stringify({ id: state.selectedModel, label: state.selectedModelLabel }),
      });
      toast((res && res.message) || `已切换模型：${state.selectedModelLabel}`);
    } catch (_) {}
  });

  $('btn-stop').addEventListener('click', () => triggerAction('stop'));
  $('btn-new-chat').addEventListener('click', enterNewChatMode);
  if ($('btn-new-chat-mobile')) {
    $('btn-new-chat-mobile').addEventListener('click', enterNewChatMode);
  }
  $('btn-manual-refresh').addEventListener('click', () => {
    refreshOverview();
    refreshConversations(false);
    if (!state.isNewChatMode && state.activeConvId) fetchMessages(state.activeConvId, false);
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
