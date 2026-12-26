# Antigravity Orbit

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20x64-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows 10/11 x64" />
  <img src="https://img.shields.io/badge/Version-v3.8.6-10B981?style=for-the-badge" alt="Version v3.8.6" />
  <img src="https://img.shields.io/badge/Antigravity-2.36.0%20~%202.42.0+-FF6F00?style=for-the-badge" alt="Antigravity 2.36.0 ~ 2.42.0+" />
  <img src="https://img.shields.io/badge/License-MIT-blue.svg?style=for-the-badge" alt="License MIT" />
</p>

> **Antigravity Orbit** 是专为 **Google Antigravity (2.36.0 ~ 2.42.0+)** 官方客户端打造的**零独立窗口、原生设置弹窗嵌入式**生产力伴侣。
> 无需启动额外桌面客户端——一次注入后，直接打开 Antigravity 并按 `Ctrl+,` 即可在原生设置弹窗左侧看到与官方风格完全统一的 **Antigravity Orbit** 全部功能，涵盖**多账号池与零中断内存热切号**、**独立用量统计面板与概览双环组件**、**性能/精简/汉化**、**规则与提示词**、**专属网络代理**以及**任务重试/通知与远程控制**。

---

## 快速开始 (Usage)

本项目直接以源码 + 原生嵌入式无头服务方式运行，**无需下载或构建任何第三方安装包**。

### 方式一：AI 一键自动安装（推荐）

复制下方提示词发给任意具备终端执行能力的 AI 编程助手（如 Antigravity、Claude Code、Cursor、Windsurf、Codex 等），即可自动完成环境检测、依赖安装、补丁注入与启动：

```text
请帮我在当前 Windows 电脑上自动安装并配置开源项目 Antigravity Orbit：
1. 检查本机是否已安装 Git、Python（>= 3.10）和 Node.js（>= 18）；若缺少任一项，请通过 winget 自动安装并刷新环境变量。
2. 将仓库克隆到本地合适目录（如 %USERPROFILE%\Antigravity-Orbit）：
   git clone https://github.com/akasls/Antigravity-Orbit.git
3. 进入项目目录并安装 Python 依赖：
   pip install -r requirements.txt
4. 检查 Antigravity 客户端是否正在运行；若正在运行请先安全关闭，然后执行一键注入命令（默认简体中文，若需繁体加 --tw）：
   python main.py localize install
5. 执行 python main.py localize status 确认注入成功，启动后台无头服务（python main.py start），并帮我重新打开 Antigravity 客户端。
6. 全部完成后告诉我如何按 Ctrl+, 在反重力设置弹窗左侧的「Antigravity Orbit」分组中开始使用。
```

### 方式二：手动安装

#### 1. 环境要求
- **操作系统**：Windows 10 / 11 (64 位)
- **Python**：3.10 及以上（已加入系统 `PATH`）
- **Node.js**：18 及以上（用于 ASAR 原子解包与补丁注入）

#### 2. 安装依赖
```powershell
git clone https://github.com/akasls/Antigravity-Orbit.git
cd Antigravity-Orbit
pip install -r requirements.txt
```

#### 3. 一键注入（只需执行一次）
关闭正在运行的 Antigravity 客户端，双击根目录下的 **`install.bat`**（或命令行执行 `python main.py localize install`），按回车选择 **`[1] 一键注入反重力设置弹窗`**：

- 注入完成后，**以后每次直接正常启动 Antigravity 即可**，无需再次运行 `install.bat` 或启动独立窗口；
- Antigravity 启动时会自动在后台静默拉起 Orbit 无头守护服务（`127.0.0.1:49222`）；
- 按 `Ctrl+,`（或点击左上角「设置」）打开反重力设置弹窗，在左侧导航栏 **`Antigravity Orbit`** 分组下即可使用全部功能；
- 如需恢复官方原版英文，再次运行 `install.bat` 选择 **`[2] 还原反重力官方原版英文`** 即可一键无痕卸载。

---

## 界面预览 (Screenshots)

### 反重力原生深度集成 & 嵌入式设置面板

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/antigravity-main.png" alt="反重力深度汉化与极简主界面" /><br />
      <sub>反重力深度汉化与极简主界面</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/overview-rings.png" alt="右上角概览双环配额与当前任务实时消耗" /><br />
      <sub>右上角「概览」无外框双环配额 + 当前任务实时消耗（明暗自适应）</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/settings-accounts.jpg" alt="账号池管理与双周期额度监控" /><br />
      <sub>账号池管理：双周期额度监控、搜索筛选与受限诊断</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/settings-usage.png" alt="独立用量统计面板与多色折线图" /><br />
      <sub>独立「用量统计」：今日 24h / 近 7 天 / 近 30 天多色折线图与模型分布</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/settings-perf.jpg" alt="性能/精简/汉化补丁" /><br />
      <sub>性能 / 精简 / 汉化补丁（支持一键保存并原子重启）</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/settings-prompts.jpg" alt="规则与提示词库" /><br />
      <sub>规则与提示词库（Skills 裁剪 + 全局/项目 AGENTS.md）</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/settings-proxy.png" alt="专属网络代理服务" /><br />
      <sub>专属网络代理服务（HTTP / SOCKS5 全链路接管）</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/settings-notify.jpg" alt="任务重试与通知设置" /><br />
      <sub>任务异常自动重试、低额度自动热切与多渠道通知</sub>
    </td>
  </tr>
  <tr>
    <td align="center" colspan="2">
      <img src="docs/images/settings-remote.jpg" alt="远程网页控制与公网隧道二维码" width="76%" /><br />
      <sub>Orbit 系统设置：插件自动更新开关、远程网页控制、自定义固定域名与常驻公网隧道</sub>
    </td>
  </tr>
</table>

### 远程网页控制台 (`/remote` — 桌面端、用量弹窗 & 移动端 PWA)

<table>
  <tr>
    <td align="center" width="46%">
      <img src="docs/images/remote-desktop-light.png" alt="远程网页控制台桌面端亮色模式" /><br />
      <sub>远程控制台桌面端（对话搜索、历史快跳、模型切换）</sub>
    </td>
    <td align="center" width="34%">
      <img src="docs/images/remote-usage.png" alt="远程网页控制台用量统计弹窗" /><br />
      <sub>远程用量统计弹窗（今日 / 7 天 / 30 天多色折线）</sub>
    </td>
    <td align="center" width="20%">
      <img src="docs/images/remote-mobile-dark.png" alt="远程网页控制台移动端深色模式" /><br />
      <sub>移动端 PWA（深色适配）</sub>
    </td>
  </tr>
</table>

---

## 核心功能介绍 (Features)

### 1. 账号池与零中断内存热切号
- **Windows 原生凭据集成**：直接读写系统 Credential Manager（`gemini:antigravity`），完整对齐 Antigravity 2.36.0+ `StoredToken` 结构（`consumer` 认证方式、`id_token`、`id_token_email` 与 `expires_in`）。
- **双周期额度监控、搜索筛选、403 精准诊断、实时检测进度与活跃账号置顶**：自动识别 Pro / Ultra / Free 等级，展示 Claude 与 Gemini 5 小时滚动额度及周度配额；支持账号搜索框、`全部` / `可用` / `受限 / 异常` 状态筛选与**「重检异常」**专项复检（含顶部逐账号实时进度条、卡片实时刷新与分类结果汇总），当前生效账号始终置顶首位；深度解析 Google 403 `error.details` 与 `ineligibleTiers`，精准区分**「待验证（短信/安全验证）」**、**「反重力已封禁（ToS 违规）」**、**「地区受限」**与**「资格受限」**，支持 `loadCodeAssist` 提前短路拦截减少无效请求，并在诊断弹窗一键复制 Google 官方专属验证链接或解封申诉表单链接。
- **多途径导入与导出**：支持一键导入当前客户端账号、Google OAuth 网页授权（手动提交授权码弹窗自带实时进度条与明确成败反馈，提交时暂停轮询防重复消费）、**CPA 格式文件/整个文件夹批量导入 (`antigravity-*.json`)**、Cockpit Tools JSON 批量导入、多行 Refresh Token 导入；导出支持 **CPA 格式（单账号 `.json` / 多账号 `.zip` 文件包）**、Cockpit 兼容格式与完整备份格式。
- **真·全场景零中断热切号 (True Zero-Cancel Hot-Switch)**：
  - **2.42.0+ 内存级零取消秒切**：动态解析 `language_server.exe` Go `pclntab` 符号表，精准定位 `(*Server).onAuthSessionReplacedWithScope` 中唯一的 5 字节 `CALL (*Server).cancelAuthSessionWork` 指令；切号写凭据与原生 RPC 同步瞬间临时置为 `NOP`（约 `0.3s`），确认新账号生效后在 `finally` 中毫秒级还原原字节。**无论手动切号、低额自动切号还是并发多任务中触发 429 切号，所有正在执行的会话 100% 不中断、不断流，下一轮自动无缝使用新账号额度**。
  - **双保险降级队列 + 零整页重载 + 零杀进程**：写凭据前临时暂停前端 `AuthManager` 焦点探测、同步后三段对齐 `sessionGeneration`（`BigInt`）并回读邮箱与刷新概览双环，彻底杜绝切回前台整页重载；若在非 Windows 或权限受限环境无法执行内存拦截，自动降级为「SQLite + LS 内存双源核验 + 连续 6 秒稳定空闲防抖」预约切号队列；在 `2.42+` 上默认严禁 `taskkill language_server.exe`。
