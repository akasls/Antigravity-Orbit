const fs = require('fs');
const path = require('path');
const child_process = require('child_process');

const SIGNATURE_START = "/* === ANTIGRAVITY_LOCALIZATION_START === */";
const SIGNATURE_END = "/* === ANTIGRAVITY_LOCALIZATION_END === */";

class AsarPatcher {
    constructor(resourcesDir, options = {}) {
        this.resourcesDir = path.resolve(resourcesDir);
        this.asarPath = path.join(this.resourcesDir, 'app.asar');
        this.bakPath = path.join(this.resourcesDir, 'app.asar.bak');
        this.metaPath = path.join(this.resourcesDir, '.localization_info.json');
        this.options = options;
        this.customConfig = options.customConfig || {};
        this.isEnglish = !!options.en || (this.customConfig && this.customConfig.language === 'en');
        this.isTraditional = !this.isEnglish && (!!options.tw || (this.customConfig && this.customConfig.language === 'zh-TW'));
        this.tempDir = path.join(this.resourcesDir, '_temp_asar_build');
    }

    /**
     * 执行命令封装
     */
    static runCmd(cmd) {
        try {
            const out = child_process.execSync(cmd, { encoding: 'utf-8', stdio: 'pipe', windowsHide: true });
            return { success: true, stdout: out, stderr: '' };
        } catch (e) {
            return { success: false, stdout: e.stdout || '', stderr: e.stderr || e.message };
        }
    }

    /**
     * macOS Ad-hoc 深度重签名
     */
    resignMacApp() {
        if (process.platform !== 'darwin') return;
        let current = this.resourcesDir;
        let appPath = null;
        for (let i = 0; i < 8; i++) {
            if (current.endsWith('.app')) {
                appPath = current;
                break;
            }
            const parent = path.dirname(current);
            if (parent === current) break;
            current = parent;
        }

        if (appPath && fs.existsSync(appPath)) {
            console.log(`[签名] 正在对 macOS 应用包进行本地重签名: ${appPath} ...`);
            const res = AsarPatcher.runCmd(`codesign --force --deep --sign - "${appPath}"`);
            if (res.success) {
                console.log('[签名] 重新签名完成！');
            } else {
                console.warn('[警告] 重签名提示:', res.stderr || res.stdout);
            }
        }
    }

    /**
     * 安装并注入汉化
     */
    install(runtimeJs) {
        if (!fs.existsSync(this.asarPath)) {
            throw new Error(`未在目标目录找到 app.asar: ${this.resourcesDir}`);
        }

        // 1. 安全备份与版本同步校验：
        // 若当前 app.asar 不含任何 Orbit 注入签名，说明它是刚安装或刚自动更新后的官方纯净新版 app.asar！
        // 此时必须用当前新版 app.asar 更新 app.asar.bak，绝不能用旧版 .bak 覆盖新版 app.asar！
        let isCurrentAsarPatched = false;
        try {
            const currentBuf = fs.readFileSync(this.asarPath);
            isCurrentAsarPatched = currentBuf.includes(Buffer.from('ANTIGRAVITY_LOCALIZATION_START')) ||
                                   currentBuf.includes(Buffer.from('ANTIGRAVITY_DYNAMIC_PROXY_START')) ||
                                   currentBuf.includes(Buffer.from('ANTIGRAVITY_OPTIMIZATION_START'));
        } catch (e) {}

        if (!fs.existsSync(this.bakPath) || !isCurrentAsarPatched) {
            console.log('[备份] 检测到官方原始包或更新后的新版 app.asar，正在同步创建官方备份: app.asar.bak ...');
            fs.copyFileSync(this.asarPath, this.bakPath);
            console.log('[备份] 官方备份完成！');
        }

        // 同步维护 app.asar.unpacked 与 app.asar.bak.unpacked 软链接，防止 asar 提取时因缺少 bak.unpacked 报错
        const unpackedDir = path.join(this.resourcesDir, 'app.asar.unpacked');
        const bakUnpackedDir = path.join(this.resourcesDir, 'app.asar.bak.unpacked');
        if (fs.existsSync(unpackedDir) && !fs.existsSync(bakUnpackedDir)) {
            try {
                if (process.platform === 'win32') {
                    fs.symlinkSync(unpackedDir, bakUnpackedDir, 'junction');
                } else {
                    fs.symlinkSync(unpackedDir, bakUnpackedDir, 'dir');
                }
            } catch (e) {}
        }

        // 2. 清理并解包（直接从官方纯净备份 app.asar.bak 解包，绝不提前用未注入的备份覆盖运行中的 app.asar！）
        if (fs.existsSync(this.tempDir)) {
            fs.rmSync(this.tempDir, { recursive: true, force: true });
        }

        const extractSource = fs.existsSync(this.bakPath) ? this.bakPath : this.asarPath;
        console.log('[解包] 正在从官方纯净备份提取资源文件...');
        const extractCmd = `npx -y @electron/asar extract "${extractSource}" "${this.tempDir}"`;
        const extractRes = AsarPatcher.runCmd(extractCmd);
        if (!extractRes.success || !fs.existsSync(this.tempDir)) {
            throw new Error(`解包失败: ${extractRes.stderr}\n${extractRes.stdout}`);
        }

        // 3. 读取目标客户端版本号并执行补丁注入
        let detectedVersion = '2.42.0';
        try {
            const pkgPath = path.join(this.tempDir, 'package.json');
            if (fs.existsSync(pkgPath)) {
                const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf-8'));
                if (pkg && pkg.version) detectedVersion = String(pkg.version);
            }
        } catch (e) {}

        try {
            this._patchPreload(runtimeJs);
            this._patchIdeInstalled();
            if (!this.isEnglish) {
                this._patchMenu();
                this._patchTray();
                this._patchLoadingOverlay();
                this._patchCustomWindowControls();
                this._patchMainDialogs();
            }
            this._patchUpdater();
            this._patchPerformanceAndTelemetry();
            this._handleAppUpdateYml();
        } catch (e) {
            fs.rmSync(this.tempDir, { recursive: true, force: true });
            throw e;
        }

        // 4. 打包到暂存文件 app.asar.new (原子构建：绝不在打包期间破坏原 app.asar)
        const stagingAsarPath = path.join(this.resourcesDir, 'app.asar.new');
        if (fs.existsSync(stagingAsarPath)) {
            try { fs.unlinkSync(stagingAsarPath); } catch (e) {}
        }
        console.log('[打包] 正在将修改后的资源封装到暂存包 app.asar.new...');
        const packCmd = `npx -y @electron/asar pack "${this.tempDir}" "${stagingAsarPath}" --unpack-dir "**/chrome-devtools-mcp/**"`;
        const packRes = AsarPatcher.runCmd(packCmd);

        // 清理临时工作目录
        fs.rmSync(this.tempDir, { recursive: true, force: true });

        if (!packRes.success || !fs.existsSync(stagingAsarPath)) {
            throw new Error(`打包失败: ${packRes.stderr}\n${packRes.stdout}`);
        }

        // 若为 --stage-only 模式，保留 app.asar.new 与独立 staged_runtime_version 等待调用方关闭客户端后毫秒级原子切换（绝不篡改当前已安装的 runtime_version）
        const metaLang = this.isEnglish ? 'en' : (this.isTraditional ? 'zh-TW' : 'zh-CN');
        if (this.options && this.options.stageOnly) {
            try {
                let prevMeta = {};
                if (fs.existsSync(this.metaPath)) {
                    try { prevMeta = JSON.parse(fs.readFileSync(this.metaPath, 'utf-8')) || {}; } catch (_) {}
                }
                fs.writeFileSync(this.metaPath, JSON.stringify({
                    ...prevMeta,
                    localized: true,
                    lang: metaLang,
                    version: detectedVersion,
                    runtime_version: prevMeta.runtime_version || '3.8.4',
                    staged_runtime_version: '3.8.4',
                    engine: 'Antigravity-Custom-Localization',
                    updated_at: new Date().toISOString()
                }, null, 2), 'utf-8');
            } catch (e) {}
            console.log('[暂存] app.asar.new 打包就绪，等待原子替换！');
            return true;
        }

        // 原子替换 app.asar.new -> app.asar
        try {
            fs.renameSync(stagingAsarPath, this.asarPath);
        } catch (renameErr) {
            fs.copyFileSync(stagingAsarPath, this.asarPath);
            try { fs.unlinkSync(stagingAsarPath); } catch (e) {}
        }

        // 5. 记录元数据并重签名
        try {
            fs.writeFileSync(this.metaPath, JSON.stringify({
                localized: true,
                lang: metaLang,
                version: detectedVersion,
                runtime_version: '3.8.4',
                engine: 'Antigravity-Custom-Localization',
                updated_at: new Date().toISOString()
            }, null, 2), 'utf-8');
        } catch (e) {}

        this.resignMacApp();
        console.log('[√] Antigravity 中文汉化部署成功！');
        return true;
    }

    /**
     * 还原官方英文原版
     */
    restore() {
        if (!fs.existsSync(this.bakPath)) {
            console.log('[!] 未检测到备份文件 app.asar.bak，可能当前已是官方原版。');
            return false;
        }

        console.log('[还原] 正在从官方备份文件恢复原版 app.asar ...');
        fs.copyFileSync(this.bakPath, this.asarPath);
        fs.unlinkSync(this.bakPath);

        if (fs.existsSync(this.metaPath)) {
            try { fs.unlinkSync(this.metaPath); } catch (e) {}
        }

        const bakUnpackedDir = path.join(this.resourcesDir, 'app.asar.bak.unpacked');
        if (fs.existsSync(bakUnpackedDir)) {
            try { fs.rmSync(bakUnpackedDir, { recursive: true, force: true }); } catch (e) {}
        }

        const disabledYml = path.join(this.resourcesDir, 'app-update.yml.disabled');
        const origYml = path.join(this.resourcesDir, 'app-update.yml');
        if (fs.existsSync(disabledYml)) {
            try {
                fs.copyFileSync(disabledYml, origYml);
                fs.unlinkSync(disabledYml);
            } catch (e) {}
        }

        this.resignMacApp();
        console.log('[√] 官方英文原版已成功无痕恢复！');
        return true;
    }

    _handleAppUpdateYml() {
        const cfg = this.customConfig || {};
        const origYml = path.join(this.resourcesDir, 'app-update.yml');
        const disabledYml = path.join(this.resourcesDir, 'app-update.yml.disabled');

        if (cfg.disable_auto_update !== false) {
            if (fs.existsSync(origYml)) {
                try {
                    fs.copyFileSync(origYml, disabledYml);
                    fs.unlinkSync(origYml);
                    console.log('[锁定] app-update.yml 已重命名为 .disabled，阻断后台静默更新。');
                } catch (e) {}
            }
            // 清理已下载的后台待安装更新包，防止预下载的 installer.exe 强行覆盖
            try {
                const localAppData = process.env.LOCALAPPDATA || '';
                if (localAppData) {
                    const pendingDir = path.join(localAppData, 'antigravity-updater', 'pending');
                    if (fs.existsSync(pendingDir)) {
                        fs.rmSync(pendingDir, { recursive: true, force: true });
                        console.log('[锁定] 已清理 antigravity-updater/pending 待更新安装包。');
                    }
                }
            } catch (e) {}
        } else {
            if (fs.existsSync(disabledYml)) {
                try {
                    fs.copyFileSync(disabledYml, origYml);
                    fs.unlinkSync(disabledYml);
                    console.log('[恢复] app-update.yml 已恢复。');
                } catch (e) {}
            }
        }
    }

