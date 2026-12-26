import os
import json
import copy
import threading
from pathlib import Path

import sys
import platform

_config_cache_lock = threading.Lock()
_config_cache: tuple[str, int, int, dict] | None = None
_tg_migration_checked_paths: set[str] = set()
_state_lock = threading.RLock()

# Antigravity 核心系统路径 (跨平台动态解析用户家目录)
GEMINI_DIR = Path.home() / ".gemini" / "antigravity"
BRAIN_DIR = GEMINI_DIR / "brain"
DB_PATH = GEMINI_DIR / "conversation_summaries.db"

def get_app_dir() -> Path:
    """获取用户数据与可写配置存储目录 (支持源码运行与 PyInstaller 打包)"""
    if getattr(sys, "frozen", False):
        if platform.system().lower() == "darwin":
            user_dir = Path.home() / ".antigravity-orbit"
        elif platform.system().lower() == "windows":
            appdata = os.environ.get("APPDATA")
            if appdata:
                user_dir = Path(appdata) / "Antigravity-Orbit"
            else:
                user_dir = Path.home() / ".antigravity-orbit"
        else:
            user_dir = Path.home() / ".antigravity-orbit"

        user_dir.mkdir(parents=True, exist_ok=True)

        # 首次从旧版安装目录或当前目录自动平滑迁移已有配置文件与状态
        target_cfg = user_dir / "config.json"
        if not target_cfg.exists():
            legacy_candidates = [
                Path(sys.executable).resolve().parent / "config.json",
                Path.cwd() / "config.json",
                Path.home() / ".antigravity-orbit" / "config.json",
            ]
            for cand in legacy_candidates:
                if cand.exists() and cand != target_cfg:
                    try:
                        import shutil
                        shutil.copy2(cand, target_cfg)
                        break
                    except Exception:
                        pass
        return user_dir
    return Path(__file__).resolve().parent.parent