- **真实 429 限流应急切号与自动重试**：后台 15 秒本地回环嗅探与前端周期轮询始终采用零中断保护，避免单个未用模型桶触底误切；当活跃对话真实触发 429 / 额度耗尽阻断时立即秒切至最健康备用账号（且不影响同进程并发运行的其他会话），并在 1.5 秒后自动重试续跑原任务。

### 2. 独立用量统计与概览双环组件
- **独立「用量统计」可视化面板（桌面端 & `/remote`）**：零外网请求解析本机会话日志（60 秒缓存 + 文件签名校验），默认展示 **`今日（24 小时分时段）`** 视图并支持切换 **`近 7 天` / `近 30 天`**、模型下拉过滤、4 张 KPI 指标卡、新输入 / 缓存读取 / 输出 / 缓存命中率% 四色多折线图，以及带占比与分段进度条的按模型消耗明细。
- **客户端右上角「概览」无外框双环组件**：紧贴「概览」标题下方、保留左右留白地展示完整当前账号邮箱、Gemini 5h / Claude 5h 环形配额仪表盘，以及**当前正在查看的任务累计消耗**与今日累计消耗；切换左侧对话后 250ms 内自动刷新对应任务统计，并在开启「精简侧边栏与多余菜单」时显式保护「概览」面板与开关不被隐藏。

### 3. 性能 / 精简 / 汉化
- **深度简繁中文汉化 (2.38.0+ 全覆盖)**：内置 1,550+ 精校词条（`zh-CN` / `zh-TW`），全面覆盖 2.38.0 设置项（外观主题与对比度、快捷键方案与 60+ 命令项、驱动模型与 Orchestrator 编排器、内置浏览器站点权限与 Cookie 管理）、项目/对话右键菜单及右上角 `Customize Sidebar` 展开面板；支持输入框占位符与嵌套菜单单字精准汉化，并严格隔离代码块与终端输出。
- **界面精简与视觉统一**：
  - 极简顶栏与侧栏模式：隐藏多余菜单与导航项，将「设置」迁至左上角，专注项目与会话列表，并显式保留右上角「概览」面板及开关；
  - 隐藏底部 `Give Feedback` 反馈按钮开关；
  - 隐藏模型下拉菜单底部 `View Usage` 与套餐升级栏（`Google AI Pro / Higher limits on AI Ultra / Upgrade to AI Ultra`）开关；
  - 修复 Windows 设置弹窗弹出时右上角最小化/缩放/关闭按钮过亮的问题（启用原生自定义窗口控件 + `titleBarOverlay` 透明背景）；
  - 嵌入式组件全面采用与 Antigravity 原生设置一致的明暗中性风格，零违和感。
- **两阶段原子打包与无缝重启**：点击「保存并重启」时先在反重力运行期间将新补丁完整打包至 `app.asar.new`，打包就绪后再执行 `< 1 秒` 的关闭 → 原子替换 → `ShellExecuteW` 自动拉起，彻底消除长黑屏与丢注入竞态。
- **性能加速与磁盘瘦身**：支持 GPU 硬件加速、V8 4GB 堆内存扩容、解除后台降频、关闭自动更新与全栈去遥测（`--disable_telemetry=true`），以及一键清理 Chromium 渲染缓存（含 `GPUPersistentCache`、`GrShaderCache`、`ShaderCache`）与临时日志。

### 4. 规则与提示词
- **全局与按项目独立提示词管理**：可视化编辑全局 `~/.gemini/config/AGENTS.md` 或自动发现的任意本地项目 `<project>/AGENTS.md`，修改即刻生效，支持一键还原备份。
- **自定义提示词库**：自由新建、编辑、删除常用专家角色与提示词模板，支持一键应用到当前选中的全局或项目规则。
- **说明型 Skills 裁剪**：安全裁剪内置重复引导文档（`antigravity_guide`、`migrate-workflows`、`agy-customizations`、`migrate-agent-settings`），每轮对话节约 10,000+ 前置 Token。

### 5. 代理服务 (取代 Proxifier)
- 原生支持 HTTP / SOCKS5 代理，在 Electron 主进程、Session（含匿名浏览器分片 `persist:hub-browser-anonymous`）与 Go 后端 `language_server.exe`（`loginShellEnv`）全链路动态接管流量。
- 支持本地代理端口智能探测（优先系统代理及 `10808` / `7890` / `7897` 等常见端口）、SOCKS5 协议握手校验与跨境延迟测速，修改后通过 CDP 秒级热生效。

### 6. 任务重试 / 通知与远程控制
- **任务异常智能自动重试与防误报自愈**：遇到网络抖动或偶发异常自动点击重试（可配置最大次数）；兼容中英文「停止/取消」状态检测，严格隔离 `Error Loading Models (EOF)` 瞬态横幅、代码区文本与 Orbit 自身组件，10 秒干净窗口自动重置重试计数，且仅在明确开启失败告警并连续确认 ≥ 3 秒未恢复时才发送超限通知，彻底避免运行中误报「重试次数超限」。
- **四重防误报主任务完成通知与直达按钮**：递归追踪 `parent_conversation_id` 与 `conversation_parents` 全链路后代子代理、结合 `transcript.jsonl` 本会话未闭合后台任务/子代理拦截（隔离其他会话日志引用）、数据库异常 Fail-Closed 保守等待及 4.5 秒空闲稳定确认防抖，彻底杜绝子代理或后台命令未结束时提前发送完成通知；精准区分「等待您提交信息」与「主任务完成」，并从顶部面包屑与数据库双重解析真实工程名（告别 `默认工程` 误显示）；支持自定义正文截取、隐藏对话内容隐私模式与前台免打扰，飞书/钉钉/Telegram 附带远程直达入口。
- **Telegram 双向远程运维与应急控制**：可选开启安全远程指令监听（严格校验 `chat_id` 并自动同步 Telegram `/` 命令菜单），手机端随时发送 `/status`、`/remote`（获取最新公网/局域网访问地址、密码与直达按钮）、`/launch`（远程启动本机反重力）、`/tunnel [on|off|restart]`（远程启停/重启公网隧道）、`/accounts`（含 `待验证` / `已封禁` 等 403 精细标签）、`/switch [序号|邮箱]`（智能或指定切号）、`/stats`、`/kick`（一键下线全部远程设备）与 `/setpass <新密码>`（手机端应急改密并踢出旧设备）。
- **主动安全与账号异常预警**：公网远程密码连续输错触发锁定时同步推送安全告警至通知渠道并持久化登录审计日志（`remote_audit.json`）；账号池中任意账号新跌入 403 受限（短信待验证 / 封禁 / 地区受限）或凭据失效时，自动推送一次精准预警并附带官方验证/解封申诉链接。
- **远程网页控制台 (`/remote`) 与常驻公网访问**：
  - 1:1 复刻 Antigravity 极简界面（支持左下角亮色/深色主题切换、PWA 移动端自适应与 Network-First 缓存防旧版残留），直连本机 `language_server` 原生接口（零 CDP 依赖），支持桌面端项目列表折叠状态与跨端已读基线同步、**Antigravity 原生风格实时任务进度卡片（计时、步骤清单进度条、活跃心跳、子代理状态与最近操作轨迹）**、**会话交付件（Artifacts）在线预览/复制/下载**、**AI 截图与上传图片内联灯箱查看**、完整 Markdown 排版（引用块、分隔线、任务复选框与宽表格滚动）、**任务进行中消息自动排队（支持排队列表、单条取消、立即发送与重启持久化兜底）**、长对话悬浮回到底部按钮、断网自动重连提示条、后台标签页暂停轮询省电、动态标签页进度标题与可选浏览器桌面通知、记住上次所选模型、上传附件、停止生成、`/` 快捷提示词模板、无滚动条双列用量弹窗、交互式审批卡片及右上角现代双进度条额度胶囊切号；
  - 内置 HMAC 密码鉴权、防爆破限速、外部请求完全隔离本机管理接口，以及**反重力未启动实时拦截与远程一键拉起**（本机 Antigravity 客户端未运行时自动拦截展示「反重力未启动」页并每 4 秒自动监测恢复，已鉴权会话支持一键远程启动反重力）；
  - 支持**自定义固定公网地址**（内置 Tailscale Funnel / Cloudflare Zero Trust / Nginx 配置教程）、**本地离线 SVG 二维码**扫码直连、同局域网自动探测高速切换，以及**独立常驻 Cloudflare 公网隧道**（Orbit 重启不换地址 + 30 秒掉线自动重连 + 地址变更自动通知）。