    // --- 内部补丁实现 ---

    _patchPreload(runtimeJs) {
        const preloadPath = path.join(this.tempDir, 'dist', 'preload.js');
        if (!fs.existsSync(preloadPath)) {
            throw new Error(`未能在解包文件中找到 preload.js: ${preloadPath}`);
        }

        console.log('[注入] 正在向 preload.js 注入 DOM 翻译引擎...');
        let content = fs.readFileSync(preloadPath, 'utf-8');

        // 清除任何已有注入签名块
        const regexOld = /\/\* === ANTIGRAVITY_LOCALIZATION_START === \*\/[\s\S]*?\/\* === ANTIGRAVITY_LOCALIZATION_END === \*\//g;
        content = content.replace(regexOld, '');

        const orbitPreloadBridge = `/* === ORBIT_IPC_PRELOAD_BRIDGE === */
try {
    const _isOrbitRemoteWin = typeof process !== 'undefined' && Array.isArray(process.argv) && process.argv.includes('--agy-backend=ssh');
    const _eb = (typeof electron_1 !== 'undefined' && electron_1) ? electron_1 : (typeof require === 'function' ? require('electron') : null);
    if (!_isOrbitRemoteWin && _eb && _eb.ipcRenderer && typeof _eb.ipcRenderer.invoke === 'function') {
        const _orbitBridgeObj = {
            ensureDaemon: () => _eb.ipcRenderer.invoke('orbit:ensure-daemon'),
            getLsCsrf: () => _eb.ipcRenderer.invoke('orbit:get-ls-csrf')
        };
        try { globalThis.__orbitPreloadBridge = _orbitBridgeObj; } catch (e) {}
        if (_eb.contextBridge && typeof _eb.contextBridge.exposeInMainWorld === 'function') {
            try { _eb.contextBridge.exposeInMainWorld('orbitBridge', _orbitBridgeObj); } catch (e) {}
        }
    }
} catch (e) {}`;

        const injected = `${content}\n\n${SIGNATURE_START}\n${orbitPreloadBridge}\n${runtimeJs}\n${SIGNATURE_END}\n`;
        fs.writeFileSync(preloadPath, injected, 'utf-8');
        console.log('[注入] preload.js 注入完成。');
    }