def get_resource_dir() -> Path:
    """获取静态资源根目录 (只读资源如字典、脚本)"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent

def get_canonical_config_file() -> Path:
    """获取系统规范唯一的持久化配置文件路径 (彻底解决多处候选配置文件抢占覆盖问题)"""
    env_dir = os.environ.get("ORBIT_CONFIG_DIR")
    if env_dir:
        p = Path(env_dir) / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    if platform.system().lower() == "windows":
        appdata = os.environ.get("APPDATA")
        if appdata:
            p = Path(appdata) / "Antigravity-Orbit" / "config.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        return Path.home() / ".antigravity-orbit" / "config.json"
    else:
        p = Path.home() / ".antigravity-orbit" / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


def deep_merge(target: dict, source: dict) -> dict:
    """
    深度合并字典，递归保留 target 中的已有字段，防止浅层覆盖导致开关/字典字段丢失。
    返回合并后的 target。
    """
    if not isinstance(target, dict) or not isinstance(source, dict):
        return copy.deepcopy(source)
    for k, v in source.items():
        if k in target and isinstance(target[k], dict) and isinstance(v, dict):
            deep_merge(target[k], v)
        else:
            target[k] = copy.deepcopy(v)
    return target


# 本地数据存储路径 (统一锚定规范目录，杜绝源码/打包模式分裂导致 watch_state.json 不同步与重复推送)
BASE_DIR = get_app_dir()
RESOURCE_DIR = get_resource_dir()
CONFIG_FILE = get_canonical_config_file()
STATE_FILE = CONFIG_FILE.parent / "watch_state.json"
LOG_FILE = CONFIG_FILE.parent / "watch_log.txt"

# 客户端全局版本号
APP_VERSION = "3.8.5"

DEFAULT_CONFIG = {
    "enabled": True,
    "scan_interval": 3.0,
    "lock_port": 49222,
    "close_to_tray": False,          # 默认点击关闭窗口时彻底退出，由用户自主开启托盘常驻
    "app_autostart": False,         # Orbit 客户端开机静默驻留托盘
    "auto_retry_on_error": False,
    "max_retry_count": 3,
    "notify_on_quota_exhausted": False,
    "customization": {
        "language": "zh-CN",            # "zh-CN" (简体), "zh-TW" (繁体), "en" (原版英文)
        "auto_chinese_conv_titles": False, # 自动将侧边栏英文对话标题生成为中文（实时生效，不覆盖手动改名）
        "show_quota_badge": False,       # 是否在顶栏显示模型额度胶囊徽章
        "quota_refresh_interval": 60,    # 顶栏模型额度自动刷新间隔 (秒，保持兼容)
        "quota_refresh_active_interval": 60,    # 使用中活跃账号额度刷新间隔 (秒，默认 1 分钟)
        "quota_refresh_idle_interval": 900,     # 未使用闲置账号刷新间隔 (秒，默认 15 分钟)
        "enable_gpu_acceleration": False,# GPU 硬件栅格化加速与零拷贝
        "disable_background_throttling": False, # 解除后台定时器降频与窗口遮挡冻结
        "expand_v8_memory": False,       # 扩充 V8 垃圾回收堆内存至 4GB/8GB
        "disable_telemetry": False,      # 全栈关闭遥测与数据回传
        "hide_ide_buttons": False,       # 彻底隐藏右上角多余推广按钮
        "clean_ui": False,              # 净化界面多余横幅
        "clean_sidebar_and_menu": True, # 极简顶栏与侧栏 (隐藏菜单与多余图标，专注项目与对话列表，设置移至左上角)
        "hide_feedback_button": False,  # 隐藏设置弹窗与侧边栏底部的 Give Feedback / 提供反馈 按钮
        "hide_model_menu_footer": False, # 隐藏模型下拉菜单底部的 View Usage 与套餐升级推广栏
        "opt_gpu": False,
        "opt_max_heap": False,
        "opt_nosleep": False,
        "opt_telemetry": False,
        "proxy_enabled": False,         # Antigravity 专属网络代理 (彻底取代 Proxifier)
        "proxy_host": "127.0.0.1",
        "proxy_port": 10808,
        "proxy_type": "socks5",
        "proxy_url": "",                # 代理地址 (支持 http/socks5)
        "proxy_bypass": "<local>;localhost;127.0.0.1;::1;127.0.0.0/8;*.local",
        "disable_auto_update": True,     # 默认开启：锁定稳定版本，禁止反重力后台静默更新导致汉化/代理/优化补丁被覆盖
        "orbit_auto_update": False,      # 默认关闭：自动拉取 Orbit 插件 GitHub 最新版本并平滑重启 (开启前有红色风险提示)
        "enable_smooth_scrolling": False,# 硬件级长文本平滑滚动与 60FPS 渲染
        "compact_ui_mode": False,       # 紧凑代码视野模式 (有效代码显示面积提升 35%~50%)
        "prune_guide_skills": True,     # 裁剪内置说明型 Skills，节省前置 Token 预算 (默认开启并持久记忆)
        "auto_retry_on_error": False,        # 任务异常自动重试 (意外出错时自动点击重试继续工作)
        "max_retry_count": 3,                # 最大重试次数
        "notify_on_quota_exhausted": False,  # 额度用尽告警 (发送"任务中断：额度已耗尽")
        "notify_on_max_retry_failed": False, # 重试超限告警 (达到最大重试次数发送"任务失败")
        "skip_notify_when_foreground": False, # 反重力窗口在前台活动时免打扰，不发送通知
        "notify_only_when_minimized": False,  # 仅在反重力窗口最小化（或隐藏至托盘/未打开）时发送通知
        "notify_hide_content": False,        # 通知中隐藏对话正文内容（仅发送工程、状态、时间与远程链接）
        "notify_max_summary_chars": 300,     # 通知中截取对话内容的最大字符数 (默认 300)
        "tg_bot_commands_enabled": False,    # 允许通过 Telegram 机器人发送 /status /accounts /switch 远程指令
        "remote_access_enabled": False,      # 开启远程网页控制面板 (/remote)
        "remote_access_password": "",        # 远程网页访问密码（必须设置后才允许远程登录/公网隧道）
        "remote_allow_lan": False,           # 允许同局域网 / Tailscale 设备直接访问 (监听 0.0.0.0)
        "remote_tunnel_enabled": False,      # 记住公网隧道开启状态，服务重启后自动恢复公网链接
        "remote_custom_public_url": "",      # 可选：自定义固定公网访问地址（如自有域名反代 / Tailscale Funnel）
        "auto_switch_on_low_quota": True,    # 低额度自动热切换账号 (额度低于阈值时自动免重启切换至健康账号)
        "auto_resume_after_switch": True,    # 0%/429 强制切号打断任务后，自动向被中断会话发送续跑指令继续工作
        "low_quota_threshold_pct": 10,       # 触发自动切号的 5h 剩余额度百分比阈值 (默认 10%)
        "auto_switch_cooldown_sec": 60,      # 自动切号保护冷却 (秒，默认 60 秒，防止死循环切换)
        "start_maximized": False             # 启动时自动最大化反重力客户端窗口
    },
    "channels": {
        "telegram": {
            "enabled": False,
            "bot_token": "",
            "chat_id": "",
            "proxy": ""  # e.g. "http://127.0.0.1:7890"
        },
        "feishu": {
            "enabled": False,
            "webhook_url": ""
        },
        "wecom": {
            "enabled": False,
            "webhook_url": ""
        },
        "bark": {
            "enabled": False,
            "server_url": "",
            "device_key": "",
            "sound": ""
        },
        "dingtalk": {
            "enabled": False,
            "webhook_url": "",
            "secret": ""
        },
        "webhook": {
            "enabled": False,
            "webhook_url": "",
            "headers_json": ""
        }
    }
}

def get_config_search_paths() -> list:
    """返回配置文件的候选探测路径列表，按优先级排序"""
    env_dir = os.environ.get("ORBIT_CONFIG_DIR")
    if env_dir:
        return [Path(env_dir) / "config.json"]

    paths = []
    # 0. Windows AppData 目录 (保证打包版与源码版共享最新用户设定)
    if platform.system().lower() == "windows":
        appdata = os.environ.get("APPDATA")
        if appdata:
            paths.append(Path(appdata) / "Antigravity-Orbit" / "config.json")

    # 1. 应用程序自身目录及 dist 目录
    app_dir = get_app_dir()
    paths.append(app_dir / "config.json")
    paths.append(app_dir / "dist" / "config.json")

    # 2. 当前工作目录
    paths.append(Path.cwd() / "config.json")
    paths.append(Path.cwd() / "dist" / "config.json")

    # 3. 源码工程或打包上一级工程目录
    if getattr(sys, "frozen", False):
        exe_parent = Path(sys.executable).resolve().parent
        paths.append(exe_parent / "config.json")
        paths.append(exe_parent.parent / "config.json")
    else:
        root_dir = Path(__file__).resolve().parent.parent
        paths.append(root_dir / "config.json")
        paths.append(root_dir / "dist" / "config.json")

    # 4. 用户家目录 ~/.antigravity-orbit/config.json
    paths.append(Path.home() / ".antigravity-orbit" / "config.json")

    unique = []
    for p in paths:
        if p not in unique:
            unique.append(p)
    return unique


def _atomic_write_json(target: Path, data: dict):
    """原子化写入 JSON 配置文件，杜绝并发读写或意外断电导致 0 字节截断与配置丢失"""
    import threading
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    tmp_file = target.parent / f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            f.write(serialized)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(str(tmp_file), str(target))
    except Exception:
        try:
            if tmp_file.exists():
                tmp_file.unlink()
        except Exception:
            pass
        with open(target, "w", encoding="utf-8") as f:
            f.write(serialized)


def find_active_config_file() -> Path:
    """寻找实际生效的配置文件，始终保证规范路径唯一性并自动平滑迁移旧路径配置"""
    canonical = get_canonical_config_file()
    if canonical.exists() and canonical.is_file():
        try:
            content = canonical.read_text(encoding="utf-8").strip()
            if content and content != "{}":
                return canonical
        except Exception:
            pass

    # 若规范路径为空或损坏，优先检查规范路径同级 .bak 备份
    bak_file = canonical.parent / "config.json.bak"
    if bak_file.exists() and bak_file.is_file():
        try:
            content = bak_file.read_text(encoding="utf-8").strip()
            if content and content != "{}":
                data = json.loads(content)
                if isinstance(data, dict) and (data.get("customization") or data.get("channels")):
                    _atomic_write_json(canonical, data)
                    return canonical
        except Exception:
            pass

    # 若规范路径尚未建立或为空，从候选路径寻找最佳历史配置迁移过来
    best_candidate = None
    for p in get_config_search_paths():
        if p != canonical and p.exists() and p.is_file():
            try:
                content = p.read_text(encoding="utf-8").strip()
                if content and content != "{}":
                    data = json.loads(content)
                    if data.get("channels") or data.get("customization"):
                        best_candidate = p
                        break
                    elif best_candidate is None:
                        best_candidate = p
            except Exception:
                pass

    if best_candidate and best_candidate != canonical:
        try:
            import shutil
            canonical.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(best_candidate, canonical)
            return canonical
        except Exception:
            return best_candidate

    return canonical


def is_placeholder(val: any) -> bool:
    if not val:
        return True
    s = str(val).strip()
    return s in ("", "YOUR_TELEGRAM_BOT_TOKEN", "YOUR_CHAT_ID", "xxxxxxxx")


def _sync_config_aliases(merged: dict, user_config: dict | None = None):
    """双向同步根级与 customization 别名字段，防止前后端或不同模块读取不一致"""
    custom = merged.setdefault("customization", {})
    for a, b in [
        ("opt_gpu", "enable_gpu_acceleration"),
        ("opt_max_heap", "expand_v8_memory"),
        ("opt_nosleep", "disable_background_throttling"),
        ("opt_telemetry", "disable_telemetry"),
        ("clean_ui", "hide_ide_buttons"),
    ]:
        if custom.get(a) or custom.get(b):
            custom[a] = True
            custom[b] = True

    # 同步 auto_retry_on_error / notify_on_quota_exhausted / max_retry_count（以 customization 为主真相，避免单侧关闭后被根级旧 True 复活）
    u_custom_in = (user_config.get("customization", {}) if isinstance(user_config, dict) and isinstance(user_config.get("customization"), dict) else None)
    for field in ("auto_retry_on_error", "notify_on_quota_exhausted"):
        if u_custom_in is not None:
            if field in u_custom_in:
                val = bool(u_custom_in[field])
            elif field in user_config:
                val = bool(user_config[field])
            else:
                val = bool(custom.get(field, merged.get(field, False)))
        else:
            if field in custom:
                val = bool(custom[field])
            else:
                val = bool(merged.get(field, False))
        merged[field] = val
        custom[field] = val

    max_retries = custom.get("max_retry_count") or merged.get("max_retry_count") or 3
    merged["max_retry_count"] = int(max_retries)
    custom["max_retry_count"] = int(max_retries)

    if user_config is not None:
        u_custom = user_config.get("customization", {}) if isinstance(user_config.get("customization"), dict) else {}
        if "quota_refresh_active_interval" not in u_custom:
            custom["quota_refresh_active_interval"] = u_custom.get("quota_refresh_interval", 60)
        if "quota_refresh_idle_interval" not in u_custom:
            custom["quota_refresh_idle_interval"] = 900
        # 若旧版配置未显式关闭 disable_auto_update，确保升级后默认开启防自动更新保护
        if "disable_auto_update" not in u_custom:
            custom["disable_auto_update"] = True


def load_config() -> dict:
    global _config_cache
    active_file = find_active_config_file()
    active_key = str(active_file)
    stat_sig = None
    if active_file.exists():
        try:
            st = active_file.stat()
            stat_sig = (active_key, st.st_mtime_ns, st.st_size)
            with _config_cache_lock:
                if _config_cache and _config_cache[:3] == stat_sig:
                    return copy.deepcopy(_config_cache[3])
        except Exception:
            stat_sig = None

    merged = copy.deepcopy(DEFAULT_CONFIG)
    user_config = {}
    read_failed = False

    if active_file.exists():
        loaded = None
        for attempt in range(2):
            try:
                with open(active_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and loaded:
                    break
            except Exception:
                if attempt == 0:
                    import time
                    time.sleep(0.04)

        # 若主文件因异常损坏或读取失败，尝试从 .bak 或镜像候选路径恢复完整配置
        if not isinstance(loaded, dict) or not loaded:
            read_failed = True
            bak_file = active_file.parent / "config.json.bak"
            recovery_candidates = [bak_file] + [p for p in get_config_search_paths() if p != active_file]
            for cand in recovery_candidates:
                if cand.exists() and cand.is_file():
                    try:
                        cand_data = json.loads(cand.read_text(encoding="utf-8"))
                        if isinstance(cand_data, dict) and (cand_data.get("customization") or cand_data.get("channels")):
                            loaded = cand_data
                            read_failed = False
                            break
                    except Exception:
                        pass

        if isinstance(loaded, dict) and loaded:
            user_config = loaded
            deep_merge(merged, user_config)
            _sync_config_aliases(merged, user_config)

    # 自动探测与迁移：如果当前生效配置中缺少有效的 Telegram 或其它推送凭据，自动从历史候选路径中合并提取 (每个配置路径仅扫描一次，避免热路径反复读盘)
    migrated = False
    current_tg = merged.get("channels", {}).get("telegram", {})
    tg_bot = current_tg.get("bot_token", "")
    tg_chat = current_tg.get("chat_id", "")
    if (is_placeholder(tg_bot) or is_placeholder(tg_chat)) and active_key not in _tg_migration_checked_paths:
        _tg_migration_checked_paths.add(active_key)
        for cand_path in get_config_search_paths():
            if cand_path != active_file and cand_path.exists() and cand_path.is_file():
                try:
                    c_data = json.loads(cand_path.read_text(encoding="utf-8"))
                    c_channels = c_data.get("channels", {})
                    c_tg = c_channels.get("telegram", {})
                    c_bot = str(c_tg.get("bot_token", "")).strip()
                    c_chat = str(c_tg.get("chat_id", "")).strip()
                    if not is_placeholder(c_bot) and not is_placeholder(c_chat):
                        if "channels" not in merged:
                            merged["channels"] = {}
                        if "telegram" not in merged["channels"]:
                            merged["channels"]["telegram"] = DEFAULT_CONFIG["channels"]["telegram"].copy()
                        merged["channels"]["telegram"].update(c_tg)
                        migrated = True
                        break
                except Exception:
                    pass

    # 清除任何残留的占位符文本，避免在界面上显示 YOUR_TELEGRAM_BOT_TOKEN 等
    tg_conf = merged.get("channels", {}).get("telegram", {})
    if is_placeholder(tg_conf.get("bot_token")):
        tg_conf["bot_token"] = ""
    if is_placeholder(tg_conf.get("chat_id")):
        tg_conf["chat_id"] = ""

    # 规范化 Telegram 代理：若仅填写了端口如 "10808"，自动转为 "http://127.0.0.1:10808"
    tg_proxy = str(tg_conf.get("proxy", "")).strip()
    if tg_proxy and tg_proxy.isdigit():
        tg_conf["proxy"] = f"http://127.0.0.1:{tg_proxy}"
        migrated = True

    # 若发生了自动继承或规范化（且未发生读取异常），写回生效文件以长久保持
    if migrated and not read_failed:
        try:
            save_config(merged)
        except Exception:
            pass
    elif not read_failed and stat_sig is not None:
        with _config_cache_lock:
            _config_cache = (stat_sig[0], stat_sig[1], stat_sig[2], copy.deepcopy(merged))

    return merged


def normalize_proxy_settings(custom: dict) -> dict:
    """规范化代理配置：清洗误填协议头/斜杠、兼容 IPv6、统一协议别名并同步 proxy_url"""
    if not isinstance(custom, dict):
        return custom
    import urllib.parse

    p_type = str(custom.get("proxy_type") or "socks5").strip().lower()
    raw_host = str(custom.get("proxy_host") or "").strip()
    raw_port = custom.get("proxy_port")
    raw_url = str(custom.get("proxy_url") or "").strip()

    parsed_from_str = None
    if raw_host and "://" in raw_host:
        parsed_from_str = raw_host
    elif not raw_host and raw_url and "://" in raw_url:
        parsed_from_str = raw_url

    if parsed_from_str:
        try:
            u = urllib.parse.urlparse(parsed_from_str)
            if u.scheme:
                p_type = u.scheme.lower()
            if u.hostname:
                raw_host = u.hostname
            if u.port:
                raw_port = u.port
        except Exception:
            pass
    elif raw_host and raw_host.count(":") == 1 and not raw_host.startswith("["):
        h_part, p_part = raw_host.rsplit(":", 1)
        if h_part.strip() and p_part.strip().isdigit():
            raw_host = h_part.strip()
            raw_port = int(p_part.strip())

    if raw_host:
        raw_host = raw_host.strip("[]/ ")
    if p_type in ("socks", "socks5h"):
        p_type = "socks5"
    if p_type not in ("http", "https", "socks5", "socks4"):
        p_type = "socks5"

    try:
        port_int = int(raw_port) if raw_port is not None and str(raw_port).strip() != "" else 0
    except Exception:
        port_int = 0

    custom["proxy_type"] = p_type
    if raw_host:
        custom["proxy_host"] = raw_host
    if port_int > 0:
        custom["proxy_port"] = port_int
    if custom.get("proxy_host") and port_int > 0:
        host_s = str(custom["proxy_host"]).strip()
        host_fmt = f"[{host_s}]" if (":" in host_s and not host_s.startswith("[")) else host_s
        custom["proxy_url"] = f"{p_type}://{host_fmt}:{port_int}"
    return custom


def save_config(cfg: dict):
    # 自动保障 proxy_url 与别名格式完整
    allow_clear_channels = bool(cfg.pop("_allow_clear_channels", False))
    _sync_config_aliases(cfg)
    custom = cfg.get("customization", {})
    if isinstance(custom, dict):
        normalize_proxy_settings(custom)

    canonical_file = get_canonical_config_file()

    # 防误清空保护：若非用户在「自愈推送」页主动修改，当传入的推送凭据为空而磁盘或备份中已有有效凭据时，自动保留已有推送配置
    if not allow_clear_channels:
        for existing_path in (canonical_file, canonical_file.parent / "config.json.bak"):
            if existing_path.exists() and existing_path.is_file():
                try:
                    existing_data = json.loads(existing_path.read_text(encoding="utf-8"))
                    ex_ch = existing_data.get("channels", {}) if isinstance(existing_data, dict) else {}
                    cur_ch = cfg.setdefault("channels", {})
                    # Telegram 保护
                    ex_tg = ex_ch.get("telegram", {})
                    cur_tg = cur_ch.setdefault("telegram", {})
                    if (is_placeholder(cur_tg.get("bot_token")) or is_placeholder(cur_tg.get("chat_id"))) and (
                        not is_placeholder(ex_tg.get("bot_token")) and not is_placeholder(ex_tg.get("chat_id"))
                    ):
                        cur_ch["telegram"] = copy.deepcopy(ex_tg)
                    # 飞书 / 企微 / 钉钉 / 自定义 Webhook / Bark 防误清空保护
                    for ch_key in ("feishu", "wecom", "dingtalk", "webhook"):
                        ex_item = ex_ch.get(ch_key, {})
                        cur_item = cur_ch.setdefault(ch_key, {})
                        ex_url = ex_item.get("webhook_url") or ex_item.get("webhook") or ""
                        cur_url = cur_item.get("webhook_url") or cur_item.get("webhook") or ""
                        if not cur_url and ex_url:
                            cur_ch[ch_key] = copy.deepcopy(ex_item)
                    ex_bark = ex_ch.get("bark", {})
                    cur_bark = cur_ch.setdefault("bark", {})
                    if (not cur_bark.get("server_url") and not cur_bark.get("device_key")) and (
                        ex_bark.get("server_url") or ex_bark.get("device_key")
                    ):
                        cur_ch["bark"] = copy.deepcopy(ex_bark)
                    break
                except Exception:
                    pass

    _atomic_write_json(canonical_file, cfg)
    global _config_cache
    with _config_cache_lock:
        _config_cache = None

    # 同步维护一份可靠的 .bak 快照
    try:
        bak_file = canonical_file.parent / "config.json.bak"
        _atomic_write_json(bak_file, cfg)
    except Exception:
        pass

    # 若在测试隔离目录中运行，切勿镜像污染真实系统目录
    if os.environ.get("ORBIT_CONFIG_DIR"):
        return

    # 镜像同步到源码/应用目录、AppData 及全局家目录与安装目录，彻底杜绝不同工作目录/启动方式下读取到旧配置
    sync_targets = [
        canonical_file,
        BASE_DIR / "config.json",
        Path.home() / ".antigravity-orbit" / "config.json",
        Path.cwd() / "config.json",
        Path(__file__).resolve().parent.parent / "config.json",
    ]
    if getattr(sys, "frozen", False):
        exe_parent = Path(sys.executable).resolve().parent
        sync_targets.append(exe_parent / "config.json")
    if platform.system().lower() == "windows":
        appdata = os.environ.get("APPDATA")
        if appdata:
            sync_targets.append(Path(appdata) / "Antigravity-Orbit" / "config.json")
        for drive in ["C", "D", "E"]:
            cand = Path(f"{drive}:/Antigravity-Orbit/config.json")
            if cand.exists():
                sync_targets.append(cand)

    seen = set()
    for target in sync_targets:
        try:
            t_key = str(target.resolve()) if target.exists() else str(target)
            if t_key in seen:
                continue
            seen.add(t_key)
            _atomic_write_json(target, cfg)
        except Exception:
            pass

def load_state() -> dict:
    with _state_lock:
        if STATE_FILE.exists():
            try:
                with open(STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return {"last_seen_steps": {}}

def save_state(state: dict):
    with _state_lock:
        try:
            _atomic_write_json(STATE_FILE, state)
        except Exception:
            pass