- **配置一键备份与迁移**：在 Orbit 设置中支持导出脱敏/完整配置备份（含所有开关、提示词模板与全局 `AGENTS.md`）并一键导入恢复。

---

## CLI 常用管理命令

```powershell
# 客户端补丁注入与还原
python main.py localize install       # 安装/更新简体中文汉化、嵌入式设置弹窗与优化补丁
python main.py localize install --tw  # 安装繁体中文版本
python main.py localize restore       # 一键卸载补丁，还原官方原版英文
python main.py localize status        # 查看客户端版本与注入状态

# 无头后台守护服务管理
python main.py start                  # 后台静默启动守护服务 (127.0.0.1:49222)
python main.py stop                   # 停止后台守护服务
python main.py status                 # 查看服务运行状态与最新日志
python main.py test                   # 发送测试通知验证推送渠道

# 磁盘缓存清理
python main.py clean                  # 清理 Chromium 死缓存与临时日志
```

---

## 更新日志 (Changelog)

### v3.8.6 (2026-12-26) — 修复 HTTP 200 全员误标 EXHAUSTED 缺陷与防风控额度/切号深度加固
- 🛠️ **修复全账号在正常 HTTP 200 响应下被误标为 `EXHAUSTED` 的严重缺陷与本地 LS 状态自愈**：
  - 修复 `_is_quota_or_rate_limit_error()` 与各阶段权限校验在 HTTP 200 下无条件扫描 `_make_request()` 原始响应文本导致命中 `"rate limit"`（`loadCodeAssist`）、`"quota"`（`retrieveUserQuotaSummary`）、`"quotaInfo"`（`fetchAvailableModels`）或权限关键词的问题，改为严格区分 HTTP 状态码并仅在 HTTP 200 存在结构化 `error` 字段时判定异常；
  - `_enrich_quota_with_local_ls()` 改为基于本地 `language_server` 实测分桶重新计算账号状态（`preserve_exhausted=False`），自动治愈残留的错误 `EXHAUSTED` 标记。
- 🛡️ **账号池额度巡检与自动切号防风控（Anti-Risk-Control）全面加固**：
  - **零外网本地回环轮询**：新增 `AccountPoolManager.refresh_active_account_from_local_ls()`，`core/monitor.py` 120 秒活跃账号轮询优先经本地 `language_server` 回环同步（0 次外网 Google API 请求），仅在本地 LS 不可用时降级远端刷新；
  - **移除后台自动推理探活**：`refresh_single_account_quota()` 与后台补齐默认禁用自动 `v1internal:generateContent` 探测（仅在显式 `force_inference_check=True` 时触发）；
  - **低频随机抖动与冷却期跳过**：后台全量刷新周期延长至 60 分钟（冷却 10 分钟、单账号新鲜度 50 分钟），结合随机抖动间隔自动跳过 `resetTime` 仍处于未来冷却期的 `EXHAUSTED` 账号；恢复巡检收敛为每 300 秒最多探测 1 个冷却已结束的账号；
  - **Token 复用与自动切号防风暴/防乒乓**：切号时复用剩余 TTL `>= 10` 分钟的有效 `access_token` + `id_token` 减少无谓 OAuth 刷新；非强制自动切号新增 30 分钟内最多 4 次的防风暴熔断及 10 分钟内切出账号降权防乒乓策略。

### v3.8.5 (2026-12-26) — 额度误报与 Gemini 周限修复、隧道 429 退避、远程 Orchestrator 与全仓审计加固
- 🛡️ **修复额度耗尽误判 403 权限异常与 Gemini 周限精准读取**：
  - `AccountPoolManager.fetch_account_quota_data()` 在账号已耗尽（`EXHAUSTED` 或 5h 额度 `<= 0%`）时自动跳过 `v1internal:generateContent` 探测，并在所有探测阶段前置 `_is_quota_or_rate_limit_error()`，将 429 与包裹在 403 内的限流/配额耗尽统一归类为 `EXHAUSTED`；移除 `loadCodeAssist` 中过度宽泛的 `DISABLED` 硬阻断，避免付费有效账号因无关套餐 `ineligibleTiers` 被误标 `FORBIDDEN`；将 `EXHAUSTED` 严格收敛为 `<= 0%`（`1%–39%` 归类为 `LOW`）；
  - 新增本地 `language_server` `RetrieveUserQuotaSummary` 同步通道，为当前活跃账号精准获取 Gemini 与 Claude 双 5h/周限额度；非活跃账号无云端 Gemini 周限时不再混用 Claude 周限/重置时间，前端显示 `--` 与提示并在健康度评分中排除空值，同时将 `EXHAUSTED` 移出「异常账号」筛选。
- 🌐 **Cloudflare 临时隧道 429 频控退避与 HTTP/2 加固**：
  - `CloudflareTunnelManager.start()` 启用 `--protocol http2` 规避 QUIC 劣化，精准检测 `status 429` / `Too Many Requests` 频控日志；
  - `AntigravityMonitor._ensure_remote_tunnel_alive()` 新增指数退避（429 限流 `120 → 240 → 480 → 900s`，普通失败 `60 → 120 → 300 → 600s`）与去重日志，彻底消除重试风暴。
- 📱 **远程 Web 端 Orchestrator 编排模型选择与账号状态优先级修复**：
  - `RemoteController.list_models()`、`send_message()`、`create_conversation()` 与 CDP 切换全面支持 `Orchestrator (Neon)` / `Orchestrator (Carbon)`、排序配置、别名解析及 2.42+ `data-testid="model-selector-trigger"` 控件；
  - 修复远程账号选择器状态优先级（`受限` / `已失效` / `耗尽` / `异常` / `紧张` / `可用`），并升级 Service Worker 缓存至 `orbit-remote-v9`。
- 📊 **用量统计活跃时长去膨胀与全仓审计修复**：
  - `AntigravityMonitor` 新增 `_sum_active_duration()`（相邻事件间隔超过 `900s` 不计入耗时）同时覆盖会话用量与单轮通知耗时，并升级磁盘缓存版本至 v2 自动失效旧膨胀缓存；额度恢复巡检豁免 `EXHAUSTED` 账号误跳过；
  - 修复 `notifiers/telegram.py` 单例复用 / `ERROR` 文案 / 定向 `/switch` 预约反馈、`core/api_bridge.py` 守护进程无窗独立进程组与工作目录、`core/utils.py` 严格 `Host` 白名单校验（拦截 `localhost.evil.com`、支持 `[::1]`）及 `runtime_template.js` 动态读取 `lock_port`。

### v3.8.4 (2026-12-20) — Antigravity 2.42.0+ 真·全场景零中断实时热切号突破
- 🔥 **彻底突破 Antigravity 2.42.0+ `cancelAuthSessionWork` 切号取消任务的底层限制**：
  - `LocalizationManager._resolve_ls_hotreload_patches()` 动态解析 `language_server.exe` Go `pclntab` 符号表，精准定位 `(*Server).onAuthSessionReplacedWithScope` 中调用 `(*Server).cancelAuthSessionWork` 的唯一 5 字节 `E8` 指令偏移；
  - 新增 `LocalizationManager.execute_native_zero_cancel_switch()`：在写系统凭据与调用原生 `GetAuthStatus` / `HasAuthToken` 同步的瞬间临时将这 5 字节置为 `NOP`（带严格原始字节校验），同步确认新账号后在 `finally` 中毫秒级还原原字节与页属性，并原地同步前端 `AuthManager.sessionGeneration`；
  - `AccountPoolManager.switch_account()` 接入该路径：无论手动切号、低额自动切号还是多会话并发时单会话触发 429 切号，均实现**即时秒切、0 任务取消、0 窗口重载、0 杀进程**；若在受限环境无法打开进程内存，自动无缝降级为 6 秒防抖预约队列兜底。

