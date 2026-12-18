/**
 * Antigravity 客户端现代化 DOM 实时汉化注入引擎 (Client Runtime)
 * 采用智能上下文语义识别、精确白名单优先与代码/聊天正文沙箱隔离机制
 */
(() => {
    'use strict';

    // 热注入重挂载前先清理上一版本定时器与观察器，避免重复挂钩
    try {
        if (typeof window.__orbitRuntimeCleanup === 'function') {
            window.__orbitRuntimeCleanup();
        }
    } catch (e) {}

    /* --- I18N_CONFIG_PLACEHOLDER --- */

    const exactMap = new Map(Object.entries(TRANSLATIONS_MAP));
    const lowerMap = new Map();
    for (const [k, v] of exactMap.entries()) {
        lowerMap.set(k.toLowerCase(), v);
    }

    const phrases = PHRASE_REPLACEMENTS; // Array of [english, chinese] sorted by length DESC
    const translatedTextMap = new WeakMap(); // 记录每个文本节点最近一次翻译后的值，既高速短路又支持 React 复用节点二次翻译

    // 标签白名单与黑名单定义
    const BLOCKED_TAGS = new Set(['SCRIPT', 'STYLE', 'CODE', 'PRE', 'INPUT', 'TEXTAREA', 'SVG', 'CANVAS', 'SYMBOL', 'PATH']);
    const ALWAYS_TRANSLATE_ROLES = new Set([
        'menu', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'menubar',
        'listbox', 'option', 'combobox', 'dialog', 'tooltip', 'tab', 'button',
        'switch', 'radio', 'radiogroup', 'status', 'alert'
    ]);

    // 真实代码与聊天正文禁区类名
    const BLOCKED_LEAF_CLASSES = [
        'view-lines', 'view-line', 'monaco-editor', 'xterm-screen', 'terminal',
        'markdown-body', 'prose', 'agent-response-content', 'user-query-content'
    ];

    /**
     * 文本规范化：处理空格与特殊标点
     */
    function normalize(str) {
        if (!str) return '';
        return str.replace(/\s+/g, ' ')
                  .replace(/[‘’]/g, "'")
                  .replace(/[“”]/g, '"')
                  .replace(/…/g, '...')
                  .trim();
    }

    // 常用单字动词/动作词白名单 (这些单词极易出现在命令行或代码中，如 apt update && apt install)
    // 强制规则：此类单词仅允许在真正的 UI 按钮、菜单项等直接交互元素中被汉化，绝不污染普通正文与代码！
    const ISOLATED_UI_WORDS = new Set([
        'update', 'install', 'run', 'build', 'test', 'start', 'stop', 'open', 'close',
        'save', 'add', 'edit', 'delete', 'copy', 'view', 'check', 'clear', 'new',
        'next', 'back', 'exit', 'done', 'error', 'info', 'help', 'debug', 'exec',
        'reset', 'undo', 'redo', 'apply', 'cancel', 'status', 'diff', 'format',
        'search', 'filter', 'cut', 'paste', 'load', 'send', 'export', 'import',
        'plan', 'tab', 'app', 'global', 'models', 'around', 'fill', 'fork',
        'grill-me', 'learn', 'btw'
    ]);

    /**
     * 判断当前节点是否为直接交互型 UI 控件 (按钮、链接、菜单项、选项等；穿透内部 span/div 包装层)
     */
    function isDirectUiControl(node) {
        if (!node) return false;
        const el = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
        if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
        if (el.closest) {
            if (el.closest('button, a, option, label, [role="button"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="tab"], [role="option"], [role="switch"], [role="radio"], [data-radix-collection-item]')) {
                return true;
            }
        }
        let cur = el;
        for (let depth = 0; cur && depth < 4; depth++) {
            if (cur.nodeType === Node.ELEMENT_NODE) {
                const tag = cur.tagName;
                if (tag === 'BUTTON' || tag === 'A' || tag === 'OPTION' || tag === 'LABEL') return true;
                const role = (cur.getAttribute('role') || '').toLowerCase();
                if (role === 'button' || role === 'menuitem' || role === 'menuitemcheckbox' || role === 'menuitemradio' || role === 'tab' || role === 'option' || role === 'switch' || role === 'radio') return true;
                const cls = typeof cur.className === 'string' ? cur.className.toLowerCase() : '';
                if (cls.includes('btn') || cls.includes('button') || cls.includes('menu-item') || cls.includes('tab-item')) return true;
            }
            cur = cur.parentElement;
        }
        return false;
    }

    /**
     * 判断当前节点是否属于菜单、弹出框、对话框等必须 100% 汉化的 UI 控件
     */
    function isUiControl(node) {
        let el = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
        let depth = 0;
        while (el && depth < 10) {
            if (el.nodeType === Node.ELEMENT_NODE) {
                const role = el.getAttribute('role');
                if (role && ALWAYS_TRANSLATE_ROLES.has(role.toLowerCase())) return true;

                const cls = el.className;
                if (typeof cls === 'string' && cls) {
                    const cl = cls.toLowerCase();
                    if (cl.includes('menu') || cl.includes('dropdown') || cl.includes('popover') ||
                        cl.includes('tooltip') || cl.includes('dialog') || cl.includes('modal') ||
                        cl.includes('context-menu') || cl.includes('select-item') || cl.includes('btn') ||
                        cl.includes('button') || cl.includes('header') || cl.includes('title') ||
                        cl.includes('artifact') || cl.includes('card') || cl.includes('badge') ||
                        cl.includes('stat') || cl.includes('diff') || cl.includes('summary') ||
                        cl.includes('tool-') || cl.includes('action') || cl.includes('thinking') ||
                        cl.includes('tag') || cl.includes('footer') || cl.includes('bar')) {
                        return true;
                    }
                }

                if (el.hasAttribute('data-radix-popper-content-wrapper') ||
                    el.hasAttribute('data-floating-ui-portal') ||
                    el.hasAttribute('data-floating-ui-focusable') ||
                    el.hasAttribute('data-base-ui-focusable') ||
                    el.hasAttribute('data-popup') ||
                    el.hasAttribute('data-side') ||
                    el.hasAttribute('data-radix-dropdown-menu-content')) {
                    return true;
                }
            }
            el = el.parentElement || (el.parentNode && el.parentNode.host);
            depth++;
        }
        return false;
    }

    /**
     * 智能判定是否位于需要保护的“代码/终端/消息正文禁区”
     * 核心规则：
     * 1. 任何代码 (pre/code)、等宽字体 (font-mono)、终端 (terminal/xterm)、Monaco、输入框、代码高亮标签绝对阻断！优先级最高，绝不被任何外部 UI 控制条绕过！
     * 2. 聊天正文容器内部段落与文本非按钮类元素阻断，防止 AI 正常输出或用户提示词被污染！
     */
    function isHardBlockedContainer(el) {
        if (!el || el.nodeType !== Node.ELEMENT_NODE) return false;
        if (BLOCKED_TAGS.has(el.tagName)) return true;
        if (el.getAttribute && el.getAttribute('contenteditable') === 'true') return true;
        const cls = el.className;
        if (typeof cls === 'string' && cls) {
            const cl = cls.toLowerCase();
            if (
                cl.includes('monaco-editor') ||
                cl.includes('view-lines') ||
                cl.includes('xterm') ||
                cl.includes('code-block')
            ) {
                return true;
            }
        }
        return false;
    }

    function isInsideBlockedZone(node, knownUiControl) {
        let curr = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
        if (!curr) return false;

        // 1. 代码块、富文本编辑器、终端、语法高亮与等宽字体绝对不能汉化，优先级最高！
        if (curr.closest) {
            if (curr.closest('code, pre, kbd, samp, var, textarea, input, svg, canvas, symbol, path, [contenteditable="true"], .monaco-editor, .view-lines, .xterm, .terminal, [data-testid*="terminal"], [data-testid*="run-command"], .font-mono, [class*="font-mono"], [class*="shiki"], [class*="prism"], [class*="hljs"], [class*="token"], [class*="code-block"], [class*="syntax"]')) {
                return true;
            }
        }

        // 兜底向上遍历 (处理 Shadow DOM 或 closest 边界)
        let checkEl = curr;
        let d = 0;
        while (checkEl && d < 12) {
            if (checkEl.nodeType === Node.ELEMENT_NODE) {
                const tag = checkEl.tagName;
                if (BLOCKED_TAGS.has(tag)) return true;
                if (checkEl.getAttribute('contenteditable') === 'true') return true;
                const cls = checkEl.className;
                if (typeof cls === 'string' && cls) {
                    const cl = cls.toLowerCase();
                    if (cl.includes('monaco-editor') || cl.includes('view-lines') || cl.includes('xterm') ||
                        cl.includes('terminal') || cl.includes('font-mono') || cl.includes('code-block') ||
                        cl.includes('syntax') || cl.includes('token') || cl.includes('shiki') ||
                        cl.includes('prism') || cl.includes('hljs')) {
                        return true;
                    }
                }
                const testId = checkEl.getAttribute('data-testid');
                if (testId && (testId.includes('terminal') || testId.includes('run-command') || testId.includes('code'))) {
                    return true;
                }
            }
            checkEl = checkEl.parentElement || (checkEl.parentNode && checkEl.parentNode.host);
            d++;
        }

        // 2. 聊天正文区域与 Markdown 生成内容禁区 (AI 输出与用户消息段落，非 UI 控件)
        if (curr.closest) {
            const insideChat = curr.closest('[data-testid="conversation-view"], [data-testid="autoscroll-viewport"], .prose, .markdown-body, [data-role="message-body"]');
            if (insideChat) {
                const isInteractive = curr.closest('button, a, [role="button"], [role="menuitem"], [role="menu"], [role="listbox"], [role="option"], [role="dialog"], [role="tab"], [role="switch"], [data-floating-ui-portal], [data-radix-popper-content-wrapper], [data-base-ui-portal], [data-testid*="button"], [data-testid*="toggle"], [data-testid*="collapsible"]');
                if (!isInteractive) {
                    return true;
                }
            }
        }

        // 3. 检查类名白名单控件 (只有真正的按钮、菜单、弹层等 UI 控件才允许汉化)
        if (knownUiControl === true || (knownUiControl === undefined && isUiControl(node))) {
            return false;
        }

        // 4. 用户消息正文、智能体普通文字正文禁区
        let depth = 0;
        while (curr && depth < 10) {
            if (curr.nodeType === Node.ELEMENT_NODE) {
                const cls = curr.className;
                if (typeof cls === 'string' && cls) {
                    for (const blocked of BLOCKED_LEAF_CLASSES) {
                        if (cls.includes(blocked)) return true;
                    }
                }

                // 阻断明确标记了用户文本正文的角色
                const dataRole = curr.getAttribute('data-role');
                if (dataRole && /^(message-body|user-text|code-content)$/i.test(dataRole)) return true;
            }
            curr = curr.parentElement || (curr.parentNode && curr.parentNode.host);
            depth++;
        }
        return false;
    }

    /**
     * 规范化时间时长显示，例如 "6 days, 23 hours" -> "6 天 23 小时", "1m" -> "1 分钟", "5s" -> "5 秒"
     */
    function formatDuration(dur) {
        if (!dur) return '';
        let s = dur.trim();
        s = s.replace(/(\d+)\s*(?:days?|d)\b/gi, '$1 天')
             .replace(/(\d+)\s*(?:hours?|hrs?|h)\b/gi, IS_TRADITIONAL ? '$1 小時' : '$1 小时')
             .replace(/(\d+)\s*(?:minutes?|mins?|m)\b/gi, IS_TRADITIONAL ? '$1 分鐘' : '$1 分钟')
             .replace(/(\d+)\s*(?:seconds?|secs?|s)\b/gi, '$1 秒')
             .replace(/,\s*/g, ' ')
             .replace(/\s+/g, ' ')
             .trim();
        return s;
    }

    /**
     * 处理快捷键组合文本，例如 "Copy (Ctrl+C)"
     */
    function translateShortcut(text) {
        if (!text) return null;
        const match = text.match(/^(.+?)\s*\((Ctrl|Cmd|Alt|Shift|⌘|⌥|⇧|⌃)\+?([^)]*)\)$/i);
        if (match) {
            const prefix = normalize(match[1]);
            const trans = exactMap.get(prefix) || lowerMap.get(prefix.toLowerCase());
            if (trans) {
                return `${trans} (${match[2]}${match[3] ? '+' + match[3] : ''})`;
            }
        }
        return null;
    }

    /**
     * 核心翻译算法：精确匹配 -> 规则匹配 -> 长句滑动替换
     */
    function translateString(raw, node = null) {
        if (typeof IS_ENGLISH !== 'undefined' && IS_ENGLISH) return null;
        if (!raw || raw.length < 1) return null;
        // 极速短路：不含任何英文字母的文本（如已汉化中文、纯数字/符号）直接跳过，零查表开销
        if (!/[A-Za-z]/.test(raw)) return null;
        const norm = normalize(raw);
        if (!norm) return null;

        const lower = norm.toLowerCase();

        // 关键隔离：常用单字动作词 (如 update, install, run) 极易出现在命令行或代码中 (如 apt update && apt install)
        // 此类单字仅允许在真正的 UI 按钮、菜单项或属性中汉化，绝对禁止在普通文本/代码节点上触发！
        if (ISOLATED_UI_WORDS.has(lower)) {
            if (node && !isDirectUiControl(node)) {
                return null;
            }
        }

        // 1. 快捷键检测
        const shortcut = translateShortcut(norm);
        if (shortcut) return shortcut;

        // 2. 精确字典匹配
        if (exactMap.has(norm)) return exactMap.get(norm);
        if (lowerMap.has(lower)) return lowerMap.get(lower);

        // 3. 动态模式规则匹配 (Pattern Matching)
        // 3.1 "Learn more about ..." 支持单字或带 ⓘ 图标及参数
        if (/^Learn more about$/i.test(norm)) {
            return IS_TRADITIONAL ? '瞭解更多關於' : '了解更多关于';
        }
        if (/^Learn more about\s+(.+)$/i.test(norm)) {
            return norm.replace(/^Learn more about\s+(.+)$/i, (match, param) => {
                let p = param.trim();
                let icon = '';
                if (p.endsWith('ⓘ') || p.endsWith('(i)')) {
                    icon = ' ⓘ';
                    p = p.replace(/(ⓘ|\(i\))$/, '').trim();
                }
                const transParam = exactMap.get(p) || lowerMap.get(p.toLowerCase()) || p;
                return (IS_TRADITIONAL ? `瞭解更多關於 ${transParam} 的詳細資訊` : `了解更多关于 ${transParam} 的详细信息`) + icon;
            });
        }

        // 3.2 刷新限制倒计时匹配
        if (/^Refreshes in (\d+)\s*(days?|hours?|minutes?),?\s*(\d+)?\s*(hours?|minutes?)?\.?$/i.test(norm)) {
            return norm.replace(/(\d+)\s*days?/gi, '$1 天')
                       .replace(/(\d+)\s*hours?/gi, IS_TRADITIONAL ? '$1 小時' : '$1 小时')
                       .replace(/(\d+)\s*minutes?/gi, IS_TRADITIONAL ? '$1 分鐘' : '$1 分钟')
                       .replace(/Refreshes in/gi, IS_TRADITIONAL ? '將於' : '将在')
                       .replace(/$/gi, IS_TRADITIONAL ? '後更新' : '后刷新');
        }

        // 3.3 限额完全刷新语句匹配 (e.g. "You have used some of your weekly limit, it will fully refresh in 6 days, 23 hours.")
        if (/^You have (used some of|used all of|reached)\s+(?:your\s+)?(.+?),\s*it will fully refresh in\s+(.+?)\.?$/i.test(norm)) {
            const m = norm.match(/^You have (used some of|used all of|reached)\s+(?:your\s+)?(.+?),\s*it will fully refresh in\s+(.+?)\.?$/i);
            const action = m[1].toLowerCase();
            const quotaType = m[2].trim();
            const rawTime = m[3].trim();
            const formattedTime = formatDuration(rawTime);

            const quotaMap = {
                'weekly limit': IS_TRADITIONAL ? '每週限額' : '每周限额',
                '5-hour limit': IS_TRADITIONAL ? '五小時限額' : '五小时限额',
                '5-hour limit remaining': IS_TRADITIONAL ? '五小時剩餘限額' : '五小时剩余限额',
                'model quota': IS_TRADITIONAL ? '模型配額' : '模型配额'
            };
            const transQuota = quotaMap[quotaType.toLowerCase()] || exactMap.get(quotaType) || lowerMap.get(quotaType.toLowerCase()) || quotaType;

            if (action === 'used some of') {
                return IS_TRADITIONAL ? `您已使用部分 ${transQuota}，將於 ${formattedTime} 後完全重新整理。` : `您已使用部分 ${transQuota}，将于 ${formattedTime} 后完全刷新。`;
            } else {
                return IS_TRADITIONAL ? `您的 ${transQuota} 已達上限，將於 ${formattedTime} 後完全重新整理。` : `您的 ${transQuota} 已达上限，将于 ${formattedTime} 后完全刷新。`;
            }
        }

        // 3.4 "... Remaining" 模式匹配 (e.g. "Weekly Limit Remaining", "五小时限制 Remaining")
        if (/^(.+?)\s+Remaining$/i.test(norm)) {
            const prefix = norm.replace(/\s+Remaining$/i, '').trim();
            const transPrefix = exactMap.get(prefix) || lowerMap.get(prefix.toLowerCase()) || prefix;
            return IS_TRADITIONAL ? `${transPrefix} 剩餘` : `${transPrefix} 剩余`;
        }

        // 3.5 版本号匹配
        if (/^Version\s+([\d.]+)$/i.test(norm)) {
            return norm.replace(/^Version\s+([\d.]+)$/i, '版本 $1');
        }

        // 3.6 相对时间格式 "5m", "2h", "3d"
        if (/^(\d+)(s|m|h|d|w|mo|yr)$/i.test(norm)) {
            const units = {
                s: '秒前', m: IS_TRADITIONAL ? '分鐘前' : '分钟前',
                h: IS_TRADITIONAL ? '小時前' : '小时前', d: '天前',
                w: IS_TRADITIONAL ? '週前' : '周前', mo: IS_TRADITIONAL ? '個月前' : '个月前', yr: '年前'
            };
            return norm.replace(/^(\d+)(s|m|h|d|w|mo|yr)$/i, (_, num, u) => num + (units[u.toLowerCase()] || u));
        }

        // 3.7 工作时长 "Worked for 1m", "Worked for 45s"
        if (/^Worked for\s+(.+)$/i.test(norm)) {
            const dur = norm.replace(/^Worked for\s+/i, '').trim();
            return `已工作 ${formatDuration(dur)}`;
        }

        // 3.8 思考时长 "Thinking for 5s", "Thought for 12s", "Thought for X seconds"
        if (/^(?:Thinking|Thought) for\s+(.+)$/i.test(norm)) {
            const dur = norm.replace(/^(?:Thinking|Thought) for\s+/i, '').trim();
            return `已思考 ${formatDuration(dur)}`;
        }

        // 3.9 文件浏览统计 "Explored 2 files", "Explored 1 file"
        if (/^Explored\s+(\d+)\s+files?$/i.test(norm)) {
            const m = norm.match(/^Explored\s+(\d+)\s+files?$/i);
            return IS_TRADITIONAL ? `已瀏覽 ${m[1]} 個檔案` : `已浏览 ${m[1]} 个文件`;
        }
        if (/^Explored\s+(.+)$/i.test(norm)) {
            const target = norm.replace(/^Explored\s+/i, '').trim();
            const transTarget = exactMap.get(target) || lowerMap.get(target.toLowerCase()) || target;
            return IS_TRADITIONAL ? `已瀏覽 ${transTarget}` : `已浏览 ${transTarget}`;
        }

        // 3.10 分支与版本差异 "Branch main", "All changes since origin/main"
        if (/^Branch\s+([a-zA-Z0-9_\-./]+)$/i.test(norm)) {
            const b = norm.match(/^Branch\s+([a-zA-Z0-9_\-./]+)$/i)[1];
            return `分支 ${b}`;
        }
        if (/^All changes since\s+(.+)$/i.test(norm)) {
            const ref = norm.replace(/^All changes since\s+/i, '').trim();
            return IS_TRADITIONAL ? `自 ${ref} 以來的所有變更` : `自 ${ref} 以来的所有变更`;
        }

        // 3.11 继承权限语句匹配
        if (/^Inherits your\s+(.+?)\s+when working in this project\.?$/i.test(norm)) {
            const m = norm.match(/^Inherits your\s+(.+?)\s+when working in this project\.?$/i);
            const perm = m[1].trim();
            const transPerm = exactMap.get(perm) || lowerMap.get(perm.toLowerCase()) || (perm.includes('全局') || perm.includes('全域') ? perm : (IS_TRADITIONAL ? '全域權限' : '全局权限'));
            return IS_TRADITIONAL ? `在此專案中工作時繼承您的 ${transPerm}。` : `在此项目中工作时继承您的 ${transPerm}。`;
        }
        if (/^Also includes\s+(.+?)\s+when working in this project\.?(?:\s*Learn more\.?)?$/i.test(norm)) {
            const m = norm.match(/^Also includes\s+(.+?)\s+when working in this project\.?(?:\s*Learn more\.?)?$/i);
            const perm = m[1].trim();
            const transPerm = exactMap.get(perm) || lowerMap.get(perm.toLowerCase()) || (perm.includes('全局') || perm.includes('全域') ? perm : (IS_TRADITIONAL ? '全域權限' : '全局权限'));
            return IS_TRADITIONAL ? `在此專案中工作時同樣包含 ${transPerm}。瞭解更多。` : `在此项目中工作时同样包含 ${transPerm}。了解更多。`;
        }

        // 3.12 浏览器子代理与插件目录残片匹配
        if (/Browse and enable plugins from the\s*(?:基于 Google 构建|基於 Google 構建|Built on Google)\s*catalog\.?/i.test(norm)) {
            return IS_TRADITIONAL ? '瀏覽並啟用「基於 Google 構建」目錄中的外掛程式。' : '浏览并启用“基于 Google 构建”目录中的插件。';
        }
        if (/to be installed\.\s*The browser subagent can be invoked by typing/i.test(norm)) {
            return norm.replace(/to be installed\.\s*The browser subagent can be invoked by typing/gi, IS_TRADITIONAL ? '。您可以透過在對話框中輸入' : '。您可以通过在对话框中输入');
        }
        if (/in the conversation input box\.?/i.test(norm)) {
            return norm.replace(/in the conversation input box\.?/gi, IS_TRADITIONAL ? ' 來呼叫瀏覽器子代理。' : ' 来调用浏览器子代理。');
        }

        // 3.13 智能体工具计数 "X tools enabled"
        if (/^(\d+)\s+tools?\s+enabled$/i.test(norm)) {
            return norm.replace(/^(\d+)\s+tools?\s+enabled$/i, IS_TRADITIONAL ? '$1 個工具已啟用' : '$1 个工具已启用');
        }

        // 3.14 确认删除项目弹窗
        if (/^Are you sure you want to delete (the |this )?project (.+?)\??$/i.test(norm)) {
            return norm.replace(/^Are you sure you want to delete (the |this )?project (.+?)\??$/i, (_, __, name) => {
                return IS_TRADITIONAL ? `您確定要刪除專案 ${name} 嗎？` : `您确定要删除项目 ${name} 吗？`;
            });
        }

        // 3.15 代码变更统计 "X files changed", "1 file changed"
        if (/^(\d+)\s+files?\s+changed\b/i.test(norm)) {
            return norm.replace(/^(\d+)\s+files?\s+changed\b/i, (_, num) => {
                return IS_TRADITIONAL ? `${num} 個檔案已變更` : `${num} 个文件已修改`;
            });
        }
        if (/files?\s+changed/i.test(norm)) {
            return norm.replace(/files?\s+changed/gi, IS_TRADITIONAL ? '個檔案已變更' : '个文件已修改');
        }

        // 3.16 2.38.0 新增动态文案（配额百分比、对比度警告、侧栏计数、Cookie 删除错误）
        if (/^(\d+)%\s+left$/i.test(norm)) {
            return norm.replace(/^(\d+)%\s+left$/i, IS_TRADITIONAL ? '剩餘 $1%' : '剩余 $1%');
        }
        if (/^Low contrast ratio \(([\d.]+):1\)\. Text may be hard to read\.?$/i.test(norm)) {
            return norm.replace(/^Low contrast ratio \(([\d.]+):1\)\. Text may be hard to read\.?$/i,
                IS_TRADITIONAL ? '對比度較低 ($1:1)，文字可能難以辨認。' : '对比度较低 ($1:1)，文字可能难以辨认。');
        }
        if (/^Show more \((\d+)\)$/i.test(norm)) {
            return norm.replace(/^Show more \((\d+)\)$/i, IS_TRADITIONAL ? '顯示更多 ($1)' : '显示更多 ($1)');
        }
        if (/^Show submitted \((\d+)\)$/i.test(norm)) {
            return norm.replace(/^Show submitted \((\d+)\)$/i, IS_TRADITIONAL ? '顯示已提交 ($1)' : '显示已提交 ($1)');
        }
        if (/^Show all \((\d+)\)$/i.test(norm)) {
            return norm.replace(/^Show all \((\d+)\)$/i, IS_TRADITIONAL ? '顯示全部 ($1)' : '显示全部 ($1)');
        }
        if (/^Hide non-admin \((\d+)\)$/i.test(norm)) {
            return norm.replace(/^Hide non-admin \((\d+)\)$/i, IS_TRADITIONAL ? '隱藏非管理員 ($1)' : '隐藏非管理员 ($1)');
        }
        if (/^Couldn't delete cookies for\s+(.+)$/i.test(norm)) {
            return norm.replace(/^Couldn't delete cookies for\s+(.+)$/i, IS_TRADITIONAL ? '無法刪除 $1 的 Cookie' : '无法删除 $1 的 Cookie');
        }

        // 4. 长句滑动替换 (仅针对长度 >= 15 的文本，避免短词无意义遍历全量短语表)
        if (norm.length < 15) return null;

        let modified = raw;
        let matchedPhrase = false;
        for (const [en, cn] of phrases) {
            if (en.length >= 15 && modified.includes(en)) {
                modified = modified.split(en).join(cn);
                matchedPhrase = true;
            }
        }
        if (matchedPhrase) return modified;

        if (norm !== raw) {
            let modifiedNorm = norm;
            let matchedNorm = false;
            for (const [en, cn] of phrases) {
                if (en.length >= 15 && modifiedNorm.includes(en)) {
                    modifiedNorm = modifiedNorm.split(en).join(cn);
                    matchedNorm = true;
                }
            }
            if (matchedNorm) return modifiedNorm;
        }

        return null;
    }

    /**
     * 翻译 DOM 元素及其属性
     */
    function translateElement(el) {
        if (!el) return;

        // 1. 属性翻译 (placeholder, title, aria-label, data-tooltip)
        // 允许输入框/文本域翻译 placeholder/aria-label/title（仅改提示属性，绝不触碰用户输入值 .value）
        const isInputHintHost = el.tagName === 'INPUT' || el.tagName === 'TEXTAREA';
        const isControl = isUiControl(el);
        if (isInputHintHost || isControl || !isInsideBlockedZone(el, isControl)) {
            for (const attr of ['placeholder', 'title', 'aria-label', 'data-tooltip']) {
                const val = el.getAttribute(attr);
                if (val) {
                    // 属性值允许单字动词直接翻译（传入 null 跳过正文单字限制）
                    const trans = translateString(val, null);
                    if (trans && trans !== val) {
                        el.setAttribute(attr, trans);
                    }
                }
            }
        }

        // 2. 硬阻断容器（代码块、编辑器、终端、SVG 等）直接短路，不再递归海量子节点
        if (isHardBlockedContainer(el)) return;
        if (el.shadowRoot) translateNode(el.shadowRoot);
        for (const child of el.childNodes) {
            translateNode(child);
        }
    }

    /**
     * 递归分发翻译节点
     */
    function translateNode(node) {
        if (!node) return;

        try {
            if (node.nodeType === Node.TEXT_NODE) {
                const original = node.nodeValue;
                if (!original || original.trim().length < 1) return;
                if (translatedTextMap.get(node) === original) return;

                // 骨架屏占位与禁区过滤
                if (original.toLowerCase().includes('pack.info')) {
                    translatedTextMap.set(node, original);
                    return;
                }
                if (isInsideBlockedZone(node)) {
                    translatedTextMap.set(node, original);
                    return;
                }

                const trans = translateString(original, node);
                if (trans && trans !== original) {
                    node.nodeValue = trans;
                    translatedTextMap.set(node, trans);
                } else {
                    // 缓存未命中词库的原文，避免同一文本节点在后续全页巡检时重复跑正则与短语匹配
                    translatedTextMap.set(node, original);
                }
            } else if (node.nodeType === Node.ELEMENT_NODE) {
                translateElement(node);
            }
        } catch (e) {
            // 静默安全保护，绝不中断主进程
        }
    }

    /**
     * 自动拦截并彻底隐藏顶部及界面各处的“打开 / 安装 IDE”多余按钮
     */
    function removeIdeHeaderButtons(scope = document) {
        if (!scope || !scope.querySelectorAll) return;
        try {
            const targets = scope.querySelectorAll('button, a, [role="button"]');
            for (const el of targets) {
                if (el.closest && el.closest('#antigravity-orbit-overview-card, [data-orbit-overview-guard="true"]')) continue;
                const text = (el.textContent || '').trim();
                const aria = (el.getAttribute('aria-label') || '').trim();
                const title = (el.getAttribute('title') || '').trim();

                if (/^(?:Overview|概览|概覽)$/i.test(text) || /(?:Overview|概览|概覽)/i.test(aria) || /(?:Overview|概览|概覽)/i.test(title)) {
                    continue;
                }

                const isIdeButton =
                    text === 'Open IDE' || text === '打开 IDE' || text === '開啟 IDE' ||
                    text === 'Install IDE' || text === '安装 IDE' || text === '安裝 IDE' ||
                    text === 'Open in IDE' || text === '在 IDE 中打开' || text === '在 IDE 中開啟' ||
                    text === '打开IDE' || text === '安装IDE' || text === '開啟IDE' || text === '安裝IDE' ||
                    text.includes('Open IDE') || text.includes('Install IDE') ||
                    aria.includes('Open IDE') || aria.includes('Install IDE') ||
                    title.includes('Open IDE') || title.includes('Install IDE');

                if (isIdeButton) {
                    el.style.setProperty('display', 'none', 'important');
                    el.style.setProperty('visibility', 'hidden', 'important');
                    el.style.setProperty('width', '0', 'important');
                    el.style.setProperty('height', '0', 'important');
                    el.style.setProperty('margin', '0', 'important');
                    el.style.setProperty('padding', '0', 'important');
                    el.setAttribute('data-ide-hidden', 'true');

                    // 如果父容器仅容纳此 IDE 按钮，连同父容器一同隐藏，彻底防止留下空白占位
                    const parent = el.parentElement;
                    if (parent && parent.children && parent.children.length === 1 && !parent.classList.contains('min-w-0')) {
                        parent.style.setProperty('display', 'none', 'important');
                    }
                }
            }
        } catch (e) {}
    }

    /**
     * 注入全局隐藏 IDE 按钮强力样式规则
     */
    function injectIdeHidingStyle(doc = document) {
        if (!doc) return;
        const target = doc.head || doc;
        if (!target) return;
        if ((doc.getElementById && doc.getElementById('antigravity-ide-hider-style')) ||
            (doc.querySelector && doc.querySelector('#antigravity-ide-hider-style'))) return;
        try {
            const style = (doc.ownerDocument || document).createElement('style');
            style.id = 'antigravity-ide-hider-style';
            style.textContent = `
                [data-ide-hidden="true"],
                button[aria-label*="Install IDE" i],
                button[aria-label*="Open IDE" i],
                button[aria-label*="安装 IDE"],
                button[aria-label*="安裝 IDE"],
                button[aria-label*="打开 IDE"],
                button[aria-label*="開啟 IDE"],
                button[title*="Install IDE" i],
                button[title*="Open IDE" i],
                button[title*="安装 IDE"],
                button[title*="安裝 IDE"],
                button[title*="打开 IDE"],
                button[title*="開啟 IDE"],
                a[href*="antigravity-ide"],
                a[href*="ide-install"] {
                    display: none !important;
                    visibility: hidden !important;
                    width: 0 !important;
                    height: 0 !important;
                    margin: 0 !important;
                    padding: 0 !important;
                    border: none !important;
                    pointer-events: none !important;
                }
            `;
            target.appendChild(style);
        } catch (e) {}
    }

    /**
     * =========================================================================
     * 紧凑代码视野排版模式 (Compact UI Mode)
     * =========================================================================
     */
    function injectCompactUiStyle(doc = document) {
        if (!doc) return;
        const target = doc.head || doc;
        if (!target) return;
        if ((doc.getElementById && doc.getElementById('antigravity-compact-ui-style')) ||
            (doc.querySelector && doc.querySelector('#antigravity-compact-ui-style'))) return;
        try {
            const style = (doc.ownerDocument || document).createElement('style');
            style.id = 'antigravity-compact-ui-style';
            style.textContent = `
                /* Antigravity Compact UI Mode - 紧凑代码视野排版模式 */
                .agent-response-content, .user-query-content {
                    padding-top: 6px !important;
                    padding-bottom: 6px !important;
                }
                [data-testid*="tool-call"], .tool-call-container, .thinking-container, div[class*="tool-call-"], div[class*="thinking-"] {
                    margin-top: 4px !important;
                    margin-bottom: 4px !important;
                    padding-top: 4px !important;
                    padding-bottom: 4px !important;
                }
                pre, code, .monaco-editor {
                    line-height: 1.45 !important;
                }
                [data-testid*="chat-message"], div[class*="message-wrapper"], div[class*="chat-item"] {
                    padding-top: 4px !important;
                    padding-bottom: 4px !important;
                    margin-top: 2px !important;
                    margin-bottom: 2px !important;
                }
            `;
            target.appendChild(style);
        } catch (e) {}
    }

    /**
     * =========================================================================
     * 极简顶栏与侧栏模式 (Clean Sidebar and Top Menu)
     * 1. 隐藏顶栏中的 文件、视图、窗口 菜单项
     * 2. 隐藏左侧边栏顶部第一行：反重力图标、侧栏折叠按钮、前进/后退、后台/辅助面板图标
     * 3. 隐藏左侧边栏快捷操作：新建对话、对话历史、计划任务及分割线
     * 4. 隐藏左侧边栏底部的设置按钮，将设置按钮移至左上角原“文件”菜单所在位置
     * =========================================================================
     */
    function injectCleanSidebarStyle(doc = document) {
        if (!doc) return;
        const target = doc.head || doc;
        if (!target) return;
        if ((doc.getElementById && doc.getElementById('antigravity-clean-sidebar-style')) ||
            (doc.querySelector && doc.querySelector('#antigravity-clean-sidebar-style'))) return;
        try {
            const style = (doc.ownerDocument || document).createElement('style');
            style.id = 'antigravity-clean-sidebar-style';
            style.textContent = `
                /* 1. 隐藏旧版 2.36/2.38 顶部原生菜单栏中的 文件、视图、窗口 菜单项 (保留第一个 Antigravity 及新设置按钮与额度胶囊) */
                [data-testid="title-menu-bar"] > div.relative:not(:first-child):not(#antigravity-top-settings-wrapper):not(#antigravity-quota-root) {
                    display: none !important;
                }

                /* 2. 隐藏左侧边栏顶部多余浮动图标，兼容 2.42+ app-logo-menu-trigger 且绝不误伤 overview-panel-settled-sentinel */
                div.absolute.left-0.top-0:not(:has([data-testid="app-logo-menu-trigger"])):not(:has([data-testid="overview-panel-settled-sentinel"])),
                div.absolute.left-0.top-0:has([data-testid="app-logo-menu-trigger"]) > div > div:not(#antigravity-top-settings-wrapper),
                [data-testid="sidebar-toggle"],
                [data-testid="sidebar-search-button"],
                [data-testid="app-icon-new-conversation-button"] {
                    display: none !important;
                }

                /* 2b. 2.42+ 存在 app-logo-menu-trigger 时，保留左侧顶栏紧凑占位高度，避免项目列表与左上角 Logo+设置按钮重叠 */
                body:has([data-testid="app-logo-menu-trigger"]) .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div.shrink-0:first-child {
                    display: flex !important;
                    height: 44px !important;
                    min-height: 44px !important;
                }

                /* 3. 隐藏侧边栏顶部快捷操作（新建对话、历史、自动化、插件）及旧版空白占位，严格排除设置弹窗侧栏 settings-sidebar */
                body:not(:has([data-testid="app-logo-menu-trigger"])) .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div.shrink-0:first-child,
                body:not(:has([data-testid="app-logo-menu-trigger"])) .bg-sidebar:not([data-testid="settings-sidebar"]) > div.shrink-0.flex.items-center.pr-2,
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:has([data-testid="new-conversation-button"]),
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:has([data-testid="history-button"]),
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:has([data-testid="automations-button"]),
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:has([data-testid="sidebar-navigation-items"]),
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:has(a[href="/customizations"]) {
                    display: none !important;
                }

                /* 隐藏快捷操作与项目列表之间、以及项目列表与底部设置之间的分割线 */
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div.h-px,
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div.mx-2.h-px {
                    display: none !important;
                }

                /* 4. 仅当左上角设置按钮成功挂载后才隐藏左下角设置按钮，彻底杜绝未来改版导致双设置入口同时消失 */
                html.orbit-top-settings-mounted .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:has([data-testid="settings-button"]),
                html.orbit-top-settings-mounted .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div:last-child:has([data-testid="settings-button"]) {
                    display: none !important;
                }

                /* 5. 消除项目列表上方多余的留白，紧凑优雅展示项目列表 */
                .bg-sidebar.flex-col:not([data-testid="settings-sidebar"]) > div.flex-1.min-h-0 {
                    padding-top: 4px !important;
                }

                /* 6. 顶部设置按钮精致微调 (兼容 2.36/2.38 菜单栏与 2.42+ 顶栏明暗双主题) */
                #antigravity-top-settings-wrapper {
                    display: inline-flex !important;
                    align-items: center;
                    position: relative;
                    user-select: none;
                    -webkit-app-region: no-drag;
                    app-region: no-drag;
                    margin-left: 4px;
                }
                #antigravity-top-settings-btn {
                    display: inline-flex;
                    align-items: center;
                    gap: 5px;
                    padding: 0 8px;
                    height: 28px;
                    border-radius: 8px;
                    font-size: 12.5px;
                    font-weight: 500;
                    line-height: 1;
                    cursor: pointer;
                    background: transparent;
                    border: none;
                    outline: none;
                    color: inherit;
                    opacity: 0.82;
                    transition: background-color 0.15s ease, opacity 0.15s ease;
                }
                #antigravity-top-settings-btn:hover {
                    background-color: color-mix(in srgb, currentColor 10%, transparent);
                    opacity: 1;
                }

                /* 7. 精简界面保护：绝不隐藏右上角「概览」卡片与 Orbit 实时概览组件 */
                [data-orbit-overview-guard="true"],
                #antigravity-orbit-overview-card {
                    display: block !important;
                    visibility: visible !important;
                }
            `;
            target.appendChild(style);
        } catch (e) {}
    }

    function mountTopSettingsButton(doc = document) {
        if (!doc) return;
        // 若侧边栏当前处于收缩状态，先自动展开保证项目与对话列表正常可视
        try {
            const toggleBtn = doc.querySelector('[data-testid="sidebar-toggle"]');
            if (toggleBtn && toggleBtn.getAttribute('aria-expanded') === 'false') {
                toggleBtn.click();
            }
        } catch (e) {}

        const existing = doc.getElementById('antigravity-top-settings-wrapper');
        if (existing) {
            // 校验已挂载节点是否仍可见，若父容器被隐藏或已脱离 DOM 则移除重挂
            let isVis = existing.isConnected;
            if (isVis && typeof window !== 'undefined' && window.getComputedStyle) {
                try {
                    const r = existing.getBoundingClientRect();
                    const st = window.getComputedStyle(existing);
                    if (st.display === 'none' || st.visibility === 'hidden' || (r.width === 0 && r.height === 0)) {
                        isVis = false;
                    }
                } catch (e) {}
            }
            if (isVis) {
                if (doc.documentElement && doc.documentElement.classList && typeof doc.documentElement.classList.add === 'function') {
                    doc.documentElement.classList.add('orbit-top-settings-mounted');
                }
                return;
            }
            try { existing.remove(); } catch (e) {}
        }

        // 按版本优先级查找顶栏挂载点：
        // 1) 2.36/2.38 原生顶栏 [data-testid="title-menu-bar"]
        // 2) 2.42.0+ 左上角应用菜单触发器 [data-testid="app-logo-menu-trigger"]
        // 3) 兜底：可见的 div.absolute.left-0.top-0 标题容器
        const titleBar = doc.querySelector('[data-testid="title-menu-bar"]');
        const logoMenuBtn = doc.querySelector('[data-testid="app-logo-menu-trigger"]');
        const absTopBar = doc.querySelector('div.absolute.left-0.top-0:not(:has([data-testid="overview-panel-settled-sentinel"]))');
        const absHidden = !!(absTopBar && typeof window !== 'undefined' && window.getComputedStyle && window.getComputedStyle(absTopBar).display === 'none');
        const titleSpan = (!absHidden && absTopBar)
            ? (absTopBar.querySelector('span.font-semibold') ||
               Array.from(absTopBar.querySelectorAll('*')).find(el => (el.textContent || '').trim() === 'Antigravity'))
            : null;

        if (!titleBar && !logoMenuBtn && !titleSpan) {
            if (doc.documentElement && doc.documentElement.classList && typeof doc.documentElement.classList.remove === 'function') {
                doc.documentElement.classList.remove('orbit-top-settings-mounted');
            }
            return;
        }

        const isEn = typeof IS_ENGLISH !== 'undefined' && IS_ENGLISH;
        const isTw = typeof IS_TRADITIONAL !== 'undefined' && IS_TRADITIONAL;
        const wrapper = doc.createElement('div');
        wrapper.id = 'antigravity-top-settings-wrapper';
        wrapper.className = 'relative flex items-center text-secondary-foreground';
        wrapper.setAttribute('data-no-drag', '');
        wrapper.innerHTML = `
            <button id="antigravity-top-settings-btn" type="button" title="${isEn ? 'Open Settings (Ctrl+,)' : (isTw ? '開啟設定 (Ctrl+,)' : '打开设置 (Ctrl+,)')}">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="opacity: 0.9;">
                    <circle cx="12" cy="12" r="3"></circle>
                    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path>
                </svg>
                <span>${isEn ? 'Settings' : (isTw ? '設定' : '设置')}</span>
            </button>
        `;

        if (titleBar) {
            const firstItem = titleBar.querySelector('div.relative');
            if (firstItem) firstItem.after(wrapper);
            else titleBar.appendChild(wrapper);
        } else if (logoMenuBtn) {
            logoMenuBtn.after(wrapper);
        } else if (titleSpan) {
            titleSpan.after(wrapper);
        }

        if (doc.documentElement && doc.documentElement.classList && typeof doc.documentElement.classList.add === 'function') {
            doc.documentElement.classList.add('orbit-top-settings-mounted');
        }

        const btn = wrapper.querySelector('#antigravity-top-settings-btn');
        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            const realSettingsBtn = doc.querySelector('[data-testid="settings-button"]');
            if (realSettingsBtn) {
                realSettingsBtn.click();
            } else {
                window.dispatchEvent(new KeyboardEvent('keydown', { key: ',', ctrlKey: true, metaKey: true, bubbles: true }));
            }
        });
    }

    /**
     * =========================================================================
     * 顶部标题栏实时模型额度胶囊组件 (Top-Right Live Model Quota Badge)
     * =========================================================================
     */
    let latestQuotaData = null;
    let isFetchingQuota = false;
    let lastFetchTime = null;
    let quotaPollTimer = null;
    let overviewPollTimer = null;
    let latestOverviewSummary = null;
    let lastOverviewFetchTs = 0;
    let lastOverviewConvKey = '';
    let overviewSwitchDebounceTimer = null;

    function injectQuotaBadgeStyle(doc = document) {
        if (!doc || !doc.head || doc.getElementById('antigravity-quota-style')) return;
        try {
            const style = doc.createElement('style');
            style.id = 'antigravity-quota-style';
            style.textContent = `
                @keyframes ag-spin { 100% { transform: rotate(360deg); } }
                @keyframes ag-popover-in {
                    from { opacity: 0; transform: translateY(-4px) scale(0.98); }
                    to { opacity: 1; transform: translateY(0) scale(1); }
                }
                #antigravity-quota-root {
                    display: inline-flex;
                    align-items: center;
                    margin-left: auto;
                    margin-right: 145px;
                    height: 26px;
                    z-index: 99999;
                    -webkit-app-region: no-drag !important;
                    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Microsoft YaHei", sans-serif;
                    position: relative;
                    user-select: none;
                }
                .ag-quota-pill {
                    display: inline-flex;
                    align-items: center;
                    gap: 7px;
                    padding: 2px 12px;
                    height: 24px;
                    border-radius: 12px;
                    background: rgba(0, 0, 0, 0.05) !important;
                    border: 1px solid rgba(0, 0, 0, 0.12) !important;
                    font-size: 11.5px;
                    font-weight: 600;
                    color: #0f172a !important;
                    cursor: pointer;
                    box-sizing: border-box;
                    transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
                    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05), inset 0 1px 0 rgba(255, 255, 255, 0.8);
                    opacity: 1 !important;
                }
                .ag-quota-pill:hover {
                    background: rgba(0, 0, 0, 0.09) !important;
                    border-color: rgba(0, 0, 0, 0.22) !important;
                    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.1), inset 0 1px 0 rgba(255, 255, 255, 0.9);
                    color: #0f172a !important;
                    transform: translateY(-0.5px);
                }
                .ag-quota-dot {
                    width: 7px;
                    height: 7px;
                    border-radius: 50%;
                    display: inline-block;
                    flex-shrink: 0;
                }
                .ag-dot-green { background: #10b981; box-shadow: 0 0 5px rgba(16, 185, 129, 0.5); }
                .ag-dot-purple { background: #8b5cf6; box-shadow: 0 0 5px rgba(139, 92, 246, 0.5); }
                .ag-dot-yellow { background: #f59e0b; box-shadow: 0 0 5px rgba(245, 158, 11, 0.5); }
                .ag-dot-red { background: #ef4444; box-shadow: 0 0 5px rgba(239, 68, 68, 0.5); }
                .ag-quota-divider {
                    width: 1px;
                    height: 12px;
                    background: rgba(0, 0, 0, 0.15);
                    margin: 0 3px;
                }
                .ag-quota-popover {
                    position: absolute;
                    top: calc(100% + 8px);
                    right: 0;
                    width: 320px;
                    background: #ffffff !important;
                    border: 1px solid #e2e8f0 !important;
                    border-radius: 12px;
                    padding: 14px 16px;
                    box-shadow: 0 10px 30px -4px rgba(0, 0, 0, 0.15), 0 4px 12px -2px rgba(0, 0, 0, 0.08) !important;
                    z-index: 100000;
                    color: #0f172a !important;
                    font-size: 12px;
                    display: none;
                    box-sizing: border-box;
                }
                .ag-quota-popover.open {
                    display: block;
                    animation: ag-popover-in 0.16s cubic-bezier(0.16, 1, 0.3, 1);
                }
                .ag-pop-head {
                    display: flex;
                    justify-content: space-between;
                    align-items: center;
                    padding-bottom: 10px;
                    border-bottom: 1px solid #f1f5f9;
                    margin-bottom: 12px;
                }
                .ag-pop-title {
                    font-weight: 600;
                    font-size: 13px;
                    color: #0f172a;
                    display: flex;
                    align-items: center;
                    gap: 6px;
                }
                .ag-pop-refresh-btn {
                    background: #f8fafc;
                    border: 1px solid #e2e8f0;
                    color: #475569;
                    border-radius: 6px;
                    padding: 3px 9px;
                    cursor: pointer;
                    font-size: 11px;
                    font-weight: 500;
                    display: inline-flex;
                    align-items: center;
                    gap: 4px;
                    transition: all 0.2s;
                }
                .ag-pop-refresh-btn:hover {
                    background: #f1f5f9;
                    color: #0f172a;
                    border-color: #cbd5e1;
                }
                .ag-group {
                    margin-bottom: 14px;
                }
                .ag-group:last-of-type {
                    margin-bottom: 8px;
                }
                .ag-group-name {
                    font-size: 12px;
                    font-weight: 600;
                    color: #334155;
                    margin-bottom: 8px;
                    display: flex;
                    align-items: center;
                    gap: 6px;
                }
                .ag-meter {
                    margin-bottom: 8px;
                }
                .ag-meter:last-child {
                    margin-bottom: 0;
                }
                .ag-meter-row {
                    display: flex;
                    justify-content: space-between;
                    font-size: 11px;
                    margin-bottom: 4px;
                }
                .ag-meter-label {
                    color: #475569;
                    font-weight: 500;
                }
                .ag-meter-pct {
                    font-weight: 600;
                }
                .ag-track {
                    height: 6px;
                    background: #f1f5f9;
                    border: 1px solid #e2e8f0;
                    border-radius: 3px;
                    overflow: hidden;
                }
                .ag-fill {
                    height: 100%;
                    border-radius: 3px;
                    transition: width 0.3s ease;
                }
                .ag-meter-desc {
                    font-size: 10.5px;
                    color: #64748b;
                    margin-top: 3px;
                }
                .ag-pop-foot {
                    display: flex;
                    justify-content: space-between;
                    align-items: center;
                    margin-top: 10px;
                    padding-top: 8px;
                    border-top: 1px solid #f1f5f9;
                    font-size: 10.5px;
                    color: #94a3b8;
                }
            `;
            (doc.head || doc).appendChild(style);
        } catch (e) {}
    }

    function formatCountdown(isoString) {
        if (!isoString) return '';
        try {
            const target = new Date(isoString).getTime();
            const now = Date.now();
            const diff = target - now;
            if (diff <= 0) return '即将刷新';
            const totalHours = Math.floor(diff / 3600000);
            const minutes = Math.floor((diff % 3600000) / 60000);
            const days = Math.floor(totalHours / 24);
            const hours = totalHours % 24;
            if (days > 0) return `距离刷新还有 ${days} 天 ${hours} 小时`;
            if (hours > 0) return `距离刷新还有 ${hours} 小时 ${minutes} 分钟`;
            return `距离刷新还有 ${minutes} 分钟`;
        } catch (e) {
            return '';
        }
    }

    function getModelColor(pct, isGemini = true) {
        if (pct < 20) return { dot: 'ag-dot-red', color: '#ef4444' };
        if (pct < 50) return { dot: 'ag-dot-yellow', color: '#d97706' };
        if (isGemini) return { dot: 'ag-dot-green', color: '#059669' };
        return { dot: 'ag-dot-purple', color: '#7c3aed' };
    }

    /**
     * 动态提取 CSRF Token (穿透 Electron contextIsolation 独立沙箱隔离)
     */
    function getCsrfToken() {
        try {
            if (window.__APP_CONFIG__ && window.__APP_CONFIG__.csrfToken) {
                return window.__APP_CONFIG__.csrfToken;
            }
        } catch (e) {}

        try {
            const scripts = document.getElementsByTagName('script');
            for (let i = 0; i < scripts.length; i++) {
                const txt = scripts[i].textContent || scripts[i].innerText || '';
                const m = txt.match(/["']csrfToken["']\s*:\s*["']([^"']+)["']/);
                if (m && m[1]) return m[1];
            }
        } catch (e) {}

        try {
            if (document.head) {
                const m = document.head.innerHTML.match(/["']csrfToken["']\s*:\s*["']([^"']+)["']/);
                if (m && m[1]) return m[1];
            }
        } catch (e) {}

        try {
            if (document.documentElement) {
                const m = document.documentElement.innerHTML.match(/["']csrfToken["']\s*:\s*["']([^"']+)["']/);
                if (m && m[1]) return m[1];
            }
        } catch (e) {}

        return '';
    }

    let _cachedOrbitLsCsrf = '';
    async function resolveCsrfToken(forceRefresh = false) {
        const inlineCsrf = getCsrfToken();
        if (inlineCsrf) {
            _cachedOrbitLsCsrf = inlineCsrf;
            return inlineCsrf;
        }
        if (!forceRefresh && _cachedOrbitLsCsrf) {
            return _cachedOrbitLsCsrf;
        }
        // 兼容 Antigravity 2.42.0+：前端 __APP_CONFIG__.csrfToken 置空，通过本地安全 IPC 向主进程获取活动 LS CSRF Token
        try {
            if (typeof globalThis !== 'undefined' && globalThis.__orbitPreloadBridge && typeof globalThis.__orbitPreloadBridge.getLsCsrf === 'function') {
                const tok = await globalThis.__orbitPreloadBridge.getLsCsrf();
                if (tok) {
                    _cachedOrbitLsCsrf = String(tok);
                    return _cachedOrbitLsCsrf;
                }
            }
        } catch (e) {}
        try {
            if (window.orbitBridge && typeof window.orbitBridge.getLsCsrf === 'function') {
                const tok = await window.orbitBridge.getLsCsrf();
                if (tok) {
                    _cachedOrbitLsCsrf = String(tok);
                    return _cachedOrbitLsCsrf;
                }
            }
        } catch (e) {}
        return _cachedOrbitLsCsrf || '';
    }

    /**
     * 健壮解析模型额度限额数据 (兼容 Connect-RPC 各种包装层级与命名规范)
     */
    function parseQuotaBuckets(data) {
        let g5h = null, gWeekly = null;
        let c5h = null, cWeekly = null;

        let groups = [];
        if (data) {
            if (data.response && Array.isArray(data.response.groups)) {
                groups = data.response.groups;
            } else if (Array.isArray(data.groups)) {
                groups = data.groups;
            } else if (data.data && Array.isArray(data.data.groups)) {
                groups = data.data.groups;
            }
        }

        for (const g of groups) {
            const name = (g.displayName || g.name || '').toLowerCase();
            const isGemini = name.includes('gemini');
            for (const b of (g.buckets || [])) {
                const p = (b.window || b.bucketId || b.period || '').toLowerCase();
                if (p.includes('5h') || p.includes('five_hour') || p.includes('5-hour')) {
                    if (isGemini) g5h = b; else c5h = b;
                } else if (p.includes('week')) {
                    if (isGemini) gWeekly = b; else cWeekly = b;
                }
            }
        }

        if (data && (data.error || data.code === 429)) {
            return {
                gemini: { pct5h: 0, time5h: null, pctWeekly: 0, timeWeekly: null },
                claude: { pct5h: 0, time5h: null, pctWeekly: 0, timeWeekly: null }
            };
        }

        const getPct = (b) => {
            if (!b) return 100;
            if (typeof b.remainingFraction === 'number') {
                return Math.min(100, Math.max(0, Math.round(b.remainingFraction * 100)));
            }
            if (b.resetTime || b.bucketId) {
                return 0;
            }
            return 100;
        };

        return {
            gemini: {
                pct5h: getPct(g5h),
                time5h: g5h ? g5h.resetTime : null,
                pctWeekly: getPct(gWeekly),
                timeWeekly: gWeekly ? gWeekly.resetTime : null
            },
            claude: {
                pct5h: getPct(c5h),
                time5h: c5h ? c5h.resetTime : null,
                pctWeekly: getPct(cWeekly),
                timeWeekly: cWeekly ? cWeekly.resetTime : null
            }
        };
    }

    /**
     * 渲染模型额度顶部胶囊与详情弹窗
     */
    function renderQuotaUi() {
        const root = document.getElementById('antigravity-quota-root');
        if (!root) return;

        const info = parseQuotaBuckets(latestQuotaData);
        const g5h = info.gemini.pct5h;
        const c5h = info.claude.pct5h;
        const gColor = getModelColor(g5h, true);
        const cColor = getModelColor(c5h, false);

        const pill = root.querySelector('.ag-quota-pill');
        if (pill) {
            pill.title = `Gemini: 5H ${info.gemini.pct5h}% | 周限 ${info.gemini.pctWeekly}%\nClaude: 5H ${info.claude.pct5h}% | 周限 ${info.claude.pctWeekly}%\n点击展开详情`;
            pill.innerHTML = `
                <span class="ag-quota-dot ${gColor.dot}"></span>
                <span>Gemini 5H ${g5h}%</span>
                <span class="ag-quota-divider"></span>
                <span class="ag-quota-dot ${cColor.dot}"></span>
                <span>Claude 5H ${c5h}%</span>
            `;
        }

        const popover = root.querySelector('.ag-quota-popover');
        if (popover) {
            const timeStr = lastFetchTime ? lastFetchTime.toTimeString().split(' ')[0] : '--:--:--';
            const gWeekColor = getModelColor(info.gemini.pctWeekly, true);
            const cWeekColor = getModelColor(info.claude.pctWeekly, false);

            popover.innerHTML = `
                <div class="ag-pop-head">
                    <div class="ag-pop-title">
                        <span>📊</span>
                        <span>模型额度详情</span>
                    </div>
                    <button class="ag-pop-refresh-btn" type="button" title="点击立即刷新额度">
                        <span class="ag-spin-icon">🔄</span>
                        <span>刷新</span>
                    </button>
                </div>
                
                <div class="ag-group">
                    <div class="ag-group-name">
                        <span class="ag-quota-dot ${gColor.dot}"></span>
                        <span>Gemini 模型</span>
                    </div>
                    <div class="ag-meter">
                        <div class="ag-meter-row">
                            <span class="ag-meter-label">5小时限制剩余</span>
                            <span class="ag-meter-pct" style="color: ${gColor.color}">${info.gemini.pct5h}%</span>
                        </div>
                        <div class="ag-track">
                            <div class="ag-fill" style="width: ${info.gemini.pct5h}%; background: ${gColor.color}"></div>
                        </div>
                        <div class="ag-meter-desc">${formatCountdown(info.gemini.time5h)}</div>
                    </div>
                    <div class="ag-meter" style="margin-top: 6px;">
                        <div class="ag-meter-row">
                            <span class="ag-meter-label">周限制剩余</span>
                            <span class="ag-meter-pct" style="color: ${gWeekColor.color}">${info.gemini.pctWeekly}%</span>
                        </div>
                        <div class="ag-track">
                            <div class="ag-fill" style="width: ${info.gemini.pctWeekly}%; background: ${gWeekColor.color}"></div>
                        </div>
                        <div class="ag-meter-desc">${formatCountdown(info.gemini.timeWeekly)}</div>
                    </div>
                </div>

                <div class="ag-group">
                    <div class="ag-group-name">
                        <span class="ag-quota-dot ${cColor.dot}"></span>
                        <span>Claude & GPT 模型</span>
                    </div>
                    <div class="ag-meter">
                        <div class="ag-meter-row">
                            <span class="ag-meter-label">5小时限制剩余</span>
                            <span class="ag-meter-pct" style="color: ${cColor.color}">${info.claude.pct5h}%</span>
                        </div>
                        <div class="ag-track">
                            <div class="ag-fill" style="width: ${info.claude.pct5h}%; background: ${cColor.color}"></div>
                        </div>
                        <div class="ag-meter-desc">${formatCountdown(info.claude.time5h)}</div>
                    </div>
                    <div class="ag-meter" style="margin-top: 6px;">
                        <div class="ag-meter-row">
                            <span class="ag-meter-label">周限制剩余</span>
                            <span class="ag-meter-pct" style="color: ${cWeekColor.color}">${info.claude.pctWeekly}%</span>
                        </div>
                        <div class="ag-track">
                            <div class="ag-fill" style="width: ${info.claude.pctWeekly}%; background: ${cWeekColor.color}"></div>
                        </div>
                        <div class="ag-meter-desc">${formatCountdown(info.claude.timeWeekly)}</div>
                    </div>
                </div>

                <div class="ag-pop-foot">
                    <span>更新于 ${timeStr}</span>
                    <span>Antigravity Orbit</span>
                </div>
            `;

            const refBtn = popover.querySelector('.ag-pop-refresh-btn');
            if (refBtn) {
                refBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    const icon = refBtn.querySelector('.ag-spin-icon');
                    if (icon) icon.style.animation = 'ag-spin 0.6s linear infinite';
                    fetchQuotaSummary().finally(() => {
                        if (icon) icon.style.animation = 'none';
                    });
                });
            }
        }
    }

    /**
     * 发送通知到 Orbit 守护进程及原生桌面通知
     */
    function resolveActiveWorkspaceName() {
        try {
            const titleEl = document.querySelector('[data-testid*="workspace-title"], [class*="project-title"], [data-testid*="project-name"], header h1');
            if (titleEl && titleEl.textContent && titleEl.textContent.trim()) {
                return titleEl.textContent.trim();
            }
            // 读取顶部面包屑栏（如 "Antigravity Orbit / Antigravity Orbit 仓库优化"）
            const topEls = document.querySelectorAll('header span, header div, header a, [role="banner"] span, [role="banner"] div');
            for (let i = 0; i < topEls.length; i++) {
                const el = topEls[i];
                if (!el || el.children.length > 3 || el.offsetParent === null) continue;
                const r = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
                if (!r || r.top > 70 || r.height > 44) continue;
                const txt = (el.textContent || '').trim();
                if (txt.includes(' / ') && txt.length <= 120) {
                    const firstSeg = txt.split(' / ')[0].trim();
                    if (firstSeg && !/^(Antigravity|Settings|设置)$/i.test(firstSeg)) {
                        return firstSeg;
                    }
                }
            }
            if (document.title) {
                const cleaned = document.title.replace(/\s*[-—|]\s*Antigravity.*$/i, '').trim();
                if (cleaned && !/^(Antigravity|Untitled)$/i.test(cleaned)) {
                    return cleaned;
                }
            }
        } catch (e) {}
        return '默认工程';
    }

    function sendOrbitNotification(status, summary) {
        const projectName = resolveActiveWorkspaceName();

        const payload = JSON.stringify({
            project_name: projectName,
            status: status,
            summary: summary,
            timestamp: new Date().toISOString()
        });

        // 1. 优先向本地守护服务分发
        try {
            fetch('http://127.0.0.1:49222/notify', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: payload
            }).catch(() => {
                fetch('http://127.0.0.1:49223/notify', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: payload
                }).catch(() => {});
            });
        } catch (e) {}

        // 2. 原生桌面通知兜底
        try {
            if (typeof Notification !== 'undefined') {
                if (Notification.permission === 'granted') {
                    new Notification('Antigravity Orbit · ' + status, {
                        body: `【${projectName}】\n${summary}`
                    });
                } else if (Notification.permission !== 'denied') {
                    Notification.requestPermission().then(p => {
                        if (p === 'granted') {
                            new Notification('Antigravity Orbit · ' + status, {
                                body: `【${projectName}】\n${summary}`
                            });
                        }
                    });
                }
            }
        } catch (e) {}
    }

    /**
     * =========================================================================
     * 智能任务异常自愈与额度监控引擎 (Auto Self-Healing & Quota Protection Engine)
     * =========================================================================
     */
    const healingState = {
        currentRetryCount: 0,
        isRetrying: false,
        consecutiveWorkingSeconds: 0,
        consecutiveCleanSeconds: 0,
        lastRetrySeenTs: 0,
        hasNotifiedQuota: false,
        hasNotifiedMaxRetries: false,
        lastAutoSwitchTs: 0,
        lastModelRecoveryTs: 0,
        modelRecoveryAttempts: 0
    };

    function checkQuotaLimits(data) {
        const cfg = (typeof CUSTOM_CONFIG !== 'undefined' ? CUSTOM_CONFIG : {}) || {};
        const autoSwitchEnabled = cfg.auto_switch_on_low_quota !== false;
        const notifyExhausted = cfg.notify_on_quota_exhausted === true;
        if (!autoSwitchEnabled && !notifyExhausted) return;

        const info = parseQuotaBuckets(data);
        const threshold = (typeof cfg.low_quota_threshold_pct === 'number') ? cfg.low_quota_threshold_pct : 10;
        const min5h = Math.min(info.gemini.pct5h, info.claude.pct5h);
        const geminiExhausted = (info.gemini.pct5h === 0 || info.gemini.pctWeekly === 0);
        const claudeExhausted = (info.claude.pct5h === 0 || info.claude.pctWeekly === 0);

        if (autoSwitchEnabled && (min5h <= threshold || geminiExhausted || claudeExhausted)) {
            const now = Date.now();
            const cooldownMs = ((typeof cfg.auto_switch_cooldown_sec === 'number') ? cfg.auto_switch_cooldown_sec : 60) * 1000;
            if (now - healingState.lastAutoSwitchTs >= cooldownMs) {
                healingState.lastAutoSwitchTs = now;
                const orbitPort = cfg.lock_port || 49222;
                const detail = `当前活跃账号 5H 剩余额度已降至 ${min5h}% (阈值: ${threshold}%)`;
                console.warn('[AutoHealing] 检测到低额度阈值触发，请求 Orbit 内存级热切换:', detail);
                // 仅触发无感自动切号与电脑悬浮提醒，不向外部通知渠道发消息打扰
                fetch(`http://127.0.0.1:${orbitPort}/api/trigger_auto_switch`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ args: [geminiExhausted || claudeExhausted] })
                }).catch(() => {});
                setTimeout(() => { fetchQuotaSummary(); }, 2500);
            }
        }

        if (notifyExhausted && (geminiExhausted || claudeExhausted)) {
            if (!healingState.hasNotifiedQuota) {
                healingState.hasNotifiedQuota = true;
                const detail = geminiExhausted
                    ? `Gemini 额度耗尽 (5h限制剩余: ${info.gemini.pct5h}%, 周限制剩余: ${info.gemini.pctWeekly}%)`
                    : `Claude & GPT 额度耗尽 (5h限制剩余: ${info.claude.pct5h}%, 周限制剩余: ${info.claude.pctWeekly}%)`;
                console.warn('[AutoHealing] 检测到模型额度耗尽:', detail);
                sendOrbitNotification('任务中断：额度已耗尽', `${detail}，任务已自动暂停保护，请等待限额刷新或切换模型。`);
            }
        }
    }

    function isElementVisible(el) {
        if (!el || !el.isConnected) return false;
        if (el.offsetParent !== null) return true;
        try {
            const st = window.getComputedStyle(el);
            if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        } catch (e) {
            return false;
        }
    }

    function isIgnoredHealingNode(el) {
        if (!el || !el.closest) return true;
        return Boolean(el.closest(
            '#antigravity-orbit-settings-panel, #orbit-embedded-iframe, #orbit-nonblocking-toast-box, #antigravity-orbit-overview-card, pre, code, .monaco-editor, [data-testid="settings-sidebar"]'
        ));
    }

    function isAgentActivelyWorking() {
        try {
            // 1. 存在停止按钮 (兼容中英文 Stop / 停止 / Cancel / 取消)
            const stopBtns = document.querySelectorAll(
                'button[aria-label*="Stop" i], button[title*="Stop" i], button[aria-label*="停止" i], button[title*="停止" i], ' +
                'button[aria-label*="Cancel" i], button[aria-label*="取消" i], button[data-testid*="stop" i], button[data-testid*="cancel" i]'
            );
            for (let i = 0; i < stopBtns.length; i++) {
                const btn = stopBtns[i];
                if (!isIgnoredHealingNode(btn) && isElementVisible(btn)) return true;
            }

            // 2. 思考中 / 工具进度 / 流式输出 / 正在运行子代理指示器存在
            const indicators = document.querySelectorAll('.thinking-container, [data-testid*="thinking"], [class*="streaming"], [class*="tool-call-progress"]');
            for (let i = 0; i < indicators.length; i++) {
                if (!isIgnoredHealingNode(indicators[i]) && isElementVisible(indicators[i])) return true;
            }
        } catch (e) {}
        return false;
    }

    function resetHealingCounters() {
        healingState.currentRetryCount = 0;
        healingState.isRetrying = false;
        healingState.lastRetrySeenTs = 0;
        healingState.hasNotifiedMaxRetries = false;
    }

    function runHealingCheckCycle() {
        const cfg = (typeof CUSTOM_CONFIG !== 'undefined' ? CUSTOM_CONFIG : {}) || {};
        if (cfg.auto_retry_on_error === false) return;

        const maxRetries = (typeof cfg.max_retry_count === 'number' && cfg.max_retry_count >= 1) ? cfg.max_retry_count : 3;
        const MODEL_LOAD_TRANSIENT_RE = /(?:Error\s+Loading\s+Models|fetchAvailableModels|加载模型(?:列表)?失败)[\s\S]{0,240}(?:\bEOF\b|context\s+deadline\s+exceeded|i\/o\s+timeout|connection\s+reset|TLS\s+handshake|ECONNRESET|ETIMEDOUT|socket\s+hang\s+up)/i;
        const MODEL_LOAD_FATAL_AUTH_RE = /(?:\b401\b|unauthenticated|invalid_grant|sign\s*in|re-?authenticate|unauthorized)/i;

        const working = isAgentActivelyWorking();
        if (working) {
            healingState.consecutiveWorkingSeconds++;
            healingState.consecutiveCleanSeconds = 0;
            // 若重试后智能体已连续工作 3 秒以上，严格重置重试次数为 0
            if (healingState.consecutiveWorkingSeconds >= 3) {
                if (healingState.currentRetryCount > 0 || healingState.hasNotifiedMaxRetries) {
                    console.log(`[AutoHealing] 智能体已恢复正常工作 (持续 ${healingState.consecutiveWorkingSeconds}s)，重置重试计数为 0。`);
                    resetHealingCounters();
                }
                if (healingState.hasNotifiedQuota) {
                    healingState.hasNotifiedQuota = false;
                }
            }
            return;
        } else {
            healingState.consecutiveWorkingSeconds = 0;
        }

        // 检测是否有错误卡片或错误提示（严格排除 Orbit 面板、代码区、与瞬态模型加载 EOF 横幅）
        try {
            const errorNodes = document.querySelectorAll('[role="alert"], [class*="error-message"], [class*="error-banner"], [class*="error-card"], [data-testid*="error"]');
            let detectedErrorText = '';
            let retryBtn = null;
            let staleModelAlert = null;

            for (let i = 0; i < errorNodes.length; i++) {
                const el = errorNodes[i];
                if (isIgnoredHealingNode(el) || !isElementVisible(el)) continue;
                const txt = (el.textContent || '').trim();
                if (!txt) continue;
                if (txt.length <= 600 && MODEL_LOAD_TRANSIENT_RE.test(txt) && !MODEL_LOAD_FATAL_AUTH_RE.test(txt)) {
                    if (!staleModelAlert) staleModelAlert = el;
                    continue;
                }
                if (!detectedErrorText) detectedErrorText = txt;
                const candidateBtn = el.querySelector('button[data-testid*="retry" i], button[aria-label*="retry" i], button[aria-label*="重试" i]') ||
                                     Array.from(el.querySelectorAll('button')).find(b => /^(Retry|重试|Try again|重新尝试)$/i.test((b.textContent || '').trim()));
                if (candidateBtn && isElementVisible(candidateBtn)) {
                    retryBtn = candidateBtn;
                    detectedErrorText = txt;
                    break;
                }
            }

            // 仅扫描主对话区可见的重试按钮，绝不命中隐藏节点/代码区/弹窗设置区
            if (!retryBtn) {
                const retryCandidates = document.querySelectorAll('button[data-testid*="retry" i], button[aria-label*="retry" i], button[aria-label*="重试" i]');
                for (let i = retryCandidates.length - 1; i >= 0; i--) {
                    const b = retryCandidates[i];
                    if (!isIgnoredHealingNode(b) && isElementVisible(b) && !b.closest('[role="dialog"]')) {
                        retryBtn = b;
                        break;
                    }
                }
                if (!retryBtn) {
                    const allBtns = document.querySelectorAll('button');
                    for (let i = allBtns.length - 1; i >= 0; i--) {
                        const b = allBtns[i];
                        if (!isIgnoredHealingNode(b) && isElementVisible(b) && !b.closest('[role="dialog"]') &&
                            /^(Retry|重试|Try again|重新尝试)$/i.test((b.textContent || '').trim())) {
                            retryBtn = b;
                            break;
                        }
                    }
                }
            }

            // 若既未命中 staleModelAlert，再检查通用 alert 节点处理 "Error Loading Models ... EOF"
            if (!staleModelAlert) {
                const modelAlertEls = document.querySelectorAll('[role="alert"], [class*="alert"]');
                for (let i = 0; i < modelAlertEls.length; i++) {
                    const el = modelAlertEls[i];
                    if (isIgnoredHealingNode(el) || !isElementVisible(el)) continue;
                    const txt = (el.textContent || '').trim();
                    if (txt && txt.length <= 600 && MODEL_LOAD_TRANSIENT_RE.test(txt) && !MODEL_LOAD_FATAL_AUTH_RE.test(txt)) {
                        staleModelAlert = el;
                        break;
                    }
                }
            }

            try {
                if (staleModelAlert) {
                    const nowMs = Date.now();
                    if (nowMs - healingState.lastModelRecoveryTs >= 5000 && healingState.modelRecoveryAttempts < 6) {
                        healingState.lastModelRecoveryTs = nowMs;
                        healingState.modelRecoveryAttempts++;
                        const runModelRecover = async () => {
                            const csrf = await resolveCsrfToken();
                            const headers = { 'Content-Type': 'application/json', 'Connect-Protocol-Version': '1' };
                            if (csrf) {
                                headers['x-antigravity-csrf-token'] = csrf;
                                headers['x-codeium-csrf-token'] = csrf;
                            }
                            let r = await fetch('/exa.language_server_pb.LanguageServerService/GetUserStatus', {
                                method: 'POST',
                                headers: headers,
                                credentials: 'include',
                                body: '{}'
                            });
                            if (r.status === 401 || r.status === 403) {
                                const freshCsrf = await resolveCsrfToken(true);
                                if (freshCsrf && freshCsrf !== csrf) {
                                    headers['x-antigravity-csrf-token'] = freshCsrf;
                                    headers['x-codeium-csrf-token'] = freshCsrf;
                                    r = await fetch('/exa.language_server_pb.LanguageServerService/GetUserStatus', {
                                        method: 'POST',
                                        headers: headers,
                                        credentials: 'include',
                                        body: '{}'
                                    });
                                }
                            }
                            return r.ok ? r.json() : null;
                        };
                        runModelRecover().then(data => {
                            const cfgs = (data && data.userStatus && data.userStatus.cascadeModelConfigData && data.userStatus.cascadeModelConfigData.clientModelConfigs) || [];
                            if (cfgs.length > 0 && staleModelAlert && staleModelAlert.isConnected) {
                                const closeBtn = staleModelAlert.querySelector('button[aria-label*="close" i], button[aria-label*="dismiss" i], button[title*="close" i], button');
                                if (closeBtn && !closeBtn.disabled) {
                                    closeBtn.click();
                                }
                                healingState.modelRecoveryAttempts = 0;
                                try { fetchQuotaSummary(); } catch (e) {}
                            }
                        }).catch(() => {});
                    }
                } else if (healingState.modelRecoveryAttempts > 0) {
                    healingState.modelRecoveryAttempts = 0;
                }
            } catch (e) {}

            // 若页面持续 10 秒无可见重试按钮且无真实报错卡片，自动清理历史累计重试次数，防止跨时段误累加触发超限告警
            if (!retryBtn && !detectedErrorText) {
                healingState.consecutiveCleanSeconds++;
                if (healingState.consecutiveCleanSeconds >= 10 && (healingState.currentRetryCount > 0 || healingState.hasNotifiedMaxRetries)) {
                    resetHealingCounters();
                }
                return;
            }
            healingState.consecutiveCleanSeconds = 0;

            if (detectedErrorText || retryBtn) {
                const errLower = detectedErrorText.toLowerCase();

                // 1. 判断是否是模型额度用尽 (Rate Limit / Quota Exceeded / 429)
                const isQuota = /(?:quota|resource|rate\s*limit).*(?:exhausted|exceed|reach|limit)|(?:exceeded|reached)\s*(?:your\s*)?(?:quota|limit)|\b429\b.*(?:too\s*many|rate|request)|额度.*(?:耗尽|用完|不足)|配额.*(?:超限|耗尽)/i.test(errLower);
                if (isQuota) {
                    const autoSwitchOn = cfg.auto_switch_on_low_quota !== false;
                    if (autoSwitchOn && !healingState.isRetrying) {
                        const nowMs = Date.now();
                        const swCooldown = Math.max(15000, ((typeof cfg.auto_switch_cooldown_sec === 'number') ? cfg.auto_switch_cooldown_sec : 60) * 1000);
                        if (nowMs - healingState.lastAutoSwitchTs >= swCooldown) {
                            healingState.lastAutoSwitchTs = nowMs;
                            healingState.isRetrying = true;
                            const orbitPort = cfg.lock_port || 49222;
                            console.warn('[AutoHealing] 捕获到 429/额度耗尽，正在请求 Orbit 内存级免中断自动切号并续跑任务...');
                            fetch(`http://127.0.0.1:${orbitPort}/api/trigger_auto_switch`, {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ args: [true] })
                            }).then(r => r.json()).then(resp => {
                                const res = resp && resp.result;
                                if (res && res.success && res.switched) {
                                    console.log('[AutoHealing] 已无感切换至健康备用账号，1.5 秒后自动续跑当前任务:', res.message);
                                    healingState.hasNotifiedQuota = false;
                                    setTimeout(() => { autoDismissAntigravityPopups(document); }, 600);
                                    setTimeout(() => {
                                        try {
                                            autoDismissAntigravityPopups(document);
                                            if (retryBtn && !retryBtn.disabled) retryBtn.click();
                                        } catch (e) {}
                                        setTimeout(() => { healingState.isRetrying = false; }, 3500);
                                    }, 1500);
                                } else {
                                    healingState.isRetrying = false;
                                    if (!healingState.hasNotifiedQuota && cfg.notify_on_quota_exhausted === true) {
                                        healingState.hasNotifiedQuota = true;
                                        sendOrbitNotification('任务中断：额度已耗尽', (res && res.message) || detectedErrorText || '检测到模型额度已耗尽且暂无可用健康备用账号，任务已暂停保护。');
                                    }
                                }
                            }).catch(() => {
                                healingState.isRetrying = false;
                                if (!healingState.hasNotifiedQuota && cfg.notify_on_quota_exhausted === true) {
                                    healingState.hasNotifiedQuota = true;
                                    sendOrbitNotification('任务中断：额度已耗尽', detectedErrorText || '检测到模型额度已耗尽或触发 429 请求频控，任务已自动暂停保护。');
                                }
                            });
                            return;
                        }
                    }
                    if (!healingState.hasNotifiedQuota && cfg.notify_on_quota_exhausted === true) {
                        healingState.hasNotifiedQuota = true;
                        console.warn('[AutoHealing] 捕获到模型额度用尽阻断:', detectedErrorText);
                        sendOrbitNotification('任务中断：额度已耗尽', detectedErrorText || '检测到模型额度已耗尽或触发 429 请求频控，任务已自动暂停保护。');
                    }
                    return; // 无可用备用账号时绝不盲目重试
                }

                // 2. 普通可恢复异常：自动重试
                if (retryBtn && !retryBtn.disabled) {
                    if (healingState.currentRetryCount < maxRetries) {
                        healingState.lastRetrySeenTs = 0;
                        if (!healingState.isRetrying) {
                            healingState.isRetrying = true;
                            healingState.currentRetryCount++;
                            const current = healingState.currentRetryCount;
                            console.log(`[AutoHealing] 检测到任务意外异常，正在执行自动重试 (${current}/${maxRetries})...`);

                            // 延时 2.5 秒执行点击，防止服务端高频重放
                            setTimeout(() => {
                                try {
                                    if (retryBtn && retryBtn.isConnected && !retryBtn.disabled) {
                                        retryBtn.click();
                                        console.log(`[AutoHealing] 已触发重试点击 (${current}/${maxRetries})。`);
                                    }
                                } catch (e) {}
                                setTimeout(() => {
                                    healingState.isRetrying = false;
                                }, 3500);
                            }, 2500);
                        }
                    } else if (!healingState.isRetrying) {
                        // 超过最大重试次数：连续确认 >= 3 秒仍可见报错与重试按钮且任务未恢复运行，且用户明确开启了超限通知时才发送
                        const nowMs = Date.now();
                        if (!healingState.lastRetrySeenTs) {
                            healingState.lastRetrySeenTs = nowMs;
                            return;
                        }
                        if (nowMs - healingState.lastRetrySeenTs < 3000) {
                            return;
                        }
                        if (!healingState.hasNotifiedMaxRetries && cfg.notify_on_max_retry_failed === true) {
                            healingState.hasNotifiedMaxRetries = true;
                            console.error(`[AutoHealing] 任务重试 ${maxRetries} 次仍未恢复，发送失败通知。`);
                            sendOrbitNotification('任务失败：重试次数超限', `任务在执行过程中发生异常，已连续自动重试 ${maxRetries} 次仍未恢复。\n报错摘要: ${detectedErrorText.slice(0, 300)}`);
                        }
                    }
                }
            }
        } catch (e) {
            // 静默安全保护
        }
    }

    // 启动智能自愈周期轮询 (每 2.5 秒检测一次，显著降低空闲期 DOM 扫描开销)
    const healingTimer = setInterval(runHealingCheckCycle, 2500);
    let activeObserver = null;
    let observerSweepTimer = null;
    let lastObserverSweepTs = 0;
    let autoDismissTimer = null;
    let startupBurstTimer = null;
    const startupInitTimers = [];
    const trackedShadowRoots = new Set();

    /**
     * 自动确认/关闭 Antigravity 客户端启动/切换账号后阻塞任务的引导确认弹窗，
     * 以及右下角「xxx now available! / 忽略」推广卡片（穿透 Shadow DOM、严格避开 Orbit 设置、代码区与危险确认框）
     */
    const ONBOARDING_MODAL_RE = /(?:One last thing before getting started|Telemetry is turned off for your account|A few things to know,\s*and a couple settings to review|Optimized for you[\s\S]{0,600}You are in control|Continue with different account|Account\s+(?:has\s+)?changed|开始前的最后一步|使用其他账号继续|已针对您的账号关闭遥测)/i;
    const PROMO_CARD_RE = /(?:\bnow available\b!?|新模型|现已可用|现已推出|全新上线|What's new in Antigravity|Introducing\s+Gemini)/i;
    const DANGEROUS_MODAL_RE = /(?:permanently\s+delete|永久删除|不可撤销|cannot\s+be\s+undone|terminal\s+command|执行终端命令|Run command|Ask every time)/i;
    const CONTINUE_BTN_RE = /^(?:Continue|Continue with different account|Confirm|Accept|OK|Got it|继续|继续使用|使用其他账号继续|确认|确定|知道了|好的)$/i;
    const DISMISS_BTN_RE = /^(?:忽略|关闭|跳过|以后再说|不再提示|知道了|Dismiss|Ignore|Close|Skip|No thanks|Not now|Got it|Maybe later)$/i;

    function isVisibleClickable(el) {
        if (!el || el.disabled) return false;
        if (el.getAttribute('aria-disabled') === 'true') return false;
        const r = el.getBoundingClientRect();
        if (r.width < 12 || r.height < 12) return false;
        const st = window.getComputedStyle(el);
        return st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0;
    }

    function _scanRootForPopups(rootNode) {
        if (!rootNode || !rootNode.querySelectorAll) return false;
        const vw = window.innerWidth || 1280;
        const vh = window.innerHeight || 720;

        // A. 按钮向上回溯优先策略：直接定位 Continue / 确认 / 忽略 按钮再校验最近弹窗容器（兼容非 fixed 容器与 Shadow DOM）
        const buttons = rootNode.querySelectorAll('button, [role="button"], a');
        for (const btn of buttons) {
            if (!isVisibleClickable(btn) || btn.getAttribute('data-orbit-dismiss-clicked') === '1') continue;
            if (btn.closest('#antigravity-orbit-settings-iframe, #antigravity-orbit-settings-panel, #orbit-nonblocking-toast-box, .orbit-settings-nav-section')) continue;
            const bTxt = (btn.innerText || btn.textContent || '').trim();
            const aria = (btn.getAttribute('aria-label') || btn.getAttribute('title') || '').trim();
            const isContinue = CONTINUE_BTN_RE.test(bTxt);
            const isDismiss = DISMISS_BTN_RE.test(bTxt) || /^(?:close|dismiss|ignore|关闭|忽略)$/i.test(aria);
            if (!isContinue && !isDismiss) continue;

            let cur = btn.parentElement;
            for (let depth = 0; depth < 10 && cur && cur !== document.body && cur !== document.documentElement; depth++) {
                if (cur.id === 'root' || cur.id === 'app') break;
                const txt = (cur.innerText || cur.textContent || '').trim();
                if (!txt) { cur = cur.parentElement; continue; }
                if (txt.includes('Antigravity Orbit') || txt.includes('Orbit 设置') || txt.includes('账号池')) break;
                if (DANGEROUS_MODAL_RE.test(txt)) break;

                if (isContinue && txt.length <= 4500 && ONBOARDING_MODAL_RE.test(txt)) {
                    btn.setAttribute('data-orbit-dismiss-clicked', '1');
                    cur.setAttribute('data-orbit-dismiss-clicked', '1');
                    btn.click();
                    return true;
                }
                const rect = cur.getBoundingClientRect();
                const isFloatingCard = rect.width >= 120 && rect.width <= 620 && rect.height >= 50 && rect.height <= 460 && txt.length <= 450;
                const curPos = window.getComputedStyle ? window.getComputedStyle(cur).position : '';
                const isOverlayPopup = curPos === 'fixed' || curPos === 'absolute' || cur.getAttribute('role') === 'dialog';
                if (isDismiss && isFloatingCard && isOverlayPopup && PROMO_CARD_RE.test(txt)) {
                    if (!/(?:quota|429|error|failed|retry|sign in|login|登录|失败|重试|报错|异常)/i.test(txt)) {
                        btn.setAttribute('data-orbit-dismiss-clicked', '1');
                        cur.setAttribute('data-orbit-dismiss-clicked', '1');
                        btn.click();
                        return true;
                    }
                }
                cur = cur.parentElement;
            }
        }
        return false;
    }

    function autoDismissAntigravityPopups(scope = document) {
        try {
            if (_scanRootForPopups(scope && scope.querySelectorAll ? scope : document)) return true;
            for (const sr of trackedShadowRoots) {
                if (sr && sr.host && sr.host.isConnected) {
                    if (_scanRootForPopups(sr)) return true;
                }
            }
        } catch (e) {}
        return false;
    }

    /**
     * 向 Language Server 独立发起额度查询请求
     */
    async function fetchQuotaSummary() {
        if (isFetchingQuota) return latestQuotaData;
        isFetchingQuota = true;

        let csrf = await resolveCsrfToken();
        try {
            const buildHeaders = (tok) => {
                const h = {
                    'Content-Type': 'application/json',
                    'Connect-Protocol-Version': '1'
                };
                if (tok) {
                    h['x-antigravity-csrf-token'] = tok;
                    h['x-codeium-csrf-token'] = tok;
                }
                return h;
            };
            let headers = buildHeaders(csrf);

            let res = await fetch('/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary', {
                method: 'POST',
                headers: headers,
                credentials: 'include',
                body: '{}'
            });
            if (res.status === 401 || res.status === 403) {
                const freshCsrf = await resolveCsrfToken(true);
                if (freshCsrf && freshCsrf !== csrf) {
                    csrf = freshCsrf;
                    headers = buildHeaders(csrf);
                    res = await fetch('/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary', {
                        method: 'POST',
                        headers: headers,
                        credentials: 'include',
                        body: '{}'
                    });
                }
            }

            if (res.ok) {
                const data = await res.json();
                latestQuotaData = data;
                lastFetchTime = new Date();
                renderQuotaUi();
                checkQuotaLimits(data);
                return data;
            }

            // 2.36+ 兜底：若 RetrieveUserQuotaSummary 未返回有效数据，回退查询 GetUserStatus
            const fallbackRes = await fetch('/exa.language_server_pb.LanguageServerService/GetUserStatus', {
                method: 'POST',
                headers: headers,
                credentials: 'include',
                body: '{}'
            });
            if (fallbackRes.ok) {
                const statusData = await fallbackRes.json();
                const configs = (statusData && statusData.userStatus && statusData.userStatus.cascadeModelConfigData && statusData.userStatus.cascadeModelConfigData.clientModelConfigs) || [];
                if (configs.length > 0) {
                    let gMin = 1.0, gReset = null, cMin = 1.0, cReset = null;
                    for (const c of configs) {
                        const label = ((c.label || '') + ' ' + ((c.modelOrAlias && c.modelOrAlias.model) || '')).toLowerCase();
                        const q = c.quotaInfo;
                        if (!q) continue;
                        const frac = typeof q.remainingFraction === 'number' ? q.remainingFraction : (q.resetTime ? 0 : 1);
                        if (label.includes('gemini')) {
                            if (frac < gMin) { gMin = frac; gReset = q.resetTime || gReset; }
                        } else {
                            if (frac < cMin) { cMin = frac; cReset = q.resetTime || cReset; }
                        }
                    }
                    const synth = {
                        groups: [
                            { displayName: 'Gemini', buckets: [{ window: '5h', remainingFraction: gMin, resetTime: gReset }] },
                            { displayName: 'Claude', buckets: [{ window: '5h', remainingFraction: cMin, resetTime: cReset }] }
                        ]
                    };
                    latestQuotaData = synth;
                    lastFetchTime = new Date();
                    renderQuotaUi();
                    checkQuotaLimits(synth);
                    return synth;
                }
            }
        } catch (err) {
            // 静默处理启动阶段网络尚未就绪
        } finally {
            isFetchingQuota = false;
        }
        return latestQuotaData;
    }

    try {
        window.__agRefreshQuota = fetchQuotaSummary;
        window.__orbitDismissPopups = () => autoDismissAntigravityPopups(document);
        window.__orbitRuntimeVersion = '3.7.9';
        window.__orbitRuntimeActive = true;
        window.__orbitRuntimeCleanup = () => {
            try { clearInterval(healingTimer); } catch (e) {}
            try { if (autoDismissTimer) { clearInterval(autoDismissTimer); autoDismissTimer = null; } } catch (e) {}
            try { if (startupBurstTimer) { clearInterval(startupBurstTimer); startupBurstTimer = null; } } catch (e) {}
            try { while (startupInitTimers.length) clearTimeout(startupInitTimers.pop()); } catch (e) {}
            try { if (quotaPollTimer) { clearInterval(quotaPollTimer); quotaPollTimer = null; } } catch (e) {}
            try { if (overviewPollTimer) { clearInterval(overviewPollTimer); overviewPollTimer = null; } } catch (e) {}
            try { if (overviewSwitchDebounceTimer) { clearTimeout(overviewSwitchDebounceTimer); overviewSwitchDebounceTimer = null; } } catch (e) {}
            try { if (observerSweepTimer) { clearTimeout(observerSweepTimer); observerSweepTimer = null; } } catch (e) {}
            try { if (activeObserver) { activeObserver.disconnect(); activeObserver = null; } } catch (e) {}
            try {
                if (window.__orbitModelMenuClickHandler) {
                    document.removeEventListener('click', window.__orbitModelMenuClickHandler, true);
                    window.__orbitModelMenuClickHandler = null;
                }
            } catch (e) {}
            try {
                if (window.__orbitQuotaFocusHandler) {
                    window.removeEventListener('focus', window.__orbitQuotaFocusHandler);
                    window.__orbitQuotaFocusHandler = null;
                }
                if (window.__orbitQuotaVisHandler) {
                    document.removeEventListener('visibilitychange', window.__orbitQuotaVisHandler);
                    window.__orbitQuotaVisHandler = null;
                }
                if (window.__orbitLoadObserverHandler) {
                    window.removeEventListener('load', window.__orbitLoadObserverHandler);
                    window.__orbitLoadObserverHandler = null;
                }
            } catch (e) {}
        };
    } catch (e) {}

    /**
     * 确保额度定时轮询器启动 (完全脱离 Orbit 客户端独立工作)
     */
    function ensureQuotaPolling() {
        const cfg = (typeof CUSTOM_CONFIG !== 'undefined' ? CUSTOM_CONFIG : {}) || {};
        if (!cfg.show_quota_badge && cfg.auto_switch_on_low_quota === false && !cfg.notify_on_quota_exhausted) return;

        if (!quotaPollTimer) {
            const intervalSec = (cfg.quota_refresh_interval && cfg.quota_refresh_interval >= 5) ? cfg.quota_refresh_interval : 60;
            quotaPollTimer = setInterval(fetchQuotaSummary, intervalSec * 1000);
            window.__orbitQuotaFocusHandler = fetchQuotaSummary;
            window.__orbitQuotaVisHandler = () => {
                if (document.visibilityState === 'visible') fetchQuotaSummary();
            };
            window.addEventListener('focus', window.__orbitQuotaFocusHandler);
            document.addEventListener('visibilitychange', window.__orbitQuotaVisHandler);
            // 立即发起一次刷新
            fetchQuotaSummary();
        }
    }

    function mountQuotaBadge() {
        // 已按要求移除反重力右上角悬浮额度显示组件，但保留后台低额度静默轮询以保障自动无感切号
        try {
            const existing = document.getElementById('antigravity-quota-root');
            if (existing) existing.remove();
        } catch (e) {}
        ensureQuotaPolling();
    }

    /**
     * =========================================================================
     * 原生设置弹窗深度集成引擎 (Antigravity Native Settings Modal Integration)
     * 直接在反重力自带的设置弹窗左侧导航栏中注入 Antigravity Orbit 全部功能页签，无需独立窗口！
     * =========================================================================
     */
    const ORBIT_SETTINGS_TABS = [
        { id: 'accounts', label: IS_TRADITIONAL ? '帳號池' : '账号池', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>' },
        { id: 'usage', label: IS_TRADITIONAL ? '用量統計' : '用量统计', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>' },
        { id: 'perf_localization', label: IS_TRADITIONAL ? '效能/精簡/漢化' : '性能/精简/汉化', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>' },
        { id: 'rules_prompts', label: IS_TRADITIONAL ? '規則與提示詞' : '规则与提示词', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>' },
        { id: 'proxy', label: IS_TRADITIONAL ? '代理服務' : '代理服务', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/></svg>' },
        { id: 'healing_notify', label: IS_TRADITIONAL ? '任務重試/通知' : '任务重试/通知', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/></svg>' },
        { id: 'remote_control', label: IS_TRADITIONAL ? '遠端控制' : '远程控制', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>' },
        { id: 'settings', label: IS_TRADITIONAL ? 'Orbit 設定' : 'Orbit 设置', icon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>' },
    ];

    function detectHostTheme(dialogEl) {
        try {
            if (document.documentElement.classList.contains('dark') || document.body.classList.contains('dark')) {
                return 'dark';
            }
            const bg = window.getComputedStyle(dialogEl || document.body).backgroundColor || '';
            const m = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
            if (m) {
                const lum = (0.299 * parseInt(m[1], 10) + 0.587 * parseInt(m[2], 10) + 0.114 * parseInt(m[3], 10));
                if (lum < 128) return 'dark';
            }
        } catch (e) {}
        return 'light';
    }

    function injectOrbitSettingsModalStyle(doc = document) {
        if (!doc || !doc.head || doc.getElementById('antigravity-orbit-settings-style')) return;
        try {
            const style = doc.createElement('style');
            style.id = 'antigravity-orbit-settings-style';
            style.textContent = `
                .orbit-settings-nav-section {
                    margin-top: 12px;
                    padding-top: 10px;
                    border-top: 1px solid rgba(128, 128, 128, 0.2);
                    display: flex;
                    flex-direction: column;
                    gap: 2px;
                }
                .orbit-settings-nav-title {
                    font-size: 12px;
                    font-weight: 500;
                    opacity: 0.6;
                    padding: 4px 12px 6px;
                    user-select: none;
                }
                .orbit-settings-nav-btn {
                    display: flex;
                    align-items: center;
                    gap: 8px;
                    width: 100%;
                    padding: 7px 10px;
                    border: none;
                    border-radius: 7px;
                    background: transparent;
                    color: inherit;
                    font-size: 13px;
                    font-weight: 500;
                    text-align: left;
                    cursor: pointer;
                    opacity: 0.82;
                    transition: background-color 0.14s ease, opacity 0.14s ease;
                }
                .orbit-settings-nav-btn:hover {
                    background: rgba(128, 128, 128, 0.09);
                    opacity: 1;
                }
                .orbit-settings-nav-btn[data-orbit-active="true"] {
                    background: rgba(128, 128, 128, 0.14);
                    color: inherit;
                    opacity: 1;
                    font-weight: 600;
                }
                #antigravity-orbit-settings-panel {
                    position: absolute !important;
                    inset: 0 !important;
                    z-index: 50 !important;
                    width: 100% !important;
                    height: 100% !important;
                    display: none;
                    flex-direction: column;
                    background: var(--orbit-host-bg, #ffffff);
                    overflow: hidden;
                }
                #antigravity-orbit-settings-panel.orbit-panel-visible {
                    display: flex !important;
                }
                #antigravity-orbit-settings-iframe {
                    width: 100%;
                    height: 100%;
                    flex: 1 1 auto;
                    border: none;
                    background: transparent;
                    display: block;
                }
                .orbit-settings-offline {
                    display: none;
                    flex-direction: column;
                    align-items: center;
                    justify-content: center;
                    gap: 12px;
                    height: 100%;
                    padding: 32px;
                    text-align: center;
                    opacity: 0.9;
                }
                .orbit-settings-offline-btn {
                    padding: 6px 14px;
                    border-radius: 6px;
                    border: 1px solid rgba(59, 130, 246, 0.4);
                    background: rgba(59, 130, 246, 0.15);
                    color: #3b82f6;
                    font-size: 12.5px;
                    font-weight: 600;
                    cursor: pointer;
                }
                .orbit-settings-offline-btn:hover {
                    background: rgba(59, 130, 246, 0.25);
                }
            `;
            (doc.head || doc).appendChild(style);
        } catch (e) {}
    }

    function mountOrbitInSettingsModal(doc = document) {
        if (!doc) return;
        try {
            // 优先精准定位 Antigravity 2.36+ 设置侧栏 [data-testid="settings-sidebar"]
            const sidebars = Array.from(doc.querySelectorAll('[data-testid="settings-sidebar"]'));
            if (sidebars.length === 0) return;

            for (const sidebar of sidebars) {
                if (sidebar.querySelector('.orbit-settings-nav-section')) continue;

                // 向上定位设置弹窗根节点 (包含左右 SplitPane)
                const modalRoot = sidebar.closest('[role="dialog"]') ||
                                  sidebar.closest('[data-base-ui-portal]') ||
                                  sidebar.closest('div.h-full.w-full.bg-background') ||
                                  doc.body;
                if (!modalRoot) continue;

                // 精准定位 Antigravity 2.36+ 设置弹窗右侧内容面板 (不触碰左侧栏内部的 Projects 等区块!)
                let rightPane = modalRoot.querySelector('div.relative.w-full.h-full.min-h-0.flex-grow.flex.flex-col');
                if (!rightPane || sidebar.contains(rightPane) || rightPane.contains(sidebar)) {
                    // 兜底：从 sidebar 所在 SplitPane 单元格找右侧兄弟面板
                    let cur = sidebar;
                    while (cur && cur !== modalRoot) {
                        const parent = cur.parentElement;
                        if (parent && parent.children.length >= 2) {
                            const sibs = Array.from(parent.children).filter((ch) => ch !== cur && !ch.contains(sidebar));
                            const best = sibs.find((ch) => {
                                const r = ch.getBoundingClientRect ? ch.getBoundingClientRect() : { width: 0 };
                                return r.width >= 260;
                            });
                            if (best) {
                                rightPane = best;
                                break;
                            }
                        }
                        cur = parent;
                    }
                }
                if (!rightPane) continue;

                injectOrbitSettingsModalStyle(doc);

                // 确保 rightPane 可作为 absolute 定位基准
                const rpPos = window.getComputedStyle(rightPane).position;
                if (!rpPos || rpPos === 'static') {
                    rightPane.style.position = 'relative';
                }

                const cfg = (typeof CUSTOM_CONFIG !== 'undefined' ? CUSTOM_CONFIG : {}) || {};
                const orbitPort = cfg.lock_port || 49222;
                const orbitBaseUrl = `http://127.0.0.1:${orbitPort}`;

                // 1. 在右侧主面板叠加绝对定位的 Orbit 嵌入式容器 (零侵入 React 原生 DOM，绝不破坏原生项目设置显示)
                let panel = rightPane.querySelector('#antigravity-orbit-settings-panel');
                if (!panel) {
                    panel = doc.createElement('div');
                    panel.id = 'antigravity-orbit-settings-panel';
                    panel.innerHTML = `
                        <iframe id="antigravity-orbit-settings-iframe" title="Antigravity Orbit"></iframe>
                        <div class="orbit-settings-offline">
                            <div style="font-size: 15px; font-weight: 600;">Antigravity Orbit 后台服务未连接</div>
                            <div class="orbit-settings-offline-hint" style="font-size: 12.5px; opacity: 0.72; max-width: 380px;">
                                请确认 Orbit 后台守护服务已启动（可点击下方「重新连接」自动拉起，或运行 <code>python main.py start</code>）。
                            </div>
                            <button type="button" class="orbit-settings-offline-btn">重新连接</button>
                        </div>
                    `;
                    rightPane.appendChild(panel);
                }

                const iframe = panel.querySelector('#antigravity-orbit-settings-iframe');
                const offlineBox = panel.querySelector('.orbit-settings-offline');
                const offlineHint = panel.querySelector('.orbit-settings-offline-hint');
                const retryBtn = panel.querySelector('.orbit-settings-offline-btn');
                let iframeLoaded = false;
                let currentOrbitTab = 'accounts';
                let isReconnectingOrbit = false;
                const defaultOfflineHintHtml = '请确认 Orbit 后台守护服务已启动（可点击下方「重新连接」自动拉起，或运行 <code>python main.py start</code>）。';

                const checkOrbitPing = async () => {
                    try {
                        const pingRes = await fetch(`${orbitBaseUrl}/ping`, { method: 'GET', cache: 'no-store' });
                        return !!pingRes.ok;
                    } catch (e) {
                        return false;
                    }
                };

                const invokeEnsureOrbitDaemon = async () => {
                    try {
                        if (typeof globalThis !== 'undefined' && globalThis.__orbitPreloadBridge && typeof globalThis.__orbitPreloadBridge.ensureDaemon === 'function') {
                            return await globalThis.__orbitPreloadBridge.ensureDaemon();
                        }
                    } catch (e) {}
                    try {
                        if (window.orbitBridge && typeof window.orbitBridge.ensureDaemon === 'function') {
                            return await window.orbitBridge.ensureDaemon();
                        }
                    } catch (e) {}
                    return null;
                };

                const syncHostSurfaceBg = () => {
                    try {
                        const theme = detectHostTheme(modalRoot);
                        const bg = window.getComputedStyle(rightPane).backgroundColor;
                        const modalBg = window.getComputedStyle(modalRoot).backgroundColor;
                        const effectiveBg = (bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent')
                            ? bg
                            : ((modalBg && modalBg !== 'rgba(0, 0, 0, 0)' && modalBg !== 'transparent')
                                ? modalBg
                                : (theme === 'dark' ? '#18181b' : '#ffffff'));
                        panel.style.setProperty('--orbit-host-bg', effectiveBg);
                        return theme;
                    } catch (e) {
                        return 'light';
                    }
                };

                const showNativePane = () => {
                    panel.classList.remove('orbit-panel-visible');
                    section.querySelectorAll('.orbit-settings-nav-btn').forEach((b) => b.removeAttribute('data-orbit-active'));
                };

                const mountOnlineIframe = (tabId, theme) => {
                    offlineBox.style.display = 'none';
                    if (offlineHint) offlineHint.innerHTML = defaultOfflineHintHtml;
                    iframe.style.display = 'block';
                    if (!iframeLoaded) {
                        iframeLoaded = true;
                        iframe.src = `${orbitBaseUrl}/ui/?embedded=1&tab=${encodeURIComponent(tabId)}&theme=${encodeURIComponent(theme)}`;
                    } else if (iframe.contentWindow) {
                        iframe.contentWindow.postMessage({ type: 'orbit-theme', theme }, '*');
                        iframe.contentWindow.postMessage({ type: 'orbit-switch-tab', tab: tabId }, '*');
                    }
                };

                const openOrbitTab = async (tabId, allowAutoWake = true) => {
                    currentOrbitTab = tabId;
                    const theme = syncHostSurfaceBg();
                    panel.classList.add('orbit-panel-visible');

                    section.querySelectorAll('.orbit-settings-nav-btn').forEach((b) => {
                        if (b.getAttribute('data-orbit-tab') === tabId) {
                            b.setAttribute('data-orbit-active', 'true');
                        } else {
                            b.removeAttribute('data-orbit-active');
                        }
                    });

                    if (await checkOrbitPing()) {
                        mountOnlineIframe(tabId, theme);
                        return true;
                    }

                    if (allowAutoWake) {
                        if (offlineHint) offlineHint.textContent = '检测到后台服务未响应，正在尝试自动拉起并连接...';
                        if (retryBtn) {
                            retryBtn.disabled = true;
                            retryBtn.textContent = '正在拉起并重连...';
                        }
                        iframeLoaded = false;
                        iframe.style.display = 'none';
                        offlineBox.style.display = 'flex';
                        await invokeEnsureOrbitDaemon();
                        for (let attempt = 0; attempt < 6; attempt++) {
                            if (await checkOrbitPing()) {
                                if (retryBtn) {
                                    retryBtn.disabled = false;
                                    retryBtn.textContent = '重新连接';
                                }
                                mountOnlineIframe(tabId, theme);
                                return true;
                            }
                            await new Promise((r) => setTimeout(r, 350));
                        }
                        if (retryBtn) {
                            retryBtn.disabled = false;
                            retryBtn.textContent = '重新连接';
                        }
                        if (offlineHint) offlineHint.innerHTML = defaultOfflineHintHtml;
                        return false;
                    }

                    iframeLoaded = false;
                    iframe.style.display = 'none';
                    offlineBox.style.display = 'flex';
                    return false;
                };

                if (retryBtn) {
                    retryBtn.addEventListener('click', async () => {
                        if (isReconnectingOrbit) return;
                        isReconnectingOrbit = true;
                        retryBtn.disabled = true;
                        retryBtn.textContent = '正在拉起并重连...';
                        if (offlineHint) offlineHint.textContent = '正在拉起 Orbit 后台服务并检测端口 49222...';
                        try {
                            const ipcRes = await invokeEnsureOrbitDaemon();
                            for (let attempt = 0; attempt < 8; attempt++) {
                                if (await checkOrbitPing()) {
                                    mountOnlineIframe(currentOrbitTab, syncHostSurfaceBg());
                                    return;
                                }
                                await new Promise((r) => setTimeout(r, 400));
                            }
                            if (offlineHint) {
                                if (ipcRes === null) {
                                    offlineHint.innerHTML = '当前客户端尚未加载后台拉起桥接，请先运行 <code>python main.py start</code>，或重启反重力客户端生效。';
                                } else {
                                    offlineHint.innerHTML = defaultOfflineHintHtml;
                                }
                            }
                        } finally {
                            isReconnectingOrbit = false;
                            retryBtn.disabled = false;
                            retryBtn.textContent = '重新连接';
                        }
                    });
                }

                // 2. 在左侧设置栏滚动区中注入 Antigravity Orbit 分组 (放在底部 flex-1 占位之前，不遮挡 Projects 项目列表)
                const scrollArea = sidebar.firstElementChild || sidebar;
                const section = doc.createElement('div');
                section.className = 'orbit-settings-nav-section';
                section.innerHTML = `<div class="orbit-settings-nav-title">Antigravity Orbit</div>`;

                for (const item of ORBIT_SETTINGS_TABS) {
                    const btn = doc.createElement('button');
                    btn.type = 'button';
                    btn.className = 'orbit-settings-nav-btn';
                    btn.setAttribute('data-orbit-tab', item.id);
                    btn.innerHTML = `${item.icon}<span>${item.label}</span>`;
                    btn.addEventListener('click', (e) => {
                        e.stopPropagation();
                        openOrbitTab(item.id);
                    });
                    section.appendChild(btn);
                }

                const flexSpacer = Array.from(scrollArea.children).find((ch) =>
                    ch.tagName === 'DIV' && ch.className === 'flex-1' && ch.children.length === 0
                );
                if (flexSpacer) {
                    scrollArea.insertBefore(section, flexSpacer);
                } else {
                    scrollArea.appendChild(section);
                }

                // 3. 点击左侧栏任意原生设置项 (包括通用、模型、项目列表 Projects、工作区、账号等) 立即隐藏 Orbit 覆层恢复原生设置页
                sidebar.addEventListener('click', (e) => {
                    if (e.target && e.target.closest && e.target.closest('.orbit-settings-nav-section')) {
                        return;
                    }
                    showNativePane();
                }, true);

                // 若由外部快捷入口（如右上角「概览」卡片）触发打开指定页签，立即切换过去
                if (window.__orbitPendingTab) {
                    const pending = window.__orbitPendingTab;
                    window.__orbitPendingTab = null;
                    setTimeout(() => openOrbitTab(pending), 30);
                }
            }
        } catch (e) {}
    }

    /**
     * =========================================================================
     * 右上角「概览 (Overview)」顶部内嵌 Orbit 环形配额与当前任务消耗组件
     * 无突兀外框包裹，紧贴「概览」标题下方、功能列表顶部展示，精简界面模式下绝对保留显示
     * =========================================================================
     */
    function injectOverviewOrbitStyle(doc = document) {
        if (!doc || !doc.head || doc.getElementById('antigravity-orbit-overview-style')) return;
        try {
            const style = doc.createElement('style');
            style.id = 'antigravity-orbit-overview-style';
            style.textContent = `
                #antigravity-orbit-overview-card {
                    margin: 4px 12px 8px;
                    padding: 6px 2px 10px;
                    border: none;
                    border-bottom: 1px solid rgba(128, 128, 128, 0.14);
                    background: transparent;
                    font-size: 11px;
                    line-height: 1.38;
                    color: inherit;
                }
                .orbit-ov-head {
                    display: flex;
                    align-items: flex-start;
                    gap: 6px;
                    margin-bottom: 8px;
                }
                .orbit-ov-dot {
                    width: 6px;
                    height: 6px;
                    margin-top: 4px;
                    border-radius: 999px;
                    background: #10b981;
                    flex-shrink: 0;
                }
                .orbit-ov-dot.is-offline {
                    background: #f59e0b;
                }
                .orbit-ov-acc {
                    font-size: 11px;
                    font-weight: 600;
                    opacity: 0.9;
                    word-break: break-all;
                    line-height: 1.35;
                }
                .orbit-ov-rings {
                    display: grid;
                    grid-template-columns: repeat(2, minmax(0, 1fr));
                    gap: 10px;
                    align-items: center;
                    margin-bottom: 8px;
                }
                .orbit-ov-ring-item {
                    display: flex;
                    align-items: center;
                    gap: 7px;
                    min-width: 0;
                }
                .orbit-ov-ring-svg {
                    width: 38px;
                    height: 38px;
                    flex-shrink: 0;
                    display: block;
                }
                .orbit-ov-ring-bg {
                    fill: none;
                    stroke: rgba(128, 128, 128, 0.18);
                    stroke-width: 3.5;
                }
                .orbit-ov-ring-fg {
                    fill: none;
                    stroke: #10b981;
                    stroke-width: 3.5;
                    stroke-linecap: round;
                    transition: stroke-dashoffset 0.35s ease, stroke 0.25s ease;
                }
                .orbit-ov-ring-pct {
                    font-size: 10px;
                    font-weight: 700;
                    fill: currentColor;
                    text-anchor: middle;
                    dominant-baseline: central;
                    font-variant-numeric: tabular-nums;
                }
                .orbit-ov-ring-meta {
                    display: flex;
                    flex-direction: column;
                    min-width: 0;
                }
                .orbit-ov-ring-name {
                    font-size: 11px;
                    font-weight: 600;
                    opacity: 0.88;
                    white-space: nowrap;
                }
                .orbit-ov-ring-sub {
                    font-size: 9.5px;
                    opacity: 0.58;
                    white-space: nowrap;
                }
                .orbit-ov-stats {
                    display: flex;
                    flex-direction: column;
                    gap: 4px;
                    padding-top: 6px;
                    border-top: 1px dashed rgba(128, 128, 128, 0.14);
                    font-size: 10.5px;
                }
                .orbit-ov-stat-row {
                    display: flex;
                    align-items: center;
                    justify-content: space-between;
                    gap: 8px;
                }
                .orbit-ov-stat-lbl {
                    opacity: 0.65;
                    white-space: nowrap;
                }
                .orbit-ov-stat-val {
                    font-weight: 600;
                    opacity: 0.88;
                    overflow: hidden;
                    text-overflow: ellipsis;
                    white-space: nowrap;
                    text-align: right;
                    font-variant-numeric: tabular-nums;
                }
            `;
            (doc.head || doc).appendChild(style);
        } catch (e) {}
    }

    function _orbitQuotaBarColor(pct) {
        if (pct <= 20) return '#ef4444';
        if (pct <= 50) return '#f59e0b';
        return '#10b981';
    }

    function _orbitResolveCurrentConvInfo() {
        let convId = '';
        let title = '';
        const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
        try {
            // 1. 优先从 URL hash/search 或当前选中带 data-conversation-id 的 DOM 提取精确 convId
            const urlMatch = String(window.location.href || '').match(UUID_RE);
            if (urlMatch) convId = urlMatch[0];
            if (!convId) {
                const activeCidEl = document.querySelector('[aria-current="page"][data-conversation-id], [aria-selected="true"][data-conversation-id], [data-active="true"][data-conversation-id]');
                if (activeCidEl) {
                    const attrVal = activeCidEl.getAttribute('data-conversation-id') || '';
                    if (UUID_RE.test(attrVal)) convId = attrVal.match(UUID_RE)[0];
                }
            }

            // 2. 扫描顶部面包屑区域（优先限定在顶部标题栏/导航栏内查找，避免流式输出时全页 getBoundingClientRect 重排）
            const vw = window.innerWidth || 1280;
            const headerScope = document.querySelector('header, nav, [role="banner"], [class*="titlebar"], [class*="header"]') || document;
            const topEls = headerScope.querySelectorAll('div, span, a, p, h1, h2');
            const scanLimit = Math.min(topEls.length, 180);
            for (let i = 0; i < scanLimit; i++) {
                const el = topEls[i];
                if (!el || !el.getBoundingClientRect) continue;
                if (el.closest && el.closest('#antigravity-orbit-settings-panel, #antigravity-orbit-overview-card, [role="dialog"], .bg-sidebar')) continue;
                if (el.children && el.children.length > 4) continue;
                const txt = (el.textContent || '').trim();
                if (!txt.includes(' / ') || txt.length < 5 || txt.length > 160) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0 || r.top < 16 || r.top > 76 || r.height > 44 || r.left > vw * 0.72) continue;
                const segs = txt.split(' / ');
                const lastSeg = (segs[segs.length - 1] || '').replace(/(?:\.\.\.|…)+$/, '').trim();
                if (lastSeg && !/^(Antigravity|Settings|设置)$/i.test(lastSeg)) {
                    title = lastSeg;
                    break;
                }
            }

            // 3. 兜底读取左侧栏当前高亮激活的会话标题
            if (!title) {
                const activeSide = document.querySelector('.bg-sidebar [aria-current], .bg-sidebar [aria-selected="true"], .bg-sidebar [data-state="active"]');
                if (activeSide) {
                    const st = (activeSide.textContent || '').split('\n')[0].replace(/(?:\.\.\.|…)+$/, '').trim();
                    if (st && st.length >= 2 && st.length <= 120) title = st;
                }
            }
        } catch (e) {}
        return { convId, title };
    }

    const ORBIT_RING_CIRCUMFERENCE = 2 * Math.PI * 15; // r=15 -> ~94.248

    function renderOverviewOrbitCardContent(cardEl) {
        if (!cardEl) return;
        const sum = latestOverviewSummary;
        let gPct = null;
        let cPct = null;
        let accName = 'Orbit';
        let usageTxt = '--';
        let taskTxt = '读取中...';
        let isOffline = false;

        if (latestQuotaData) {
            try {
                const qInfo = parseQuotaBuckets(latestQuotaData);
                if (typeof qInfo.gemini.pct5h === 'number') gPct = Math.max(0, Math.min(100, Math.round(qInfo.gemini.pct5h)));
                if (typeof qInfo.claude.pct5h === 'number') cPct = Math.max(0, Math.min(100, Math.round(qInfo.claude.pct5h)));
            } catch (e) {}
        }
        if (sum && sum.success) {
            const act = sum.active_account || {};
            const t = sum.today || {};
            const ct = sum.current_task || {};
            if (act.email) accName = String(act.email).trim();
            if (gPct === null && typeof act.gemini_5h === 'number') gPct = Math.max(0, Math.min(100, Math.round(act.gemini_5h)));
            if (cPct === null && typeof act.claude_5h === 'number') cPct = Math.max(0, Math.min(100, Math.round(act.claude_5h)));
            usageTxt = `${t.turns || 0}轮 · ${t.input_str || '0'} / 命中${t.cache_hit_pct || 0}%`;
            if (ct && (ct.turns > 0 || ct.input_tokens > 0 || ct.output_tokens > 0)) {
                taskTxt = `${ct.turns || 0}轮 · ${ct.input_str || '0'} / 命中${ct.cache_hit_pct || 0}%`;
            } else {
                taskTxt = '暂无消耗';
            }
        } else if (sum && sum.offline) {
            isOffline = true;
            usageTxt = '未连接';
            taskTxt = '服务离线';
        }

        const dotEl = cardEl.querySelector('.orbit-ov-dot');
        const accEl = cardEl.querySelector('.orbit-ov-acc');
        const uEl = cardEl.querySelector('.orbit-ov-today-val');
        const tEl = cardEl.querySelector('.orbit-ov-task-val');
        if (dotEl) dotEl.classList.toggle('is-offline', isOffline);
        if (accEl && accEl.textContent !== accName) {
            accEl.textContent = accName;
            accEl.title = accName;
        }
        if (uEl && uEl.textContent !== usageTxt) uEl.textContent = usageTxt;
        if (tEl && tEl.textContent !== taskTxt) tEl.textContent = taskTxt;

        const setRing = (kind, pct) => {
            const fgEl = cardEl.querySelector(`.orbit-ov-ring-fg[data-kind="${kind}"]`);
            const pctEl = cardEl.querySelector(`.orbit-ov-ring-pct[data-kind="${kind}"]`);
            if (pct === null || Number.isNaN(pct)) {
                if (fgEl) {
                    fgEl.style.strokeDasharray = `${ORBIT_RING_CIRCUMFERENCE.toFixed(2)}`;
                    fgEl.style.strokeDashoffset = `${ORBIT_RING_CIRCUMFERENCE.toFixed(2)}`;
                }
                if (pctEl && pctEl.textContent !== '--') pctEl.textContent = '--';
            } else {
                const offset = ORBIT_RING_CIRCUMFERENCE * (1 - pct / 100);
                if (fgEl) {
                    fgEl.style.strokeDasharray = `${ORBIT_RING_CIRCUMFERENCE.toFixed(2)}`;
                    fgEl.style.strokeDashoffset = `${offset.toFixed(2)}`;
                    fgEl.style.stroke = _orbitQuotaBarColor(pct);
                }
                const txt = `${pct}%`;
                if (pctEl && pctEl.textContent !== txt) pctEl.textContent = txt;
            }
        };
        setRing('gemini', gPct);
        setRing('claude', cPct);
    }

    async function refreshOverviewOrbitData(force = false) {
        const now = Date.now();
        const convInfo = _orbitResolveCurrentConvInfo();
        const curKey = `${convInfo.convId}|${convInfo.title}`;
        const convChanged = Boolean(curKey && curKey !== lastOverviewConvKey);
        if (convChanged) {
            lastOverviewConvKey = curKey;
        }
        if (!force && !convChanged && (now - lastOverviewFetchTs < 10000)) return;
        lastOverviewFetchTs = now;
        const cfg = (typeof CUSTOM_CONFIG !== 'undefined' ? CUSTOM_CONFIG : {}) || {};
        const orbitPort = cfg.lock_port || 49222;
        const params = [];
        if (convInfo.convId) params.push(`conv_id=${encodeURIComponent(convInfo.convId)}`);
        if (convInfo.title) params.push(`title=${encodeURIComponent(convInfo.title)}`);
        const qs = params.length ? `?${params.join('&')}` : '';
        try {
            const res = await fetch(`http://127.0.0.1:${orbitPort}/usage_summary${qs}`, { method: 'GET', cache: 'no-store' });
            if (!res.ok) throw new Error('http_' + res.status);
            latestOverviewSummary = await res.json();
        } catch (e) {
            latestOverviewSummary = { success: false, offline: true };
        }
        const card = document.getElementById('antigravity-orbit-overview-card');
        if (card) renderOverviewOrbitCardContent(card);
    }

    function scheduleOverviewSwitchCheck() {
        try {
            const convInfo = _orbitResolveCurrentConvInfo();
            const curKey = `${convInfo.convId}|${convInfo.title}`;
            if (!curKey || curKey === lastOverviewConvKey) return;
            if (overviewSwitchDebounceTimer) clearTimeout(overviewSwitchDebounceTimer);
            overviewSwitchDebounceTimer = setTimeout(() => {
                overviewSwitchDebounceTimer = null;
                refreshOverviewOrbitData(true);
            }, 250);
        } catch (e) {}
    }

    function mountOverviewOrbitWidget(doc = document) {
        if (!doc || !doc.body) return;
        try {
            const existing = doc.getElementById('antigravity-orbit-overview-card');
            if (existing && existing.isConnected) {
                renderOverviewOrbitCardContent(existing);
                scheduleOverviewSwitchCheck();
                return;
            }
            const vw = window.innerWidth || 1280;
            const vh = window.innerHeight || 720;
            const candidates = doc.querySelectorAll('div, span, h2, h3, p');
            let targetCard = null;
            let headerNode = null;
            for (const node of candidates) {
                if (!node || !node.getBoundingClientRect) continue;
                if (node.closest && node.closest('[data-testid="settings-sidebar"], .bg-sidebar, #antigravity-orbit-settings-panel, #antigravity-orbit-overview-card')) continue;
                if (node.closest && node.closest('[role="dialog"]') && !node.closest('[data-testid^="overview-panel-host"]')) continue;
                const txt = (node.textContent || '').trim();
                if (!/^(?:Overview|概览|概覽)$/i.test(txt)) continue;
                if (node.children && node.children.length > 1) continue;
                const nr = node.getBoundingClientRect();
                if (nr.width === 0 || nr.left < vw * 0.5 || nr.top > vh * 0.45) continue;

                let cur = node.parentElement;
                for (let d = 0; d < 4 && cur && cur !== doc.body; d++) {
                    const cTxt = (cur.textContent || '');
                    const hits = [/(?:Review|评审|評審)/i, /(?:Files|文件|檔案)/i, /Terminal|终端|終端/i, /(?:Marketplace|Plugins|插件中心)/i].filter(re => re.test(cTxt)).length;
                    const cr = cur.getBoundingClientRect();
                    if (hits >= 2 && cr.width >= 150 && cr.width <= 480) {
                        targetCard = cur;
                        headerNode = node;
                        break;
                    }
                    cur = cur.parentElement;
                }
                if (targetCard) break;
            }
            if (!targetCard) return;

            targetCard.setAttribute('data-orbit-overview-guard', 'true');
            injectOverviewOrbitStyle(doc);
            const card = doc.createElement('div');
            card.id = 'antigravity-orbit-overview-card';
            const circ = ORBIT_RING_CIRCUMFERENCE.toFixed(2);
            card.innerHTML = `
                <div class="orbit-ov-head">
                    <span class="orbit-ov-dot"></span>
                    <span class="orbit-ov-acc">Orbit</span>
                </div>
                <div class="orbit-ov-rings">
                    <div class="orbit-ov-ring-item">
                        <svg class="orbit-ov-ring-svg" viewBox="0 0 38 38">
                            <circle class="orbit-ov-ring-bg" cx="19" cy="19" r="15"></circle>
                            <circle class="orbit-ov-ring-fg" data-kind="gemini" cx="19" cy="19" r="15" transform="rotate(-90 19 19)" stroke-dasharray="${circ}" stroke-dashoffset="${circ}"></circle>
                            <text class="orbit-ov-ring-pct" data-kind="gemini" x="19" y="19">--</text>
                        </svg>
                        <div class="orbit-ov-ring-meta">
                            <span class="orbit-ov-ring-name">Gemini</span>
                            <span class="orbit-ov-ring-sub">5h 配额</span>
                        </div>
                    </div>
                    <div class="orbit-ov-ring-item">
                        <svg class="orbit-ov-ring-svg" viewBox="0 0 38 38">
                            <circle class="orbit-ov-ring-bg" cx="19" cy="19" r="15"></circle>
                            <circle class="orbit-ov-ring-fg" data-kind="claude" cx="19" cy="19" r="15" transform="rotate(-90 19 19)" stroke-dasharray="${circ}" stroke-dashoffset="${circ}"></circle>
                            <text class="orbit-ov-ring-pct" data-kind="claude" x="19" y="19">--</text>
                        </svg>
                        <div class="orbit-ov-ring-meta">
                            <span class="orbit-ov-ring-name">Claude</span>
                            <span class="orbit-ov-ring-sub">5h 配额</span>
                        </div>
                    </div>
                </div>
                <div class="orbit-ov-stats">
                    <div class="orbit-ov-stat-row">
                        <span class="orbit-ov-stat-lbl">当前任务</span>
                        <span class="orbit-ov-stat-val orbit-ov-task-val">读取中...</span>
                    </div>
                    <div class="orbit-ov-stat-row">
                        <span class="orbit-ov-stat-lbl">今日累计</span>
                        <span class="orbit-ov-stat-val orbit-ov-today-val">--</span>
                    </div>
                </div>
            `;

            // 紧贴「概览」标题行下方插入，保留左右留白、无突兀方形外框且不带多余按钮
            let headerChild = headerNode;
            while (headerChild && headerChild.parentElement && headerChild.parentElement !== targetCard) {
                headerChild = headerChild.parentElement;
            }
            if (headerChild && headerChild.parentElement === targetCard && headerChild.nextSibling) {
                targetCard.insertBefore(card, headerChild.nextSibling);
            } else {
                targetCard.insertBefore(card, targetCard.firstChild);
            }
            renderOverviewOrbitCardContent(card);
            refreshOverviewOrbitData(true);
        } catch (e) {}
    }

    /**
     * 隐藏底部 "Give Feedback / Provide Feedback / 提供反馈" 按钮
     */
    function injectHideFeedbackStyle(doc = document) {
        if (!doc || !doc.head || doc.getElementById('antigravity-hide-feedback-style')) return;
        try {
            const style = doc.createElement('style');
            style.id = 'antigravity-hide-feedback-style';
            style.textContent = `
                [data-testid="settings-nav-item-Provide Feedback"],
                [data-orbit-feedback-hidden="true"] {
                    display: none !important;
                }
            `;
            (doc.head || doc).appendChild(style);
        } catch (e) {}
    }

    function hideFeedbackButtons(scope = document) {
        if (!scope || !scope.querySelectorAll) return;
        try {
            const btns = scope.querySelectorAll('[data-testid="settings-sidebar"] button, .bg-sidebar button, [data-testid="settings-nav-item-Provide Feedback"]');
            for (const b of btns) {
                const txt = (b.textContent || '').trim();
                if (/^(Give Feedback|Provide Feedback|Feedback|提供反馈|提供回饋)$/i.test(txt)) {
                    b.setAttribute('data-orbit-feedback-hidden', 'true');
                    b.style.setProperty('display', 'none', 'important');
                }
            }
        } catch (e) {}
    }

    /**
     * 启动 MutationObserver 监听引擎
     */
    // =========================================================================
    // 界面精简：隐藏模型下拉菜单底部的「View Usage」与「Google AI Pro / Upgrade to AI Ultra」升级栏
    // =========================================================================
    function getCustomCfg() {
        return (typeof CUSTOM_CONFIG !== 'undefined' && CUSTOM_CONFIG) ? CUSTOM_CONFIG : {};
    }

    try {
        if (window.__orbitModelMenuClickHandler) {
            document.removeEventListener('click', window.__orbitModelMenuClickHandler, true);
        }
    } catch (_) {}

    const _onOrbitModelMenuClick = () => {
        if (getCustomCfg().hide_model_menu_footer !== true) return;
        setTimeout(() => { try { applyModelMenuFooterHider(document); } catch (_) {} }, 60);
        setTimeout(() => { try { applyModelMenuFooterHider(document); } catch (_) {} }, 220);
    };
    window.__orbitModelMenuClickHandler = _onOrbitModelMenuClick;
    document.addEventListener('click', _onOrbitModelMenuClick, true);

    function findOpenModelDropdownPopups(root) {
        const results = new Set();
        if (!root) return results;
        const containerNode = root.body || root;
        const fullText = containerNode.textContent || '';
        // 极速短路：页面中未出现模型弹窗特征词（含中英文）时直接返回，零性能开销
        if (
            !fullText.includes('View Usage') &&
            !fullText.includes('查看用量') &&
            !fullText.includes('查看使用量') &&
            !fullText.includes('Upgrade to AI Ultra') &&
            !fullText.includes('升级到 AI Ultra') &&
            !fullText.includes('升級至 AI Ultra') &&
            !fullText.includes('Higher limits on AI Ultra') &&
            !fullText.includes('AI Ultra 享更高限额') &&
            !fullText.includes('AI Ultra 享更高限額')
        ) {
            return results;
        }

        const isModelMenuText = (tc) => (
            (tc.includes('Gemini') || tc.includes('Claude') || tc.includes('Orchestrator')) &&
            (tc.includes('View Usage') || tc.includes('查看用量') || tc.includes('查看使用量') ||
             tc.includes('Upgrade to AI Ultra') || tc.includes('升级到 AI Ultra') || tc.includes('升級至 AI Ultra') ||
             tc.includes('Higher limits on AI Ultra') || tc.includes('AI Ultra 享更高限额') || tc.includes('AI Ultra 享更高限額'))
        );

        const anchorRe = /^(?:View Usage|查看用量|查看使用量|Upgrade to AI Ultra|升级到 AI Ultra|升級至 AI Ultra|Higher limits on AI Ultra|AI Ultra 享更高限额|AI Ultra 享更高限額)(?:\s*[›>→])?$/i;
        const nodes = containerNode.querySelectorAll('button, a, span, div');
        for (let i = 0; i < nodes.length; i++) {
            const el = nodes[i];
            if (!el || (el.closest && el.closest('#antigravity-orbit-settings-panel, #antigravity-orbit-overview-card'))) {
                continue;
            }
            const t = (el.textContent || '').trim();
            if (!t || t.length > 42 || !anchorRe.test(t)) continue;

            // 从锚点向上查找同时包含模型列表与底部栏的最小弹层卡片（兼容 Portal / #root / Radix / Shadow DOM）
            let cur = el.parentElement;
            let best = null;
            for (let depth = 0; cur && cur !== document.body && cur !== document.documentElement && depth < 14; depth++) {
                const r = cur.getBoundingClientRect ? cur.getBoundingClientRect() : null;
                if (r && r.width >= 180 && r.width <= 540 && r.height >= 110 && r.height <= 780) {
                    const tc = cur.textContent || '';
                    if (isModelMenuText(tc)) {
                        best = cur;
                        break;
                    }
                }
                cur = cur.parentElement;
            }
            if (best) results.add(best);
        }
        return results;
    }

    function hideModelMenuFooterInPopup(pop) {
        if (!pop || getCustomCfg().hide_model_menu_footer !== true) return;
        const isModelListBlock = (node) => {
            const tc = (node && node.textContent) || '';
            return tc.includes('Gemini') || tc.includes('Claude') || tc.includes('Orchestrator');
        };
        const hideWithPrevDivider = (targetEl) => {
            if (!targetEl || targetEl.getAttribute('data-orbit-hidden-footer') === '1') return;
            targetEl.setAttribute('data-orbit-hidden-footer', '1');
            targetEl.style.setProperty('display', 'none', 'important');
            const prev = targetEl.previousElementSibling;
            if (prev) {
                const pt = (prev.textContent || '').trim();
                const pr = prev.getBoundingClientRect ? prev.getBoundingClientRect() : null;
                if (!pt && (!pr || pr.height <= 4)) {
                    prev.setAttribute('data-orbit-hidden-footer', '1');
                    prev.style.setProperty('display', 'none', 'important');
                }
            }
        };

        const elems = pop.querySelectorAll('button, a, div, span');
        elems.forEach((el) => {
            if (!el) return;
            const t = (el.textContent || '').trim();
            if (/^(?:View Usage|查看用量|查看使用量)(?:\s*[›>→])?$/i.test(t)) {
                let row = el.closest('button, a, [role="menuitem"]') || el;
                while (row.parentElement && row.parentElement !== pop && !isModelListBlock(row.parentElement)) {
                    const pt = (row.parentElement.textContent || '').trim();
                    if (pt.length <= 24) row = row.parentElement;
                    else break;
                }
                hideWithPrevDivider(row);
            } else if (/^(?:Upgrade to AI Ultra|升级到 AI Ultra|升級至 AI Ultra|Higher limits on AI Ultra|AI Ultra 享更高限额|AI Ultra 享更高限額)$/i.test(t)) {
                let box = el;
                while (box.parentElement && box.parentElement !== pop && !isModelListBlock(box.parentElement)) {
                    const pt = (box.parentElement.textContent || '').trim();
                    if (pt.includes('View Usage') || pt.includes('查看用量') || pt.includes('查看使用量')) break;
                    box = box.parentElement;
                }
                hideWithPrevDivider(box);
            }
        });
    }

    function applyModelMenuFooterHider(doc) {
        if (!doc || !doc.body) return;
        if (getCustomCfg().hide_model_menu_footer !== true) return;
        const candidates = findOpenModelDropdownPopups(doc);
        if (typeof trackedShadowRoots !== 'undefined' && trackedShadowRoots && trackedShadowRoots.forEach) {
            trackedShadowRoots.forEach((sr) => {
                findOpenModelDropdownPopups(sr).forEach((el) => candidates.add(el));
            });
        }
        candidates.forEach((pop) => hideModelMenuFooterInPopup(pop));
    }

    function startLocalizationObserver() {
        const root = document.body || document.documentElement;
        if (!root) return;

        const cfg = (typeof CUSTOM_CONFIG !== 'undefined' ? CUSTOM_CONFIG : {}) || {};

        // 同步通过 nativeStorage 禁用后台自动检查更新，实时阻断运行中实例的定时更新器（兼容 preload 隔离上下文与主世界）
        try {
            const _ns = (typeof storageAPI !== 'undefined' && storageAPI && typeof storageAPI.updateItems === 'function')
                ? storageAPI
                : window.nativeStorage;
            if (cfg.disable_auto_update !== false && _ns && typeof _ns.updateItems === 'function') {
                _ns.updateItems({ autoCheckForUpdates: 'false' });
            }
        } catch (e) {}

        if (cfg.hide_ide_buttons === true || cfg.clean_ui === true) {
            injectIdeHidingStyle(document);
            removeIdeHeaderButtons(root);
        } else {
            const oldIdeStyle = document.getElementById('antigravity-ide-hider-style');
            if (oldIdeStyle) oldIdeStyle.remove();
        }

        if (cfg.compact_ui_mode === true) {
            injectCompactUiStyle(document);
        } else {
            const oldCompact = document.getElementById('antigravity-compact-ui-style');
            if (oldCompact) oldCompact.remove();
        }

        if (cfg.clean_sidebar_and_menu === true) {
            // 热重载时先移除旧版样式确保新规则立即生效
            const prevCleanStyle = document.getElementById('antigravity-clean-sidebar-style');
            if (prevCleanStyle) prevCleanStyle.remove();
            injectCleanSidebarStyle(document);
            mountTopSettingsButton(document);
        } else {
            const oldSidebarStyle = document.getElementById('antigravity-clean-sidebar-style');
            if (oldSidebarStyle) oldSidebarStyle.remove();
            const oldSettingsBtn = document.getElementById('antigravity-top-settings-wrapper');
            if (oldSettingsBtn) oldSettingsBtn.remove();
            if (document.documentElement && document.documentElement.classList && typeof document.documentElement.classList.remove === 'function') {
                document.documentElement.classList.remove('orbit-top-settings-mounted');
            }
        }

        // 移除顶栏右上角悬浮额度胶囊，同时保留后台低额度自动切换监控轮询
        const oldQuota = document.getElementById('antigravity-quota-root');
        if (oldQuota) oldQuota.remove();
        if (cfg.auto_switch_on_low_quota !== false || cfg.notify_on_quota_exhausted === true) {
            ensureQuotaPolling();
        }

        if (cfg.hide_feedback_button === true) {
            injectHideFeedbackStyle(document);
            hideFeedbackButtons(root);
        } else {
            const oldFbStyle = document.getElementById('antigravity-hide-feedback-style');
            if (oldFbStyle) oldFbStyle.remove();
            try {
                document.querySelectorAll('[data-orbit-feedback-hidden="true"]').forEach((el) => {
                    el.removeAttribute('data-orbit-feedback-hidden');
                    el.style.removeProperty('display');
                });
            } catch (e) {}
        }

        if (cfg.hide_model_menu_footer !== true) {
            try {
                document.querySelectorAll('[data-orbit-hidden-footer="1"]').forEach((el) => {
                    el.removeAttribute('data-orbit-hidden-footer');
                    el.style.removeProperty('display');
                });
            } catch (e) {}
        }

        mountOrbitInSettingsModal(document);
        mountOverviewOrbitWidget(document);
        try { applyModelMenuFooterHider(document); } catch (e) {}
        if (!overviewPollTimer) {
            overviewPollTimer = setInterval(() => {
                mountOverviewOrbitWidget(document);
                refreshOverviewOrbitData(false);
            }, 10000);
        }
        autoDismissAntigravityPopups(document);
        if (!autoDismissTimer) {
            autoDismissTimer = setInterval(() => autoDismissAntigravityPopups(document), 1000);
        }
        if (!startupBurstTimer) {
            let burstCount = 0;
            startupBurstTimer = setInterval(() => {
                burstCount++;
                autoDismissAntigravityPopups(document);
                if (burstCount >= 50) {
                    clearInterval(startupBurstTimer);
                    startupBurstTimer = null;
                }
            }, 350);
        }

        try {
            translateNode(root);
        } catch (e) {}

        if (activeObserver) return;

        const runDomMaintenanceSweep = () => {
            lastObserverSweepTs = Date.now();
            if (cfg.hide_ide_buttons === true || cfg.clean_ui === true) {
                removeIdeHeaderButtons(root);
            }
            if (cfg.hide_feedback_button === true) {
                if (!document.getElementById('antigravity-hide-feedback-style')) {
                    injectHideFeedbackStyle(document);
                }
                hideFeedbackButtons(root);
            }
            if (cfg.compact_ui_mode === true && !document.getElementById('antigravity-compact-ui-style')) {
                injectCompactUiStyle(document);
            }
            if (cfg.clean_sidebar_and_menu === true) {
                if (!document.getElementById('antigravity-clean-sidebar-style')) {
                    injectCleanSidebarStyle(document);
                }
                if (!document.getElementById('antigravity-top-settings-wrapper')) {
                    mountTopSettingsButton(document);
                }
            }
            const staleQuota = document.getElementById('antigravity-quota-root');
            if (staleQuota) staleQuota.remove();
            mountOrbitInSettingsModal(document);
            mountOverviewOrbitWidget(document);
            try { applyModelMenuFooterHider(document); } catch (_) {}
            autoDismissAntigravityPopups(document);
        };

        const scheduleDomMaintenanceSweep = () => {
            const elapsed = Date.now() - lastObserverSweepTs;
            if (elapsed >= 300) {
                if (observerSweepTimer) {
                    clearTimeout(observerSweepTimer);
                    observerSweepTimer = null;
                }
                runDomMaintenanceSweep();
                return;
            }
            if (!observerSweepTimer) {
                observerSweepTimer = setTimeout(() => {
                    observerSweepTimer = null;
                    runDomMaintenanceSweep();
                }, Math.max(40, 300 - elapsed));
            }
        };

        activeObserver = new MutationObserver((mutations) => {
            // 1. 全页 DOM 巡检合并至 120ms 首尾节流，避免 AI 流式输出时每帧重复扫描全页
            scheduleDomMaintenanceSweep();
            // 2. 仅对本次新增节点或变更文本节点即时翻译，保证弹窗与菜单零延迟
            for (const m of mutations) {
                if (m.type === 'childList') {
                    for (const n of m.addedNodes) {
                        translateNode(n);
                        if ((cfg.hide_ide_buttons === true || cfg.clean_ui === true) && n.nodeType === Node.ELEMENT_NODE) {
                            removeIdeHeaderButtons(n);
                        }
                    }
                } else if (m.type === 'characterData') {
                    translateNode(m.target);
                }
            }
        });

        const config = { childList: true, subtree: true, characterData: true };
        try {
            activeObserver.observe(root, config);
        } catch (e) {}

        // Shadow DOM 穿透拦截（通过动态回调挂钩，CDP 热注入新版运行时自动切换至最新闭包，绝不残留旧观察器）
        window.__orbitOnAttachShadow = (shadowRoot) => {
            try {
                trackedShadowRoots.add(shadowRoot);
                if (cfg.hide_ide_buttons === true || cfg.clean_ui === true) {
                    injectIdeHidingStyle(shadowRoot);
                    removeIdeHeaderButtons(shadowRoot);
                }
                if (cfg.compact_ui_mode === true) {
                    injectCompactUiStyle(shadowRoot);
                }
                if (cfg.clean_sidebar_and_menu === true) {
                    injectCleanSidebarStyle(shadowRoot);
                }
                if (activeObserver) activeObserver.observe(shadowRoot, config);
                translateNode(shadowRoot);
                autoDismissAntigravityPopups(shadowRoot);
            } catch (e) {}
        };
        if (!Element.prototype.__orbitShadowHooked) {
            Element.prototype.__orbitShadowHooked = true;
            const originalAttachShadow = Element.prototype.attachShadow;
            Element.prototype.attachShadow = function(...args) {
                const shadowRoot = originalAttachShadow.apply(this, args);
                if (typeof window.__orbitOnAttachShadow === 'function') {
                    window.__orbitOnAttachShadow(shadowRoot);
                }
                return shadowRoot;
            };
        }
    }

    // 页面生命周期挂载（追踪启动期兜底定时器并在 activeObserver 就绪后跳过冗余重挂载）
    const _retryStartObserver = () => {
        if (activeObserver) {
            try {
                if (document.body) translateNode(document.body);
                mountTopSettingsButton(document);
                mountOverviewOrbitWidget(document);
            } catch (e) {}
            return;
        }
        startLocalizationObserver();
    };
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', startLocalizationObserver);
    } else {
        startLocalizationObserver();
    }
    window.__orbitLoadObserverHandler = _retryStartObserver;
    window.addEventListener('load', window.__orbitLoadObserverHandler);
    for (const _delayMs of [150, 500, 1200, 2500]) {
        startupInitTimers.push(setTimeout(_retryStartObserver, _delayMs));
    }
})();