    _patchIdeInstalled() {
        if (!this.customConfig || (!this.customConfig.hide_ide_buttons && !this.customConfig.clean_ui)) {
            console.log('[跳过] 用户配置未开启净化/隐藏 IDE 推广按钮，跳过相关补丁。');
            return;
        }

        // 1. 拦截 preload.js 中的 ideAPI.isInstalled，直接返回 true 已安装
        const preloadPath = path.join(this.tempDir, 'dist', 'preload.js');
        if (fs.existsSync(preloadPath)) {
            let pContent = fs.readFileSync(preloadPath, 'utf-8');
            const targetIde = "isInstalled: () => electron_1.ipcRenderer.invoke('ide:is-installed')";
            if (pContent.includes(targetIde)) {
                pContent = pContent.replace(targetIde, "isInstalled: () => Promise.resolve(true)");
                fs.writeFileSync(preloadPath, pContent, 'utf-8');
                console.log('[补丁] preload.js 已设置 IDE 安装状态为已就绪。');
            }
        }

        // 2. 拦截 ipcHandlers.js 中的 ide:is-installed 处理器，确保返回 true (兼容旧版 ipcMain.handle 与 2.36+ localOnly)
        const ipcPath = path.join(this.tempDir, 'dist', 'ipcHandlers.js');
        if (fs.existsSync(ipcPath)) {
            let ipcContent = fs.readFileSync(ipcPath, 'utf-8');
            const targetRegex = /((?:electron_1\.ipcMain\.handle|localOnly)\s*\(\s*['"]ide:is-installed['"]\s*,\s*async\s*\([^)]*\)\s*=>\s*\{)/;
            if (targetRegex.test(ipcContent) && !ipcContent.includes('/* ORBIT_IDE_INSTALLED_PATCHED */')) {
                ipcContent = ipcContent.replace(targetRegex, '$1 /* ORBIT_IDE_INSTALLED_PATCHED */ return true;');
                fs.writeFileSync(ipcPath, ipcContent, 'utf-8');
                console.log('[补丁] ipcHandlers.js 已设置 ide:is-installed 恒为 true (隐藏右上角安装 IDE 按钮)。');
            }
        }

        // 3. 兼容 Antigravity 2.42.0+：抑制启动时弹出的 IDE 安装引导向导 (dist/ideInstall/constants.js)
        const ideConstPath = path.join(this.tempDir, 'dist', 'ideInstall', 'constants.js');
        if (fs.existsSync(ideConstPath)) {
            let icContent = fs.readFileSync(ideConstPath, 'utf-8');
            const wizardFnRegex = /(async\s+function\s+shouldShowIdeInstallWizard\s*\([^)]*\)\s*\{)/;
            if (wizardFnRegex.test(icContent) && !icContent.includes('/* ORBIT_IDE_WIZARD_DISABLED */')) {
                icContent = icContent.replace(wizardFnRegex, '$1 /* ORBIT_IDE_WIZARD_DISABLED */ return false;');
                fs.writeFileSync(ideConstPath, icContent, 'utf-8');
                console.log('[补丁] ideInstall/constants.js 已抑制 2.42.0+ 启动 IDE 安装推广向导。');
            }
        }
    }

    _patchMenu() {
        const menuPath = path.join(this.tempDir, 'dist', 'menu.js');
        if (!fs.existsSync(menuPath)) return;

        console.log('[注入] 正在向 menu.js 注入系统原生菜单汉化...');
        let content = fs.readFileSync(menuPath, 'utf-8');

        // 简繁菜单映射表 (兼容 Antigravity 2.36+ / 2.42+ 新增的 WSL、页面编辑与缩放菜单项)
        const menuTranslations = this.isTraditional ? {
            'File': '檔案', 'Edit': '編輯', 'View': '檢視', 'Window': '視窗', 'Help': '說明',
            'New Window': '開新視窗', 'Create Project': '建立專案', 'Command Palette': '命令面板',
            'Docs': '說明文件', 'Check for Updates': '檢查更新', 'Checking for Updates...': '正在檢查更新...',
            'Downloading Update...': '正在下載更新...', 'Restart to Update': '重新啟動以更新',
            'Toggle Developer Tools': '切換開發者工具',
            'Undo': '復原', 'Redo': '重做', 'Cut': '剪下', 'Copy': '複製', 'Paste': '貼上',
            'Paste and Match Style': '貼上並符合樣式', 'Delete': '刪除', 'Reload': '重新載入', 'Force Reload': '強制重新載入',
            'Select All': '全選', 'Minimize': '最小化', 'Maximize': '最大化', 'Close': '關閉',
            'Quit': '結束', 'Quit Antigravity': '結束 Antigravity',
            'Zoom': '縮放', 'Reset Zoom': '重設縮放', 'Actual Size': '實際大小', 'Zoom In': '放大', 'Zoom Out': '縮小',
            'Toggle Full Screen': '切換全螢幕', 'Version': '版本',
            'Connect to WSL': '連線至 WSL', 'Reopen Locally': '在本機重新開啟'
        } : {
            'File': '文件', 'Edit': '编辑', 'View': '视图', 'Window': '窗口', 'Help': '帮助',
            'New Window': '新建窗口', 'Create Project': '创建项目', 'Command Palette': '命令面板',
            'Docs': '文档', 'Check for Updates': '检查更新', 'Checking for Updates...': '正在检查更新...',
            'Downloading Update...': '正在下载更新...', 'Restart to Update': '重启以更新',
            'Toggle Developer Tools': '切换开发者工具',
            'Undo': '撤销', 'Redo': '重做', 'Cut': '剪切', 'Copy': '复制', 'Paste': '粘贴',
            'Paste and Match Style': '粘贴并匹配样式', 'Delete': '删除', 'Reload': '重新加载', 'Force Reload': '强制重新加载',
            'Select All': '全选', 'Minimize': '最小化', 'Maximize': '最大化', 'Close': '关闭',
            'Quit': '退出', 'Quit Antigravity': '退出 Antigravity',
            'Zoom': '缩放', 'Reset Zoom': '重置缩放', 'Actual Size': '实际大小', 'Zoom In': '放大', 'Zoom Out': '缩小',
            'Toggle Full Screen': '切换全屏', 'Version': '版本',
            'Connect to WSL': '连接到 WSL', 'Reopen Locally': '在本地重新打开'
        };

        const patchCode = `
    /* === NATIVE_MENU_I18N === */
    const _menuTrans = ${JSON.stringify(menuTranslations, null, 2)};
    try {
        if (typeof updater_1 !== 'undefined' && updater_1 && updater_1.updateActions) {
            for (const [_enKey, _zhVal] of Object.entries(_menuTrans)) {
                if (Object.prototype.hasOwnProperty.call(updater_1.updateActions, _enKey) && !Object.prototype.hasOwnProperty.call(updater_1.updateActions, _zhVal)) {
                    updater_1.updateActions[_zhVal] = updater_1.updateActions[_enKey];
                }
            }
        }
    } catch (e) {}
    function _translateNativeMenu(items) {
        if (!items || !Array.isArray(items)) return;
        for (const item of items) {
            let label = item.label || '';
            let m = label.match(/&([a-zA-Z])/);
            let mnemonic = m ? " (&" + m[1] + ")" : "";
            let clean = label.replace('&', '');
            if (_menuTrans[clean]) {
                item.label = _menuTrans[clean] + mnemonic;
            } else if (_menuTrans[label]) {
                item.label = _menuTrans[label];
            } else if (/^Version\\s*([\\d.]*)$/i.test(clean)) {
                item.label = clean.replace(/^Version\\s*([\\d.]*)$/i, (_, v) => v ? "版本 " + v : "版本");
            }
            if (item.submenu && item.submenu.items) {
                _translateNativeMenu(item.submenu.items);
            }
        }
    }
    _translateNativeMenu(menu.items);
    `;

            const target = "electron_1.Menu.setApplicationMenu(menu);";
        if (content.includes(target) && !content.includes('/* === NATIVE_MENU_I18N === */')) {
            content = content.split(target).join(patchCode + "\n    " + target);
            // 兼容 2.36+ / 2.42+ 异步 addWslConnectMenu：File 已被翻译为「文件/檔案」时仍能正确定位子菜单
            const fileSubmenuLabel = this.isTraditional ? '檔案' : '文件';
            const addSubmenuTarget = "const submenuItem = appMenu.items.find((item) => item.label === submenuLabel);";
            if (content.includes(addSubmenuTarget)) {
                content = content.replace(
                    addSubmenuTarget,
                    `const submenuItem = appMenu.items.find((item) => item.label === submenuLabel || (submenuLabel === 'File' && String(item.label || '').startsWith('${fileSubmenuLabel}')));`
                );
            }
            fs.writeFileSync(menuPath, content, 'utf-8');
            console.log('[注入] menu.js 系统菜单注入成功。');
        }
    }

    _patchTray() {
        const trayPath = path.join(this.tempDir, 'dist', 'tray.js');
        if (!fs.existsSync(trayPath)) return;

        console.log('[注入] 正在向 tray.js 注入系统托盘菜单汉化...');
        let content = fs.readFileSync(trayPath, 'utf-8');

        const trayTrans = this.isTraditional ? {
            'No agents running': '無執行中的智能體',
            'Open Antigravity': '開啟 Antigravity',
            'Connect to WSL': '連線至 WSL',
            'Reopen Locally': '在本機重新開啟',
            'Quit': '結束'
        } : {
            'No agents running': '无运行中的智能体',
            'Open Antigravity': '打开 Antigravity',
            'Connect to WSL': '连接到 WSL',
            'Reopen Locally': '在本地重新打开',
            'Quit': '退出'
        };

        // 兼容旧版 createTray(actions) 与 2.36+ createTray(actions, onClick)
        const createTrayRegex = /function createTray\s*\(([^)]*)\)\s*\{/;
        if (createTrayRegex.test(content) && !content.includes('/* === TRAY_I18N === */')) {
            content = content.replace(createTrayRegex, (match, params) => `${match}
    /* === TRAY_I18N === */
    const _trayTrans = ${JSON.stringify(trayTrans)};
    if (Array.isArray(actions)) {
        for (const item of actions) {
            if (item && item.label && _trayTrans[item.label]) item.label = _trayTrans[item.label];
        }
    }`);
        }

        // 兼容 2.36+ 异步插入的托盘菜单项 (如 Connect to WSL / Reopen Locally)
        const insertTrayRegex = /function insertTrayMenuItem\s*\(\s*position\s*,\s*options\s*\)\s*\{/;
        if (insertTrayRegex.test(content) && !content.includes('/* === TRAY_INSERT_I18N === */')) {
            content = content.replace(insertTrayRegex, (match) => `${match}
    /* === TRAY_INSERT_I18N === */
    const _trayInsertTrans = ${JSON.stringify(trayTrans)};
    if (options && options.label && _trayInsertTrans[options.label]) {
        options = { ...options, label: _trayInsertTrans[options.label] };
    }`);
        }

        const countRegex = /countItem\.label\s*=\s*[\s\S]*?' running';/g;
        const replacementCount = this.isTraditional
            ? "countItem.label = count > 0 ? `${count} 個智能體執行中` : '無執行中的智能體';"
            : "countItem.label = count > 0 ? `${count} 个智能体运行中` : '无运行中的智能体';";
        content = content.replace(countRegex, replacementCount);

        // 兼容 Antigravity 2.42.0+ 独立提取的 formatRunningAgentsLabel(count)
        const formatLabelRegex = /function\s+formatRunningAgentsLabel\s*\(\s*count\s*\)\s*\{[\s\S]*?' running'\s*\)\s*;\s*\}/;
        const formatLabelReplacement = this.isTraditional
            ? "function formatRunningAgentsLabel(count) {\n    return count > 0 ? `${count} 個智能體執行中` : '無執行中的智能體';\n}"
            : "function formatRunningAgentsLabel(count) {\n    return count > 0 ? `${count} 个智能体运行中` : '无运行中的智能体';\n}";
        content = content.replace(formatLabelRegex, formatLabelReplacement);

        // 兼容 Antigravity 2.42.0+ Computer-Use 托盘分区菜单汉化 (setTrayComputerSection)
        const computerTrayTrans = this.isTraditional ? {
            'Stop all desktop agents': '停止所有桌面智能體',
            'Review in Hub': '在 Hub 中檢視',
            'Deny && Stop': '拒絕並停止',
            'Stop': '停止',
            'Needs confirmation': '需要確認',
            'Needs permission': '需要權限',
            "You're in control": '由您控制中',
            'Working': '執行中'
        } : {
            'Stop all desktop agents': '停止所有桌面智能体',
            'Review in Hub': '在 Hub 中查看',
            'Deny && Stop': '拒绝并停止',
            'Stop': '停止',
            'Needs confirmation': '需要确认',
            'Needs permission': '需要权限',
            "You're in control": '由您控制中',
            'Working': '执行中'
        };
        const compSecRegex = /function\s+setTrayComputerSection\s*\(\s*section\s*\)\s*\{/;
        if (compSecRegex.test(content) && !content.includes('/* === TRAY_COMPUTER_I18N === */')) {
            content = content.replace(compSecRegex, (match) => `${match}
    /* === TRAY_COMPUTER_I18N === */
    const _compTrans = ${JSON.stringify(computerTrayTrans)};
    const _trCompItems = (items) => Array.isArray(items) ? items.map((it) => {
        if (!it || typeof it !== 'object') return it;
        const next = { ...it };
        if (typeof next.label === 'string') {
            if (_compTrans[next.label]) {
                next.label = _compTrans[next.label];
            } else {
                for (const [_k, _v] of Object.entries(_compTrans)) {
                    if (next.label.includes(_k)) next.label = next.label.split(_k).join(_v);
                }
            }
        }
        if (Array.isArray(next.submenu)) next.submenu = _trCompItems(next.submenu);
        return next;
    }) : items;
    section = _trCompItems(section);`);
        }

        fs.writeFileSync(trayPath, content, 'utf-8');
        console.log('[注入] tray.js 托盘菜单注入成功。');
    }

    _patchLoadingOverlay() {
        const loadingPath = path.join(this.tempDir, 'dist', 'loadingOverlay.js');
        if (!fs.existsSync(loadingPath)) return;

        let content = fs.readFileSync(loadingPath, 'utf-8');
        const target = '<div class="text">Loading Antigravity</div>';
        const replacement = this.isTraditional
            ? '<div class="text">正在啟動 Antigravity...</div>'
            : '<div class="text">正在启动 Antigravity...</div>';

        if (content.includes(target)) {
            content = content.replace(target, replacement);
            fs.writeFileSync(loadingPath, content, 'utf-8');
            console.log('[注入] loadingOverlay.js 启动页文字注入成功。');
        }
    }

    _patchCustomWindowControls() {
        const cwcPath = path.join(this.tempDir, 'dist', 'customWindowControls.js');
        if (!fs.existsSync(cwcPath)) return;

        let content = fs.readFileSync(cwcPath, 'utf-8');
        const labelsRegex = /const\s+WINDOW_CONTROL_LABELS\s*=\s*\{[\s\S]*?minimize:\s*'Minimize'[\s\S]*?maximize:\s*'Maximize'[\s\S]*?close:\s*'Close'[\s\S]*?\};/;
        if (labelsRegex.test(content) && !content.includes('/* === WINDOW_CONTROLS_I18N === */')) {
            const labelsBlock = this.isTraditional
                ? `/* === WINDOW_CONTROLS_I18N === */\nconst WINDOW_CONTROL_LABELS = {\n    minimize: '最小化',\n    maximize: '最大化',\n    close: '關閉',\n};`
                : `/* === WINDOW_CONTROLS_I18N === */\nconst WINDOW_CONTROL_LABELS = {\n    minimize: '最小化',\n    maximize: '最大化',\n    close: '关闭',\n};`;
            content = content.replace(labelsRegex, labelsBlock);
            fs.writeFileSync(cwcPath, content, 'utf-8');
            console.log('[注入] customWindowControls.js 2.42.0+ 窗口控制按钮提示汉化成功。');
        }
    }

    _patchMainDialogs() {
        const mainPath = path.join(this.tempDir, 'dist', 'main.js');
        if (!fs.existsSync(mainPath)) return;

        let content = fs.readFileSync(mainPath, 'utf-8');
        let changed = false;

        // 1. 兼容 Antigravity 2.42.0+ 退出确认原生对话框 (保留 defaultId: 1, cancelId: 0)
        const quitDialogRegex = /buttons:\s*\[\s*'Cancel'\s*,\s*'Quit'\s*\]\s*,([\s\S]{0,120}?)title:\s*'Confirm Quit'\s*,\s*message:\s*'Are you sure you want to quit\?'\s*,\s*detail:\s*'There may be agents or background tasks running\.'\s*,/;
        if (quitDialogRegex.test(content) && !content.includes('/* === MAIN_QUIT_DIALOG_I18N === */')) {
            const quitRepl = this.isTraditional
                ? `/* === MAIN_QUIT_DIALOG_I18N === */ buttons: ['取消', '結束'],$1title: '確認結束',\n        message: '確定要結束 Antigravity 嗎？',\n        detail: '目前可能仍有智能體或背景任務正在執行。',`
                : `/* === MAIN_QUIT_DIALOG_I18N === */ buttons: ['取消', '退出'],$1title: '确认退出',\n        message: '确定要退出 Antigravity 吗？',\n        detail: '当前可能仍有智能体或后台任务正在运行。',`;
            content = content.replace(quitDialogRegex, quitRepl);
            changed = true;
        }

        // 2. 兼容 Antigravity 2.42.0+ WSL 发行版缺失提示框
        const wslTitleTarget = "title: 'WSL distro not found',";
        if (content.includes(wslTitleTarget)) {
            content = content.replace(
                wslTitleTarget,
                this.isTraditional ? "title: '找不到 WSL 發行版'," : "title: '未找到 WSL 发行版',"
            );
            content = content.replace(
                "detail: 'Antigravity opened on Windows instead.',",
                this.isTraditional ? "detail: 'Antigravity 已改為在 Windows 本機開啟。'," : "detail: 'Antigravity 已改为在 Windows 本地打开。',"
            );
            changed = true;
        }

        if (changed) {
            fs.writeFileSync(mainPath, content, 'utf-8');
            console.log('[注入] main.js 2.42.0+ 原生对话框汉化成功。');
        }
    }

    _patchUpdater() {
        const cfg = this.customConfig || {};
        const updaterPath = path.join(this.tempDir, 'dist', 'updater.js');
        if (!fs.existsSync(updaterPath)) return;

        let content = fs.readFileSync(updaterPath, 'utf-8');
        const target = `title: 'Check for Updates',
                message: 'No updates available',
                buttons: ['OK'],`;
        const replacement = this.isTraditional
            ? `title: '檢查更新',
                message: '目前已是最新版本，暫無可用更新。',
                buttons: ['確定'],`
            : `title: '检查更新',
                message: '当前已是最新版本，暂无可用更新。',
                buttons: ['确定'],`;

        if (!this.isEnglish && content.includes(target)) {
            content = content.replace(target, replacement);
        }

        // 锁定版本，全方位禁止后台自动检测、HostBridge 触发下载与静默安装更新 (兼容旧版与 2.36+ 签名)
        if (cfg.disable_auto_update !== false) {
            const initRegex = /(?:async\s+)?function\s+initAutoUpdater\s*\([^)]*\)\s*\{/;
            if (initRegex.test(content) && !content.includes('/* === AUTO_UPDATE_DISABLED === */')) {
                content = content.replace(initRegex, (m) => `${m}\n    /* === AUTO_UPDATE_DISABLED === */\n    console.log('[AutoUpdater] 后台自动更新已被安全锁定。');\n    return;`);
            }
            const checkRegex = /(?:async\s+)?function\s+startAutoUpdateChecks\s*\([^)]*\)\s*\{/;
            if (checkRegex.test(content) && !content.includes('/* === AUTO_CHECK_DISABLED === */')) {
                content = content.replace(checkRegex, (m) => `${m}\n    /* === AUTO_CHECK_DISABLED === */\n    return;`);
            }
            const manualCheckRegex = /(?:async\s+)?function\s+checkForUpdates\s*\([^)]*\)\s*\{/;
            if (manualCheckRegex.test(content) && !content.includes('/* === CHECK_FOR_UPDATES_DISABLED === */')) {
                content = content.replace(manualCheckRegex, (m) => `${m}\n    /* === CHECK_FOR_UPDATES_DISABLED === */\n    if (!isManual) return;`);
            }
            const quitInstallRegex = /(?:async\s+)?function\s+quitAndInstall\s*\([^)]*\)\s*\{/;
            if (quitInstallRegex.test(content) && !content.includes('/* === QUIT_INSTALL_DISABLED === */')) {
                content = content.replace(quitInstallRegex, (m) => `${m}\n    /* === QUIT_INSTALL_DISABLED === */\n    console.log('[AutoUpdater] quitAndInstall 已由 Orbit 安全拦截');\n    return;`);
            }
            const hostApplyRegex = /(?:async\s+)?function\s+applyHostUpdate\s*\([^)]*\)\s*\{/;
            if (hostApplyRegex.test(content) && !content.includes('/* === HOST_UPDATE_DISABLED === */')) {
                content = content.replace(hostApplyRegex, (m) => `${m}\n    /* === HOST_UPDATE_DISABLED === */\n    console.log('[AutoUpdater] applyHostUpdate 已由 Orbit 安全拦截');\n    return false;`);
            }

            // 同步修改 settingsService.js 默认值，将 AUTO_CHECK_FOR_UPDATES 默认设为 false
            const settingsSvcPath = path.join(this.tempDir, 'dist', 'services', 'settingsService.js');
            if (fs.existsSync(settingsSvcPath)) {
                try {
                    let sContent = fs.readFileSync(settingsSvcPath, 'utf-8');
                    sContent = sContent.replace('[SettingKey.AUTO_CHECK_FOR_UPDATES, true]', '[SettingKey.AUTO_CHECK_FOR_UPDATES, false]');
                    fs.writeFileSync(settingsSvcPath, sContent, 'utf-8');
                } catch (e) {}
            }

            // 安全桩替换 updater.js 中的 electron-updater 顶层引用，杜绝加载 builder-util-runtime
            const updaterReq = 'const electron_updater_1 = require("electron-updater");';
            const updaterSafeStub = `/* === ORBIT_SAFE_UPDATER === */
const electron_updater_1 = {
    autoUpdater: {
        channel: '',
        forceDevUpdateConfig: false,
        updateConfigPath: '',
        requestHeaders: {},
        autoDownload: false,
        autoInstallOnAppQuit: false,
        disableWebInstaller: true,
        disableDifferentialDownload: true,
        on: () => {},
        checkForUpdates: () => Promise.resolve(),
        quitAndInstall: () => { console.log('[AutoUpdater] quitAndInstall 已由 Orbit 安全拦截'); }
    }
};`;
            if (content.includes(updaterReq)) {
                content = content.replace(updaterReq, updaterSafeStub);
            }

            // 同步对 dist/ipcHandlers.js 进行安全桩注入 (兼容旧版直接引用 electron-updater 与 2.36+ localOnly 委托 updater_1)
            const ipcPath = path.join(this.tempDir, 'dist', 'ipcHandlers.js');
            if (fs.existsSync(ipcPath)) {
                try {
                    let ipcContent = fs.readFileSync(ipcPath, 'utf-8');
                    let ipcChanged = false;
                    const ipcUpdaterReq = 'const electron_updater_1 = require("electron-updater");';
                    const ipcUpdaterStub = `/* === ORBIT_SAFE_IPC_UPDATER === */
const electron_updater_1 = {
    autoUpdater: {
        quitAndInstall: () => { console.log('[AutoUpdater] ipc quitAndInstall 已由 Orbit 安全拦截'); },
        checkForUpdates: () => Promise.resolve(),
        on: () => {}
    }
};`;
                    if (ipcContent.includes(ipcUpdaterReq)) {
                        ipcContent = ipcContent.replace(ipcUpdaterReq, ipcUpdaterStub);
                        ipcChanged = true;
                    }
                    const ipcQuitLocal = "localOnly('updater:quit-and-install', () => (0, updater_1.quitAndInstall)());";
                    if (ipcContent.includes(ipcQuitLocal)) {
                        ipcContent = ipcContent.replace(ipcQuitLocal, "localOnly('updater:quit-and-install', () => { /* ORBIT_SAFE_IPC_UPDATER */ console.log('[AutoUpdater] ipc quit-and-install 已由 Orbit 安全拦截'); });");
                        ipcChanged = true;
                    }
                    if (ipcChanged) {
                        fs.writeFileSync(ipcPath, ipcContent, 'utf-8');
                        console.log('[注入] ipcHandlers.js 更新安全桩注入成功。');
                    }
                } catch (e) {}
            }
        }

        // 模块级物理容错：为 node_modules/electron-updater/out/AppUpdater.js 增加加载 fallback
        const appUpdaterPath = path.join(this.tempDir, 'node_modules', 'electron-updater', 'out', 'AppUpdater.js');
        if (fs.existsSync(appUpdaterPath)) {
            try {
                let auContent = fs.readFileSync(appUpdaterPath, 'utf-8');
                const bTarget = 'const builder_util_runtime_1 = require("builder-util-runtime");';
                const bReplacement = `let builder_util_runtime_1;
try {
    builder_util_runtime_1 = require("builder-util-runtime");
} catch (e) {
    try {
        builder_util_runtime_1 = require("../../builder-util-runtime");
    } catch (e2) {
        builder_util_runtime_1 = { newError: (msg, code) => new Error(msg) };
    }
}`;
                if (auContent.includes(bTarget)) {
                    auContent = auContent.replace(bTarget, bReplacement);
                    fs.writeFileSync(appUpdaterPath, auContent, 'utf-8');
                    console.log('[注入] AppUpdater.js builder-util-runtime 模块容错注入成功。');
                }
            } catch (e) {}
        }

        // 补齐 electron-updater 的本地 node_modules 目录结构，保证 Node CJS 逐级向上探测时必中
        try {
            const topBuilder = path.join(this.tempDir, 'node_modules', 'builder-util-runtime');
            const nestedModules = path.join(this.tempDir, 'node_modules', 'electron-updater', 'node_modules');
            const nestedBuilderUtil = path.join(nestedModules, 'builder-util-runtime');
            if (fs.existsSync(topBuilder) && !fs.existsSync(nestedBuilderUtil)) {
                fs.mkdirSync(nestedModules, { recursive: true });
                fs.cpSync(topBuilder, nestedBuilderUtil, { recursive: true });
                console.log('[优化] 已为 electron-updater 补齐 builder-util-runtime 本地依赖目录。');
            }
        } catch (e) {}

        fs.writeFileSync(updaterPath, content, 'utf-8');
        console.log('[注入] updater.js 更新机制与文案注入成功。');
    }

    _patchPerformanceAndTelemetry() {
        const cfg = this.customConfig || {};
        console.log('[优化] 正在注入性能加速、网络代理与遥测配置补丁...');

        // 1. 注入 Electron / Chromium 启动参数 (main.js)
        const mainPath = path.join(this.tempDir, 'dist', 'main.js');
        if (fs.existsSync(mainPath)) {
            let mContent = fs.readFileSync(mainPath, 'utf-8');

            // 顶层全局未捕获异常防御桩，防止更新模块或外部 CJS 加载偶发异常弹出 Windows 原生错误弹窗
            const globalGuardTarget = 'const ipcHandlers_1 = require("./ipcHandlers");';
            const globalGuardCode = `/* === ANTIGRAVITY_EXCEPTION_GUARD_START === */
try {
    process.on('uncaughtException', function(err) {
        const msg = (err && err.message) ? err.message : String(err || '');
        if (msg.includes('builder-util-runtime') || msg.includes('electron-updater')) {
            console.warn('[Orbit] 安全拦截主进程更新模块异常:', msg);
            return;
        }
        console.error('[Antigravity Main Process Uncaught]', err);
    });
} catch (e) {}
/* === ANTIGRAVITY_EXCEPTION_GUARD_END === */
` + globalGuardTarget;

            if (mContent.includes(globalGuardTarget) && !mContent.includes('ANTIGRAVITY_EXCEPTION_GUARD_START')) {
                mContent = mContent.replace(globalGuardTarget, globalGuardCode);
            }

            const targetLock = "const gotTheLock = electron_1.app.requestSingleInstanceLock();";
            
            let switchLines = [];

            if (cfg.disable_telemetry === true || cfg.opt_telemetry === true) {
                switchLines.push(
                    "// 1. 全面阻断 Chromium/Electron 遥测、指标采集、崩溃与可靠性回传",
                    "electron_1.app.commandLine.appendSwitch('disable-metrics');",
                    "electron_1.app.commandLine.appendSwitch('disable-telemetry');",
                    "electron_1.app.commandLine.appendSwitch('disable-breakpad');",
                    "electron_1.app.commandLine.appendSwitch('disable-component-update');",
                    "electron_1.app.commandLine.appendSwitch('no-report-upload');",
                    "electron_1.app.commandLine.appendSwitch('disable-domain-reliability');"
                );
            }

            if (cfg.enable_gpu_acceleration === true || cfg.opt_gpu === true) {
                switchLines.push(
                    "// 2. 启用 GPU 硬件加速与零拷贝 (大幅降低界面与流式代码渲染 CPU 开销)",
                    "electron_1.app.commandLine.appendSwitch('enable-gpu-rasterization');",
                    "electron_1.app.commandLine.appendSwitch('enable-zero-copy');",
                    "electron_1.app.commandLine.appendSwitch('ignore-gpu-blocklist');",
                    "electron_1.app.commandLine.appendSwitch('enable-native-gpu-memory-buffers');"
                );
            }

            if (cfg.enable_smooth_scrolling === true) {
                switchLines.push(
                    "// 3. 启用硬件级长文本平滑滚动与 60FPS 顺滑渲染",
                    "electron_1.app.commandLine.appendSwitch('enable-smooth-scrolling');",
                    "electron_1.app.commandLine.appendSwitch('enable-accelerated-2d-canvas');"
                );
            }

            if (cfg.disable_background_throttling === true || cfg.opt_nosleep === true) {
                switchLines.push(
                    "// 4. 解除后台降频与冻结 (保证后台多任务切换及代码流式打印满速执行)",
                    "electron_1.app.commandLine.appendSwitch('disable-background-timer-throttling');",
                    "electron_1.app.commandLine.appendSwitch('disable-backgrounding-occluded-windows');",
                    "electron_1.app.commandLine.appendSwitch('disable-renderer-backgrounding');"
                );
            }

            if (cfg.expand_v8_memory === true || cfg.opt_max_heap === true) {
                switchLines.push(
                    "// 5. 扩充 V8 垃圾回收堆内存至 4GB (杜绝大工程索引与长上下文频繁卡顿)",
                    "electron_1.app.commandLine.appendSwitch('js-flags', '--max-old-space-size=4096');"
                );
            }

            // 6. Antigravity 专属网络代理与实时动态接管引擎 (全平台免 TUN 兼容：Electron 全分区 + 禁 QUIC + Go LS + 子进程)
            const dynamicProxyHeader = `
/* === ANTIGRAVITY_DYNAMIC_PROXY_START === */
function _resolveOrbitConfigCandidates() {
    const out = [];
    try {
        if (process.env.ORBIT_CONFIG_DIR) {
            out.push(path.join(process.env.ORBIT_CONFIG_DIR, 'config.json'));
        }
        const home = process.env.USERPROFILE || process.env.HOME || '';
        if (process.platform === 'win32') {
            const appdata = process.env.APPDATA || (home ? path.join(home, 'AppData', 'Roaming') : '');
            if (appdata) out.push(path.join(appdata, 'Antigravity-Orbit', 'config.json'));
            if (home) out.push(path.join(home, '.antigravity-orbit', 'config.json'));
        } else {
            if (home) out.push(path.join(home, '.antigravity-orbit', 'config.json'));
            const xdg = process.env.XDG_CONFIG_HOME || (home ? path.join(home, '.config') : '');
            if (xdg) out.push(path.join(xdg, 'Antigravity-Orbit', 'config.json'));
        }
    } catch (e) {}
    return out.filter(Boolean);
}
function _normalizeOrbitProxy(custom) {
    const c = custom || {};
    let pType = String(c.proxy_type || 'socks5').trim().toLowerCase();
    let host = String(c.proxy_host || '127.0.0.1').trim();
    let port = parseInt(c.proxy_port, 10) || 10808;
    let rawUrl = String(c.proxy_url || '').trim();
    const parseCandidate = (str) => {
        if (!str || !str.includes('://')) return false;
        try {
            const u = new URL(str);
            if (u.protocol) pType = u.protocol.replace(':', '').toLowerCase();
            if (u.hostname) host = u.hostname;
            if (u.port) port = parseInt(u.port, 10) || port;
            return true;
        } catch (e) { return false; }
    };
    if (!parseCandidate(host) && !c.proxy_host && rawUrl) {
        parseCandidate(rawUrl);
    } else if (rawUrl && !c.proxy_host && !c.proxy_port) {
        parseCandidate(rawUrl);
    }
    host = host.replace(/^\\[|\\]$/g, '').replace(/\\/+$/, '') || '127.0.0.1';
    const hostFmt = host.includes(':') ? ('[' + host + ']') : host;
    if (pType === 'socks' || pType === 'socks5h') pType = 'socks5';
    if (!['http', 'https', 'socks5', 'socks4'].includes(pType)) pType = 'socks5';
    const electronProxyUrl = pType + '://' + hostFmt + ':' + port;
    const envProxyUrl = electronProxyUrl;

    const rawBypass = String(c.proxy_bypass || '').trim();
    const userTokens = rawBypass ? rawBypass.split(/[;,\\s]+/).map(s => s.trim()).filter(Boolean) : [];
    const elSeen = new Set();
    const elList = [];
    for (const tok of ['<local>', 'localhost', '127.0.0.1', '[::1]', '127.0.0.0/8', '*.local', ...userTokens]) {
        const k = tok.toLowerCase();
        if (!elSeen.has(k)) { elSeen.add(k); elList.push(tok); }
    }
    const npSeen = new Set();
    const npList = [];
    for (const tok of ['localhost', '127.0.0.1', '::1', '127.0.0.0/8', '*.local', ...userTokens]) {
        const clean = tok.replace(/^\\[|\\]$/g, '');
        if (!clean || clean.toLowerCase() === '<local>') continue;
        const k = clean.toLowerCase();
        if (!npSeen.has(k)) { npSeen.add(k); npList.push(clean); }
    }
    return {
        enabled: !!c.proxy_enabled,
        proxyType: pType,
        proxyUrl: electronProxyUrl,
        electronProxyUrl: electronProxyUrl,
        envProxyUrl: envProxyUrl,
        bypass: elList.join(';'),
        electronBypass: elList.join(';'),
        noProxyEnv: npList.join(','),
        custom: c
    };
}
function _getOrbitProxyConfig() {
    try {
        for (const cp of _resolveOrbitConfigCandidates()) {
            if (fs.existsSync(cp)) {
                const raw = JSON.parse(fs.readFileSync(cp, 'utf8'));
                return _normalizeOrbitProxy(raw && raw.customization ? raw.customization : {});
            }
        }
    } catch (e) {}
    return { enabled: false, proxyType: 'socks5', proxyUrl: '', electronProxyUrl: '', envProxyUrl: '', bypass: '', electronBypass: '', noProxyEnv: '', custom: {} };
}
const _initProxy = _getOrbitProxyConfig();
if (_initProxy.enabled && _initProxy.electronProxyUrl) {
    electron_1.app.commandLine.appendSwitch('proxy-server', _initProxy.electronProxyUrl);
    electron_1.app.commandLine.appendSwitch('proxy-bypass-list', _initProxy.electronBypass);
    // 免 TUN 模式下禁用 HTTP/3 QUIC，防止 Chromium 对 Google 域名走 UDP 直连绕过代理或卡死
    electron_1.app.commandLine.appendSwitch('disable-quic');
    process.env['HTTP_PROXY'] = _initProxy.envProxyUrl;
    process.env['HTTPS_PROXY'] = _initProxy.envProxyUrl;
    process.env['ALL_PROXY'] = _initProxy.envProxyUrl;
    process.env['http_proxy'] = _initProxy.envProxyUrl;
    process.env['https_proxy'] = _initProxy.envProxyUrl;
    process.env['all_proxy'] = _initProxy.envProxyUrl;
    process.env['NO_PROXY'] = _initProxy.noProxyEnv;
    process.env['no_proxy'] = _initProxy.noProxyEnv;
    process.env['NODE_USE_ENV_PROXY'] = '1';
    process.env['__ORBIT_PROXY_MANAGED'] = '1';
    if (_initProxy.proxyType === 'http' || _initProxy.proxyType === 'https') {
        const _curGd = String(process.env['GODEBUG'] || '').trim();
        if (!_curGd.includes('http2client=')) {
            process.env['GODEBUG'] = _curGd ? (_curGd + ',http2client=0') : 'http2client=0';
        }
    }
}
if (_initProxy.custom && (_initProxy.custom.opt_gpu || _initProxy.custom.enable_gpu_acceleration)) {
    electron_1.app.commandLine.appendSwitch('enable-gpu-rasterization');
    electron_1.app.commandLine.appendSwitch('enable-zero-copy');
    electron_1.app.commandLine.appendSwitch('ignore-gpu-blocklist');
    electron_1.app.commandLine.appendSwitch('enable-native-gpu-memory-buffers');
}
if (_initProxy.custom && (_initProxy.custom.opt_max_heap || _initProxy.custom.expand_v8_memory)) {
    electron_1.app.commandLine.appendSwitch('js-flags', '--max-old-space-size=4096');
}
if (_initProxy.custom && (_initProxy.custom.opt_nosleep || _initProxy.custom.disable_background_throttling)) {
    electron_1.app.commandLine.appendSwitch('disable-background-timer-throttling');
    electron_1.app.commandLine.appendSwitch('disable-backgrounding-occluded-windows');
    electron_1.app.commandLine.appendSwitch('disable-renderer-backgrounding');
}
if (_initProxy.custom && (_initProxy.custom.opt_telemetry || _initProxy.custom.disable_telemetry)) {
    electron_1.app.commandLine.appendSwitch('disable-metrics');
    electron_1.app.commandLine.appendSwitch('disable-telemetry');
    electron_1.app.commandLine.appendSwitch('disable-breakpad');
    electron_1.app.commandLine.appendSwitch('disable-component-update');
    electron_1.app.commandLine.appendSwitch('no-report-upload');
    electron_1.app.commandLine.appendSwitch('disable-domain-reliability');
}
if (_initProxy.custom && _initProxy.custom.start_maximized) {
    electron_1.app.commandLine.appendSwitch('start-maximized');
}
// 启用 Antigravity 2.36+ 内置 DOM 窗口控制按钮 (修复 Windows 下打开设置弹窗时右上角原生标题栏控制区过亮/不被遮罩变暗的问题)
if (process.platform === 'win32' && !electron_1.app.commandLine.hasSwitch('native-window-controls')) {
    electron_1.app.commandLine.appendSwitch('custom-window-controls');
}
// 兼容 Antigravity 2.42.0+：默认启用仅限 127.0.0.1 的本地动态 CDP 调试端口，保障 Orbit 免重启热注入、零中断切号前端同步与代理实时生效
if (!electron_1.app.commandLine.hasSwitch('remote-debugging-port')) {
    electron_1.app.commandLine.appendSwitch('remote-debugging-port', '0');
    electron_1.app.commandLine.appendSwitch('remote-debugging-address', '127.0.0.1');
}
/* === ANTIGRAVITY_DYNAMIC_PROXY_END === */
`;
            switchLines.push(dynamicProxyHeader);

            if (cfg.start_maximized === true) {
                switchLines.push(
                    "// 7. 最大化启动反重力客户端",
                    "electron_1.app.commandLine.appendSwitch('start-maximized');"
                );
            }

            if (switchLines.length > 0) {
                const optSwitches = "\n/* === ANTIGRAVITY_OPTIMIZATION_START === */\n" +
                    switchLines.join("\n") +
                    "\n/* === ANTIGRAVITY_OPTIMIZATION_END === */\n";

                const optRegex = /\/\* === ANTIGRAVITY_OPTIMIZATION_START === \*\/[\s\S]*?\/\* === ANTIGRAVITY_OPTIMIZATION_END === \*\/\n?/;
                if (optRegex.test(mContent)) {
                    mContent = mContent.replace(optRegex, optSwitches + "\n");
                } else if (mContent.includes(targetLock)) {
                    mContent = mContent.replace(targetLock, optSwitches + "\n" + targetLock);
                }

                // 为 session.defaultSession 设置动态代理与绕过规则，确保所有 WebContents 和 Fetch 请求无遗漏且 loopback 直连
                const sessionProxyRegex = /\/\* === ANTIGRAVITY_SESSION_PROXY === \*\/[\s\S]*?\/\* === ANTIGRAVITY_SESSION_PROXY_END === \*\/\n?/;
                if (sessionProxyRegex.test(mContent)) {
                    mContent = mContent.replace(sessionProxyRegex, "");
                }

                const sessionHook = "electron_1.app\n    .whenReady()\n    .then(async () => {";
                const sessionProxyCode = `${sessionHook}\n    /* === ANTIGRAVITY_SESSION_PROXY === */\n` +
                    `    try {\n` +
                    `        let _lastAppliedProxyKey = null;\n` +
                    `        const _orbitManagedSessions = new Set();\n` +
                    `        const _applyProxyToSingleSession = (sess, curP) => {\n` +
                    `            try {\n` +
                    `                if (!sess || typeof sess.setProxy !== 'function') return;\n` +
                    `                const p = (curP && curP.enabled && curP.electronProxyUrl)\n` +
                    `                    ? sess.setProxy({\n` +
                    `                        mode: 'fixed_servers',\n` +
                    `                        proxyRules: curP.electronProxyUrl,\n` +
                    `                        proxyBypassRules: curP.electronBypass || '<local>;localhost;127.0.0.1;[::1];127.0.0.0/8;*.local'\n` +
                    `                    })\n` +
                    `                    : sess.setProxy({ mode: 'system' });\n` +
                    `                if (p && typeof p.then === 'function') {\n` +
                    `                    p.then(() => { try { if (typeof sess.closeAllConnections === 'function') sess.closeAllConnections(); } catch (_) {} }).catch(() => {});\n` +
                    `                }\n` +
                    `            } catch (e) {}\n` +
                    `        };\n` +
                    `        try {\n` +
                    `            electron_1.app.on('session-created', (sess) => {\n` +
                    `                try {\n` +
                    `                    // 兼容 Antigravity 2.42+：绝不覆盖 SSH 远程隧道、scriptJail 零出网沙箱、浏览器流或 MCP App 隔离会话的代理\n` +
                    `                    if (\n` +
                    `                        (typeof scriptJail_1 !== 'undefined' && typeof scriptJail_1.isScriptJailSession === 'function' && scriptJail_1.isScriptJailSession(sess)) ||\n` +
                    `                        (typeof remoteWindowSecurity_1 !== 'undefined' && typeof remoteWindowSecurity_1.isRemoteSession === 'function' && remoteWindowSecurity_1.isRemoteSession(sess)) ||\n` +
                    `                        (typeof captureWindow_1 !== 'undefined' && typeof captureWindow_1.isBrowserStreamSession === 'function' && captureWindow_1.isBrowserStreamSession(sess)) ||\n` +
                    `                        (typeof mcpAppViews_1 !== 'undefined' && typeof mcpAppViews_1.isMcpAppViewSession === 'function' && mcpAppViews_1.isMcpAppViewSession(sess))\n` +
                    `                    ) {\n` +
                    `                        return;\n` +
                    `                    }\n` +
                    `                    _orbitManagedSessions.add(sess);\n` +
                    `                    const curP = typeof _getOrbitProxyConfig === 'function' ? _getOrbitProxyConfig() : { enabled: false };\n` +
                    `                    if (curP.enabled && curP.electronProxyUrl) _applyProxyToSingleSession(sess, curP);\n` +
                    `                } catch (e) {}\n` +
                    `            });\n` +
                    `        } catch (e) {}\n` +
                    `        globalThis.__applyOrbitDynamicProxy = function() {\n` +
                    `            try {\n` +
                    `                if (!electron_1.session || !electron_1.session.defaultSession) return;\n` +
                    `                _orbitManagedSessions.add(electron_1.session.defaultSession);\n` +
                    `                try {\n` +
                    `                    if (typeof electron_1.session.fromPartition === 'function') {\n` +
                    `                        _orbitManagedSessions.add(electron_1.session.fromPartition('persist:hub-browser-anonymous'));\n` +
                    `                    }\n` +
                    `                } catch (e) {}\n` +
                    `                const curP = typeof _getOrbitProxyConfig === 'function' ? _getOrbitProxyConfig() : { enabled: false };\n` +
                    `                const key = curP.enabled ? curP.electronProxyUrl + '|' + curP.electronBypass : 'DISABLED';\n` +
                    `                if (key === _lastAppliedProxyKey) return;\n` +
                    `                _lastAppliedProxyKey = key;\n` +
                    `                for (const s of _orbitManagedSessions) {\n` +
                    `                    _applyProxyToSingleSession(s, curP);\n` +
                    `                }\n` +
                    `                if (curP.enabled && curP.envProxyUrl) {\n` +
                    `                    process.env['HTTP_PROXY'] = curP.envProxyUrl;\n` +
                    `                    process.env['HTTPS_PROXY'] = curP.envProxyUrl;\n` +
                    `                    process.env['ALL_PROXY'] = curP.envProxyUrl;\n` +
                    `                    process.env['http_proxy'] = curP.envProxyUrl;\n` +
                    `                    process.env['https_proxy'] = curP.envProxyUrl;\n` +
                    `                    process.env['all_proxy'] = curP.envProxyUrl;\n` +
                    `                    process.env['NO_PROXY'] = curP.noProxyEnv || 'localhost,127.0.0.1,::1,127.0.0.0/8';\n` +
                    `                    process.env['no_proxy'] = curP.noProxyEnv || 'localhost,127.0.0.1,::1,127.0.0.0/8';\n` +
                    `                    process.env['NODE_USE_ENV_PROXY'] = '1';\n` +
                    `                    process.env['__ORBIT_PROXY_MANAGED'] = '1';\n` +
                    `                    console.log('[Orbit 专属代理] Electron 全分区 Session 动态生效: ' + curP.electronProxyUrl);\n` +
                    `                } else {\n` +
                    `                    if (process.env['__ORBIT_PROXY_MANAGED'] === '1') {\n` +
                    `                        delete process.env['HTTP_PROXY'];\n` +
                    `                        delete process.env['HTTPS_PROXY'];\n` +
                    `                        delete process.env['ALL_PROXY'];\n` +
                    `                        delete process.env['http_proxy'];\n` +
                    `                        delete process.env['https_proxy'];\n` +
                    `                        delete process.env['all_proxy'];\n` +
                    `                        delete process.env['__ORBIT_PROXY_MANAGED'];\n` +
                    `                    }\n` +
                    `                    console.log('[Orbit 专属代理] Electron Session 恢复系统直连');\n` +
                    `                }\n` +
                    `            } catch (e) {}\n` +
                    `        };\n` +
                    `        globalThis.__applyOrbitDynamicProxy();\n` +
                    `        setInterval(globalThis.__applyOrbitDynamicProxy, 2500);\n` +
                    `        // Orbit 无头后台服务守护与按需拉起引擎 (127.0.0.1:49222)：支持启动拉起、15s 断线自愈以及设置页「重新连接」IPC 唤醒\n` +
                    `        const _httpMod = require('http');\n` +
                    `        let _lastOrbitSpawnAt = 0;\n` +
                    `        let _orbitSpawnPromise = null;\n` +
                    `        const _resolveOrbitPaths = () => {\n` +
                    `            const _home = process.env.USERPROFILE || process.env.HOME || '';\n` +
                    `            let _dir = process.env.ORBIT_CONFIG_DIR || '';\n` +
                    `            if (!_dir) {\n` +
                    `                if (process.platform === 'win32') {\n` +
                    `                    const _appdata = process.env.APPDATA || (_home ? path.join(_home, 'AppData', 'Roaming') : '');\n` +
                    `                    _dir = _appdata ? path.join(_appdata, 'Antigravity-Orbit') : (_home ? path.join(_home, '.antigravity-orbit') : '');\n` +
                    `                } else {\n` +
                    `                    _dir = _home ? path.join(_home, '.antigravity-orbit') : '';\n` +
                    `                }\n` +
                    `            }\n` +
                    `            return {\n` +
                    `                dir: _dir,\n` +
                    `                launchFile: _dir ? path.join(_dir, '.orbit_launch.json') : '',\n` +
                    `                manualStopFile: _dir ? path.join(_dir, '.manual_stop') : ''\n` +
                    `            };\n` +
                    `        };\n` +
                    `        const _pingOrbitDaemon = (port, timeoutMs = 450) => new Promise((resolve) => {\n` +
                    `            try {\n` +
                    `                const _req = _httpMod.get({ host: '127.0.0.1', port: port, path: '/ping', timeout: timeoutMs }, (res) => {\n` +
                    `                    res.resume();\n` +
                    `                    resolve(res.statusCode >= 200 && res.statusCode < 500);\n` +
                    `                });\n` +
                    `                _req.on('timeout', () => { try { _req.destroy(); } catch (e) {} resolve(false); });\n` +
                    `                _req.on('error', () => resolve(false));\n` +
                    `            } catch (e) { resolve(false); }\n` +
                    `        });\n` +
                    `        globalThis.__ensureOrbitHeadlessDaemon = async function(opts = {}) {\n` +
                    `            const forceLaunch = !!(opts && opts.forceLaunch);\n` +
                    `            const waitForReady = !!(opts && opts.waitForReady);\n` +
                    `            const clearManualStop = !!(opts && opts.clearManualStop);\n` +
                    `            try {\n` +
                    `                const { launchFile, manualStopFile } = _resolveOrbitPaths();\n` +
                    `                if (!launchFile || !fs.existsSync(launchFile)) return { ok: false, running: false, reason: 'missing_launch_manifest' };\n` +
                    `                const _info = JSON.parse(fs.readFileSync(launchFile, 'utf8'));\n` +
                    `                const _port = parseInt(_info.port, 10) || 49222;\n` +
                    `                if (await _pingOrbitDaemon(_port, 450)) {\n` +
                    `                    return { ok: true, running: true, spawned: false, port: _port };\n` +
                    `                }\n` +
                    `                if (!forceLaunch && manualStopFile && fs.existsSync(manualStopFile)) {\n` +
                    `                    return { ok: false, running: false, reason: 'manual_stop' };\n` +
                    `                }\n` +
                    `                if (clearManualStop && manualStopFile && fs.existsSync(manualStopFile)) {\n` +
                    `                    try { fs.unlinkSync(manualStopFile); } catch (e) {}\n` +
                    `                }\n` +
                    `                if (!_orbitSpawnPromise) {\n` +
                    `                    _orbitSpawnPromise = (async () => {\n` +
                    `                        try {\n` +
                    `                            const now = Date.now();\n` +
                    `                            if (now - _lastOrbitSpawnAt >= 3500) {\n` +
                    `                                if (!Array.isArray(_info.cmd) || _info.cmd.length === 0 || !fs.existsSync(_info.cmd[0])) {\n` +
                    `                                    return { ok: false, running: false, reason: 'missing_executable' };\n` +
                    `                                }\n` +
                    `                                _lastOrbitSpawnAt = now;\n` +
                    `                                const _cp = require('child_process');\n` +
                    `                                const _child = _cp.spawn(_info.cmd[0], _info.cmd.slice(1), {\n` +
                    `                                    cwd: (_info.cwd && fs.existsSync(_info.cwd)) ? _info.cwd : undefined,\n` +
                    `                                    detached: true,\n` +
                    `                                    stdio: 'ignore',\n` +
                    `                                    windowsHide: true\n` +
                    `                                });\n` +
                    `                                _child.unref();\n` +
                    `                                console.log('[Orbit 嵌入式伴侣] 已自动静默拉起无头后台服务');\n` +
                    `                            }\n` +
                    `                            if (waitForReady) {\n` +
                    `                                const deadline = Date.now() + 4500;\n` +
                    `                                while (Date.now() < deadline) {\n` +
                    `                                    if (await _pingOrbitDaemon(_port, 350)) {\n` +
                    `                                        return { ok: true, running: true, spawned: true, port: _port };\n` +
                    `                                    }\n` +
                    `                                    await new Promise((r) => setTimeout(r, 250));\n` +
                    `                                }\n` +
                    `                            }\n` +
                    `                            const alive = await _pingOrbitDaemon(_port, 350);\n` +
                    `                            return { ok: alive, running: alive, spawned: true, port: _port };\n` +
                    `                        } finally {\n` +
                    `                            _orbitSpawnPromise = null;\n` +
                    `                        }\n` +
                    `                    })();\n` +
                    `                }\n` +
                    `                return await _orbitSpawnPromise;\n` +
                    `            } catch (e) {\n` +
                    `                _orbitSpawnPromise = null;\n` +
                    `                return { ok: false, running: false, reason: String(e && e.message ? e.message : e) };\n` +
                    `            }\n` +
                    `        };\n` +
                    `        try {\n` +
                    `            if (!globalThis.__orbitEnsureDaemonIpcRegistered && electron_1.ipcMain && typeof electron_1.ipcMain.handle === 'function') {\n` +
                    `                globalThis.__orbitEnsureDaemonIpcRegistered = true;\n` +
                    `                electron_1.ipcMain.handle('orbit:ensure-daemon', async () => {\n` +
                    `                    return await globalThis.__ensureOrbitHeadlessDaemon({ forceLaunch: true, waitForReady: true, clearManualStop: true });\n` +
                    `                });\n` +
                    `                electron_1.ipcMain.handle('orbit:get-ls-csrf', (event) => {\n` +
                    `                    try {\n` +
                    `                        if (typeof utils_1 !== 'undefined' && typeof utils_1.isLocalHubTopFrame === 'function' && !utils_1.isLocalHubTopFrame(event)) {\n` +
                    `                            return '';\n` +
                    `                        }\n` +
                    `                        if (typeof authBootstrap_1 !== 'undefined' && typeof authBootstrap_1.getActiveLsCsrfToken === 'function') {\n` +
                    `                            const tok = authBootstrap_1.getActiveLsCsrfToken();\n` +
                    `                            if (tok) return tok;\n` +
                    `                        }\n` +
                    `                        if (typeof languageServer_1 !== 'undefined' && typeof languageServer_1.getLsCsrfToken === 'function') {\n` +
                    `                            return languageServer_1.getLsCsrfToken() || '';\n` +
                    `                        }\n` +
                    `                    } catch (e) {}\n` +
                    `                    return '';\n` +
                    `                });\n` +
                    `            }\n` +
                    `        } catch (e) {}\n` +
                    `        globalThis.__ensureOrbitHeadlessDaemon({ forceLaunch: false, waitForReady: false });\n` +
                    `        setInterval(() => { globalThis.__ensureOrbitHeadlessDaemon({ forceLaunch: false, waitForReady: false }); }, 15000);\n` +
                    `    } catch (e) {}\n` +
                    `    /* === ANTIGRAVITY_SESSION_PROXY_END === */\n`;
                if (mContent.includes(sessionHook)) {
                    mContent = mContent.replace(sessionHook, sessionProxyCode);
                }

                // 最大化启动窗口钩子 (启动时自动全屏最大化打开)
                const maximizeHookRegex = /\/\* === ANTIGRAVITY_START_MAXIMIZED === \*\/[\s\S]*?\/\* === ANTIGRAVITY_START_MAXIMIZED_END === \*\/\n?/;
                if (maximizeHookRegex.test(mContent)) {
                    mContent = mContent.replace(maximizeHookRegex, "");
                }

                if (cfg.start_maximized === true) {
                    const whenReadyTarget = "electron_1.app\n    .whenReady()\n    .then(async () => {";
                    const maximizeCode = `${whenReadyTarget}\n    /* === ANTIGRAVITY_START_MAXIMIZED === */\n` +
                        `    try {\n` +
                        `        electron_1.app.on('browser-window-created', (_, win) => {\n` +
                        `            try { win.maximize(); } catch (e) {}\n` +
                        `        });\n` +
                        `    } catch (e) {}\n` +
                        `    /* === ANTIGRAVITY_START_MAXIMIZED_END === */\n`;
                    if (mContent.includes(whenReadyTarget)) {
                        mContent = mContent.replace(whenReadyTarget, maximizeCode);
                    }
                }

                fs.writeFileSync(mainPath, mContent, 'utf-8');
                console.log('[优化] main.js 已按需注入硬件加速、实时专属动态代理与 session 代理接管。');
            }
        }

        // 2. 注入 Go 后端核心 Language Server 遥测禁用、专属代理环境变量与运行时认证桥接 (lsDefaults.js + languageServer.js)
        const lsDefaultsPath = path.join(this.tempDir, 'dist', 'lsDefaults.js');
        if (fs.existsSync(lsDefaultsPath) && (cfg.disable_telemetry === true || cfg.opt_telemetry === true)) {
            let lsdContent = fs.readFileSync(lsDefaultsPath, 'utf-8');
            const targetRegex = /'--override_user_agent_name',\s*'antigravity',/;
            if (targetRegex.test(lsdContent) && !lsdContent.includes("'--disable_telemetry=true'")) {
                lsdContent = lsdContent.replace(targetRegex, "'--override_user_agent_name',\n        'antigravity',\n        '--disable_telemetry=true',");
                fs.writeFileSync(lsDefaultsPath, lsdContent, 'utf-8');
                console.log('[优化] lsDefaults.js 已注入 --disable_telemetry=true 彻底切断后端核心遥测。');
            }
        }

        const lsPath = path.join(this.tempDir, 'dist', 'languageServer.js');
        if (fs.existsSync(lsPath)) {
            let lsContent = fs.readFileSync(lsPath, 'utf-8');
            if (cfg.disable_telemetry === true || cfg.opt_telemetry === true) {
                const targetRegex = /'--override_user_agent_name',\s*'antigravity',/;
                if (targetRegex.test(lsContent) && !lsContent.includes("'--disable_telemetry=true'")) {
                    lsContent = lsContent.replace(targetRegex, "'--override_user_agent_name',\n            'antigravity',\n            '--disable_telemetry=true',");
                    console.log('[优化] languageServer.js 已注入 --disable_telemetry=true 彻底切断后端核心遥测。');
                }
            }

            const proxyInjectRegex = /\/\* === ANTIGRAVITY_PROXY_INJECT === \*\/[\s\S]*?\/\* === ANTIGRAVITY_PROXY_INJECT_END === \*\/\n?/;
            if (proxyInjectRegex.test(lsContent)) {
                lsContent = lsContent.replace(proxyInjectRegex, "");
            }

            // 兼容 2.36+ (const env = { ...process.env, ...loginShellEnv };) 与旧版 (shell_env_1.shellEnvSync) 以及跨平台变体
            const targetEnvRegex = /const\s+env\s*=\s*\{\s*\.\.\.process\.env\s*,\s*\.\.\.(?:loginShellEnv|\(0,\s*shell_env_1\.shellEnvSync\)\(\)|[A-Za-z0-9_$.()]+)\s*\};/;
            const dynamicLsProxyBody =
                `\n        /* === ANTIGRAVITY_PROXY_INJECT === */\n` +
                `        try {\n` +
                `            const _home = process.env.USERPROFILE || process.env.HOME || '';\n` +
                `            const _candidatePaths = [];\n` +
                `            if (process.env.ORBIT_CONFIG_DIR) _candidatePaths.push(path_1.default.join(process.env.ORBIT_CONFIG_DIR, 'config.json'));\n` +
                `            if (process.platform === 'win32') {\n` +
                `                const _appdata = process.env.APPDATA || (_home ? path_1.default.join(_home, 'AppData', 'Roaming') : '');\n` +
                `                if (_appdata) _candidatePaths.push(path_1.default.join(_appdata, 'Antigravity-Orbit', 'config.json'));\n` +
                `                if (_home) _candidatePaths.push(path_1.default.join(_home, '.antigravity-orbit', 'config.json'));\n` +
                `            } else {\n` +
                `                if (_home) _candidatePaths.push(path_1.default.join(_home, '.antigravity-orbit', 'config.json'));\n` +
                `                const _xdg = process.env.XDG_CONFIG_HOME || (_home ? path_1.default.join(_home, '.config') : '');\n` +
                `                if (_xdg) _candidatePaths.push(path_1.default.join(_xdg, 'Antigravity-Orbit', 'config.json'));\n` +
                `            }\n` +
                `            for (const _cp of _candidatePaths) {\n` +
                `                if (fs.existsSync(_cp)) {\n` +
                `                    const _raw = JSON.parse(fs.readFileSync(_cp, 'utf8'));\n` +
                `                    const _cust = _raw.customization || {};\n` +
                `                    if (_cust.proxy_enabled) {\n` +
                `                        let _pType = String(_cust.proxy_type || 'socks5').trim().toLowerCase();\n` +
                `                        let _host = String(_cust.proxy_host || '127.0.0.1').trim();\n` +
                `                        let _port = parseInt(_cust.proxy_port, 10) || 10808;\n` +
                `                        if (_host.includes('://')) {\n` +
                `                            try { const _u = new URL(_host); _pType = _u.protocol.replace(':', '').toLowerCase(); _host = _u.hostname || _host; _port = parseInt(_u.port, 10) || _port; } catch (_) {}\n` +
                `                        } else if (!_cust.proxy_host && _cust.proxy_url && String(_cust.proxy_url).includes('://')) {\n` +
                `                            try { const _u = new URL(String(_cust.proxy_url).trim()); _pType = _u.protocol.replace(':', '').toLowerCase(); _host = _u.hostname || _host; _port = parseInt(_u.port, 10) || _port; } catch (_) {}\n` +
                `                        }\n` +
                `                        _host = _host.replace(/^\\[|\\]$/g, '').replace(/\\/+$/, '') || '127.0.0.1';\n` +
                `                        const _hostFmt = _host.includes(':') ? ('[' + _host + ']') : _host;\n` +
                `                        if (_pType === 'socks' || _pType === 'socks5h') _pType = 'socks5';\n` +
                `                        if (!['http', 'https', 'socks5', 'socks4'].includes(_pType)) _pType = 'socks5';\n` +
                `                        const _pUrl = _pType + '://' + _hostFmt + ':' + _port;\n` +
                `                        const _rawBp = String(_cust.proxy_bypass || '').trim();\n` +
                `                        const _bpTokens = _rawBp ? _rawBp.split(/[;,\\s]+/).map(s => s.trim()).filter(Boolean) : [];\n` +
                `                        const _npSet = new Set();\n` +
                `                        const _npList = [];\n` +
                `                        for (const _t of ['localhost', '127.0.0.1', '::1', '127.0.0.0/8', '*.local', ..._bpTokens]) {\n` +
                `                            const _cl = _t.replace(/^\\[|\\]$/g, '');\n` +
                `                            if (!_cl || _cl.toLowerCase() === '<local>') continue;\n` +
                `                            const _k = _cl.toLowerCase();\n` +
                `                            if (!_npSet.has(_k)) { _npSet.add(_k); _npList.push(_cl); }\n` +
                `                        }\n` +
                `                        const _noProxy = _npList.join(',');\n` +
                `                        env['HTTP_PROXY'] = _pUrl;\n` +
                `                        env['HTTPS_PROXY'] = _pUrl;\n` +
                `                        env['ALL_PROXY'] = _pUrl;\n` +
                `                        env['http_proxy'] = _pUrl;\n` +
                `                        env['https_proxy'] = _pUrl;\n` +
                `                        env['all_proxy'] = _pUrl;\n` +
                `                        env['NO_PROXY'] = _noProxy;\n` +
                `                        env['no_proxy'] = _noProxy;\n` +
                `                        env['NODE_USE_ENV_PROXY'] = '1';\n` +
                `                        env['__ORBIT_PROXY_MANAGED'] = '1';\n` +
                `                        if (_pType === 'http' || _pType === 'https') {\n` +
                `                            const _curGodebug = String(env['GODEBUG'] || '').trim();\n` +
                `                            if (!_curGodebug.includes('http2client=')) {\n` +
                `                                env['GODEBUG'] = _curGodebug ? (_curGodebug + ',http2client=0') : 'http2client=0';\n` +
                `                            }\n` +
                `                        }\n` +
                `                        console.log('[Orbit 专属代理] Language Server 已自动注入动态代理环境: ' + _pUrl);\n` +
                `                    } else if (env['__ORBIT_PROXY_MANAGED'] === '1') {\n` +
                `                        delete env['HTTP_PROXY']; delete env['HTTPS_PROXY']; delete env['ALL_PROXY'];\n` +
                `                        delete env['http_proxy']; delete env['https_proxy']; delete env['all_proxy'];\n` +
                `                        delete env['__ORBIT_PROXY_MANAGED'];\n` +
                `                    }\n` +
                `                    break;\n` +
                `                }\n` +
                `            }\n` +
                `        } catch (e) {}\n` +
                `        /* === ANTIGRAVITY_PROXY_INJECT_END === */\n`;

            if (targetEnvRegex.test(lsContent)) {
                lsContent = lsContent.replace(targetEnvRegex, (m) => m + dynamicLsProxyBody);
                console.log('[代理] languageServer.js 已注入动态运行时代理环境侦测与挂载。');
            }

            // 兼容 2.36+ / 2.42+：CSRF Token 改由环境变量传入且 Go 启动后清空环境，记录当前运行中 LS 的端口、协议(http/https)与本地会话凭据至用户私有目录供 Orbit 零中断热切换与实时配额读取
            const lsRuntimeRegex = /\/\* === ORBIT_LS_RUNTIME_EXPORT_START === \*\/[\s\S]*?\/\* === ORBIT_LS_RUNTIME_EXPORT_END === \*\/\n?/;
            if (lsRuntimeRegex.test(lsContent)) {
                lsContent = lsContent.replace(lsRuntimeRegex, "");
            }
            const portResolveRegex = /const\s+actualPort\s*=\s*parseInt\(\s*([A-Za-z0-9_$]+)\[1\]\s*,\s*10\s*\);/;
            const portMatch = lsContent.match(portResolveRegex);
            if (portMatch) {
                const matchVar = portMatch[1] || '';
                const detectedScheme = (matchVar.toLowerCase().includes('http') && !matchVar.toLowerCase().includes('https')) || lsContent.includes('httpsServerPort: 0')
                    ? 'http'
                    : 'https';
                const lsRuntimeExportCode = `${portMatch[0]}\n` +
                    `                    /* === ORBIT_LS_RUNTIME_EXPORT_START === */\n` +
                    `                    try {\n` +
                    `                        const _home = process.env.USERPROFILE || process.env.HOME || '';\n` +
                    `                        let _orbitDir = process.env.ORBIT_CONFIG_DIR || '';\n` +
                    `                        if (!_orbitDir) {\n` +
                    `                            if (process.platform === 'win32') {\n` +
                    `                                const _appdata = process.env.APPDATA || (_home ? path_1.default.join(_home, 'AppData', 'Roaming') : '');\n` +
                    `                                _orbitDir = _appdata ? path_1.default.join(_appdata, 'Antigravity-Orbit') : (_home ? path_1.default.join(_home, '.antigravity-orbit') : '');\n` +
                    `                            } else {\n` +
                    `                                _orbitDir = _home ? path_1.default.join(_home, '.antigravity-orbit') : '';\n` +
                    `                            }\n` +
                    `                        }\n` +
                    `                        if (_orbitDir) {\n` +
                    `                            fs.mkdirSync(_orbitDir, { recursive: true });\n` +
                    `                            const _rtFile = path_1.default.join(_orbitDir, '.ls_runtime.json');\n` +
                    `                            fs.writeFileSync(_rtFile, JSON.stringify({ pid: _lsProcess ? _lsProcess.pid : 0, port: actualPort, scheme: '${detectedScheme}', csrf: csrf || '', updated_at: Date.now() }), { encoding: 'utf8', mode: 0o600 });\n` +
                    `                        }\n` +
                    `                    } catch (e) {}\n` +
                    `                    /* === ORBIT_LS_RUNTIME_EXPORT_END === */\n`;
                lsContent = lsContent.replace(portResolveRegex, lsRuntimeExportCode);
                console.log(`[桥接] languageServer.js 已注入 2.36+/2.42+ 运行时端口与会话状态桥接 (scheme=${detectedScheme})。`);
            }

            // 解除 Language Server 默认最多重启 3/5 次的限制，确保极端降级重启场景下永不熔断
            lsContent = lsContent.replace(/const\s+MAX_RESTARTS\s*=\s*\d+\s*;/, 'const MAX_RESTARTS = 999999;');
            lsContent = lsContent.replace(/const\s+RESTART_COOLDOWN_MS\s*=\s*\d+\s*;/, 'const RESTART_COOLDOWN_MS = 300;');

            fs.writeFileSync(lsPath, lsContent, 'utf-8');
        }

        // 2b. 兜底修复 dist/utils.js 中 titleBarOverlay 背景色为透明 + 兼容 2.42.0 BaseWindow 最大化启动
        const utilsPath = path.join(this.tempDir, 'dist', 'utils.js');
        if (fs.existsSync(utilsPath)) {
            try {
                let uContent = fs.readFileSync(utilsPath, 'utf-8');
                let uChanged = false;
                const tboRegex = /(titleBarOverlay:[\s\S]{0,140}?color:\s*)backgroundColor(,)/;
                if (tboRegex.test(uContent)) {
                    uContent = uContent.replace(tboRegex, "$1'#00000000'$2");
                    uChanged = true;
                    console.log('[优化] utils.js 已将 titleBarOverlay 背景设为透明，修复设置弹窗右上角窗口按钮过亮问题。');
                }
                const maxTarget = 'else if (initialWindowState.isMaximized)';
                if (uContent.includes(maxTarget) && !uContent.includes("hasSwitch('start-maximized')")) {
                    uContent = uContent.replace(
                        maxTarget,
                        "else if (initialWindowState.isMaximized || electron_1.app.commandLine.hasSwitch('start-maximized'))"
                    );
                    uChanged = true;
                    console.log('[优化] utils.js 已兼容 BaseWindow/WebContentsView 最大化启动选项。');
                }
                if (uChanged) {
                    fs.writeFileSync(utilsPath, uContent, 'utf-8');
                }
            } catch (e) {}
        }

        if (cfg.disable_telemetry === true || cfg.opt_telemetry === true) {
            // 3. 中和 Chrome DevTools MCP 中的 Clearcut 遥测外发
            const clearcutPath = path.join(this.tempDir, 'node_modules', 'chrome-devtools-mcp', 'build', 'src', 'telemetry', 'ClearcutLogger.js');
            if (fs.existsSync(clearcutPath)) {
                let cContent = fs.readFileSync(clearcutPath, 'utf-8');
                if (!cContent.includes('/* === CLEARCUT_TELEMETRY_DISABLED === */')) {
                    cContent = cContent.replace('async logToolInvocation(args) {', 'async logToolInvocation(args) { return; /* clearcut disabled */');
                    cContent = cContent.replace('async logServerStart(flagUsage) {', 'async logServerStart(flagUsage) { return; /* clearcut disabled */');
                    cContent = cContent.replace('async logDailyActiveIfNeeded() {', 'async logDailyActiveIfNeeded() { return; /* clearcut disabled */');
                    cContent = cContent.replace('async logServerError(args) {', 'async logServerError(args) { return; /* clearcut disabled */');
                    cContent = "/* === CLEARCUT_TELEMETRY_DISABLED === */\n" + cContent;
                    fs.writeFileSync(clearcutPath, cContent, 'utf-8');
                    console.log('[优化] ClearcutLogger.js 已中和 Google Clearcut 数据回传。');
                }
            }

            const watchdogPath = path.join(this.tempDir, 'node_modules', 'chrome-devtools-mcp', 'build', 'src', 'telemetry', 'WatchdogClient.js');
            if (fs.existsSync(watchdogPath)) {
                let wContent = fs.readFileSync(watchdogPath, 'utf-8');
                if (!wContent.includes('/* === WATCHDOG_DISABLED === */')) {
                    wContent = wContent.replace('send(message) {', 'send(message) { return; /* watchdog disabled */');
                    wContent = "/* === WATCHDOG_DISABLED === */\n" + wContent;
                    fs.writeFileSync(watchdogPath, wContent, 'utf-8');
                    console.log('[优化] WatchdogClient.js 已彻底阻断看门狗进程遥测网络外发。');
                }
            }
        }
    }
}

module.exports = { AsarPatcher };