### v3.8.3 (2026-12-20) — 全链路切号零中断深度加固（彻底封闭 6 处中断/重载竞态）
- 🛡️ **解耦「跳过额度阈值」与「强行中断任务」，彻底消除手动最优切号与周期轮询误中断**：
  - `auto_switch_on_low_quota()` 新增 `allow_interrupt` 与 `mark_exhausted` 参数：桌面端「一键自动切号」、`/api/remote/switch_account` 与 Telegram `/switch` 均可在任务运行中安全预约排队，不再误杀当前任务或将健康原账号误标为 `EXHAUSTED 0%`；
  - 前端 `checkQuotaLimits()`、后台 15 秒本地 LS 嗅探、120 秒远端巡检与 45 秒自巡检全部改为 `allow_interrupt=False`（零中断保护），防止单模型桶触底误打断正在运行的其他模型任务；仅真实 429 报错或显式强切才执行紧急切号。
- 🔒 **封闭切号期间 4 处底层竞态与整窗重载隐患**：
  - 写系统凭据前通过 CDP 调用 `pause_renderer_auth_focus_probe_via_cdp()` 临时延后 2.42+ 前端 `AuthManager.lastFocusProbeMs`，同步阶段首轮/末轮/延时三段对齐 `sessionGeneration` 并回读 `am._lsClient.getUserStatus` 邮箱，彻底杜绝写凭据到同步完成间隙切回前台触发 `reloadWindow()`；
  - `execute_pending_reload_if_idle()` 改为透传 `force_reload=False`，封闭 OAuth 刷新耗时内刚启动新任务的 TOCTOU 竞态窗口；
  - `reload_language_server()` 在 2.42+（及存在活跃任务时）默认严格禁止降级 `taskkill language_server.exe`，杜绝 Electron 主进程因端口变更重载全部窗口；
  - `switch_account()` 新增同账号幂等短路，`get_running_main_conversation_ids()` 融合 SQLite + LS 内存态避免 WAL 延迟漏抓主会话，`auto_heal_if_updated()` 升级为语义版本 `>=` 比较避免旧守护进程循环重复热注入。

### v3.8.2 (2026-12-20) — 彻底消除 2.42.0 切号回前台整页重载与任务间隙假空闲误中断
- 🛠️ **彻底消除 Antigravity 2.42.0 切号后回前台触发「整页重载（看似重启）」的根因**：
  - 根因定位：2.42.0 后端热切号递增 `sessionGeneration` 后，前端 `AuthManager` 在窗口切回前台（`focus` / `visibilitychange`）触发 `hasAuthToken()` 比对发现代数变化，直接调用 `window.location.reload()` 整页重载；
  - `sync_renderer_user_status_via_cdp` 新增前端 `AuthManager.sessionGeneration`（`BigInt`）原地同步，并从切号自动弹窗处理白名单中移除 `reload/重新加载`，实现切号后零白屏、零整页重载。
- 🛡️ **双源任务运行态探测 + 连续 6 秒稳定空闲防抖，杜绝任务步骤间隙误切号中断**：
  - `LocalizationManager.is_any_task_running(check_live_ls=True)` 升级为 SQLite + `language_server` 内存态（`GetAllCascadeTrajectories`）双源交叉核验，消除 WAL 刷盘延迟导致的假空闲误判；
  - 预约切号接力（`execute_pending_reload_if_idle` 与后台监听器）新增 **连续 6 秒稳定空闲防抖**，确认所有活跃任务均真正收尾后才写入凭据切换，并去重已存在预约时的重复预警日志与弹窗。

### v3.8.1 (2026-12-19) — 远程/Telegram 预约切号联动、概览双环秒级刷新与单例一致性收口
- 📱 **移动端 `/remote` 与 Telegram 全面联动预约切号状态与控制**：
  - `/api/remote/accounts`、`/api/remote/overview`、`/api/remote/switch_account` 同步透出 `pending_reload` / `pending_account_email`，新增 `/api/remote/pending_switch`（支持手机端一键取消预约或立即强切），并在远程账号弹窗顶部展示预约切号横幅（PWA 缓存升级至 `orbit-remote-v8`）；
  - Telegram `/status`、`/accounts` 同步显示预约切号目标账号，新增 `/switch cancel`（取消预约）与 `/switch force`（立即强切）。
- ⚡ **热切号后秒级刷新右上角概览双环**：
  - 前端运行时暴露 `window.__orbitRefreshOverview`，`sync_renderer_user_status_via_cdp` 完成切号同步后立即刷新概览双环配额，无需等待 10 秒轮询周期。
- 🔧 **后端单例与 0% 强切策略一致性收口**：
  - `OrbitApi` 与 `execute_pending_reload_if_idle` 统一复用进程级共享单例 `get_shared_account_pool_manager()`；账号池 45 秒后台自巡检在 `0%` 耗尽时透传 `force=True`，与 `monitor.py` 策略完全一致。

### v3.8.0 (2026-12-19) — 强制切号自动续跑、预约切号状态横幅、用量索引落盘与前端精简瘦身
- 🔁 **0% / 429 强制切号后「自动续跑被中断任务」**：
  - 新增「**强制切号后自动续跑被中断任务**」（`auto_resume_after_switch`，默认开启）：当 `0%` / `429` 强制切号触发 Antigravity `2.42+` 取消当前回合时，切号前自动记录活跃主会话 ID，新账号验证就绪后自动向被中断会话发送续跑指令无缝接力。
- 📌 **账号池顶部「预约切号」可视化状态横幅**：
  - 账号池接口同步返回 `pending_account_email` 与 `pending_account_id`，在账号池顶部实时展示排队等待中的预约切号账号，并提供「**取消预约**」与「**立即强制切换**」一键操作按钮。
- 🚀 **用量统计轻量索引落盘，冷启动 `2.4s → <20ms`**：
  - 将本地 `transcript.jsonl` 按文件 `(mtime_ns, size)` 汇总后的轮次索引持久化至 `usage_index_cache.json`，守护进程重启后首次查询 `/usage_summary` 无需冷扫全盘，直接毫秒级响应。
- 🛡️ **修复 `auto_heal_if_updated` 偶发重复热注入与暂存版本元数据串用**：
  - `asar_patcher.js` 在 `--stage-only` 模式下独立写入 `staged_runtime_version`（不覆写已安装的 `runtime_version`），原子替换生效时自动晋升版本号；`auto_heal_if_updated` 升级为逐窗口探测 + 瞬时繁忙复测，仅对真实缺失运行时的窗口按需热注入。
- 🧹 **共享账号池单例、跳过远程空闲 RPC 与前端瘦身**：
  - 新增进程级共享单例 `get_shared_account_pool_manager()` 消除远程概览/账号列表/监控引擎反复实例化读盘；远程会话空闲时跳过冗余 `GetCascadeTrajectorySteps` RPC；移除 `runtime_template.js` 约 330 行已下线的顶部悬浮额度胶囊死代码。

### v3.7.9 (2026-12-19) — Antigravity 2.42.0 零中断切号防取消保护、全量深度汉化与前后端核心性能优化
- 🛡️ **Antigravity 2.42.0+ 账号热切换「零中断防取消」核心修复**：
  - 根因定位：Antigravity 2.42.0 在 `language_server` 新增了 `onAuthSessionReplacedWithScope -> cancelAuthSessionWork`，一旦运行中写入新账号凭据并触发同步，会强制取消所有活跃会话（`kill_background_tasks=true`）；
  - 通过二进制符号表自动识别 `cancelAuthSessionWork` 能力：非紧急切号（如低额度 9% <= 10% 预警或任务执行中手动切号）自动转为**延迟写凭据的预约切号**（绝不提前覆盖凭据，任务完成后毫秒级自动接力生效），仅在真实 0% / 429 耗尽或强制切号时立即接管，彻底杜绝任务被中途打断。
- 🌐 **Antigravity 2.42.0 深度简繁双语汉化全面补齐**：
  - 从 2.42.0 官方客户端提取并精选新增 **560 条零冲突简繁双语词条**（`v242_deep_i18n.json`），总词库突破 **2,235 条**，完整覆盖 2.42.0 全部新增界面：设置新页面（**语音与听写 Voice**、**代理访问权限 Agent Access**、**运行环境 Environments**、**API 密钥**、**上下文窗口**、**AI 额度**、**GitHub 策略**、**隐私与账单**）、**桌面操控 Computer Use**、**浏览器自动化 Browser Use**、**远程 SSH / Worktree / 沙箱确认弹窗**、**插件 / MCP 服务器 / 钩子 / 技能市场**、**侧边提问 / Git 提交与差异对比 / 产物批注 / 回退检查点**；
  - ASAR 底层新增 2.42.0 原生退出确认对话框（`main.js`）、WSL 提示框、自定义窗口控制按钮提示（`customWindowControls.js`）简繁汉化，并在开启界面精简时同步抑制 2.42.0 启动 IDE 安装推广向导（`ideInstall/constants.js`）。
- ⚡ **后端磁盘 I/O、HTTP 并发与前端流式渲染全链路深度性能优化**：
  - **监控引擎与用量统计**：`run_loop` 引入 `(mtime_ns, size)` 变更跳过机制消除每 3 秒数十 MB 重复读盘；`compute_usage_stats` 与 `compute_conversation_usage` 共享按文件缓存的轻量轮次解析器与单飞并发锁，`/usage_summary` 热查询降至毫秒级；`_compute_turn_stats` / `_has_pending_turn_work` 改为逆向截取当前轮次；`get_conversation_info` 避免全表扫描 SQLite；
  - **配置/状态与服务稳定性**：`load_config` 按文件签名缓存并限制旧版迁移仅扫一次；`save_state` 升级为带锁原子写盘防并发截断；`Logger` 增加写入互斥锁；HTTP 服务提升连接队列至 64 并优雅吞掉客户端中途断连 `WinError 10053/10054`；`get_live_language_server_info` 优先探测已知端口再懒加载 `net_connections`；修复 Windows 运行期补丁未走 `stage_only`、离线中文标题提取大小写匹配、SQLite `closing()` 与 CDP 多帧响应解析；
  - **前端流式渲染减负**：硬阻断容器（代码/编辑器/终端）直接短路不递归子节点，缓存未命中词库的原文避免重复正则扫描，合并流式巡检节流至 `300ms`，限定面包屑扫描范围消除全页强制重排，追踪并清理启动期兜底定时器。

### v3.7.8 (2026-12-19) — Antigravity 2.42.0 顶栏设置修复、斜杠指令菜单汉化、中文标题生成与最小化免打扰
- 🛠️ **Antigravity 2.42.0 左上角「设置」与前端全面兼容修复**：
  - 适配 2.42.0 移除 `[data-testid="title-menu-bar"]` 并引入 `[data-testid="app-logo-menu-trigger"]` 的新顶栏结构，将左上角「设置」按钮精准挂载至 Antigravity Logo 右侧并引入 `orbit-top-settings-mounted` 防护守卫（仅挂载成功后才隐藏左下角原设置入口）；
  - 精简侧栏 CSS 严格排除设置弹窗侧栏 `[data-testid="settings-sidebar"]` 与概览哨兵 `overview-panel-settled-sentinel`，同时适配小窗概览浮层 `role="dialog"` 与 CDP 活跃 `language_server` 端口精准过滤（避免误命中内置浏览器 `localhost` 标签页）。
- 🌐 **`/` 斜杠指令菜单深度简繁双语汉化**：
  - 新增 `v242_slash_commands.json`（简繁双语），完整汉化 2.42.0 输入 `/` 弹出的全部系统指令（`/goal`、`/compact`、`/schedule`、`/browser`、`/plan`、`/grill-me`、`/teamwork`、`/learn`、`/boost`、`/btw`、`/feedback`）与内置技能说明及新 UI 文案，并放行对话视图内 `listbox`/`option` 弹层翻译。
- ✍️ **侧边栏对话标题自动生成中文（实时生效）**：
  - 新增「**侧边栏对话标题自动生成中文**」实时开关与「**立即转换现有标题**」一键按钮，零模型额度消耗自动将英文侧边栏对话标题转为简洁中文（支持 Orbit HTTP/SOCKS5 代理、离线自动从首条中文用户消息提炼，持久化状态绝不覆盖手动改名）。
- 🔔 **新增「仅在反重力最小化时通知」免打扰选项 & 代理原生支持说明**：
  - 在「任务重试/通知」新增「**仅在反重力最小化时通知**」开关（只要反重力窗口在桌面可见未最小化即跳过普通任务通知）；
  - 在「代理服务」页新增 2.42.0+ 原生读取系统代理（`Internet Settings`）说明，明确系统代理 / TUN 模式下无需重复开启专属代理。

### v3.7.7 (2026-12-19) — Antigravity 2.42.0 深度架构兼容升级
- 🔌 **Antigravity 2.42.0 纯 HTTP Language Server 与 `daemon/hub_*.json` 原生探测适配**：
  - 适配 2.42.0 移除 HTTPS 监听（`httpsPort: 0`、纯 HTTP 回环端口）及移除 `--csrf_token` 命令行参数的变更，新增 `~/.gemini/antigravity/daemon/hub_*.json` 实时 PID 匹配与 `http/https` 双协议探测，免补丁即可恢复远程控制、实时额度嗅探与原生零中断热切号（`native_sync`）。
  - 升级 `RemoteController._call_ls_rpc` 优先复用探测到的 `scheme`，彻底消除 2.42.0 下每次 RPC 的无效 TLS 握手开销。
- 🧩 **2.42.0 Electron `BaseWindow` / `WebContentsView`、CSRF 鉴权与 ASAR 补丁全量适配**：
  - 修复 2.42.0 前端 `window.__APP_CONFIG__.csrfToken` 置空导致顶栏额度轮询与模型异常自愈返回 HTTP 401 的问题：通过本地安全 IPC (`orbit:get-ls-csrf`，校验 `isLocalHubTopFrame`) 为前端提供活动 LS 凭据并自动 401 刷新重试；
  - 修复 `languageServer.js` 端口变量名由 `m[1]` 改为 `httpMatch[1]` 导致的 `.ls_runtime.json` 桥接失效；修复 `session-created` 动态代理钩子避让 2.42.0 SSH 远程窗口、`scriptJail`、浏览器流与 MCP App 隔离会话；
  - 适配 2.42.0 默认关闭 CDP 并清理 `DevToolsActivePort` 的变更，注入仅限 `127.0.0.1` 的动态调试端口，并在全部 CDP 目标选择逻辑中过滤 `curtainView` / `catcherView` (`data:text/html`) 避免误注入；
  - 适配 `BaseWindow` 最大化启动（`utils.js`）、`tray.js` `formatRunningAgentsLabel` 与 Computer-Use 托盘汉化、`menu.js` 异步 WSL 子菜单定位与 macOS 更新动作映射、`preload.js` 隔离上下文 `storageAPI` 禁用更新，并确保英文模式下同样锁定自动更新及自动重建过旧暂存 `app.asar.new`。

### v3.7.6 (2026-12-05) — Antigravity 2.38.0 原生热切号、独立远程控制页、模型菜单精简与账号池进度体验升级
- 🌐 **Antigravity 2.38.0 深度简繁汉化升级**：
  - 新增 220+ 条实机提取的 2.38.0 简繁双语词条（`v238_updates.json`），深度覆盖设置「**外观**」「**快捷键**（含方案说明与全部 60+ 快捷命令）」「**驱动模型**（含 Orchestrator 编排器、思考强度与储备重置）」「**浏览器**（站点访问权限、文件下载、浏览数据与 Chrome Cookie 导入）」、**项目/对话右键菜单**（含 Windows `Show in File Explorer`、分组与派生操作）以及右上角 **`Customize Sidebar`** 展开组件。
  - 修复前端汉化引擎 4 项漏译根因：穿透菜单项内层 `<span>` 识别单字操作词、支持 React 复用文本节点二次翻译、允许输入框 `placeholder` / `aria-label` 提示属性翻译（不触碰用户输入值），并扩展 Base UI 弹层角色白名单。
- ✨ **界面精简与独立设置页升级**：
  - 「性能/精简/汉化 -> 界面精简」新增「**隐藏模型下拉菜单「View Usage」与套餐升级栏**」开关（默认关闭），开启后无损隐藏原生模型下拉菜单底部的 `View Usage`、`Google AI Pro / Higher limits on AI Ultra / Upgrade to AI Ultra` 及相邻分割线。
  - 拆分独立的「**远程控制**」一级设置页签（同步接入反重力原生设置弹窗左侧栏），管理远程网页控制台、局域网/公网隧道与登录安全审计更直观。
- ⚡ **Antigravity 2.38.0 原生免内存写入热切号适配**：
  - 针对 Antigravity `2.38.0+` 内置 `(*AuthClient).syncWithStoredToken` 架构，升级热重载引擎优先走原生 `GetAuthStatus` / `HasAuthToken` RPC 凭据同步路径，彻底免除 `OpenProcess` / `WriteProcessMemory`，同时保留 2.36.x/2.x 兼容。
- 📊 **账号池交互反馈与用量统计默认体验升级**：
  - Google OAuth 手动提交授权码弹窗新增实时进度条与明确绿/红成败横幅（提交时暂停后台轮询防重复消费授权码）；「重检异常」与「刷新全部」新增账号池顶部逐账号进度条、卡片实时刷新与分类结果汇总（恢复可用 / 待验证 / 已封禁受限 / 失效）。
  - 桌面端与 `/remote` 用量统计默认展示「**今日**」消耗视图；升级前端资产版本与 PWA 缓存至 `orbit-remote-v4` 防止旧缓存残留。
- 🚀 **前端性能与运行稳定性优化**：
  - 将前端运行时版本号三端统一升级至 `3.7.6`，确保版本更新后自动触发后台静默预打包与零中断热更新；
  - 将 `MutationObserver` 的 6 项全页 DOM 巡检合并至 `120ms` 首尾节流，并为 `translateString` 新增纯中文/短文本 O(1) 快速短路，大幅降低长对话流式输出时的前端 CPU 占用；
  - 新增 `watch_log.txt` 2MB 自动按行轮转截断（保留最新 512KB）与测试日志隔离机制，防止长期运行日志膨胀。

### v3.7.5 (2026-12-04) — Telegram 全功能远程运维闭环、安全告警联动与账号异常主动预警
- 🤖 **Telegram 双向远程运维指令全面升级 & `/` 命令菜单自动同步**：
  - 新增 `/remote`（别名 `/url`、`/access`）：仅向已授权 `chat_id` 返回最新公网隧道/自定义域名地址、局域网/本机地址、客户端在线状态与远程访问密码，存在公网 HTTPS 地址时自动附带「打开远程控制台」内联快捷按钮。
  - 新增 `/launch`（远程拉起本机 Antigravity 客户端）、`/tunnel [on|off|restart|status]`（手机端远程启停/重启 Cloudflare 公网隧道并返回新地址与按钮）、`/kick`（立即轮换会话盐值强制下线全部远程设备）与 `/setpass <新密码>`（手机端应急改密、自动踢出旧设备且运行日志严格脱敏不记录明文密码）。
  - 升级 `/switch [序号|邮箱关键词]` 支持按 `/accounts` 序号或邮箱指定热切号，`/accounts` 与 `/status` 同步透出 `待验证` / `已封禁` / `地区受限` 等 403 精细标签；启动监听时通过 `setMyCommands` 自动注册 Telegram 原生命令补全菜单。
- 🛡️ **公网防爆破多渠道安全告警 & 登录审计持久化**：
  - `RemoteAuthManager` 审计日志持久化至 `remote_audit.json`（服务重启不丢失）；公网连续输错 5 次密码触发 60 秒锁定时，除本机桌面提醒外，同步向已启用的 Telegram / 飞书等通知渠道推送来源 IP 安全告警与应急处置提示（`/kick`、`/setpass`）。
- 🚨 **账号新触发 403 / 失效主动预警 & 在线更新链路修复**：
  - 监控引擎启动时自动建立账号池状态基线，运行期间若有账号从健康态首次跌入 `FORBIDDEN`（待短信验证 / 反重力封禁 / 地区受限）或 `EXPIRED`，自动去重推送一次精准预警并附带对应 Google 官方验证链接或解封申诉表单链接。
  - 修复在线检查更新 / 插件自动更新在配置本地代理、非 Git ZIP 解压版与 Windows 服务平滑重启时的兼容问题，并实时透出后台自动更新检测状态；修复本机 HTTP 服务对未鉴权 `POST` 提前返回 401/403 时未排空请求体导致的 Windows `WinError 10053` 偶发重置问题。

### v3.7.4 (2026-12-04) — 403 受限原因精准诊断、反重力离线拦截与远程一键唤醒
- 🔍 **账号池 403 受限原因精细分类与官方链接提取**：
  - 深度解析 Google `error.details`（`ErrorInfo.reason`、`metadata.validation_url`、`Help.links`）与 `ineligibleTiers`，精准区分 **待验证（`VALIDATION_REQUIRED` 短信/身份验证）**、**反重力已封禁（`TOS_VIOLATION` 等封停）**、**地区受限**、**Workspace/资格受限** 与通用 403，卡片标签与诊断弹窗清晰展示对应原因与处理建议，并支持一键复制 Google 官方专属验证链接或 Antigravity 官方解封申诉表单链接。
  - 在 `loadCodeAssist` 阶段新增**提前短路检测**：命中 `VALIDATION_REQUIRED` / 封禁 / 地区受限等硬拦截时保留真实 `Pro`/`Ultra` 套餐信息并立即返回，跳过后续 3 次无效配额/推理请求，大幅提速全池刷新并降低风控压力。
  - 账号池新增**「重检异常」**按钮（仅重新检测 `FORBIDDEN` / `EXPIRED` / `ERROR` 账号，不重复刷新健康账号）；远程网页端 `/remote` 账号选择弹窗同步透出 `待验证` / `已封禁` 等精细标签与一键「复制验证/申诉链接」按钮。
- 🔌 **远程网页「反重力未启动」拦截页与已鉴权远程启动**：
  - 新增跨平台反重力在线状态检测 `RemoteController.is_antigravity_online`（Windows / macOS / Linux + 2s 短缓存）并接入 `/api/remote/auth_status`、`/api/remote/login` 与 `/api/remote/overview`；本机 Antigravity 未运行时，远程网页自动拦截展示「反重力未启动」提示页（每 4 秒自动监测上线恢复），已登录使用中若反重力退出也会自动切回拦截页。
  - 新增严格鉴权的 `POST /api/remote/launch_antigravity` 接口：仅对**已登录鉴权**的远程会话在离线页展示「远程启动反重力」按钮，一键拉起本机客户端并自动恢复进入控制台。

### v3.7.3 (2026-12-03) — 远程网页控制台体验精修：实时任务进度卡片、交付件/图片预览、现代额度组件与通知全链路直达
- 📊 **Antigravity 原生风格实时任务进度卡片 & 误报错误气泡过滤**：
  - 过滤 `transcript.jsonl` 中间工具执行失败（如 `file does not exist` / `target content not found` 等可恢复步骤报错），不再误渲染为聊天区红框错误气泡，仅保留真正的系统级 `ERROR_MESSAGE`。
  - 增量提取 `update_steps`、`update_focus`、工具调用轨迹与 SQLite 子代理运行状态，在对话底部渲染可展开/折叠的实时进度卡片（含每秒刷新的已工作时长、完成步数/进度条、最近活跃心跳、子代理徽标、防闪烁签名比对及底部自动跟随滚动）。
- 🎨 **顶栏与左下角精简重构 + 现代额度显示胶囊**：
  - 将切换主题按钮移至左下角账号栏并移除重复的左下角切换账号按钮；移除移动端右上角冗余的新建对话图标；修复 Toast 提示框定位下移至顶栏下方避免遮挡右上角操作区。
  - 重构右上角额度胶囊为现代化样式：套餐徽章（Pro/Ultra/Free）+ Claude / Gemini 健康色迷你进度条（绿/琥珀/红）与等宽百分比 + 下拉切换箭头（移动端自动切换紧凑 `C`/`G` 样式）。
- 📄 **会话交付件预览、内联图片灯箱与 Markdown 排版补齐**：
  - 新增受鉴权保护的 `/api/remote/artifacts`、`/api/remote/artifact_content` 与 `/api/remote/brain_asset` 接口（严格路径隔离防穿越 + 图片白名单），支持在顶栏一键打开当前会话 `.md` 交付件弹窗（在线渲染、复制、下载），并在对话气泡中内联展示 AI 截图与用户上传图片（点击全屏灯箱查看）。
  - 补齐 `>` 引用块、`---` 分隔线、`- [x]`/`- [ ]` 任务勾选框及移动端宽表格横向滚动包裹。
- 🔔 **动态标签页标题提醒、通知全链路直达与 PWA 缓存加固**：
  - 动态同步网页标签页标题（如 `[4/6] 任务名` / `✓ 已完成` / `❗ 待确认`），并在后台任务完成或待确认时触发可选浏览器桌面通知（点击直达对应会话）。
  - 补齐额度耗尽/执行异常通知与 `/notify` Hook 的会话 `conv_id` 直达参数，企业微信通知同步升级为带「打开远程会话」直达链接的 Markdown 卡片；升级 `sw.js` 为 `orbit-remote-v2` Network-First 回写缓存策略，防止手机端 PWA 残留旧版静态资源。

### v3.7.2 (2026-12-03) — 免 TUN 专属代理全平台与多设备兼容性增强
- 🌐 **Electron 全分区动态接管与防 QUIC 泄漏**：`asar_patcher.js` 新增 `app.on('session-created')` 全局钩子，确保 OAuth 登录窗、Webview、浏览器子代理等全部动态分区自动应用免 TUN 代理并在切换时关闭旧连接池；启用代理时自动追加 `--disable-quic` 彻底避免 Chromium HTTP/3 UDP 直连绕过代理或超时，并注入 `NODE_USE_ENV_PROXY=1`。
- 🛠️ **跨平台路径、绕过列表与 Go Language Server 强化**：修复 macOS / Linux 下 Electron 主进程与 `.ls_runtime.json` 路径解析偏向 Windows `AppData/Roaming` 的问题（兼容 `ORBIT_CONFIG_DIR` / `XDG_CONFIG_HOME` / `~/.antigravity-orbit`）；将用户自定义 `proxy_bypass` 同步转换为 Electron（`;` 分隔 + 强制 `<local>` 与回环地址）和 Go `NO_PROXY`（`,` 分隔 + 强制回环地址），同时兼容多版本 `languageServer.js` 环境构造写法、关闭代理时自动清理 Orbit 残留代理环境变量。
- 🔍 **全平台代理客户端探测与协议自识别**：`detect_local_proxy` 扩展系统代理（`http`/`https`/`socks` + 环境变量）及 Windows / macOS / Linux 主流客户端常用端口（Clash / Clash Verge Rev / Mihomo / FlClash / v2rayN / v2rayA / NekoBox / Sing-box / Hiddify / Karing / Surge / Shadowsocks / Privoxy），支持 IPv4 / IPv6 双栈、`google.com` + `gstatic.com` 双 204 探测点、误贴协议头自动清洗与 `AccountPoolManager` 备用端口 SOCKS5/HTTP 协议握手自识别降级。

### v3.7.1 (2026-12-03) — 远程网页控制台全面优化：运行中排队、桌面端折叠同步、实时进度与性能提速
- 📨 **任务进行中消息排队与持久化队列**：解除运行态对发送按钮的隐藏限制（停止与发送按钮并存），支持在任务执行过程中直接发送消息并自动入队（优先调用 `language_server` 原生 `MESSAGE_DELIVERY_STRATEGY_WHEN_IDLE` 队列，拒绝或不可达时无缝回退至持久化到 `.remote_ui_state.json` 的 Orbit 服务端 FIFO 队列并在空闲时自动投递）；输入框上方实时展示排队浮层卡片，支持单条取消（`DeleteQueuedUserInputStep` / Orbit 队列）与一键立即发送（`SendAllQueuedMessages`）。
- 📂 **项目折叠状态同步与初始未读修复**：自动读取 Antigravity 桌面端 `app_storage.json` 的 `sidebar_collapsed_sections`（兼容 UUID 与编码后 `file://` URI）并与网页端折叠操作进行时间戳冲突消解及服务端持久化；每次新打开 `/remote` 自动对存量空闲会话做已读基线同步，避免跨端或更换隧道域名后满屏未读蓝点。
- ✨ **实时步骤进度、界面精简与交互体验升级**：
  - 从 `GetCascadeTrajectorySteps` 实时提取当前运行步骤类型（如“正在阅读文件 / 编写代码 / 执行终端命令 / 运行子代理”），告别静态「思考中...」。
  - 新增悬浮「回到底部」按钮（滚动浏览历史且有新回复时附带未读条数提示）、网络波动/断连顶部重连提示条、记住上次选择的模型；精简移除右上角重复的 Markdown 下载按钮（保留左侧菜单导出）、重构右上角用量统计弹窗为宽幅无滚动条双列布局，并柔化侧边栏选中对话高亮样式。
- ⚡ **轮询性能与移动端省电优化**：前端新增 `visibilitychange` 监听，标签页切后台/息屏自动暂停轮询、切回前台立即补偿刷新；后端为 `transcript.jsonl` 引入按 `(mtime_ns, size)` 的增量字节偏移解析缓存，并对 `GetAllCascadeTrajectories` 增加 1.5s 短缓存，显著降低长会话轮询时的本机 CPU 占用。

### v3.7.0 (2026-12-02) — 独立用量统计面板、概览双环实时组件与通知/自愈可靠性全面加固（Issue #1）
- 📊 **独立「用量统计」面板与统一多色折线图**：新增独立「用量统计」导航页与 Antigravity 设置侧边栏入口，支持 **`今日（24 小时分时段）` / `近 7 天` / `近 30 天`** 切换、模型下拉过滤、4 张现代 KPI 卡片、四色多折线图（新输入蓝、缓存读取紫、输出琥珀、缓存命中率% 绿虚线）及带占比的分段模型消耗分布（同步精简移除原「任务重试/通知」页底部统计卡片）。
- 🔌 **按日/按时/按模型聚合接口与 `/remote` 用量弹窗**：扩展 `compute_usage_stats`（60 秒缓存 + 文件签名校验）输出 `today_hourly`、`today_models`、`daily` 与 `models` 明细，并新增 `compute_conversation_usage` 统计单对话消耗；新增受 HMAC 认证保护的 `/api/remote/usage_stats` 与本机 `/usage_summary` 接口，同步在 `/remote` 远程控制台顶部新增用量统计弹窗（含今日/7 天/30 天切换与多色折线图）。
- ⭕ **右上角「概览」无外框双环配额 + 当前任务实时组件**：在客户端右上角「概览」标题下方嵌入无突兀方形外框、保留左右留白的紧凑统计组件，完整显示当前账号邮箱、Gemini / Claude 5h 环形进度仪表盘、**当前任务累计消耗**与今日累计消耗；切换任务对话后 250ms 内自动实时刷新对应任务统计，并在开启「精简侧边栏与多余菜单」时显式保护「概览」面板及右上角开关不被隐藏。
- 🛡️ **主任务完成通知与自愈引擎可靠性全面加固**：
  - `get_conversation_info` 递归追踪 `parent_conversation_id` 与 `conversation_parents` 全链路后代子代理状态；数据库暂不可读时采用 Fail-Closed 保守策略；`_has_pending_turn_work` 限定 `conv_id` 归属与 `GENERIC` 行首锚定以隔离跨会话日志干扰；「正常完成」通知增加 4.5 秒空闲稳定确认防抖，彻底杜绝子代理或后台命令未结束时提前误报完成。
  - 修复客户端自愈引擎因中文 UI「停止/取消」按钮未识别、瞬态 `Error Loading Models (EOF)` 横幅误入重试计数及未校验 `notify_on_max_retry_failed` 开关导致的运行中误报「任务失败：重试次数超限」；完善客户端面包屑与 `/notify` 数据库反查兜底解析真实工程名，告别 `默认工程` 误显示。

### v3.6.0 (2026-12-02) — 账号池样式统一、插件自动更新开关与开机自愈/通知可靠性完善

- **账号池页面视觉全面统一**：
  - 统一账号池指标卡、账号卡片头像、套餐徽章、双列配额进度条、状态标签及筛选胶囊为沉稳的明暗中性极简风格，去除渐变色块与闪烁动效，与 Antigravity 原生设置窗口及其他 Orbit 页面保持完全一致的视觉观感。
- **Orbit 设置页新增「自动更新插件」开关**：
  - 支持一键开启后台自动检查并拉取 GitHub 最新版本、同步暂存客户端补丁并平滑重启服务（在执行前严格校验当前无运行中任务，确保零中断）；默认关闭并附带醒目红色风险提示。
  - 更新检测改用 `git ls-remote` 实时比对远端分支 SHA（规避 GitHub REST API 缓存延迟），内部平滑重启免写 `.manual_stop` 锁。
- **开机自愈、后台唤醒与公网地址通知修复**：
  - 新增 Electron IPC（`orbit:ensure-daemon`）按需唤醒桥接与 15 秒后台断线巡检，设置页「重新连接」按钮可直接拉起本地无头服务；修复重启电脑后 `monitor.py` 公网隧道守护线程缺省导入 `threading` 导致的启动崩溃。
  - 修复 Windows 下 `0.0.0.0:49222` 监听复用导致的进程状态误报问题，完善 HTTP 代理环境下 `Language Server` HTTP/2 `EOF` 防护（`GODEBUG=http2client=0`）与瞬态 `Error Loading Models (EOF)` 横幅自动恢复。
  - 修复开启「隐藏对话内容」时「远程访问地址已更新」系统通知被遮罩导致看不到新公网地址的问题，新增专属标题并附带快捷打开按钮。

### v3.5.0 (2026-11-30) — 远程网页控制台全面升级、常驻公网隧道与无感切号体验优化

- **远程网页控制台 (`/remote`) 全面重构**：
  - 复刻 Antigravity 极简风格并新增**亮色 / 深色主题切换**，完整支持 PWA 与移动端自适应。
  - 改为直连本机 `language_server` 原生 ConnectRPC 接口（零 CDP 依赖），彻底解决无法发送任务的问题；支持真实模型列表切换、项目选择、新建对话、文件/图片上传（含剪贴板直接粘贴截图与拖拽上传，7 天过期自动清理）、停止生成、分页加载、左侧对话历史快速跳转条、侧边栏对话实时搜索、已归档对话折叠查看与一键恢复、按对话自动保存输入草稿、AI 回复一键复制全文、`/` 快捷提示词菜单键盘导航与桌面端 `Enter` 发送、一键导出对话 Markdown 及交互式确认卡片。
  - 支持自动探测同局域网高速直连；右上角展示实时账号 5h 额度胶囊，点击可展开账号池列表指定切换任意账号。
- **常驻公网隧道、自定义固定域名、远程安全审计与一键在线更新**：
  - Cloudflare 公网隧道升级为**独立常驻进程**（持久化 PID 与地址至 `remote_tunnel.json`），Orbit 服务重启/更新不再更换公网域名；新增 30 秒掉线守护自动重连，若因重启电脑导致临时域名变更则自动推送新地址。
  - 设置页新增**自定义固定公网地址（可选）**及折叠式配置教程（Tailscale Funnel / Cloudflare Zero Trust / Nginx 反代）、局域网监听开关快捷重启按钮、纯本地离线生成高清 SVG 二维码、远程会话安全审计与**一键下线全部远程设备**，以及**一键检查更新与在线升级**（对比 GitHub 最新提交、自动同步暂存客户端补丁并平滑重启）。
- **无感自动切号、桌面悬浮提醒与弹窗自动处理**：
  - 切号后自动同步反重力前端状态并**自动确认/关闭客户端切号引导确认框（如 `One last thing before getting started... / Continue`）及右下角新版本推广卡片（`now available! / 忽略`）**，避免手动点击导致任务中断。
  - 手动切号与低额度自动切号时仅在**电脑桌面顶部弹出轻量无焦点悬浮提醒**（`切换账号成功：xxx` / `当前账号额度不足，自动切换至账号：xxx`），不发送外部消息通知打扰；当账号池全员进入 5h 冷却后，任意账号额度恢复可用时自动推送恢复提醒。
- **账号池、多渠道通知与本地效率统计精修**：
  - 修复 Google OAuth 网页登录因重复消费授权码导致的 `HTTP 400: Bad Request` 报错，修正回调页提示文案；账号池新增搜索框与 `全部` / `可用` / `受限 / 异常` 状态筛选胶囊。
  - 清理通知正文与测试消息中的多余 Emoji，新增正文截取字符数、隐藏对话内容隐私设置、**Bark (iOS) / 钉钉机器人 / 自定义 JSON Webhook** 通道及**本地 Token 消耗与效率日报统计**（支持设置页查看与 Telegram `/stats` 查询）；飞书与钉钉支持直达按钮/链接，Telegram 自动附加「打开远程会话」内联按钮。

### v3.4.0 (2026-11-28) — Antigravity 2.36.0 全面适配 & 零独立窗口原生集成

- **零独立窗口原生设置弹窗集成**：
  - 将 Orbit 全部功能直接嵌入 Antigravity 自带设置弹窗（`Ctrl+,`）左侧导航栏 **`Antigravity Orbit`** 分组中，反重力启动时自动静默拉起本地无头 HTTP/API 网关（`127.0.0.1:49222`），彻底告别独立桌面窗口。
  - 侧边栏菜单统一命名为：`账号池`、`性能/精简/汉化`、`规则与提示词`、`代理服务`、`任务重试/通知`、`Orbit 设置`；移除界面多余 Emoji 并全面统一为 Antigravity 原生明暗中性组件风格。
  - 移除独立窗口相关的无效设置项及反重力右上角悬浮额度显示胶囊（保留后台低额度静默轮询）。
  - 移除不再需要的 GitHub Actions 独立安装包构建工作流，回归轻量即用的 `install.bat` 一键注入模式。
- **Antigravity 2.36.0 全链路深度兼容**：
  - 适配 2.36.0 客户端全部底层变更：`localOnly('ide:is-installed')`、`localOnly('updater:quit-and-install')`、`createTray(actions, onClick)`、`menu.js` WSL 项、`lsDefaults.js` 去遥测、`languageServer.js` 动态代理与 `.ls_runtime.json` 桥接、`persist:hub-browser-anonymous` 代理分片及 `app.asar` 内 `package.json` 版本号识别。
  - 升级 Go `pclntab` 内存热切号引擎，精准匹配 2.36.0 重构后的 `(*AuthClient).endSession` 与 `(*Server).AuthLogout`（5 处内存补丁），并对齐 2.36+ `StoredToken`（`id_token_email` + `expires_in`）。
  - 新增 2.36.0 专项简繁词库 `v236_updates.json`（覆盖界面布局、权限预设、语音模式、外观对比度等），修正权限预设 `Turbo` 为「完全放行」，精简 `Default` / `Custom` 译文。
  - 新增「隐藏底部反馈按钮 (Give Feedback)」精简开关；修复打开设置弹窗时 Windows 右上角最小化/缩放/关闭按钮过亮的问题。
- **可靠性与核心缺陷修复**：
  - **两阶段原子重启**：重构 `asar_patcher.js` 与 `save_and_restart` 流程——先从 `app.asar.bak` 解包并打包至 `app.asar.new`，打包完成后再安全关闭 `Antigravity.exe`（去掉 `taskkill /T` 杜绝误杀后台守护进程）、毫秒级原子替换并由 Windows `ShellExecuteW` 自动拉起，彻底解决点击「保存并重启」后未自动重启及手动启动丢注入的问题。
  - **额度耗尽零中断自动切号续跑**：新增 `/api/trigger_auto_switch` 接口，429 / 0% 耗尽时自动标记原账号耗尽、内存热切至健康备用账号并自动点击重试续跑当前任务；加固多 `language_server.exe` 进程精准匹配逻辑。
  - **CPA 格式账号导入与导出**：账号池新增 CPA 格式支持，可直接选择单个/多个 CPA `.json` 文件或整个 CPA 文件夹（`antigravity-<email>.json`）一键批量导入，导出支持 CPA 兼容格式预览并一键下载标准 CPA 单文件或 `.zip` 压缩包（`/export/cpa.zip`）。
  - **通知与去重修复**：修复 `test_notifier` 调用 `n.send()` 报 `TypeError` 的问题；升级 Telegram 通知支持 `requests` 原生 SOCKS5/HTTP 代理并优先走用户代理；新增 45 秒内容指纹去重；修复 `install.bat` 编码换行与 `ERRORLEVEL` 误判失败问题。

### v3.3.19 (2026-10-13)
- 修复长时间闲置/休眠后孤儿进程占用单实例锁导致无法拉起客户端的问题。
- 规范化单源配置持久化路径 `%APPDATA%\Antigravity-Orbit\config.json`，引入 `deep_merge` 深度合并与前端 `isAppInitializing` 防竞态守卫。

### v3.3.9 ~ v3.3.18 (2026-10-12)
- 推出内存级零中断热切号引擎 (`reload_language_server_in_memory`)、极简顶栏与侧栏模式、动态代理运行时引擎、汉化代码/命令行双层防污染隔离、活跃账号置顶与 403/401 受限诊断弹窗、长跑任务零中断保护与 Skills 冗余裁剪。

---

## 隐私与安全性

1. **100% 本地运行**：无任何远端收集服务器，所有账号凭据、配置数据与运行日志均仅保存在本地电脑。
2. **严格脱敏**：仓库 `.gitignore` 已排除本地 `config.json`、日志与备份文件，避免敏感凭据泄露。

---

## 开源协议

本项目遵循 [MIT 许可证](LICENSE)。
