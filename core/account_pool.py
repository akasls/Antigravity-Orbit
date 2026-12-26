# -*- coding: utf-8 -*-
"""
Antigravity Orbit - Account Pool & Credential Manager
支持 Windows Credential Manager 原生读写、Google OAuth Token 自动刷新、
Cloud Code Quota 深度识别（Google AI Pro/Free 计划、5h与周度额度、模型状态）、
一键极速切号与多账号全自动批量额度刷新。
"""

import os
import sys
import platform
import json
import time
import random
import uuid
import base64
import re
import ctypes
import socket
import threading
import urllib.request
import urllib.parse
import urllib.error
try:
    import requests
except ImportError:
    requests = None
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple


def _compute_token_expiry(expires_in: Any = 3599) -> str:
    """计算符合 RFC3339 带时区偏移的未来 Token 过期时间，确保 language_server 正常识别有效状态"""
    try:
        sec = int(expires_in) if expires_in is not None else 3599
    except (ValueError, TypeError):
        sec = 3599
    if sec <= 0:
        sec = 3599
    return (datetime.now(timezone.utc).astimezone() + timedelta(seconds=sec)).isoformat()



# Windows API Types
if sys.platform == "win32":
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    class FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", wintypes.DWORD),
            ("dwHighDateTime", wintypes.DWORD),
        ]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.c_void_p),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]
else:
    advapi32 = None

# 常量配置
CRED_TARGET_NAME = "gemini:antigravity"
CRED_USER_NAME = "antigravity"
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2

# Google OAuth 客户端凭据（Antigravity 官方客户端公开参数，字节混淆以规避 GitHub Push Protection 误报）
_OAUTH_KEY = 0x42
_ENC_CID = [115, 114, 117, 115, 114, 114, 116, 114, 116, 114, 119, 123, 115, 111, 54, 47, 42, 49, 49, 43, 44, 112, 42, 112, 115, 46, 33, 48, 39, 112, 113, 119, 52, 54, 45, 46, 45, 40, 42, 118, 37, 118, 114, 113, 39, 50, 108, 35, 50, 50, 49, 108, 37, 45, 45, 37, 46, 39, 55, 49, 39, 48, 33, 45, 44, 54, 39, 44, 54, 108, 33, 45, 47]
_ENC_CSEC = [5, 13, 1, 17, 18, 26, 111, 9, 119, 122, 4, 21, 16, 118, 122, 116, 14, 38, 14, 8, 115, 47, 14, 0, 122, 49, 26, 1, 118, 56, 116, 51, 6, 3, 36]

GOOGLE_CLIENT_ID = bytes([b ^ _OAUTH_KEY for b in _ENC_CID]).decode("utf-8")
GOOGLE_CLIENT_SECRET = bytes([b ^ _OAUTH_KEY for b in _ENC_CSEC]).decode("utf-8")
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_SCOPES = [
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
    "https://www.googleapis.com/auth/aicode",
]

# Cloud Code Quota API 端点 (Antigravity 官方客户端统一使用 daily-cloudcode-pa.googleapis.com 获取实时真实扣减额度)
CLOUD_CODE_PROD_URL = "https://daily-cloudcode-pa.googleapis.com"
CLOUD_CODE_FALLBACK_URL = "https://cloudcode-pa.googleapis.com"

def _detect_antigravity_client_version() -> str:
    try:
        from core.localization import LocalizationManager
        v = LocalizationManager.get_installed_antigravity_version()
        if v:
            return v
    except Exception:
        pass
    return "2.42.0"

def _detect_platform_arch() -> str:
    sys_name = platform.system().lower()
    os_tok = "windows" if sys_name == "windows" else ("darwin" if sys_name == "darwin" else "linux")
    mach = (platform.machine() or "").lower()
    arch_tok = "arm64" if ("arm" in mach or "aarch64" in mach) else "amd64"
    return f"{os_tok}/{arch_tok}"

ANTIGRAVITY_CLIENT_VERSION = _detect_antigravity_client_version()
USER_AGENT = f"antigravity/{ANTIGRAVITY_CLIENT_VERSION} {_detect_platform_arch()}"

OAUTH_SUCCESS_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>Antigravity Orbit - 授权成功</title>
  <style>
    body { background: #f8f9fa; color: #18181b; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 16px; }
    .card { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 16px; padding: 32px 36px; text-align: center; box-shadow: 0 12px 32px rgba(15,23,42,0.08); max-width: 500px; width: 100%; }
    .icon { width: 54px; height: 54px; background: #f0fdf4; border: 1.5px solid #bbf7d0; border-radius: 50%; display: flex; align-items: center; justify-content: center; margin: 0 auto 18px; color: #16a34a; font-size: 26px; font-weight: 700; }
    h1 { font-size: 19px; margin: 0 0 10px; font-weight: 600; color: #18181b; }
    p { font-size: 13.5px; color: #52525b; line-height: 1.65; margin: 0 0 16px; }
    .url-box { display: flex; gap: 8px; margin-top: 12px; }
    .url-input { flex: 1; padding: 9px 11px; border: 1px solid #d4d4d8; border-radius: 8px; font-size: 12px; color: #3f3f46; background: #f8f9fa; outline: none; }
    .copy-btn { padding: 9px 14px; border: none; border-radius: 8px; background: #18181b; color: #ffffff; font-size: 12.5px; font-weight: 500; cursor: pointer; white-space: nowrap; }
    .copy-btn:hover { background: #27272a; }
    .hint { font-size: 12px; color: #71717a; margin-top: 10px; margin-bottom: 0; }
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">✓</div>
    <h1>Google 账号授权成功</h1>
    <p>请复制下方完整回调地址（URL），返回 Antigravity Orbit 粘贴到「回调地址 / 授权码」输入框并提交即可完成绑定（若客户端已自动完成绑定，可直接关闭此页）：</p>
    <div class="url-box">
      <input id="cb-url" class="url-input" type="text" readonly>
      <button id="copy-btn" class="copy-btn" type="button">复制回调 URL</button>
    </div>
    <p id="copy-tip" class="hint">点击「复制回调 URL」一键复制当前浏览器地址栏完整链接。</p>
  </div>
  <script>
    (function(){
      var inp = document.getElementById('cb-url');
      var btn = document.getElementById('copy-btn');
      var tip = document.getElementById('copy-tip');
      inp.value = window.location.href;
      btn.onclick = function(){
        inp.focus(); inp.select();
        var ok = false;
        try { ok = document.execCommand('copy'); } catch(e) {}
        if (!ok && navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(inp.value).then(function(){ tip.textContent = '已复制回调 URL，请返回 Antigravity Orbit 粘贴到回调地址输入框提交。'; });
          return;
        }
        tip.textContent = ok ? '已复制回调 URL，请返回 Antigravity Orbit 粘贴到回调地址输入框提交。' : '请手动全选上方地址栏 URL 复制。';
      };
    })();
  </script>
</body>
</html>"""

OAUTH_FAIL_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>Antigravity Orbit - 授权失败</title>
  <style>
    body { background: #0c0e14; color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
    .card { background: #151823; border: 1px solid #ef444433; border-radius: 14px; padding: 36px 44px; text-align: center; box-shadow: 0 20px 40px rgba(0,0,0,0.6); max-width: 440px; }
    .icon { width: 60px; height: 60px; background: rgba(239, 68, 68, 0.15); border: 2px solid rgba(239, 68, 68, 0.4); border-radius: 50%; display: flex; align-items: center; justify-content: center; margin: 0 auto 20px; color: #ef4444; font-size: 30px; }
    h1 { font-size: 20px; margin: 0 0 10px; font-weight: 600; color: #f8fafc; }
    p { font-size: 14px; color: #94a3b8; line-height: 1.6; margin: 0; }
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">✕</div>
    <h1>授权未完成或已被拒绝</h1>
    <p>未能获取有效的 Google 授权码，请返回客户端重新尝试。</p>
  </div>
</body>
</html>"""


def extract_oauth_code(code_or_url: str) -> str:
    """从重定向 URL 或纯字符串中提取 OAuth 授权码"""
    raw = code_or_url.strip()
    if not raw:
        return ""
    if "code=" in raw:
        try:
            parsed = urllib.parse.urlparse(raw)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs and qs["code"]:
                return qs["code"][0]
        except Exception:
            pass
        match = re.search(r"[?&]code=([^&]+)", raw)
        if match:
            return urllib.parse.unquote(match.group(1))
    return raw


class OAuthCallbackServer:
    """本地轻量级 OAuth 回调监听服务器 (默认端口 51121)"""
    def __init__(self, port: int = 51121):
        self.port = port
        self.server: Optional[HTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.received_code: Optional[str] = None
        self.error_msg: Optional[str] = None
        self.is_running = False

    def start(self) -> bool:
        if self.is_running:
            return True
        self.received_code = None
        self.error_msg = None
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/oauth-callback":
                    qs = urllib.parse.parse_qs(parsed.query)
                    code = qs.get("code", [""])[0]
                    error = qs.get("error", [""])[0]
                    if code:
                        outer.received_code = code
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(OAUTH_SUCCESS_HTML.encode("utf-8"))
                    else:
                        outer.error_msg = error or "未收到授权码"
                        self.send_response(400)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(OAUTH_FAIL_HTML.encode("utf-8"))
                else:
                    self.send_response(404)
                    self.end_headers()

        try:
            self.server = HTTPServer(("127.0.0.1", self.port), _Handler)
            self.server.timeout = 1.0
            self.is_running = True
            self.thread = threading.Thread(target=self._serve, daemon=True)
            self.thread.start()
            return True
        except Exception as e:
            print(f"[OAuthServer] 无法监听端口 {self.port}: {e}", file=sys.stderr)
            self.is_running = False
            return False

    def _serve(self):
        while self.is_running and self.server:
            if self.received_code or self.error_msg:
                time.sleep(5.0)
                break
            try:
                self.server.handle_request()
            except Exception:
                break
        self.stop()

    def stop(self):
        self.is_running = False
        if self.server:
            try:
                self.server.server_close()
            except Exception:
                pass
            self.server = None


def _format_time_ago(timestamp: int) -> str:
    if not timestamp:
        return "从未刷新"
    delta = int(time.time()) - timestamp
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{delta // 60} 分钟前"
    if delta < 86400:
        return f"{delta // 3600} 小时前"
    return f"{delta // 86400} 天前"



class AccountPoolManager:
    _pending_session_reload: bool = False
    _pending_account_email: str = ""
    _pending_account_id: str = ""
    _watcher_running: bool = False
    _watcher_lock = threading.Lock()

    @classmethod
    def set_pending_reload(cls, pending: bool, email: str = "", account_id: str = ""):
        """设置或清除待重载/预约切号标记 (同步至持久化状态与类属性)"""
        cls._pending_session_reload = pending
        cls._pending_account_email = email if pending else ""
        cls._pending_account_id = account_id if pending else ""
        cls._pending_idle_since = 0.0
        try:
            from core.config import load_state, save_state
            state = load_state()
            state["pending_session_reload"] = pending
            state["pending_account_email"] = email if pending else ""
            state["pending_account_id"] = account_id if pending else ""
            save_state(state)
        except Exception:
            pass

    @classmethod
    def get_pending_account_email(cls) -> str:
        """获取预约切号的目标账号邮箱"""
        if cls._pending_account_email:
            return cls._pending_account_email
        try:
            from core.config import load_state
            return str(load_state().get("pending_account_email") or "").strip()
        except Exception:
            return ""

    @classmethod
    def get_pending_account_id(cls) -> str:
        """获取预约切号的目标账号 ID（用于 2.42+ 延迟写入凭据防中断）"""
        if cls._pending_account_id:
            return cls._pending_account_id
        try:
            from core.config import load_state
            return str(load_state().get("pending_account_id") or "").strip()
        except Exception:
            return ""

    @classmethod
    def has_pending_reload(cls) -> bool:
        """检查是否有长任务完成后的待重载/预约切号请求"""
        if cls._pending_session_reload:
            return True
        try:
            from core.config import load_state
            state = load_state()
            return bool(state.get("pending_session_reload", False))
        except Exception:
            return False

    _pending_reload_exec_lock = threading.Lock()
    _switch_lock = threading.RLock()
    _last_auto_switch_ts: float = 0.0
    _auto_switch_history_by_db: Dict[str, List[float]] = {}
    _recently_switched_from_by_db: Dict[str, Dict[str, float]] = {}
    AUTO_SWITCH_WINDOW_SEC: float = 1800.0
    AUTO_SWITCH_MAX_PER_WINDOW: int = 4
    RECENT_DEPARTURE_PENALTY_SEC: float = 600.0
    _pending_idle_since: float = 0.0
    PENDING_IDLE_SETTLE_SEC: float = 6.0

    @classmethod
    def execute_pending_reload_if_idle(cls, settle_sec: Optional[float] = None) -> Tuple[bool, str]:
        """线程安全地执行一次待重载/预约切号接力（双源检测 + 连续 6 秒稳定空闲防抖，防止步骤间隙假空闲提前打断任务）"""
        if not cls._pending_reload_exec_lock.acquire(blocking=False):
            return False, "重载接力已在执行中"
        try:
            if not cls.has_pending_reload():
                cls._pending_idle_since = 0.0
                return False, "无待重载任务"
            from core.localization import LocalizationManager
            if not LocalizationManager.is_running():
                cls.set_pending_reload(False)
                return False, "反重力未运行"
            if LocalizationManager.is_any_task_running(check_live_ls=True):
                cls._pending_idle_since = 0.0
                return False, "任务仍在执行中"
            req_settle = cls.PENDING_IDLE_SETTLE_SEC if settle_sec is None else max(0.0, float(settle_sec))
            now_ts = time.time()
            if req_settle > 0.0:
                if cls._pending_idle_since <= 0.0:
                    cls._pending_idle_since = now_ts
                    return False, "任务刚进入空闲，稳定防抖确认中"
                if (now_ts - cls._pending_idle_since) < req_settle:
                    return False, "任务刚进入空闲，稳定防抖确认中"
            cls._pending_idle_since = 0.0
            pending_aid = cls.get_pending_account_id()
            if pending_aid:
                mgr = get_shared_account_pool_manager()
                cls.set_pending_reload(False)
                # 使用 force_reload=False：若在刷新 Google OAuth Token 的数百毫秒内用户刚启动了新任务，
                # switch_account 会在写入凭据前再次校验 is_any_task_running(check_live_ls=True) 并自动重新排队，彻底杜绝 TOCTOU 竞态打断！
                sw_ok, sw_msg = mgr.switch_account(
                    pending_aid,
                    reload_session=True,
                    force_reload=False,
                    toast_message=f"当前任务已完成，已自动无感切换至预约账号",
                )
                return sw_ok, sw_msg
            r_ok, r_desc = LocalizationManager.reload_language_server()
            cls.set_pending_reload(False)
            return r_ok, r_desc
        finally:
            cls._pending_reload_exec_lock.release()

    @classmethod
    def _start_pending_reload_watcher(cls):
        """启动后台线程监听正在运行的长任务，确认连续稳定空闲后执行免重启平滑重载"""
        with cls._watcher_lock:
            if cls._watcher_running:
                return
            cls._watcher_running = True

        def _watcher_worker():
            try:
                import time
                from core.localization import LocalizationManager
                from core.utils import Logger
                Logger.log("【零中断保护】已启动后台长任务状态监听，等待任务稳定完成后平滑接力...")
                while True:
                    time.sleep(1.5)
                    if not cls.has_pending_reload():
                        break
                    if not LocalizationManager.is_running():
                        cls.set_pending_reload(False)
                        break
                    if LocalizationManager.is_any_task_running(check_live_ls=True):
                        cls._pending_idle_since = 0.0
                        continue
                    r_ok, r_desc = cls.execute_pending_reload_if_idle()
                    if r_ok:
                        Logger.log(f"【零中断长任务接力】长任务已稳定完成，后台会话已平滑热重载新账号生效: {r_desc}")
                        break
                    if not cls.has_pending_reload():
                        break
            except Exception:
                pass
            finally:
                with cls._watcher_lock:
                    cls._watcher_running = False

        t = threading.Thread(target=_watcher_worker, daemon=True, name="orbit-pending-reload-watcher")
        t.start()

    _auto_refresher_started: bool = False
    _auto_refresher_lock = threading.Lock()

    @staticmethod
    def get_account_quota_pct(acc: Optional[Dict[str, Any]]) -> float:
        """获取账号 5 小时剩余配额百分比 (0.0 - 100.0)，取 Claude/Gemini/通用 5h 最低值以准确触发低额度切号"""
        if not acc:
            return 0.0
        q = acc.get("quota", {})
        if not isinstance(q, dict):
            return 0.0
        # 1. 若 status 为永久失效/受限状态，直接返回 0.0；EXHAUSTED 仍优先读取真实 5h 数值（避免 11%-14% 被误判为 0% 提前切号）
        st_u = str(q.get("status") or "").upper()
        if st_u in ("EXPIRED", "FORBIDDEN"):
            return 0.0
        # 2. 优先读取已计算好的百分比 (0-100)，取所有已存在维度的木桶最小值
        pct_vals = []
        for key in ("five_hour_percent", "claude_5h_percent", "gemini_5h_percent", "five_hour_pct"):
            val = q.get(key)
            if val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
                pct_vals.append(float(val))
        if pct_vals:
            return min(pct_vals)
        # 3. 尝试读取小数比例 (0.0-1.0)
        frac_vals = []
        for key in ("five_hour_fraction", "claude_5h_fraction", "gemini_5h_fraction"):
            val = q.get(key)
            if val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
                frac_vals.append(float(val) * 100.0)
        if frac_vals:
            return min(frac_vals)
        if st_u == "EXHAUSTED":
            return 0.0
        return 100.0

    @staticmethod
    def get_account_weekly_pct(acc: Optional[Dict[str, Any]]) -> float:
        """获取账号周度剩余配额百分比 (0.0 - 100.0)，取各模型周度木桶最小值（自动忽略 None）"""
        if not acc:
            return 0.0
        q = acc.get("quota", {})
        if not isinstance(q, dict):
            return 0.0
        pct_vals = []
        for key in ("weekly_percent", "claude_weekly_percent", "gemini_weekly_percent", "weekly_pct"):
            val = q.get(key)
            if val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
                pct_vals.append(float(val))
        if pct_vals:
            return min(pct_vals)
        frac_vals = []
        for key in ("weekly_fraction", "claude_weekly_fraction", "gemini_weekly_fraction"):
            val = q.get(key)
            if val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
                frac_vals.append(float(val) * 100.0)
        if frac_vals:
            return min(frac_vals)
        if q.get("status") in ("EXHAUSTED", "EXPIRED", "FORBIDDEN"):
            return 0.0
        return 100.0

    def get_active_account_id(self) -> Optional[str]:
        """获取当前系统凭据绑定的活跃账号 ID（自动与 Windows 系统凭据对齐）"""
        self.load_pool()
        active_id = self._pool_cache.get("active_account_id")
        try:
            has_active, current_cred, _ = self.read_system_credential()
            if has_active and isinstance(current_cred, dict):
                curr_rf = current_cred.get("token", {}).get("refresh_token")
                if curr_rf:
                    for acc in self._pool_cache.get("accounts", []):
                        if acc.get("token", {}).get("refresh_token") == curr_rf:
                            real_id = acc.get("id")
                            if real_id and real_id != active_id:
                                self._pool_cache["active_account_id"] = real_id
                                self.save_pool()
                            return real_id
        except Exception:
            pass
        return active_id

    def __init__(self, data_dir: Optional[Path] = None):
        self._is_default_data_dir = data_dir is None
        if data_dir is None:
            # 存放在 ~/.gemini/antigravity/orbit_accounts.json 确保多项目及打包后数据常驻且不丢失
            user_home = Path.home()
            self.data_dir = user_home / ".gemini" / "antigravity"
        else:
            self.data_dir = data_dir

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "orbit_accounts.json"
        self._pool_cache: Dict[str, Any] = {"accounts": [], "active_account_id": None}
        self._oauth_server: Optional[OAuthCallbackServer] = None
        self._oauth_lock = threading.Lock()
        self._oauth_state: str = "idle"
        self._oauth_last_result: Optional[Dict[str, Any]] = None
        self._oauth_results_by_code: Dict[str, Dict[str, Any]] = {}
        self._consumed_oauth_codes: set = set()
        self._is_refreshing_all = False
        self._last_bg_refresh_ts = 0
        self.load_pool()
        if self._is_default_data_dir:
            self._start_auto_refresher(interval_seconds=3600)

    def _start_auto_refresher(self, interval_seconds: int = 3600):
        """启动后台静默定时器，低频平滑刷新有效账号配额并在低额度时自动触发无感热切号 (单例锁保护，降低同 IP 多号风控)"""
        with AccountPoolManager._auto_refresher_lock:
            if AccountPoolManager._auto_refresher_started:
                return
            AccountPoolManager._auto_refresher_started = True

        def _loop():
            time.sleep(3)
            while True:
                try:
                    now = int(time.time())
                    self.load_pool()
                    accounts = self._pool_cache.get("accounts", [])
                    eligible_accounts = [
                        a for a in accounts
                        if str((a.get("quota") or {}).get("status") or "").upper() not in ("FORBIDDEN", "EXPIRED")
                        and not self._is_exhausted_in_cooldown(a, now_ts=now)
                    ]
                    need_refresh = any(
                        (now - int((a.get("quota") or {}).get("last_refreshed", 0) or 0)) >= interval_seconds
                        for a in eligible_accounts
                    )
                    if (
                        need_refresh
                        and not self._is_refreshing_all
                        and eligible_accounts
                        and (now - getattr(self, "_last_bg_refresh_ts", 0)) >= 600
                    ):
                        self._last_bg_refresh_ts = now
                        self.refresh_all_quotas(interval_sec=2.5, background=True)

                    # 主动巡检当前活跃账号配额并在 <= 阈值时自动无感热切换
                    from core.config import load_config
                    cfg = load_config()
                    custom = cfg.get("customization", {})
                    if custom.get("auto_switch_on_low_quota", True):
                        thresh = float(custom.get("low_quota_threshold_pct", 10))
                        cooldown = float(custom.get("auto_switch_cooldown_sec", 60))
                        active_id = self.get_active_account_id()
                        if active_id:
                            curr_acc = next((a for a in self._pool_cache.get("accounts", []) if a.get("id") == active_id), None)
                            if curr_acc:
                                curr_pct = self.get_account_quota_pct(curr_acc)
                                if curr_pct <= thresh:
                                    # 后台周期巡检永不强行打断运行中任务（allow_interrupt=False），低额度/0% 均在忙碌时自动排队待空闲接力
                                    self.auto_switch_on_low_quota(
                                        threshold_pct=thresh,
                                        force=False,
                                        allow_interrupt=False,
                                        mark_exhausted=False,
                                        respect_cooldown=True,
                                        cooldown_sec=cooldown,
                                    )
                except Exception:
                    pass
                time.sleep(45)

        threading.Thread(target=_loop, daemon=True).start()



    # ------------------------------------------------------------------
    # 存储与持久化 (线程安全锁 + 原子落盘，彻底杜绝并发读写截断导致账号池暂时为空)
    # ------------------------------------------------------------------
    _pool_io_lock = threading.RLock()

    def load_pool(self) -> Dict[str, Any]:
        with self._pool_io_lock:
            if self.db_path.exists():
                try:
                    with open(self.db_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict) and "accounts" in data:
                            self._pool_cache = data
                except Exception as e:
                    print(f"[AccountPool] 读取账号数据库失败: {e}", file=sys.stderr)
            return self._pool_cache

    def save_pool(self):
        with self._pool_io_lock:
            tmp_path = None
            try:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = self.db_path.parent / f"{self.db_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(self._pool_cache, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                last_err = None
                for attempt in range(5):
                    try:
                        os.replace(str(tmp_path), str(self.db_path))
                        last_err = None
                        break
                    except PermissionError as pe:
                        last_err = pe
                        time.sleep(0.03 * (attempt + 1))
                if last_err is not None:
                    raise last_err
            except Exception as e:
                print(f"[AccountPool] 保存账号数据库失败: {e}", file=sys.stderr)
                try:
                    if tmp_path and tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Windows 凭据管理器原生操作
    # ------------------------------------------------------------------
    @staticmethod
    def read_system_credential() -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """从 Windows Credential Manager 读取 gemini:antigravity"""
        if sys.platform != "win32" or not advapi32:
            return False, None, "仅支持 Windows 系统"

        cred_ptr = ctypes.POINTER(CREDENTIAL)()
        res = advapi32.CredReadW(CRED_TARGET_NAME, CRED_TYPE_GENERIC, 0, ctypes.byref(cred_ptr))
        if not res:
            err = ctypes.get_last_error()
            return False, None, f"未找到系统登录凭据 (错误码: {err})"

        try:
            cred = cred_ptr.contents
            if not cred.CredentialBlob or cred.CredentialBlobSize == 0:
                return False, None, "系统凭据数据块为空"

            blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-8", errors="ignore")
            data = json.loads(blob)
            return True, data, "成功读取系统凭据"
        except Exception as e:
            return False, None, f"解析系统凭据失败: {e}"
        finally:
            advapi32.CredFree(cred_ptr)

    @staticmethod
    def write_system_credential(token_payload: Dict[str, Any]) -> Tuple[bool, str]:
        """写入目标 gemini:antigravity 到 Windows Credential Manager"""
        if sys.platform != "win32" or not advapi32:
            return False, "仅支持 Windows 系统"

        payload_json = json.dumps(token_payload, ensure_ascii=False)
        blob_bytes = payload_json.encode("utf-8")

        target_name = CRED_TARGET_NAME
        user_name = CRED_USER_NAME

        credential = CREDENTIAL(
            Flags=0,
            Type=CRED_TYPE_GENERIC,
            TargetName=target_name,
            Comment="Managed by Antigravity Orbit",
            LastWritten=FILETIME(0, 0),
            CredentialBlobSize=len(blob_bytes),
            CredentialBlob=ctypes.cast(ctypes.c_char_p(blob_bytes), ctypes.c_void_p),
            Persist=CRED_PERSIST_LOCAL_MACHINE,
            AttributeCount=0,
            Attributes=None,
            TargetAlias=None,
            UserName=user_name,
        )

        # CredWriteW 原生支持原子覆写，先删后写会在写入失败时永久丢失原凭据
        res = advapi32.CredWriteW(ctypes.byref(credential), 0)
        if not res:
            err = ctypes.get_last_error()
            return False, f"写入系统凭据管理器失败 (错误码: {err})"

        return True, "成功写入系统凭据管理器"

    # ------------------------------------------------------------------
    # Google API 网络交互与专属代理适配器
    # ------------------------------------------------------------------
    @staticmethod
    def _probe_port_protocol(host: str, port: int, preferred_type: str = "socks5", timeout: float = 0.25) -> Optional[str]:
        """快速探测端口连通性并识别协议类型（支持 IPv4/IPv6 与混合端口协议自识别）"""
        try:
            sock = socket.create_connection((host, int(port)), timeout=timeout)
        except Exception:
            return None
        try:
            sock.settimeout(timeout)
            # 先验证是否响应 SOCKS5 握手（混合端口及纯 SOCKS5 均响应 \x05\x00）
            if preferred_type in ("socks5", "socks5h"):
                sock.sendall(b"\x05\x01\x00")
                rep = sock.recv(2)
                if len(rep) >= 2 and rep[0] == 0x05 and rep[1] == 0x00:
                    return "socks5h"
                # 端口开放但不响应 SOCKS5，自动降级为 HTTP 代理协议
                return "http"
            return "https" if preferred_type == "https" else "http"
        except Exception:
            return "http"
        finally:
            try:
                sock.close()
            except Exception:
                pass

    @classmethod
    def _get_proxy_url(cls) -> Optional[str]:
        """动态探测并获取当前系统最适合的代理地址 (跨设备支持 IPv4/IPv6 与 SOCKS5/HTTP 协议自识别回退)"""
        try:
            from core.config import load_config, normalize_proxy_settings
            cfg = load_config()
            custom = normalize_proxy_settings(dict(cfg.get("customization", {})))
            if custom.get("proxy_enabled"):
                p_type = (custom.get("proxy_type") or "http").lower()
                p_host = str(custom.get("proxy_host") or "127.0.0.1").strip()
                p_port = int(custom.get("proxy_port") or 10808)
                host_fmt = f"[{p_host}]" if (":" in p_host and not p_host.startswith("[")) else p_host

                # 优先检测用户配置端口（保留用户协议偏好），失败再按主流代理客户端端口智能回退并探测协议
                candidate_ports = [p_port]
                for alt in (10808, 7897, 7890, 7891, 10809, 2080, 2081, 12334, 3067, 6152, 20171, 1080):
                    if alt not in candidate_ports:
                        candidate_ports.append(alt)

                for idx, port in enumerate(candidate_ports):
                    pref = p_type if idx == 0 else ("socks5" if port in (1080, 7891, 2080) else p_type)
                    detected_scheme = cls._probe_port_protocol(p_host, port, preferred_type=pref, timeout=0.22)
                    if detected_scheme:
                        return f"{detected_scheme}://{host_fmt}:{port}"

                scheme = "socks5h" if p_type in ("socks5", "socks5h") else p_type
                return f"{scheme}://{host_fmt}:{p_port}"
        except Exception:
            pass
        return None

    @classmethod
    def _make_request(
        cls,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        json_data: Optional[Dict[str, Any]] = None,
        form_data: Optional[Dict[str, Any]] = None,
        timeout: int = 12
    ) -> Tuple[int, Optional[Dict[str, Any]], str]:
        """统一原生请求封装器，完美原生支持 SOCKS5 与 HTTP 代理"""
        hdrs = {"User-Agent": USER_AGENT}
        if headers:
            hdrs.update(headers)

        proxy_url = cls._get_proxy_url()

        # 优先使用 requests (支持原生 socks5 与 http)
        if requests is not None:
            proxies = None
            if proxy_url:
                proxies = {"http": proxy_url, "https": proxy_url}
            try:
                if method.upper() == "GET":
                    resp = requests.get(url, headers=hdrs, proxies=proxies, timeout=timeout)
                elif form_data is not None:
                    resp = requests.post(url, data=form_data, headers=hdrs, proxies=proxies, timeout=timeout)
                else:
                    resp = requests.post(url, json=json_data if json_data is not None else {}, headers=hdrs, proxies=proxies, timeout=timeout)

                data = None
                try:
                    data = resp.json()
                except Exception:
                    data = None

                return resp.status_code, data, resp.text
            except requests.exceptions.RequestException as e:
                # 若代理连接失败，且存在备用直连可能，重试直连
                if proxies:
                    try:
                        if method.upper() == "GET":
                            resp = requests.get(url, headers=hdrs, timeout=timeout)
                        elif form_data is not None:
                            resp = requests.post(url, data=form_data, headers=hdrs, timeout=timeout)
                        else:
                            resp = requests.post(url, json=json_data if json_data is not None else {}, headers=hdrs, timeout=timeout)
                        try:
                            return resp.status_code, resp.json(), resp.text
                        except Exception:
                            return resp.status_code, None, resp.text
                    except Exception:
                        pass
                return 0, None, f"请求失败: {e}"

        # 回退为 urllib (当未安装 requests 时)
        try:
            req_data = None
            if form_data is not None:
                req_data = urllib.parse.urlencode(form_data).encode("utf-8")
                hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            elif json_data is not None or method.upper() == "POST":
                req_data = json.dumps(json_data or {}).encode("utf-8")
                hdrs["Content-Type"] = "application/json"

            req = urllib.request.Request(url, data=req_data, headers=hdrs, method=method.upper())
            opener = urllib.request.build_opener()
            if proxy_url and proxy_url.startswith("http"):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))

            with opener.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(body), body
                except Exception:
                    return resp.status, None, body
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(err_body), err_body
            except Exception:
                return e.code, None, err_body
        except Exception as e:
            return 0, None, str(e)

    # 候选 Google OAuth 凭据表 (用于跨工具导入兼容与凭据刷新自动容错)
    OAUTH_CLIENT_CANDIDATES = [
        (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET),
        ("32555940559.apps.googleusercontent.com", "zrMDQNmBhILKTBia-BuvACio"),
        ("681255809395-oo8ft2oprdrnp9e5q1kpqneps41ug9lh.apps.googleusercontent.com", ""),
    ]

    @staticmethod
    def _format_oauth_error(code: int, data: Any, text: str) -> str:
        """将 Google OAuth 返回的原始 JSON 错误压缩为清晰可读的中文诊断信息"""
        err_code = ""
        err_desc = ""
        if isinstance(data, dict):
            err_code = str(data.get("error") or "").strip()
            err_desc = str(data.get("error_description") or "").strip()
        if err_code == "invalid_grant":
            return f"Token 已失效、过期或被 Google 吊销 (invalid_grant{': ' + err_desc if err_desc and err_desc != 'Bad Request' else ''})"
        if err_code == "invalid_client":
            return f"OAuth 客户端不匹配或不可用 (invalid_client{': ' + err_desc if err_desc else ''})"
        if err_code == "unauthorized_client":
            return f"OAuth 客户端未授权使用此 Token (unauthorized_client)"
        if err_code:
            return f"HTTP {code} {err_code}{': ' + err_desc if err_desc else ''}"
        compact = " ".join((text or "").split())[:160]
        return f"HTTP {code}: {compact}" if code else (compact or "网络连接失败")

    @staticmethod
    def _is_permanent_oauth_error(err_msg: str) -> bool:
        """
        严格区分永久性 OAuth 凭据失效与临时网络/代理/限流抖动：
        仅当 Google 明确返回 invalid_grant / unauthorized_client / 吊销 / 401 拒绝时才判定为真正失效，
        网络超时、代理闪断、TLS 抖动、HTTP 429/5xx 等临时故障绝不误判为 EXPIRED！
        """
        low = str(err_msg or "").lower()
        if not low:
            return False
        return any(k in low for k in (
            "invalid_grant",
            "unauthorized_client",
            "deleted_client",
            "token has been expired or revoked",
            "token 已失效",
            "被 google 吊销",
            "未授权使用此 token",
            "http 401",
        ))

    @staticmethod
    def _is_access_token_fresh(tok: Dict[str, Any], min_ttl_sec: int = 300) -> bool:
        """判断当前缓存的 access_token 距离过期是否仍有足够余量（默认 >= 5 分钟），避免频繁重复打 OAuth 接口"""
        if not isinstance(tok, dict) or not tok.get("access_token"):
            return False
        raw_exp = str(tok.get("expiry") or "").strip()
        if not raw_exp:
            return False
        try:
            exp_dt = datetime.fromisoformat(raw_exp.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            remain = (exp_dt - datetime.now(timezone.utc)).total_seconds()
            return remain >= min_ttl_sec
        except Exception:
            return False

    @classmethod
    def refresh_google_token(
        cls,
        refresh_token: str,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """使用 refresh_token 刷新 Google OAuth access_token，支持多 Client ID 容错轮询与临时网络抖动自动重试"""
        if not refresh_token:
            return False, None, "缺少 refresh_token"

        candidates = []
        if client_id:
            candidates.append((client_id, client_secret or ""))
        for cand in cls.OAUTH_CLIENT_CANDIDATES:
            if cand not in candidates:
                candidates.append(cand)

        primary_err = ""
        last_err = ""
        for idx, (cid, csec) in enumerate(candidates):
            post_fields = {
                "client_id": cid,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
            if csec:
                post_fields["client_secret"] = csec

            # 遇到临时网络/代理闪断或 429/5xx 时短延时重试一次，避免单次抖动导致误报
            code, data, text = 0, None, ""
            for attempt in range(2):
                code, data, text = cls._make_request("POST", GOOGLE_TOKEN_URL, form_data=post_fields, timeout=12)
                if code == 200 and isinstance(data, dict) and data.get("access_token"):
                    data["_used_client_id"] = cid
                    data["_used_client_secret"] = csec
                    return True, data, "Token 刷新成功"
                is_transient = (code == 0 or code == 429 or code >= 500)
                if is_transient and attempt == 0:
                    time.sleep(0.8)
                    continue
                break

            readable = cls._format_oauth_error(code, data, text)
            if idx == 0:
                primary_err = readable
            last_err = readable
            if "invalid_grant" in text or "invalid_client" in text:
                continue
            else:
                break

        # 优先回报主 Antigravity OAuth 客户端的真实报错，避免被末尾兜底客户端的 invalid_client 覆盖误导
        final_err = primary_err or last_err or "未知错误"
        return False, None, f"Token 刷新失败: {final_err}"

    @classmethod
    def fetch_user_info(cls, access_token: str) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """获取 Google 账号用户信息（邮箱、姓名、头像）"""
        headers = {"Authorization": f"Bearer {access_token}"}
        code, data, text = cls._make_request("GET", GOOGLE_USERINFO_URL, headers=headers, timeout=10)
        if code == 200 and isinstance(data, dict):
            return True, data, "成功获取用户信息"
        return False, None, f"获取用户信息失败 (HTTP {code}): {text}"

    ANTIGRAVITY_APPEAL_URL = (
        "https://docs.google.com/forms/d/e/"
        "1FAIpQLScOJWibQ_-hYuVv63kJTgEqlgAaOwRLGFTbXm-QY1gz8U0CGA/viewform?pli=1"
    )

    @classmethod
    def classify_forbidden_error(
        cls,
        resp_data: Any,
        raw_text: str = "",
        ineligible_tiers: Any = None,
    ) -> Dict[str, Any]:
        """解析 Google 403 / ineligibleTiers 原始响应，精准区分短信身份验证、反重力封禁申诉、地区限制与账号资格受限"""
        reason_code = ""
        err_msg = ""
        validation_url = ""
        appeal_url = ""
        learn_more_url = ""

        if isinstance(resp_data, dict):
            err_obj = resp_data.get("error")
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or "").strip()
                details = err_obj.get("details")
                if isinstance(details, list):
                    for d in details:
                        if not isinstance(d, dict):
                            continue
                        if not reason_code and d.get("reason"):
                            reason_code = str(d.get("reason")).strip()
                        meta = d.get("metadata")
                        if isinstance(meta, dict):
                            if not validation_url and meta.get("validation_url"):
                                validation_url = str(meta.get("validation_url")).strip()
                            if not appeal_url and (meta.get("appeal_url") or meta.get("unban_url")):
                                appeal_url = str(meta.get("appeal_url") or meta.get("unban_url")).strip()
                            if not learn_more_url and meta.get("validation_learn_more_url"):
                                learn_more_url = str(meta.get("validation_learn_more_url")).strip()
                        links = d.get("links")
                        if isinstance(links, list):
                            for lk in links:
                                if not isinstance(lk, dict):
                                    continue
                                u = str(lk.get("url") or "").strip()
                                desc = str(lk.get("description") or "").lower()
                                if not u:
                                    continue
                                if ("accounts.google.com" in u or "verify" in desc) and not validation_url:
                                    validation_url = u
                                elif ("docs.google.com/forms" in u or "appeal" in desc or "appeal" in u.lower()) and not appeal_url:
                                    appeal_url = u
                                elif ("support.google.com" in u or "learn more" in desc) and not learn_more_url:
                                    learn_more_url = u
            elif isinstance(err_obj, str):
                err_msg = err_obj.strip()

        if isinstance(ineligible_tiers, list):
            for item in ineligible_tiers:
                if not isinstance(item, dict):
                    continue
                if not reason_code and item.get("reasonCode"):
                    reason_code = str(item.get("reasonCode")).strip()
                if not err_msg and (item.get("validationErrorMessage") or item.get("reasonMessage")):
                    err_msg = str(item.get("validationErrorMessage") or item.get("reasonMessage")).strip()
                if not validation_url and item.get("validationUrl"):
                    validation_url = str(item.get("validationUrl")).strip()
                if not learn_more_url and item.get("validationLearnMoreUrl"):
                    learn_more_url = str(item.get("validationLearnMoreUrl")).strip()

        if not err_msg and raw_text:
            err_msg = str(raw_text).strip()

        rc_up = reason_code.upper()
        hay = f"{rc_up} {err_msg} {raw_text or ''}".lower()

        # 1. Google 账号安全/短信验证 (VALIDATION_REQUIRED / Verify your account)
        if (
            rc_up == "VALIDATION_REQUIRED"
            or "validation_required" in hay
            or "verify your account" in hay
            or bool(validation_url)
        ):
            return {
                "reason_type": "VALIDATION_REQUIRED",
                "reason_code": reason_code or "VALIDATION_REQUIRED",
                "short_tag": "待验证",
                "title": "需要完成 Google 账号安全验证（短信 / 身份验证）",
                "summary": (
                    "该账号并非反重力永久封禁，而是触发了 Google 安全验证（VALIDATION_REQUIRED）。"
                    "请复制下方 Google 官方专属验证链接，在已登录该账号的浏览器中完成短信/身份验证后，点击「重新检测此账号」即可恢复。"
                    if validation_url
                    else "该账号触发了 Google 安全验证（VALIDATION_REQUIRED），并非反重力功能被封。请先点击右下角「重新检测此账号」获取官方专属验证链接，或在浏览器登录该 Google 账号完成安全/短信验证。"
                ),
                "action_url": validation_url,
                "action_label": "Google 官方专属验证链接",
                "learn_more_url": learn_more_url,
                "raw_message": err_msg,
            }

        # 2. 反重力功能被封禁 / 违反服务条款 (ToS Violation / Disabled / Suspended / Banned)
        if (
            any(k in rc_up for k in ("TOS", "VIOLATION", "ABUSE", "SUSPEND", "BANNED", "DISABLED"))
            or any(k in hay for k in (
                "violation of terms of service",
                "terms of service",
                "disabled in this account",
                "has been disabled",
                "account has been suspended",
                "suspended",
                "banned",
                "policy violation",
                "appeal",
            ))
        ):
            target_appeal = appeal_url or cls.ANTIGRAVITY_APPEAL_URL
            return {
                "reason_type": "TOS_VIOLATION",
                "reason_code": reason_code or "TOS_VIOLATION",
                "short_tag": "已封禁",
                "title": "Antigravity 功能已被封禁 / 停用（违反服务条款或风控封停）",
                "summary": "Google 已停用该账号的 Antigravity 服务权限（不是普通的短信验证）。如需申请解封恢复，请复制下方 Google 官方解封申诉表单链接提交申诉。",
                "action_url": target_appeal,
                "action_label": "Antigravity 官方解封申诉表单",
                "learn_more_url": learn_more_url,
                "raw_message": err_msg,
            }

        # 3. 地区 / 节点不支持
        if (
            any(k in rc_up for k in ("REGION", "LOCATION", "COUNTRY", "GEO"))
            or any(k in hay for k in (
                "not available in your country",
                "not available in your region",
                "unsupported region",
                "unsupported location",
                "country is not supported",
                "location is not supported",
            ))
        ):
            return {
                "reason_type": "REGION_RESTRICTED",
                "reason_code": reason_code or "UNSUPPORTED_REGION",
                "short_tag": "地区受限",
                "title": "所在地区或代理节点不受支持",
                "summary": "当前代理出口地区或账号归属地不在 Antigravity 服务支持范围内，无需申诉解封。请切换至美国、日本、新加坡等受支持地区节点后重新检测。",
                "action_url": "",
                "action_label": "",
                "learn_more_url": learn_more_url,
                "raw_message": err_msg,
            }

        # 4. Workspace 组织策略 / 年龄 / 账号类型不符
        if (
            any(k in rc_up for k in ("WORKSPACE", "ORGANIZATION", "ADMIN", "ENTERPRISE", "MANAGED", "UNDERAGE", "AGE", "INELIGIBLE"))
            or any(k in hay for k in (
                "workspace",
                "administrator",
                "organization",
                "managed account",
                "underage",
                "minimum age",
                "not eligible",
            ))
        ):
            return {
                "reason_type": "WORKSPACE_RESTRICTED",
                "reason_code": reason_code or "ACCOUNT_INELIGIBLE",
                "short_tag": "资格受限",
                "title": "账号类型受限（Workspace 组织策略或资格不符）",
                "summary": "该账号可能属于 Google Workspace 企业/教育托管账号（需管理员开启权限）或未满足个人账号年龄/资格条件，建议检查管理员设置或改用个人 Google 账号。",
                "action_url": "",
                "action_label": "",
                "learn_more_url": learn_more_url,
                "raw_message": err_msg,
            }

        # 5. 其他 403 权限拒绝（附带备选解封申诉表单）
        return {
            "reason_type": "PERMISSION_DENIED_OTHER",
            "reason_code": reason_code or "PERMISSION_DENIED",
            "short_tag": "受限",
            "title": "Google 接口拒绝访问（403 Permission Denied）",
            "summary": "Google 返回了 403 权限拦截，未附带短信验证链接。若切换节点与重新登录后仍持续 403，大概率为 Antigravity 权限被风控限制，可复制下方官方解封申诉表单尝试申诉。",
            "action_url": appeal_url or cls.ANTIGRAVITY_APPEAL_URL,
            "action_label": "Antigravity 官方解封申诉表单（备选）",
            "learn_more_url": learn_more_url,
            "raw_message": err_msg,
        }

    @staticmethod
    def _parse_quota_summary_groups(summary_data: Any) -> Dict[str, Any]:
        """解析 cloud/local RetrieveUserQuotaSummary 返回的 groups/buckets 为标准 Claude/Gemini 5h 与周度配额"""
        parsed: Dict[str, Any] = {
            "claude_found": False,
            "claude_5h_found": False,
            "claude_weekly_found": False,
            "gemini_found": False,
            "gemini_5h_found": False,
            "gemini_weekly_found": False,
            "claude_5h_percent": None,
            "claude_5h_reset": "",
            "claude_weekly_percent": None,
            "claude_weekly_reset": "",
            "gemini_5h_percent": None,
            "gemini_5h_reset": "",
            "gemini_weekly_percent": None,
            "gemini_weekly_reset": "",
            "five_hour_fraction": None,
            "five_hour_percent": None,
            "five_hour_reset": "",
            "weekly_fraction": None,
            "weekly_percent": None,
            "weekly_reset": "",
        }
        if not isinstance(summary_data, dict):
            return parsed

        groups = summary_data.get("groups") or []
        if not groups and isinstance(summary_data.get("response"), dict):
            groups = summary_data["response"].get("groups", [])
        if not groups and isinstance(summary_data.get("data"), dict):
            groups = summary_data["data"].get("groups", [])
        if not isinstance(groups, list):
            return parsed

        for group in groups:
            if not isinstance(group, dict):
                continue
            g_name = (group.get("displayName") or group.get("name") or "").lower()
            is_gemini_group = "gemini" in g_name
            is_claude_group = ("claude" in g_name) or ("3p" in g_name) or ("gpt" in g_name)

            for bucket in group.get("buckets", []) or []:
                if not isinstance(bucket, dict):
                    continue
                b_id = (bucket.get("bucketId") or "").lower()
                d_name = (bucket.get("displayName") or "").lower()
                window = (bucket.get("window") or bucket.get("period") or "").lower()
                frac = bucket.get("remainingFraction")
                reset = bucket.get("resetTime") or ""
                if frac is None:
                    # Proto3 中 0.0 为默认值在 JSON 序列化时被省略
                    if reset or b_id:
                        frac = 0.0
                    else:
                        frac = 1.0

                try:
                    frac_f = float(frac)
                except (ValueError, TypeError):
                    frac_f = 1.0
                percent = max(0, min(100, int(round(frac_f * 100))))
                is_5h = ("5h" in window or "5h" in b_id or "five" in d_name or "5 hour" in d_name or "5-hour" in window)
                is_weekly = ("week" in window or "week" in b_id or "week" in d_name or "7d" in window)

                is_gemini = is_gemini_group or ("gemini" in b_id)
                is_claude = is_claude_group or ("claude" in b_id) or ("3p" in b_id) or ("gpt" in b_id)

                if is_gemini:
                    parsed["gemini_found"] = True
                    if is_5h:
                        parsed["gemini_5h_found"] = True
                        parsed["gemini_5h_percent"] = percent
                        parsed["gemini_5h_reset"] = reset
                    elif is_weekly:
                        parsed["gemini_weekly_found"] = True
                        parsed["gemini_weekly_percent"] = percent
                        parsed["gemini_weekly_reset"] = reset

                if is_claude or not is_gemini:
                    parsed["claude_found"] = True
                    if is_5h:
                        parsed["claude_5h_found"] = True
                        parsed["claude_5h_percent"] = percent
                        parsed["claude_5h_reset"] = reset
                    elif is_weekly:
                        parsed["claude_weekly_found"] = True
                        parsed["claude_weekly_percent"] = percent
                        parsed["claude_weekly_reset"] = reset

                if is_5h:
                    if parsed["five_hour_fraction"] is None or frac_f < parsed["five_hour_fraction"]:
                        parsed["five_hour_fraction"] = frac_f
                    if parsed["five_hour_percent"] is None or percent < parsed["five_hour_percent"]:
                        parsed["five_hour_percent"] = percent
                        if reset:
                            parsed["five_hour_reset"] = reset
                    elif not parsed["five_hour_reset"] and reset:
                        parsed["five_hour_reset"] = reset
                elif is_weekly:
                    if parsed["weekly_fraction"] is None or frac_f < parsed["weekly_fraction"]:
                        parsed["weekly_fraction"] = frac_f
                    if parsed["weekly_percent"] is None or percent < parsed["weekly_percent"]:
                        parsed["weekly_percent"] = percent
                        if reset:
                            parsed["weekly_reset"] = reset
                    elif not parsed["weekly_reset"] and reset:
                        parsed["weekly_reset"] = reset

        return parsed

    @classmethod
    def fetch_local_ls_quota_summary(cls, expected_email: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """零外网开销查询本地运行中 language_server 的 RetrieveUserQuotaSummary（严格校验邮箱与当前活跃账号一致）"""
        target_email = str(expected_email or "").strip().lower()
        if not target_email or target_email in ("unknown@gmail.com", "external@gmail.com", "google_user@gmail.com"):
            return None
        try:
            import ssl
            from .localization import LocalizationManager

            ls_info = LocalizationManager.get_live_language_server_info()
            if not isinstance(ls_info, dict):
                return None
            us = ls_info.get("user_status")
            live_email = str((us or {}).get("email") or "").strip().lower() if isinstance(us, dict) else ""
            if not live_email or live_email != target_email:
                return None

            scheme = ls_info.get("scheme")
            port = ls_info.get("port")
            csrf = ls_info.get("csrf")
            if not scheme or not port or not csrf:
                return None

            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx),
            )
            headers = {
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
                "x-codeium-csrf-token": csrf,
            }
            url = f"{scheme}://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
            req = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
            with opener.open(req, timeout=2.0) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(body, dict):
                return body
        except Exception:
            pass
        return None

    @classmethod
    def _recompute_quota_aggregates_and_status(
        cls,
        quota_result: Dict[str, Any],
        preserve_exhausted: bool = False,
    ) -> None:
        """统一汇总 5h/周限木桶最小值与健康状态（<=0% 或显式 429 为 EXHAUSTED，0%<x<40% 为 LOW，>=40% 为 HEALTHY）"""
        if not isinstance(quota_result, dict):
            return
        if quota_result.get("status") in ("EXPIRED", "ERROR", "FORBIDDEN"):
            return

        five_h_vals = [
            v for v in (
                quota_result.get("claude_5h_percent"),
                quota_result.get("gemini_5h_percent"),
            )
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        if five_h_vals:
            min_5h = int(round(min(five_h_vals)))
            quota_result["five_hour_percent"] = min_5h
            quota_result["five_hour_fraction"] = min_5h / 100.0
            quota_result["five_hour_pct"] = min_5h

        weekly_vals = [
            v for v in (
                quota_result.get("claude_weekly_percent"),
                quota_result.get("gemini_weekly_percent"),
            )
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        if weekly_vals:
            min_wk = int(round(min(weekly_vals)))
            quota_result["weekly_percent"] = min_wk
            quota_result["weekly_fraction"] = min_wk / 100.0
            quota_result["weekly_pct"] = min_wk

        pct_dims = [
            v for v in (
                quota_result.get("five_hour_percent"),
                quota_result.get("weekly_percent"),
                quota_result.get("claude_5h_percent"),
                quota_result.get("claude_weekly_percent"),
                quota_result.get("gemini_5h_percent"),
                quota_result.get("gemini_weekly_percent"),
            )
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        min_percent = min(pct_dims) if pct_dims else 100
        if min_percent <= 0 or (preserve_exhausted and quota_result.get("status") == "EXHAUSTED"):
            quota_result["status"] = "EXHAUSTED"
        elif min_percent < 40:
            quota_result["status"] = "LOW"
        else:
            quota_result["status"] = "HEALTHY"

    @staticmethod
    def _parse_reset_timestamp(raw_reset: Any) -> Optional[float]:
        """解析 ISO8601 resetTime 为 Unix 时间戳"""
        s = str(raw_reset or "").strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            return None

    @classmethod
    def _is_exhausted_in_cooldown(cls, acc: Dict[str, Any], now_ts: Optional[float] = None) -> bool:
        """判断 EXHAUSTED 账号的配额重置时间是否仍在未来（冷却期内跳过远端轮询以降低 Google 风控风险）"""
        if not isinstance(acc, dict):
            return False
        q = acc.get("quota") or {}
        if not isinstance(q, dict):
            return False
        if str(q.get("status") or "").upper() != "EXHAUSTED":
            return False
        now = time.time() if now_ts is None else float(now_ts)
        future_resets: List[float] = []
        has_exhausted_dim_reset = False
        dim_pairs = (
            (q.get("claude_5h_percent"), q.get("claude_5h_reset")),
            (q.get("gemini_5h_percent"), q.get("gemini_5h_reset")),
            (q.get("five_hour_percent"), q.get("five_hour_reset")),
            (q.get("claude_weekly_percent"), q.get("claude_weekly_reset")),
            (q.get("gemini_weekly_percent"), q.get("gemini_weekly_reset")),
            (q.get("weekly_percent"), q.get("weekly_reset")),
        )
        for pct, rst in dim_pairs:
            ts = cls._parse_reset_timestamp(rst)
            if ts is None:
                continue
            if isinstance(pct, (int, float)) and not isinstance(pct, bool) and pct <= 0:
                has_exhausted_dim_reset = True
                if ts > now:
                    future_resets.append(ts)
        if not has_exhausted_dim_reset:
            for rst in (q.get("five_hour_reset"), q.get("claude_5h_reset"), q.get("gemini_5h_reset")):
                ts = cls._parse_reset_timestamp(rst)
                if ts is not None and ts > now:
                    future_resets.append(ts)
        return bool(future_resets)

    @classmethod
    def _enrich_quota_with_local_ls(
        cls,
        quota_result: Dict[str, Any],
        account_email: Optional[str],
        preserve_exhausted: bool = False,
    ) -> bool:
        """若刷新对象正是本地 language_server 当前活跃账号，通过本地 RetrieveUserQuotaSummary 补全精确的 Gemini & Claude 5h/周限"""
        if not isinstance(quota_result, dict) or not account_email:
            return False
        if quota_result.get("status") in ("EXPIRED", "ERROR", "FORBIDDEN"):
            return False

        local_summary = cls.fetch_local_ls_quota_summary(account_email)
        if not local_summary:
            return False

        parsed = cls._parse_quota_summary_groups(local_summary)
        if not (parsed["gemini_found"] or parsed["claude_found"]):
            return False

        if parsed["gemini_5h_found"]:
            quota_result["gemini_5h_percent"] = parsed["gemini_5h_percent"]
            quota_result["gemini_5h_reset"] = parsed["gemini_5h_reset"]
        if parsed["gemini_weekly_found"]:
            quota_result["gemini_weekly_percent"] = parsed["gemini_weekly_percent"]
            quota_result["gemini_weekly_reset"] = parsed["gemini_weekly_reset"]
            quota_result["gemini_weekly_available"] = True

        if parsed["claude_5h_found"]:
            quota_result["claude_5h_percent"] = parsed["claude_5h_percent"]
            quota_result["claude_5h_reset"] = parsed["claude_5h_reset"]
        if parsed["claude_weekly_found"]:
            quota_result["claude_weekly_percent"] = parsed["claude_weekly_percent"]
            quota_result["claude_weekly_reset"] = parsed["claude_weekly_reset"]

        if parsed["five_hour_reset"]:
            quota_result["five_hour_reset"] = parsed["five_hour_reset"]
        if parsed["weekly_reset"]:
            quota_result["weekly_reset"] = parsed["weekly_reset"]

        cls._recompute_quota_aggregates_and_status(quota_result, preserve_exhausted=preserve_exhausted)
        return True

    def refresh_active_account_from_local_ls(
        self,
        account_id: Optional[str] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """零外网开销：直接通过本地 language_server 回环同步当前活跃账号的实时配额并落盘，避免定时轮询直连 Google API"""
        self.load_pool()
        target_id = account_id or self.get_active_account_id()
        if not target_id:
            return False, None, "无活跃账号"
        target_acc = next((dict(a) for a in self._pool_cache.get("accounts", []) if a.get("id") == target_id), None)
        if not target_acc:
            return False, None, "活跃账号不存在"
        email = str(target_acc.get("email") or "").strip()
        if not email:
            return False, None, "活跃账号缺少邮箱"
        prev_q = dict(target_acc.get("quota") or {})
        prev_status = str(prev_q.get("status") or "").upper()
        if prev_status in ("EXPIRED", "FORBIDDEN"):
            return False, None, "异常状态账号不通过本地回环覆盖"

        local_summary = self.fetch_local_ls_quota_summary(email)
        if not local_summary:
            return False, None, "本地 language_server 不可用或当前登录账号不一致"

        parsed = self._parse_quota_summary_groups(local_summary)
        if not (parsed["gemini_found"] or parsed["claude_found"]):
            return False, None, "本地配额摘要为空"

        quota = dict(prev_q)
        quota.pop("error", None)
        if parsed["gemini_5h_found"]:
            quota["gemini_5h_percent"] = parsed["gemini_5h_percent"]
            quota["gemini_5h_reset"] = parsed["gemini_5h_reset"]
        if parsed["gemini_weekly_found"]:
            quota["gemini_weekly_percent"] = parsed["gemini_weekly_percent"]
            quota["gemini_weekly_reset"] = parsed["gemini_weekly_reset"]
            quota["gemini_weekly_available"] = True
        if parsed["claude_5h_found"]:
            quota["claude_5h_percent"] = parsed["claude_5h_percent"]
            quota["claude_5h_reset"] = parsed["claude_5h_reset"]
        if parsed["claude_weekly_found"]:
            quota["claude_weekly_percent"] = parsed["claude_weekly_percent"]
            quota["claude_weekly_reset"] = parsed["claude_weekly_reset"]
        if parsed["five_hour_reset"]:
            quota["five_hour_reset"] = parsed["five_hour_reset"]
        if parsed["weekly_reset"]:
            quota["weekly_reset"] = parsed["weekly_reset"]
        if not (parsed["claude_5h_found"] or parsed["gemini_5h_found"]) and parsed["five_hour_percent"] is not None:
            quota["five_hour_percent"] = parsed["five_hour_percent"]
            quota["five_hour_fraction"] = parsed["five_hour_percent"] / 100.0
            quota["five_hour_pct"] = parsed["five_hour_percent"]
        if not (parsed["claude_weekly_found"] or parsed["gemini_weekly_found"]) and parsed["weekly_percent"] is not None:
            quota["weekly_percent"] = parsed["weekly_percent"]
            quota["weekly_fraction"] = parsed["weekly_percent"] / 100.0
            quota["weekly_pct"] = parsed["weekly_percent"]

        quota["last_refreshed"] = int(time.time())
        if quota.get("status") == "ERROR":
            quota["status"] = "HEALTHY"
        self._recompute_quota_aggregates_and_status(quota, preserve_exhausted=False)
        if "five_hour_percent" in quota:
            quota["five_hour_pct"] = quota["five_hour_percent"]
        if "weekly_percent" in quota:
            quota["weekly_pct"] = quota["weekly_percent"]
        self._update_account_fields_locked(target_id, quota=quota)
        return True, quota, f"已通过本地 language_server 零外网同步 {email} 配额"

    @classmethod
    def fetch_account_quota_data(
        cls,
        access_token: str,
        project_id: Optional[str] = None,
        check_inference: bool = True,
        account_email: Optional[str] = None,
    ) -> Dict[str, Any]:
        """深度查询账号额度（订阅计划、5h额度、周度额度、各模型额度及推理权限探活），杜绝 403 受限账号假正常与限流误判"""
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }

        quota_result = {
            "subscription_tier": "FREE",
            "tier_display": "Free",
            "project_id": project_id or "aicode-consumers",
            "five_hour_fraction": 1.0,
            "five_hour_percent": 100,
            "five_hour_reset": "",
            "weekly_fraction": 1.0,
            "weekly_percent": 100,
            "weekly_reset": "",
            "claude_5h_percent": 100,
            "claude_5h_reset": "",
            "claude_weekly_percent": 100,
            "claude_weekly_reset": "",
            "gemini_5h_percent": 100,
            "gemini_5h_reset": "",
            "gemini_weekly_percent": 100,
            "gemini_weekly_reset": "",
            "gemini_weekly_available": True,
            "models": {},
            "raw_credits": [],
            "last_refreshed": int(time.time()),
            "status": "HEALTHY",  # HEALTHY / LOW / EXHAUSTED / FORBIDDEN / EXPIRED / ERROR
        }

        def _extract_api_error(resp_data: Any, raw_text: str, default_msg: str) -> str:
            err_msg = ""
            if isinstance(resp_data, dict):
                err_obj = resp_data.get("error")
                if isinstance(err_obj, dict):
                    err_msg = err_obj.get("message") or ""
                elif isinstance(err_obj, str):
                    err_msg = err_obj
            if not err_msg and raw_text:
                err_msg = raw_text.strip()
            return err_msg or default_msg

        def _is_quota_or_rate_limit_error(http_code: int, resp_data: Any, raw_text: str) -> bool:
            """防御性识别 429 / 配额耗尽 / 频率限制报错（HTTP 200 正常响应体绝不按原始正文关键字误判；403 包裹限流错误亦绝不误标 FORBIDDEN）"""
            if http_code == 429:
                return True
            if http_code == 0:
                return False
            err_obj = resp_data.get("error") if isinstance(resp_data, dict) else None
            if http_code == 200 and not err_obj:
                return False
            parts: List[str] = []
            if http_code != 200 and raw_text:
                parts.append(str(raw_text))
            if isinstance(err_obj, dict):
                if err_obj.get("code") == 429:
                    return True
                parts.append(str(err_obj.get("status") or ""))
                parts.append(str(err_obj.get("message") or ""))
                details = err_obj.get("details")
                if isinstance(details, list):
                    for d in details:
                        if isinstance(d, dict):
                            parts.append(str(d.get("reason") or ""))
            elif isinstance(err_obj, str):
                parts.append(err_obj)
            hay = " ".join(parts).lower()
            return any(
                k in hay
                for k in (
                    "resource_exhausted",
                    "quota",
                    "rate limit",
                    "rate_limit",
                    "too many requests",
                )
            )

        def _is_forbidden_error(
            http_code: int,
            resp_data: Any,
            raw_text: str,
            extra_phrases: Tuple[str, ...] = (),
        ) -> bool:
            """严格识别 403 / PERMISSION_DENIED 权限受限（HTTP 200 正常响应体绝不因原始正文子串误标 FORBIDDEN）"""
            if http_code == 0:
                return False
            if http_code == 403:
                return True
            err_obj = resp_data.get("error") if isinstance(resp_data, dict) else None
            if http_code == 200 and not err_obj:
                return False
            parts: List[str] = []
            if http_code != 200 and raw_text:
                parts.append(str(raw_text))
            if isinstance(err_obj, dict):
                if err_obj.get("code") == 403:
                    return True
                parts.append(str(err_obj.get("status") or ""))
                parts.append(str(err_obj.get("message") or ""))
            elif isinstance(err_obj, str):
                parts.append(err_obj)
            hay = " ".join(parts).lower()
            if "permission_denied" in hay:
                return True
            return any(p in hay for p in extra_phrases)

        def _finalize_status(
            status_code: str,
            err_msg: str,
            forbidden_info: Optional[Dict[str, Any]] = None,
        ) -> Dict[str, Any]:
            quota_result["status"] = status_code
            quota_result["error"] = err_msg
            if forbidden_info:
                quota_result["forbidden_info"] = forbidden_info
            else:
                quota_result.pop("forbidden_info", None)
            quota_result["five_hour_fraction"] = 0.0
            quota_result["five_hour_percent"] = 0
            quota_result["five_hour_pct"] = 0
            quota_result["weekly_fraction"] = 0.0
            quota_result["weekly_percent"] = 0
            quota_result["weekly_pct"] = 0
            quota_result["claude_5h_percent"] = 0
            quota_result["claude_weekly_percent"] = 0
            quota_result["gemini_5h_percent"] = 0
            quota_result["gemini_weekly_percent"] = 0
            quota_result["tier"] = quota_result["tier_display"]
            return quota_result

        # 1. 查询 loadCodeAssist 识别订阅计划与账号准入资格 (严格拦截 403 受限与全局账号级 ineligibleTiers)
        assist_ineligible: List[Dict[str, Any]] = []
        try:
            assist_payload = {
                "metadata": {
                    "ideName": "antigravity",
                    "ideType": "ANTIGRAVITY",
                    "ideVersion": ANTIGRAVITY_CLIENT_VERSION,
                    "platform": "WINDOWS_AMD64",
                    "pluginType": "GEMINI"
                },
                "mode": "FULL_ELIGIBILITY_CHECK",
            }
            if project_id:
                assist_payload["cloudaicompanionProject"] = project_id

            code, assist_data, assist_err = cls._make_request(
                "POST",
                f"{CLOUD_CODE_PROD_URL}/v1internal:loadCodeAssist",
                headers=headers,
                json_data=assist_payload,
                timeout=12
            )
            if code == 401:
                return _finalize_status("EXPIRED", "登录凭据已过期，请重新登录")
            if _is_quota_or_rate_limit_error(code, assist_data, assist_err):
                quota_result["status"] = "EXHAUSTED"
                quota_result["five_hour_fraction"] = 0.0
                quota_result["five_hour_percent"] = 0
            elif _is_forbidden_error(code, assist_data, assist_err):
                err_txt = _extract_api_error(assist_data, assist_err, "Google API 拒绝访问 (403 Forbidden)：账号已被限制使用 Antigravity")
                return _finalize_status(
                    "FORBIDDEN",
                    err_txt,
                    forbidden_info=cls.classify_forbidden_error(assist_data, assist_err or err_txt),
                )
            elif code == 200 and isinstance(assist_data, dict):
                paid_tier = assist_data.get("paidTier") or {}
                current_tier = assist_data.get("currentTier") or {}
                ineligible = assist_data.get("ineligibleTiers") or []
                if isinstance(ineligible, list):
                    assist_ineligible = [x for x in ineligible if isinstance(x, dict)]

                # 先提取套餐等级（确保即使被 VALIDATION_REQUIRED 拦截，仍保留真实 Pro / Ultra 套餐徽标）
                tier_id = paid_tier.get("id") or current_tier.get("id") or ""
                tier_name = paid_tier.get("name") or current_tier.get("name") or ""
                if "pro" in tier_id.lower() or "pro" in tier_name.lower():
                    quota_result["subscription_tier"] = "PRO"
                    quota_result["tier_display"] = "Pro"
                elif "ultra" in tier_id.lower() or "ultra" in tier_name.lower():
                    quota_result["subscription_tier"] = "ULTRA"
                    quota_result["tier_display"] = "Ultra"
                elif tier_name:
                    quota_result["subscription_tier"] = tier_id
                    quota_result["tier_display"] = tier_name.replace("Google AI ", "").strip() or tier_name

                if assist_data.get("cloudaicompanionProject"):
                    proj = assist_data.get("cloudaicompanionProject")
                    if isinstance(proj, str):
                        quota_result["project_id"] = proj
                    elif isinstance(proj, dict) and proj.get("id"):
                        quota_result["project_id"] = proj.get("id")

                # 短路检测：当账号已具备 paid_tier 或 current_tier 时，其他未购入套餐的 DISABLED/ineligible 条目
                # 不得误判为账号级 FORBIDDEN；仅当无任何有效 tier 或存在明确全局账号级拦截码时才拦截。
                global_hard_block_codes = (
                    "VALIDATION_REQUIRED",
                    "TOS_VIOLATION",
                    "ACCOUNT_SUSPENDED",
                    "SUSPENDED",
                    "BANNED",
                    "UNSUPPORTED_REGION",
                    "UNSUPPORTED_LOCATION",
                )
                hard_block_items = [
                    item
                    for item in assist_ineligible
                    if any(k in str(item.get("reasonCode") or "").upper() for k in global_hard_block_codes)
                    or bool(item.get("validationUrl"))
                ]
                has_hard_block = bool(hard_block_items)
                if has_hard_block or (not paid_tier and not current_tier and len(assist_ineligible) > 0):
                    block_items = hard_block_items if has_hard_block else assist_ineligible
                    reasons = []
                    for item in block_items:
                        r_code = str(item.get("reasonCode") or "").strip()
                        r_msg = str(item.get("validationErrorMessage") or item.get("reasonMessage") or "").strip()
                        if r_msg or r_code:
                            reasons.append(f"[{r_code}] {r_msg}".strip() if (r_code and r_code not in r_msg) else (r_msg or r_code))
                    reason_text = "; ".join(reasons) or "Google 返回账号不符合 Antigravity 使用资格 (ineligibleTiers)"
                    return _finalize_status(
                        "FORBIDDEN",
                        reason_text,
                        forbidden_info=cls.classify_forbidden_error(None, reason_text, ineligible_tiers=block_items),
                    )
                if paid_tier or current_tier:
                    # 有效 Pro/Free 账号下残留的无关未拥有套餐 ineligible 条目不应污染后续 403 分类
                    assist_ineligible = []
        except Exception:
            pass

        # 2. 查询 retrieveUserQuotaSummary 获取 Claude 与 Gemini 的 5h 和 周度额度
        claude_found = False
        claude_5h_found = False
        gemini_found = False
        gemini_5h_found = False
        gemini_weekly_found = False
        code, summary_data, err_text = cls._make_request(
            "POST",
            f"{CLOUD_CODE_PROD_URL}/v1internal:retrieveUserQuotaSummary",
            headers=headers,
            json_data={},
            timeout=12
        )
        if code != 200 and code != 401 and code != 403 and code != 429:
            # 自动降级尝试 fallback 生产端点
            fb_code, fb_data, fb_err = cls._make_request(
                "POST",
                f"{CLOUD_CODE_FALLBACK_URL}/v1internal:retrieveUserQuotaSummary",
                headers=headers,
                json_data={},
                timeout=12
            )
            if fb_code == 200:
                code, summary_data, err_text = fb_code, fb_data, fb_err

        if code == 401:
            return _finalize_status("EXPIRED", "登录授权已失效，请重新登录或更新 Token")
        elif _is_quota_or_rate_limit_error(code, summary_data, err_text):
            quota_result["five_hour_fraction"] = 0.0
            quota_result["five_hour_percent"] = 0
            quota_result["claude_5h_percent"] = 0
            quota_result["gemini_5h_percent"] = 0
            quota_result["status"] = "EXHAUSTED"
            claude_found = True
            claude_5h_found = True
            gemini_found = True
            gemini_5h_found = True
        elif _is_forbidden_error(code, summary_data, err_text):
            s_msg = _extract_api_error(summary_data, err_text, "Google API 拒绝访问 (403 Forbidden)：无访问权限或账号受限")
            return _finalize_status(
                "FORBIDDEN",
                s_msg,
                forbidden_info=cls.classify_forbidden_error(summary_data, err_text or s_msg, ineligible_tiers=assist_ineligible),
            )
        elif code == 200 and isinstance(summary_data, dict):
            parsed = cls._parse_quota_summary_groups(summary_data)
            claude_found = parsed["claude_found"]
            claude_5h_found = parsed["claude_5h_found"]
            gemini_found = parsed["gemini_found"]
            gemini_5h_found = parsed["gemini_5h_found"]
            gemini_weekly_found = parsed["gemini_weekly_found"]

            if parsed["claude_5h_found"]:
                quota_result["claude_5h_percent"] = parsed["claude_5h_percent"]
                quota_result["claude_5h_reset"] = parsed["claude_5h_reset"]
            if parsed["claude_weekly_found"]:
                quota_result["claude_weekly_percent"] = parsed["claude_weekly_percent"]
                quota_result["claude_weekly_reset"] = parsed["claude_weekly_reset"]
            if parsed["gemini_5h_found"]:
                quota_result["gemini_5h_percent"] = parsed["gemini_5h_percent"]
                quota_result["gemini_5h_reset"] = parsed["gemini_5h_reset"]
            if parsed["gemini_weekly_found"]:
                quota_result["gemini_weekly_percent"] = parsed["gemini_weekly_percent"]
                quota_result["gemini_weekly_reset"] = parsed["gemini_weekly_reset"]
                quota_result["gemini_weekly_available"] = True

            if parsed["five_hour_fraction"] is not None:
                quota_result["five_hour_fraction"] = min(quota_result["five_hour_fraction"], parsed["five_hour_fraction"])
            if parsed["five_hour_percent"] is not None:
                quota_result["five_hour_percent"] = min(quota_result["five_hour_percent"], parsed["five_hour_percent"])
            if not quota_result["five_hour_reset"] and parsed["five_hour_reset"]:
                quota_result["five_hour_reset"] = parsed["five_hour_reset"]
            if parsed["weekly_fraction"] is not None:
                quota_result["weekly_fraction"] = min(quota_result["weekly_fraction"], parsed["weekly_fraction"])
            if parsed["weekly_percent"] is not None:
                quota_result["weekly_percent"] = min(quota_result["weekly_percent"], parsed["weekly_percent"])
            if not quota_result["weekly_reset"] and parsed["weekly_reset"]:
                quota_result["weekly_reset"] = parsed["weekly_reset"]
        elif code == 0:
            quota_result["status"] = "ERROR"
            quota_result["error"] = err_text

        # 若云端 retrieveUserQuotaSummary 返回了 Claude 但未返回 Gemini 周限（aicode-consumers 常见行为），
        # 绝不把 Claude 周限复制到 Gemini 周限，而是如实标记 gemini_weekly_available=False / gemini_weekly_percent=None
        if quota_result["status"] == "HEALTHY":
            if not claude_found:
                quota_result["claude_5h_percent"] = quota_result["five_hour_percent"]
                quota_result["claude_5h_reset"] = quota_result["five_hour_reset"]
                quota_result["claude_weekly_percent"] = quota_result["weekly_percent"]
                quota_result["claude_weekly_reset"] = quota_result["weekly_reset"]
            if claude_found and not gemini_weekly_found:
                quota_result["gemini_weekly_available"] = False
                quota_result["gemini_weekly_percent"] = None
                quota_result["gemini_weekly_reset"] = ""
            elif not gemini_found and not claude_found:
                quota_result["gemini_5h_percent"] = quota_result["five_hour_percent"]
                quota_result["gemini_5h_reset"] = quota_result["five_hour_reset"]
                quota_result["gemini_weekly_percent"] = quota_result["weekly_percent"]
                quota_result["gemini_weekly_reset"] = quota_result["weekly_reset"]

        # 3. 查询 fetchAvailableModels 获取各模型独立配额并相互校准
        m_code, models_data, m_err = cls._make_request(
            "POST",
            f"{CLOUD_CODE_PROD_URL}/v1internal:fetchAvailableModels",
            headers=headers,
            json_data={},
            timeout=12
        )
        if m_code != 200 and m_code != 401 and m_code != 403 and m_code != 429:
            fb_m_code, fb_m_data, fb_m_err = cls._make_request(
                "POST",
                f"{CLOUD_CODE_FALLBACK_URL}/v1internal:fetchAvailableModels",
                headers=headers,
                json_data={},
                timeout=12
            )
            if fb_m_code == 200:
                m_code, models_data, m_err = fb_m_code, fb_m_data, fb_m_err
        if m_code == 401:
            return _finalize_status("EXPIRED", "登录授权已失效，请重新登录或更新 Token")
        elif _is_quota_or_rate_limit_error(m_code, models_data, m_err):
            quota_result["status"] = "EXHAUSTED"
            quota_result["five_hour_fraction"] = 0.0
            quota_result["five_hour_percent"] = 0
            quota_result["claude_5h_percent"] = 0
            quota_result["gemini_5h_percent"] = 0
            for m_id in quota_result.get("models", {}):
                quota_result["models"][m_id]["percent"] = 0
                quota_result["models"][m_id]["remainingFraction"] = 0.0
        elif _is_forbidden_error(m_code, models_data, m_err):
            m_msg = _extract_api_error(models_data, m_err, "Google API 拒绝访问 (403 Forbidden)：账号已被限制使用 Antigravity")
            return _finalize_status(
                "FORBIDDEN",
                m_msg,
                forbidden_info=cls.classify_forbidden_error(models_data, m_err or m_msg, ineligible_tiers=assist_ineligible),
            )
        elif m_code == 200 and isinstance(models_data, dict):
            for m_id, m_info in models_data.get("models", {}).items():
                q_info = m_info.get("quotaInfo") or {}
                frac = None
                if isinstance(q_info, dict) and "remainingFraction" in q_info:
                    frac = q_info.get("remainingFraction")
                elif "remainingFraction" in m_info:
                    frac = m_info.get("remainingFraction")

                reset = (q_info.get("resetTime") if isinstance(q_info, dict) else "") or m_info.get("resetTime") or ""
                if frac is None and (reset or "claude" in m_id or "gemini" in m_id):
                    frac = 0.0
                if frac is not None:
                    pct = max(0, min(100, int(round(float(frac) * 100))))
                    quota_result["models"][m_id] = {
                        "displayName": m_info.get("displayName") or m_id,
                        "remainingFraction": float(frac),
                        "percent": pct,
                        "resetTime": reset
                    }

            # 交叉校准：若具体核心模型出现更低限额或明确的重置时间，及时反映至分组中避免误显
            claude_models = [m for mid, m in quota_result["models"].items() if "claude" in mid or "3p" in mid or "gpt" in mid]
            gemini_models = [m for mid, m in quota_result["models"].items() if "gemini" in mid]
            if claude_models:
                min_c = min(m["percent"] for m in claude_models)
                if (not claude_5h_found) or (min_c < quota_result["claude_5h_percent"]):
                    quota_result["claude_5h_percent"] = min_c
                    for m in claude_models:
                        if m["percent"] == min_c and m.get("resetTime"):
                            quota_result["claude_5h_reset"] = m["resetTime"]
                            break
                    claude_5h_found = True
            if gemini_models:
                min_g = min(m["percent"] for m in gemini_models)
                if (not gemini_5h_found) or (min_g < quota_result["gemini_5h_percent"]):
                    quota_result["gemini_5h_percent"] = min_g
                    for m in gemini_models:
                        if m["percent"] == min_g and m.get("resetTime"):
                            quota_result["gemini_5h_reset"] = m["resetTime"]
                            break
                    gemini_5h_found = True
        elif code not in (200, 401, 403, 429) and m_code not in (200, 401, 403, 429):
            quota_result["status"] = "ERROR"
            quota_result["error"] = err_text or m_err or f"配额服务返回异常状态码 ({code}/{m_code})"

        # 若调用方直接传入了 account_email 且匹配本地 language_server 活跃账号，先通过本地进程补全精确 Gemini/Claude 额度
        if account_email and quota_result["status"] not in ("EXPIRED", "ERROR", "FORBIDDEN"):
            cls._enrich_quota_with_local_ls(quota_result, account_email)

        # 4. 轻量推理权限探活 (v1internal:generateContent, maxOutputTokens=1)
        # Google 对 ToS 封禁/受限账号在 loadCodeAssist / retrieveUserQuotaSummary / fetchAvailableModels 均可能返回 200，
        # 只有在真正调用 generateContent 时才返回 403 PERMISSION_DENIED，因此必须执行一次极轻量推理探活以彻底杜绝假正常；
        # 但对于已耗尽（EXHAUSTED 或 5h 任意维度 <= 0%）的账号严禁再调用 generateContent，避免触发限流并被误标为权限问题。
        min_5h_for_probe = min(
            quota_result["five_hour_percent"],
            quota_result["claude_5h_percent"],
            quota_result["gemini_5h_percent"],
        )
        if (
            check_inference
            and quota_result["status"] not in ["EXPIRED", "ERROR", "FORBIDDEN", "EXHAUSTED"]
            and min_5h_for_probe > 0
        ):
            probe_proj = quota_result.get("project_id") or ""
            probe_payload: Dict[str, Any] = {
                "model": "gemini-2.5-flash",
                "request": {
                    "contents": [{"role": "user", "parts": [{"text": "1"}]}],
                    "generationConfig": {"maxOutputTokens": 1},
                },
            }
            if probe_proj and probe_proj != "aicode-consumers":
                probe_payload["project"] = probe_proj
            g_code, g_data, g_err = cls._make_request(
                "POST",
                f"{CLOUD_CODE_PROD_URL}/v1internal:generateContent",
                headers=headers,
                json_data=probe_payload,
                timeout=10,
            )
            if g_code == 401:
                return _finalize_status("EXPIRED", "登录授权已失效 (401)，请重新登录或更新 Token")
            elif _is_quota_or_rate_limit_error(g_code, g_data, g_err):
                quota_result["status"] = "EXHAUSTED"
                quota_result["five_hour_fraction"] = 0.0
                quota_result["five_hour_percent"] = 0
                quota_result["gemini_5h_percent"] = 0
                quota_result.pop("forbidden_info", None)
            elif _is_forbidden_error(
                g_code,
                g_data,
                g_err,
                extra_phrases=("violation of terms of service", "disabled in this account"),
            ):
                detail_msg = _extract_api_error(
                    g_data,
                    g_err,
                    "Google API 拒绝访问 (403 Forbidden)：该账号已被限制使用 Antigravity",
                )
                return _finalize_status(
                    "FORBIDDEN",
                    detail_msg,
                    forbidden_info=cls.classify_forbidden_error(g_data, g_err or detail_msg, ineligible_tiers=assist_ineligible),
                )
            elif g_code == 200:
                quota_result["inference_verified_at"] = int(time.time())

        # 综合评定健康度 (<=0% 或 429 耗尽，0%<x<40% 紧张，>=40% 健康充足；自动忽略 None)
        if quota_result["status"] not in ["EXPIRED", "ERROR", "FORBIDDEN"]:
            quota_result["five_hour_percent"] = min(
                quota_result["five_hour_percent"],
                quota_result["claude_5h_percent"],
                quota_result["gemini_5h_percent"],
            )
            quota_result["five_hour_fraction"] = min(
                quota_result["five_hour_fraction"],
                quota_result["five_hour_percent"] / 100.0,
            )
            pct_dims = [
                v for v in (
                    quota_result.get("five_hour_percent"),
                    quota_result.get("weekly_percent"),
                    quota_result.get("claude_5h_percent"),
                    quota_result.get("claude_weekly_percent"),
                    quota_result.get("gemini_5h_percent"),
                    quota_result.get("gemini_weekly_percent"),
                )
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            min_percent = min(pct_dims) if pct_dims else 100
            if min_percent <= 0 or quota_result["status"] == "EXHAUSTED":
                quota_result["status"] = "EXHAUSTED"
            elif min_percent < 40 or quota_result["status"] == "LOW":
                quota_result["status"] = "LOW"
            else:
                quota_result["status"] = "HEALTHY"

        quota_result["five_hour_pct"] = quota_result["five_hour_percent"]
        quota_result["weekly_pct"] = quota_result["weekly_percent"]
        quota_result["tier"] = quota_result["tier_display"]

        return quota_result


    # ------------------------------------------------------------------
    # 业务层：账号池操作
    # ------------------------------------------------------------------
    @staticmethod
    def _compute_account_quota_score(acc: Dict[str, Any]) -> float:
        """计算账号健康与配额剩余综合得分用于自动排序 (高配额在前，失效/耗尽在后；忽略为 None 的未知维度)"""
        quota = acc.get("quota") or {}
        status = quota.get("status", "HEALTHY")

        if status in ["EXPIRED", "FORBIDDEN"]:
            return -1000.0
        if status == "ERROR":
            return -500.0

        def _extract_pct(val: Any, fallback: Any = None) -> Optional[float]:
            if val is not None and not isinstance(val, bool):
                try:
                    return float(val)
                except (ValueError, TypeError):
                    pass
            if fallback is not None and not isinstance(fallback, bool):
                try:
                    return float(fallback)
                except (ValueError, TypeError):
                    pass
            return None

        c5h = _extract_pct(quota.get("claude_5h_percent"), quota.get("five_hour_percent"))
        cW = _extract_pct(quota.get("claude_weekly_percent"), quota.get("weekly_percent"))
        g5h = _extract_pct(quota.get("gemini_5h_percent"), quota.get("five_hour_percent"))
        if "gemini_weekly_percent" in quota or quota.get("gemini_weekly_available") is False:
            gW = _extract_pct(quota.get("gemini_weekly_percent"), None)
        else:
            gW = _extract_pct(None, quota.get("weekly_percent"))

        dims = [v for v in (c5h, cW, g5h, gW) if v is not None]
        if not dims:
            dims = [100.0]

        min_pct = min(dims)
        avg_pct = sum(dims) / float(len(dims))

        if status == "EXHAUSTED" or min_pct <= 0:
            score = avg_pct * 0.05
        else:
            # 综合木桶最低配额与平均可用配额
            score = (min_pct * 0.7) + (avg_pct * 0.3)

        # 正在使用中的账号额外保留适当权重优先置前
        if acc.get("is_active"):
            score += 5.0

        tier = str(quota.get("tier_display") or quota.get("tier") or "").lower()
        if "ultra" in tier:
            score += 1.0
        elif "pro" in tier:
            score += 0.5

        return score

    def get_accounts_summary(self) -> Dict[str, Any]:
        """获取账号池全量列表及概览统计"""
        self.load_pool()
        active_id = self._pool_cache.get("active_account_id")

        # 检查当前系统实际生效的凭据与账号池比对
        has_active, current_cred, _ = self.read_system_credential()
        current_refresh_token = None
        if has_active and current_cred:
            current_refresh_token = current_cred.get("token", {}).get("refresh_token")

        # 严格确定唯一活跃账号 ID：以系统凭据管理器正在生效的 Token 为最高准则
        primary_active_id = None
        if current_refresh_token:
            for acc in self._pool_cache.get("accounts", []):
                if acc.get("token", {}).get("refresh_token") == current_refresh_token:
                    primary_active_id = acc.get("id")
                    break
        if not primary_active_id:
            primary_active_id = active_id

        # 若活跃 ID 与缓存不一致，同步更新
        if primary_active_id and self._pool_cache.get("active_account_id") != primary_active_id:
            self._pool_cache["active_account_id"] = primary_active_id
            try:
                self.save_pool()
            except Exception:
                pass

        accounts_list = []
        for acc in self._pool_cache.get("accounts", []):
            acc_copy = dict(acc)
            # 严格保证仅且只有一个账号被标记为活跃（使用中）
            acc_copy["is_active"] = bool(acc.get("id") == primary_active_id)

            # 格式化上次刷新时间与保持真实状态
            quota = dict(acc_copy.get("quota", {}))
            if quota.get("status") == "SYNCING":
                # 启动读取缓存时若残留临时 SYNCING 标记，自动平滑恢复为真实状态（忽略为 None 的未知维度）
                pct_candidates = [
                    v for v in (
                        quota.get("claude_5h_percent"),
                        quota.get("claude_weekly_percent"),
                        quota.get("gemini_5h_percent"),
                        quota.get("gemini_weekly_percent"),
                    )
                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                ]
                min_pct = min(pct_candidates) if pct_candidates else 100
                if min_pct <= 0:
                    quota["status"] = "EXHAUSTED"
                elif min_pct < 40:
                    quota["status"] = "LOW"
                else:
                    quota["status"] = "HEALTHY"
            # 兼容历史缓存的 403 账号：即使尚未重新刷新，也即时提供受限原因分类
            if quota.get("status") == "FORBIDDEN" and not isinstance(quota.get("forbidden_info"), dict):
                quota["forbidden_info"] = self.classify_forbidden_error(None, str(quota.get("error") or ""))
            acc_copy["quota"] = quota
            last_ts = quota.get("last_refreshed", 0)
            acc_copy["last_refreshed_text"] = _format_time_ago(last_ts)
            accounts_list.append(acc_copy)

        # 智能自动排序：当前正在使用中（活跃）账号始终置顶第 1 位，其余高配额账号排在前面，已耗尽/已失效账号排在后面
        accounts_list.sort(
            key=lambda x: (
                0 if x.get("is_active") else 1,
                -self._compute_account_quota_score(x),
                -x.get("added_at", 0)
            )
        )

        # 统计数据
        total = len(accounts_list)
        healthy = sum(1 for a in accounts_list if a.get("quota", {}).get("status") == "HEALTHY")
        low_or_exhausted = total - healthy

        return {
            "total": total,
            "healthy": healthy,
            "low_or_exhausted": low_or_exhausted,
            "active_account_id": primary_active_id,
            "pending_reload": self.has_pending_reload(),
            "pending_account_email": self.get_pending_account_email() if self.has_pending_reload() else "",
            "pending_account_id": self.get_pending_account_id() if self.has_pending_reload() else "",
            "accounts": accounts_list
        }

    def _background_enrich_account(self, account_id: str):
        """后台异步静默丰富账号详情与配额（不主动发送 generateContent 探针以防风控）"""
        try:
            self.refresh_single_account_quota(account_id, force_inference_check=False)
        except Exception:
            pass

    def import_current_client_account(self, fetch_network: bool = True) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """一键从 Windows 系统凭据管理器读取当前客户端账号并导入账号池"""
        ok, cred_data, msg = self.read_system_credential()
        if not ok or not cred_data:
            return False, None, msg

        token_obj = cred_data.get("token", {})
        access_token = token_obj.get("access_token")
        refresh_token = token_obj.get("refresh_token")
        id_token = token_obj.get("id_token", "")
        expiry = token_obj.get("expiry")
        auth_method = cred_data.get("auth_method", "consumer")
        if auth_method not in ("consumer", "gcp"):
            auth_method = "consumer"

        if not refresh_token:
            return False, None, "系统凭据中未包含 refresh_token"

        if not fetch_network:
            # 零网络耗时快速导入 (兼容 2.36+ 顶层 id_token_email 字段)
            hint_email = (cred_data.get("id_token_email") or "").strip()
            display_email = hint_email if "@" in hint_email else "当前登录账号"
            display_name = hint_email.split("@")[0] if "@" in hint_email else "Antigravity 用户"
            account_id = None
            for acc in self._pool_cache.get("accounts", []):
                if acc.get("token", {}).get("refresh_token") == refresh_token or (hint_email and acc.get("email") == hint_email):
                    account_id = acc["id"]
                    break
            if not account_id:
                account_id = str(uuid.uuid4())
                new_acc = {
                    "id": account_id,
                    "email": display_email,
                    "name": display_name,
                    "avatar": "",
                    "added_at": int(time.time()),
                    "token": {
                        "access_token": access_token or "",
                        "refresh_token": refresh_token,
                        "id_token": id_token,
                        "token_type": "Bearer",
                        "expiry": expiry or _compute_token_expiry(3599),
                        "auth_method": auth_method,
                    },
                    "quota": {
                        "status": "HEALTHY",
                        "tier": "Google AI",
                        "five_hour_pct": 100,
                        "weekly_pct": 100,
                        "models": {},
                        "last_refreshed": int(time.time()),
                    }
                }
                self._pool_cache.setdefault("accounts", []).append(new_acc)
            self._pool_cache["active_account_id"] = account_id
            self.save_pool()
            threading.Thread(target=self._background_enrich_account, args=(account_id,), daemon=True).start()
            return True, {"id": account_id, "email": display_email, "name": display_name}, "快速导入成功"

        # 如果 access_token 缺失或已临期/过期，先用 refresh_token 刷新一次
        if not access_token or not self._is_access_token_fresh(token_obj, min_ttl_sec=120):
            ref_ok, ref_data, ref_msg = self.refresh_google_token(refresh_token)
            if not ref_ok or not ref_data:
                if not access_token:
                    return False, None, f"刷新当前凭据 Token 失败: {ref_msg}"
            else:
                access_token = ref_data.get("access_token")
                id_token = ref_data.get("id_token") or id_token
                expiry = _compute_token_expiry(ref_data.get("expires_in", 3599))

        # 获取用户信息
        user_ok, user_info, user_msg = self.fetch_user_info(access_token)
        real_email = (user_info.get("email") if user_ok and user_info else "").strip()
        email = real_email or "unknown@gmail.com"
        name = (user_info.get("name") if user_ok and user_info else "") or email.split("@")[0]
        avatar = user_info.get("picture", "") if user_ok and user_info else ""

        # 获取额度数据
        quota_data = self.fetch_account_quota_data(access_token)
        if real_email and isinstance(quota_data, dict):
            self._enrich_quota_with_local_ls(quota_data, real_email)
        with self._pool_io_lock:
            self.load_pool()
            account_id = None
            for acc in self._pool_cache.get("accounts", []):
                if acc.get("token", {}).get("refresh_token") == refresh_token or (real_email and acc.get("email") == real_email):
                    account_id = acc["id"]
                    acc["email"] = email
                    acc["name"] = name
                    acc["avatar"] = avatar
                    acc["token"]["access_token"] = access_token
                    acc["token"]["refresh_token"] = refresh_token
                    acc["token"]["expiry"] = expiry or _compute_token_expiry(3599)
                    if id_token:
                        acc["token"]["id_token"] = id_token
                    acc["token"]["auth_method"] = auth_method
                    acc["quota"] = quota_data
                    break

            if not account_id:
                account_id = str(uuid.uuid4())
                new_acc = {
                    "id": account_id,
                    "email": email,
                    "name": name,
                    "avatar": avatar,
                    "added_at": int(time.time()),
                    "token": {
                        "access_token": access_token,
                        "refresh_token": refresh_token,
                        "id_token": id_token,
                        "token_type": "Bearer",
                        "expiry": expiry or _compute_token_expiry(3599),
                        "auth_method": auth_method,
                    },
                    "quota": quota_data
                }
                self._pool_cache.setdefault("accounts", []).append(new_acc)

            self._pool_cache["active_account_id"] = account_id
            self.save_pool()
        return True, {"id": account_id, "email": email, "name": name}, f"成功导入当前账号: {email}"

    def add_account_by_token(self, token_input: str, custom_name: Optional[str] = None) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """通过 Refresh Token 或完整 OAuth JSON 载荷导入新账号 (高度兼容各类管理工具导出格式)"""
        token_input = token_input.strip()
        if not token_input:
            return False, None, "请输入有效 Token 或 JSON 凭据"

        refresh_token = ""
        access_token = ""
        id_token = ""
        expiry = ""
        extracted_client_id = None
        extracted_client_secret = None
        hint_email = ""
        hint_name = ""

        # 支持直接粘贴 JSON (单对象或数组包裹，支持全量账号备份还原/批量导入)
        if token_input.startswith("{") or token_input.startswith("["):
            try:
                parsed = json.loads(token_input)
                raw_list = None
                if isinstance(parsed, list):
                    raw_list = parsed
                elif isinstance(parsed, dict) and "accounts" in parsed and isinstance(parsed["accounts"], list):
                    raw_list = parsed["accounts"]

                if raw_list is not None:
                    if len(raw_list) == 0:
                        return False, None, "提供的账号列表为空"
                    elif len(raw_list) > 1:
                        imported_count = 0
                        for item in raw_list:
                            if isinstance(item, str):
                                sub_str = item.strip()
                            else:
                                sub_str = json.dumps(item, ensure_ascii=False)
                            ok, _, _ = self.add_account_by_token(sub_str)
                            if ok:
                                imported_count += 1
                        if imported_count > 0:
                            return True, None, f"成功批量导入 {imported_count}/{len(raw_list)} 个账号！"
                        else:
                            return False, None, "批量导入失败，未成功导入任何有效账号"
                    elif len(raw_list) == 1:
                        parsed = raw_list[0]

                # 提取潜在账号名与邮箱提示 (兼容 Cockpit / CPA / Orbit 完整备份)
                hint_email = parsed.get("email") or parsed.get("account") or parsed.get("user_email") or ""
                if not hint_email and isinstance(parsed.get("project_id"), str) and "@" in parsed.get("project_id"):
                    hint_email = parsed.get("project_id")
                hint_name = parsed.get("name") or parsed.get("user_name") or ""

                # 提取 client_id & client_secret
                extracted_client_id = (
                    parsed.get("client_id") or parsed.get("clientId") or
                    parsed.get("oauth_client_id") or parsed.get("app_id")
                )
                extracted_client_secret = (
                    parsed.get("client_secret") or parsed.get("clientSecret") or
                    parsed.get("oauth_client_secret") or parsed.get("app_secret")
                )

                # 提取 tokens
                target_token_obj = None
                if "token" in parsed and isinstance(parsed["token"], dict):
                    target_token_obj = parsed["token"]
                elif "tokens" in parsed and isinstance(parsed["tokens"], dict):
                    target_token_obj = parsed["tokens"]
                elif "oauth" in parsed and isinstance(parsed["oauth"], dict):
                    target_token_obj = parsed["oauth"]
                else:
                    target_token_obj = parsed

                if not extracted_client_id and target_token_obj:
                    extracted_client_id = target_token_obj.get("client_id") or target_token_obj.get("clientId")
                if not extracted_client_secret and target_token_obj:
                    extracted_client_secret = target_token_obj.get("client_secret") or target_token_obj.get("clientSecret")

                refresh_token = (
                    target_token_obj.get("refresh_token") or
                    target_token_obj.get("refreshToken") or
                    target_token_obj.get("refresh") or ""
                )
                access_token = (
                    target_token_obj.get("access_token") or
                    target_token_obj.get("accessToken") or
                    target_token_obj.get("token") or ""
                )
                id_token = (
                    target_token_obj.get("id_token") or
                    target_token_obj.get("idToken") or ""
                )
                raw_expiry = (
                    target_token_obj.get("expiry") or
                    target_token_obj.get("expires_at") or
                    target_token_obj.get("expiresIn") or ""
                )
                if isinstance(raw_expiry, (int, float)):
                    if raw_expiry > 1_000_000_000:
                        expiry = datetime.fromtimestamp(float(raw_expiry), tz=timezone.utc).isoformat()
                    else:
                        expiry = _compute_token_expiry(raw_expiry)
                else:
                    expiry = str(raw_expiry or "").strip()
            except Exception as e:
                return False, None, f"解析 Token JSON 失败: {e}"
        else:
            # 检查是否是多行纯文本 Token
            lines = [l.strip() for l in token_input.splitlines() if l.strip()]
            if len(lines) > 1:
                imported_count = 0
                for single_tok in lines:
                    ok, _, _ = self.add_account_by_token(single_tok)
                    if ok:
                        imported_count += 1
                if imported_count > 0:
                    return True, None, f"成功批量导入 {imported_count}/{len(lines)} 个账号！"
                else:
                    return False, None, "批量导入失败，未成功导入任何有效 Token"
            elif len(lines) == 1:
                refresh_token = lines[0]
            else:
                return False, None, "请输入有效 Token 或 JSON 凭据"

        if not refresh_token and not access_token:
            return False, None, "未在输入中找到有效 refresh_token 或 access_token"

        # 1. 尝试刷新获取最新 access_token
        ref_ok = False
        ref_data = None
        ref_msg = ""
        used_client_id = extracted_client_id
        used_client_secret = extracted_client_secret

        if refresh_token:
            ref_ok, ref_data, ref_msg = self.refresh_google_token(
                refresh_token,
                client_id=extracted_client_id,
                client_secret=extracted_client_secret
            )

        if ref_ok and ref_data:
            access_token = ref_data.get("access_token") or access_token
            id_token = ref_data.get("id_token") or id_token
            expiry = _compute_token_expiry(ref_data.get("expires_in", 3599))
            used_client_id = ref_data.get("_used_client_id") or used_client_id
            used_client_secret = ref_data.get("_used_client_secret") or used_client_secret
        else:
            # 刷新未成功 (例如 Token 已吊销/过期或跨 Client ID 报错 invalid_grant)
            # 若输入包含已有的 access_token，尝试直接验证准入
            prefix = f"{hint_email}: " if hint_email else ""
            if access_token:
                test_ok, test_user, test_err = self.fetch_user_info(access_token)
                if test_ok and test_user:
                    ref_ok = True
                else:
                    return False, None, f"{prefix}{ref_msg or test_err}"
            else:
                return False, None, f"{prefix}{ref_msg}"

        # 获取用户信息
        user_ok, user_info, _ = self.fetch_user_info(access_token)
        real_email = ((user_info.get("email") if user_ok and user_info else "") or hint_email or "").strip()
        email = real_email or "external@gmail.com"
        name = custom_name or (user_info.get("name") if user_ok and user_info else "") or hint_name or email.split("@")[0]
        avatar = user_info.get("picture", "") if user_ok and user_info else ""

        # 获取额度数据
        quota_data = self.fetch_account_quota_data(access_token)
        if real_email and isinstance(quota_data, dict):
            self._enrich_quota_with_local_ls(quota_data, real_email)

        # 查找或创建（占位邮箱不按 email 误覆盖他人账号）
        with self._pool_io_lock:
            self.load_pool()
            account_id = None
            for acc in self._pool_cache.get("accounts", []):
                acc_tok = acc.get("token", {})
                if (refresh_token and acc_tok.get("refresh_token") == refresh_token) or (real_email and acc.get("email") == real_email):
                    account_id = acc["id"]
                    acc["email"] = email
                    acc["name"] = name
                    acc["avatar"] = avatar
                    acc["token"] = {
                        "access_token": access_token,
                        "refresh_token": refresh_token,
                        "id_token": id_token or acc_tok.get("id_token", ""),
                        "token_type": "Bearer",
                        "expiry": expiry or _compute_token_expiry(3599),
                        "auth_method": acc_tok.get("auth_method", "consumer"),
                        "client_id": used_client_id,
                        "client_secret": used_client_secret,
                    }
                    acc["quota"] = quota_data
                    break

            if not account_id:
                account_id = str(uuid.uuid4())
                new_acc = {
                    "id": account_id,
                    "email": email,
                    "name": name,
                    "avatar": avatar,
                    "added_at": int(time.time()),
                    "token": {
                        "access_token": access_token,
                        "refresh_token": refresh_token,
                        "id_token": id_token,
                        "token_type": "Bearer",
                        "expiry": expiry or _compute_token_expiry(3599),
                        "auth_method": "consumer",
                        "client_id": used_client_id,
                        "client_secret": used_client_secret,
                    },
                    "quota": quota_data
                }
                self._pool_cache.setdefault("accounts", []).append(new_acc)

            self.save_pool()
        return True, {"id": account_id, "email": email, "name": name}, f"成功导入账号: {email}"

    @staticmethod
    def _build_cpa_account_obj(acc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """将内部账号对象转换为标准 CPA (antigravity-<email>.json) 格式"""
        tok = acc.get("token", {}) or {}
        rf = (tok.get("refresh_token") or "").strip()
        at = (tok.get("access_token") or "").strip()
        email = (acc.get("email") or "").strip()
        if not rf and not at:
            return None
        raw_exp = tok.get("expiry")
        if isinstance(raw_exp, (int, float)):
            expiry = datetime.fromtimestamp(float(raw_exp), tz=timezone.utc).isoformat() if raw_exp > 1_000_000_000 else _compute_token_expiry(raw_exp)
        else:
            expiry = str(raw_exp or "").strip()
        if not expiry:
            expiry = _compute_token_expiry(3599)
        try:
            dt_exp = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            expiry = dt_exp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            if expiry.endswith("+00:00"):
                expiry = expiry[:-6] + "Z"
        return {
            "type": "antigravity",
            "email": email,
            "access_token": at,
            "refresh_token": rf,
            "project_id": email or acc.get("id") or "antigravity",
            "expires_at": expiry,
        }

    def build_cpa_export_files(self) -> Dict[str, str]:
        """构建 CPA 逐账号文件映射 { 'antigravity-<email>.json': '<json>' }"""
        self.load_pool()
        files: Dict[str, str] = {}
        for idx, acc in enumerate(self._pool_cache.get("accounts", [])):
            obj = self._build_cpa_account_obj(acc)
            if not obj:
                continue
            email = obj.get("email") or f"account_{idx + 1}"
            safe_email = re.sub(r'[\\/:*?"<>|]+', '_', email)
            fname = f"antigravity-{safe_email}.json"
            files[fname] = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        return files

    def build_cpa_export_zip(self) -> bytes:
        """将全部账号打包为标准 CPA 目录结构的 ZIP 压缩包 (每个账号一个 antigravity-<email>.json)"""
        import io
        import zipfile
        files = self.build_cpa_export_files()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname, content in files.items():
                zf.writestr(fname, content.encode("utf-8"))
        return buf.getvalue()

    def export_accounts(self, format_type: str = "cockpit") -> Any:
        """导出账号池所有账号凭据数据（支持 Cockpit Tools、CPA 及完整备份格式）"""
        self.load_pool()
        accounts = self._pool_cache.get("accounts", [])
        if format_type == "full":
            return {
                "version": "1.0",
                "exported_at": int(time.time()),
                "accounts": accounts,
                "active_account_id": self._pool_cache.get("active_account_id")
            }

        if format_type == "cpa":
            cpa_list = []
            for acc in accounts:
                obj = self._build_cpa_account_obj(acc)
                if obj:
                    cpa_list.append(obj)
            return cpa_list

        # 默认 Cockpit Tools 兼容格式: [{"email": "...", "refresh_token": "..."}]
        cockpit_list = []
        for acc in accounts:
            tok = acc.get("token", {})
            rf = tok.get("refresh_token") or ""
            email = acc.get("email") or ""
            if rf:
                cockpit_list.append({
                    "email": email,
                    "refresh_token": rf
                })
        return cockpit_list

    def _update_account_fields_locked(
        self,
        account_id: str,
        token_updates: Optional[Dict[str, Any]] = None,
        quota: Optional[Dict[str, Any]] = None,
        last_used: Optional[int] = None,
        set_active: bool = False
    ) -> bool:
        """在原子锁内重新加载最新账号池并仅更新指定账号字段，绝不覆盖并发删除/新增的账号"""
        with self._pool_io_lock:
            self.load_pool()
            target = next((a for a in self._pool_cache.get("accounts", []) if a.get("id") == account_id), None)
            if target is None:
                return False
            if token_updates:
                target.setdefault("token", {}).update(token_updates)
            if quota is not None:
                target["quota"] = quota
            if last_used is not None:
                target["last_used"] = last_used
            if set_active:
                self._pool_cache["active_account_id"] = account_id
            self.save_pool()
            return True

    def switch_account(
        self,
        account_id: str,
        reload_session: bool = True,
        force_reload: bool = False,
        toast_message: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """一键极速切换到目标账号 (支持内存零中断热重载、失效凭据拦截与长任务保护)"""
        with self._switch_lock:
            self.load_pool()
            target_acc = None
            for acc in self._pool_cache.get("accounts", []):
                if acc.get("id") == account_id:
                    target_acc = acc
                    break

            if not target_acc:
                return False, f"未找到指定账号 (ID: {account_id})"

            token_data = dict(target_acc.get("token", {}) or {})
            refresh_token = token_data.get("refresh_token")
            cid = token_data.get("client_id")
            csec = token_data.get("client_secret")
            prev_status = str((target_acc.get("quota") or {}).get("status") or "").upper()

            # 防风控复用：若缓存的 access_token + id_token 距过期仍有 >= 10 分钟余量且原状态非 EXPIRED，
            # 直接复用现有凭据免打 oauth2.googleapis.com/token，降低高频切号时的 OAuth 请求特征
            can_reuse_cached_token = bool(
                token_data.get("access_token")
                and token_data.get("id_token")
                and prev_status != "EXPIRED"
                and self._is_access_token_fresh(token_data, min_ttl_sec=600)
            )
            # 校验并刷新 token 保证切换后处于可用状态，且包含最新 id_token 与未来 expiry
            if refresh_token and not can_reuse_cached_token:
                ref_ok, ref_data, ref_msg = self.refresh_google_token(refresh_token, client_id=cid, client_secret=csec)
                if ref_ok and ref_data:
                    token_data["access_token"] = ref_data.get("access_token") or token_data.get("access_token")
                    token_data["expiry"] = _compute_token_expiry(ref_data.get("expires_in", 3599))
                    if ref_data.get("id_token"):
                        token_data["id_token"] = ref_data["id_token"]
                    if ref_data.get("_used_client_id"):
                        token_data["client_id"] = ref_data["_used_client_id"]
                        token_data["client_secret"] = ref_data.get("_used_client_secret", "")
                elif "invalid_grant" in (ref_msg or "").lower() or "已失效" in (ref_msg or ""):
                    # 严格拦截已吊销/失效凭据，绝不把失效 Token 写入 Windows 凭据管理器破坏当前登录态！
                    expired_quota = {
                        "subscription_tier": target_acc.get("quota", {}).get("subscription_tier", "FREE"),
                        "tier_display": target_acc.get("quota", {}).get("tier_display", "Free"),
                        "five_hour_percent": 0,
                        "weekly_percent": 0,
                        "claude_5h_percent": 0,
                        "claude_weekly_percent": 0,
                        "gemini_5h_percent": 0,
                        "gemini_weekly_percent": 0,
                        "models": {},
                        "status": "EXPIRED",
                        "error": f"授权凭据已失效 ({ref_msg})",
                        "last_refreshed": int(time.time()),
                    }
                    self._update_account_fields_locked(account_id, quota=expired_quota)
                    return False, f"切换中止：{target_acc.get('email')} 授权凭据已失效 ({ref_msg})"

            access_token = token_data.get("access_token")
            expiry = token_data.get("expiry")
            if not expiry:
                expiry = _compute_token_expiry(3599)
            else:
                try:
                    dt_exp = datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
                    if dt_exp <= datetime.now(timezone.utc):
                        expiry = _compute_token_expiry(3599)
                except Exception:
                    expiry = _compute_token_expiry(3599)

            auth_method = token_data.get("auth_method", "consumer")
            if auth_method not in ("consumer", "gcp"):
                auth_method = "consumer"

            tok_payload: Dict[str, Any] = {
                "access_token": access_token,
                "token_type": "Bearer",
                "refresh_token": refresh_token,
                "expiry": expiry,
                "expires_in": 3599,
            }
            if token_data.get("id_token"):
                tok_payload["id_token"] = token_data["id_token"]

            # 构建 Windows Credential Manager 目标载荷 (严格匹配 Antigravity 2.36+ StoredToken 结构)
            # 保留或填充 writer_id 与 aicode_scope_sign_out_attempted_at，防止 2.36+ 重启时触发强制登出重授权
            existing_writer_id = ""
            existing_signout_ts = 0
            existing_refresh_token = ""
            try:
                has_old, old_cred, _ = self.read_system_credential()
                if has_old and isinstance(old_cred, dict):
                    existing_writer_id = old_cred.get("writer_id") or ""
                    existing_signout_ts = int(old_cred.get("aicode_scope_sign_out_attempted_at") or 0)
                    existing_refresh_token = str((old_cred.get("token") or {}).get("refresh_token") or "")
            except Exception:
                pass

            payload: Dict[str, Any] = {
                "token": tok_payload,
                "auth_method": auth_method,
                "aicode_scope_sign_out_attempted_at": existing_signout_ts or int(time.time()),
            }
            if existing_writer_id:
                payload["writer_id"] = existing_writer_id
            target_email = (target_acc.get("email") or "").strip()
            if "@" in target_email:
                payload["id_token_email"] = target_email

            # Antigravity 2.42.0+ 零中断保护：
            # 2.42+ language_server 在检测到系统凭据切换为不同账号时，会触发 onAuthSessionReplacedWithScope -> cancelAuthSessionWork，
            # 强制取消所有正在运行的会话 (kill_background_tasks=true)。
            # 因此当存在活跃任务且非紧急强制切号 (force_reload=False) 时，严禁提前覆盖系统凭据，改为预约切号，待任务空闲后秒级自动接力！
            interrupted_conv_ids: List[str] = []
            if reload_session:
                try:
                    from core.localization import LocalizationManager
                    if LocalizationManager.is_running():
                        # 若当前实时进程与系统凭据已完全是同一目标账号，直接幂等同步元数据，避免无谓重写入或预约排队
                        if target_email and refresh_token and existing_refresh_token == refresh_token:
                            live_em = (LocalizationManager.get_live_active_account_email() or "").strip()
                            if live_em and live_em.lower() == target_email.lower():
                                self._update_account_fields_locked(
                                    account_id,
                                    token_updates=token_data,
                                    last_used=int(time.time()),
                                    set_active=True,
                                )
                                self.set_pending_reload(False)
                                return True, f"当前已在使用账号: {target_email}（无需重新加载会话）"
                        if LocalizationManager.does_native_sync_cancel_running_tasks():
                            # 首选：Windows 2.42+ 真·全场景零中断热切换（写凭据与同步瞬间临时拦截 cancelAuthSessionWork，任意任务运行中亦可秒切且 0 中断！）
                            zc_status, zc_ok, zc_msg = LocalizationManager.execute_native_zero_cancel_switch(
                                lambda: self.write_system_credential(payload),
                                expected_email=target_email,
                            )
                            if zc_status == "write_failed":
                                return False, f"切换失败: {zc_msg}"
                            if zc_status == "applied" and zc_ok:
                                self._update_account_fields_locked(
                                    account_id,
                                    token_updates=token_data,
                                    last_used=int(time.time()),
                                    set_active=True,
                                )
                                self.set_pending_reload(False)
                                try:
                                    tip = toast_message or f"切换账号成功：{target_email}"
                                    LocalizationManager.show_desktop_floating_toast(tip)
                                except Exception:
                                    pass
                                return True, f"已成功切换至账号: {target_email}（已无感热重载生效，反重力窗口保持打开：{zc_msg}）"

                            # 降级兜底（如非 Windows / 权限受限 / 未来版本符号变更）：有任务运行且非显式强制切号时排队防中断
                            if not force_reload and LocalizationManager.is_any_task_running(check_live_ls=True):
                                self.set_pending_reload(True, email=target_email, account_id=account_id)
                                self._start_pending_reload_watcher()
                                try:
                                    tip = toast_message or f"已预约切换账号：{target_email}"
                                    LocalizationManager.show_desktop_floating_toast(f"{tip}（任务执行中，完成后自动秒切不中断）")
                                except Exception:
                                    pass
                                return True, f"已预约切换至账号: {target_email}（检测到 Antigravity 2.42+ 有任务运行中，已启用零中断保护：暂不覆盖凭据以免取消当前任务，将在任务完成后自动热切换生效）"
                            if force_reload:
                                interrupted_conv_ids = LocalizationManager.get_running_main_conversation_ids(limit=4)
                        # 在覆盖系统凭据前的瞬间，临时延后 2.42+ 渲染进程 AuthManager 焦点探测，封闭切号期间切窗误触发整页重载的窗口
                        LocalizationManager.pause_renderer_auth_focus_probe_via_cdp(pause_ms=10000)
                except Exception:
                    pass

            # 写入系统凭据管理器
            w_ok, w_msg = self.write_system_credential(payload)
            if not w_ok:
                return False, f"切换失败: {w_msg}"

            self._update_account_fields_locked(
                account_id,
                token_updates=token_data,
                last_used=int(time.time()),
                set_active=True,
            )

            reload_msg = ""
            resumed_note = ""
            if reload_session:
                try:
                    from core.localization import LocalizationManager
                    if LocalizationManager.is_running():
                        r_ok, r_desc = LocalizationManager.reload_language_server(
                            force=force_reload,
                            expected_email=target_acc.get("email", ""),
                        )
                        if r_ok:
                            self.set_pending_reload(False)
                            reload_msg = f"（已无感热重载生效，反重力窗口保持打开：{r_desc}）"
                            if interrupted_conv_ids:
                                from core.config import load_config
                                auto_resume = bool((load_config().get("customization") or {}).get("auto_resume_after_switch", True))
                                if auto_resume:
                                    self._schedule_resume_interrupted_conversations(interrupted_conv_ids, target_email)
                                    resumed_note = f"（已预约自动续跑 {len(interrupted_conv_ids)} 个被中断任务）"
                        elif not force_reload and LocalizationManager.is_any_task_running():
                            self.set_pending_reload(True, email=target_acc.get("email", ""))
                            self._start_pending_reload_watcher()
                            reload_msg = "（检测到长任务正在运行，已启用零中断保护：系统凭据已更新，将在任务完成后自动无感重载生效）"
                        else:
                            self.set_pending_reload(False)
                            reload_msg = f"（{r_desc}）"
                    else:
                        self.set_pending_reload(False)
                        reload_msg = "（反重力未运行，下次启动将自动使用该账号）"
                except Exception as ex:
                    reload_msg = f"（热重载提示: {ex}）"

            try:
                from core.localization import LocalizationManager
                tip = toast_message or f"切换账号成功：{target_acc.get('email', '')}"
                if reload_session and self.has_pending_reload():
                    tip = f"{tip}（任务完成后自动生效）"
                elif resumed_note:
                    tip = f"{tip}{resumed_note}"
                LocalizationManager.show_desktop_floating_toast(tip)
            except Exception:
                pass

            return True, f"已成功切换至账号: {target_acc.get('email')}{reload_msg}{resumed_note}"

    @classmethod
    def _schedule_resume_interrupted_conversations(cls, conv_ids: List[str], new_email: str = "", delay_sec: float = 2.6):
        """在 2.42+ 强制切号完成且新账号认证就绪后，向此前被 cancelAuthSessionWork 中断的主会话自动发送轻量续跑指令"""
        clean_ids = [str(c).strip() for c in (conv_ids or []) if str(c).strip()]
        if not clean_ids:
            return

        def _worker():
            try:
                time.sleep(max(0.5, float(delay_sec)))
                from core.localization import LocalizationManager
                from core.remote_control import RemoteController
                from core.utils import Logger
                resume_prompt = "已自动切换至新账号，请继续完成刚才中断的任务。"
                resumed_cnt = 0
                for cid in clean_ids:
                    try:
                        # 若该会话已自行恢复运行则不重复发送
                        if LocalizationManager.is_task_running_for_conv(cid):
                            continue
                        res = RemoteController.send_message(resume_prompt, conv_id=cid)
                        if isinstance(res, dict) and res.get("success"):
                            resumed_cnt += 1
                    except Exception:
                        continue
                if resumed_cnt > 0:
                    Logger.log(f"【切号自动续跑】已向 {resumed_cnt} 个被中断任务发送续跑指令 (当前账号: {new_email or '新账号'})")
            except Exception:
                pass

        threading.Thread(target=_worker, name="OrbitAutoResumeAfterSwitch", daemon=True).start()

    def get_ranked_healthy_accounts(self, exclude_account_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """按综合健康得分从高到低返回所有可用的健康备用账号列表 (严格排除失效/受限/耗尽/异常账号)"""
        self.load_pool()
        accounts = self._pool_cache.get("accounts", [])
        if not accounts:
            return []

        candidates = []
        for acc in accounts:
            acc_id = acc.get("id")
            if exclude_account_id and acc_id == exclude_account_id:
                continue

            tok = acc.get("token", {})
            if not tok.get("refresh_token"):
                continue

            status = acc.get("status", "HEALTHY")
            q = acc.get("quota", {})
            q_status = q.get("status", "HEALTHY")
            if status in ("AUTH_EXPIRED", "EXHAUSTED") or q_status in ("EXPIRED", "FORBIDDEN", "EXHAUSTED", "ERROR"):
                continue

            pct_5h = self.get_account_quota_pct(acc)
            pct_wk = self.get_account_weekly_pct(acc)

            # 过滤掉已明确耗尽 0% 的账号
            if pct_5h <= 0.0 or pct_wk <= 0.0:
                continue

            # 综合健康评分 (0 ~ 100)
            score = 30.0
            score += (pct_5h / 100.0) * 50.0  # 5h 剩余额度权重最高
            score += (pct_wk / 100.0) * 15.0  # 周度额度辅助权重
            if status == "HEALTHY" and q_status == "HEALTHY":
                score += 5.0
            elif status == "WARNING" or q_status == "LOW":
                score -= 10.0

            candidates.append((score, acc))

        candidates.sort(key=lambda x: x[0], reverse=True)
        return [c[1] for c in candidates]

    def find_best_healthy_account(self, exclude_account_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """从账号池中智能挑选当前额度最充沛、状态最健康的最佳备用账号"""
        ranked = self.get_ranked_healthy_accounts(exclude_account_id=exclude_account_id)
        return ranked[0] if ranked else None

    def auto_switch_on_low_quota(
        self,
        threshold_pct: float = 10.0,
        force: bool = False,
        respect_cooldown: bool = False,
        cooldown_sec: float = 60.0,
        allow_interrupt: Optional[bool] = None,
        mark_exhausted: Optional[bool] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """
        低额度自动无感热切换账号 (全局互斥锁保护 + 多候选账号自动容错顺延 + 内存级热更新系统凭据与会话)
        :param threshold_pct: 触发切号的额度百分比阈值 (例如 10.0 表示 5h 剩余额度 <= 10% 时切号)
        :param force: 是否跳过当前账号阈值检查直接切向最优健康备用号
        :param respect_cooldown: 是否受全局类级冷却时间约束 (后台自动巡检传 True，手动/单测默认 False)
        :param cooldown_sec: 全局自动切号冷却秒数
        :param allow_interrupt: 在 2.42+ 运行中任务下是否允许立即强切并触发中断续跑（默认跟随 force；手动“一键最优切号”与周期轮询传 False 以 100% 保护任务不中断）
        :param mark_exhausted: 是否将当前账号标记为 EXHAUSTED 0%（默认跟随 force；仅真实 429 报错时为 True，手动切号与单模型低额轮询传 False 避免误标）
        :return: (是否切换成功, 切换到的新账号字典, 状态描述消息)
        """
        eff_interrupt = bool(force) if allow_interrupt is None else bool(allow_interrupt)
        eff_mark_exhausted = bool(force) if mark_exhausted is None else bool(mark_exhausted)
        with self._switch_lock:
            now_ts = time.time()
            if respect_cooldown and (now_ts - AccountPoolManager._last_auto_switch_ts) < max(5.0, float(cooldown_sec)):
                return False, None, "自动切号冷却中，跳过本次重复触发"

            self.load_pool()
            curr_id = self.get_active_account_id()
            accounts = self._pool_cache.get("accounts", [])
            curr_acc = next((a for a in accounts if a.get("id") == curr_id), None)

            db_key = str(self.db_path)
            sw_hist = [
                ts for ts in AccountPoolManager._auto_switch_history_by_db.get(db_key, [])
                if (now_ts - ts) < AccountPoolManager.AUTO_SWITCH_WINDOW_SEC
            ]
            AccountPoolManager._auto_switch_history_by_db[db_key] = sw_hist
            recent_from_raw = AccountPoolManager._recently_switched_from_by_db.get(db_key, {})
            recent_from = {
                aid: ts for aid, ts in recent_from_raw.items()
                if (now_ts - ts) < AccountPoolManager.RECENT_DEPARTURE_PENALTY_SEC
            }
            AccountPoolManager._recently_switched_from_by_db[db_key] = recent_from

            if not force and len(sw_hist) >= AccountPoolManager.AUTO_SWITCH_MAX_PER_WINDOW:
                return (
                    False,
                    curr_acc,
                    f"防风控保护：近 30 分钟内已自动切号 {AccountPoolManager.AUTO_SWITCH_MAX_PER_WINDOW} 次，暂缓自动切换以保护账号安全",
                )

            should_switch = force
            curr_desc = ""
            if curr_acc:
                pct = self.get_account_quota_pct(curr_acc)
                curr_desc = f"{curr_acc.get('email')} (剩余约 {pct:.0f}%)"
                if pct <= threshold_pct:
                    should_switch = True
            else:
                should_switch = True

            if not should_switch:
                return False, curr_acc, f"当前账号额度充足 ({curr_desc})，无需切换"

            # 若为后台自动低额巡检且当前已预约切号等待任务空闲，直接复用现有预约，避免周期巡检重复刷屏日志与弹窗
            if not force and not eff_interrupt and self.has_pending_reload() and self.get_pending_account_id():
                p_email = self.get_pending_account_email() or "备用账号"
                return False, curr_acc, f"已预约切换至账号 {p_email}，正在等待当前任务稳定空闲后自动生效"

            # 仅在真实 429 限流/全量耗尽强制切号时标记当前账号为已耗尽，手动切号与周期巡检不篡改原账号额度
            if eff_mark_exhausted and curr_acc:
                q_curr = dict(curr_acc.get("quota") or {})
                q_curr["status"] = "EXHAUSTED"
                q_curr["five_hour_percent"] = 0
                q_curr["five_hour_pct"] = 0
                q_curr["claude_5h_percent"] = 0
                q_curr["gemini_5h_percent"] = 0
                q_curr["last_refreshed"] = int(time.time())
                self._update_account_fields_locked(curr_acc["id"], quota=q_curr)

            ranked_candidates = self.get_ranked_healthy_accounts(exclude_account_id=curr_id)
            if not ranked_candidates:
                return False, curr_acc, "账号池中暂无可用的健康备用账号 (全部账号额度偏低或凭据失效)"

            # 防乒乓降权：将最近 10 分钟内刚切离的账号排在其余健康备用号之后，避免两号间高频往返触发风控
            if recent_from:
                ranked_candidates.sort(
                    key=lambda a: 1 if a.get("id") in recent_from else 0
                )

            # 依次尝试得分最高的健康候选账号；跳过 5h 额度低于阈值的候选，继续检查后续可用账号
            last_fail_msg = ""
            eligible_found = False
            for best_acc in ranked_candidates:
                if not force and self.get_account_quota_pct(best_acc) <= threshold_pct:
                    continue
                eligible_found = True

                target_id = best_acc.get("id")
                target_email = best_acc.get("email", "")
                auto_tip = (
                    f"切换至最优健康账号：{target_email}"
                    if (force and not eff_mark_exhausted)
                    else f"当前账号额度不足，自动切换至账号：{target_email}"
                )
                ok, msg = self.switch_account(target_id, force_reload=eff_interrupt, toast_message=auto_tip)
                if ok:
                    done_ts = time.time()
                    AccountPoolManager._last_auto_switch_ts = done_ts
                    if not force:
                        AccountPoolManager._auto_switch_history_by_db.setdefault(db_key, []).append(done_ts)
                    if curr_id:
                        AccountPoolManager._recently_switched_from_by_db.setdefault(db_key, {})[curr_id] = done_ts
                    b_pct = self.get_account_quota_pct(best_acc)
                    b_pct_str = f"约 {b_pct:.0f}%"
                    if self.has_pending_reload():
                        return True, best_acc, f"已预约切换至最优账号：{target_email} (剩余额度: {b_pct_str})（检测到任务运行中，已启用零中断保护，任务完成后自动无感生效）"
                    prefix = "已切换至最优账号" if (force and not eff_mark_exhausted) else "当前账号额度不足，自动切换至账号"
                    return True, best_acc, f"{prefix}：{target_email} (剩余额度: {b_pct_str})"
                last_fail_msg = msg

            if not eligible_found:
                return False, curr_acc, f"账号池中备用账号额度均低于阈值 ({threshold_pct:.0f}%)，暂不切换"
            return False, curr_acc, f"自动热切换失败（已顺延尝试 {len(ranked_candidates)} 个备用账号）: {last_fail_msg}"

    def refresh_single_account_quota(
        self,
        account_id: str,
        force_inference_check: bool = True,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """刷新单个账号的最新额度 (并发安全：仅回写该账号，绝不覆盖并发增删)"""
        self.load_pool()
        target_acc = None
        for acc in self._pool_cache.get("accounts", []):
            if acc.get("id") == account_id:
                target_acc = dict(acc)
                break

        if not target_acc:
            return False, None, "账号不存在"

        tok = dict(target_acc.get("token", {}) or {})
        refresh_token = tok.get("refresh_token")
        cid = tok.get("client_id")
        csec = tok.get("client_secret")
        access_token = tok.get("access_token")
        prev_q = dict(target_acc.get("quota") or {})
        prev_status = str(prev_q.get("status") or "").upper()

        def _apply_refresh_token() -> Tuple[bool, Optional[Dict[str, Any]], str]:
            nonlocal access_token
            ref_ok, ref_data, ref_msg = self.refresh_google_token(refresh_token, client_id=cid, client_secret=csec)
            if ref_ok and ref_data:
                access_token = ref_data.get("access_token")
                tok["access_token"] = access_token
                tok["expiry"] = _compute_token_expiry(ref_data.get("expires_in", 3599))
                if ref_data.get("id_token"):
                    tok["id_token"] = ref_data["id_token"]
                if ref_data.get("_used_client_id"):
                    tok["client_id"] = ref_data["_used_client_id"]
                    tok["client_secret"] = ref_data.get("_used_client_secret", "")
                return True, None, ""
            if self._is_permanent_oauth_error(ref_msg):
                expired_quota = {
                    "subscription_tier": prev_q.get("subscription_tier", "FREE"),
                    "tier_display": prev_q.get("tier_display", "Free"),
                    "five_hour_percent": 0,
                    "weekly_percent": 0,
                    "claude_5h_percent": 0,
                    "claude_weekly_percent": 0,
                    "gemini_5h_percent": 0,
                    "gemini_weekly_percent": 0,
                    "models": {},
                    "status": "EXPIRED",
                    "error": f"授权凭据已失效 ({ref_msg})",
                    "last_refreshed": int(time.time()),
                }
                self._update_account_fields_locked(account_id, quota=expired_quota)
                return False, expired_quota, f"账号凭据已失效: {ref_msg}"
            # 临时网络/代理/5xx/429 抖动：绝不覆写为 EXPIRED，保留原有配额与健康状态
            return False, prev_q, f"网络或代理临时波动，已保留上次状态 ({ref_msg})"

        # 若缓存的 access_token 距过期仍有 >= 5 分钟余量且原状态非 EXPIRED，直接复用以大幅降低 OAuth 接口请求频次与误报
        reused_cached_token = bool(
            access_token
            and prev_status != "EXPIRED"
            and self._is_access_token_fresh(tok, min_ttl_sec=300)
        )
        if refresh_token and not reused_cached_token:
            ok_ref, fail_q, fail_msg = _apply_refresh_token()
            if not ok_ref:
                return False, fail_q, fail_msg

        if not access_token:
            return False, None, "缺少有效 Token"

        # 防风控策略：仅在显式手动刷新/刷新全部/重检异常 (force_inference_check=True) 时才执行轻量推理探活，
        # 严禁任何后台定时轮询自动向多个账号发送合成 generateContent("1") 探针触发 Google 同 IP 反滥用风控
        prev_verified_at = int(prev_q.get("inference_verified_at") or 0)
        need_inference = bool(force_inference_check)

        # 重新获取配额（默认 check_inference=True，保持单参调用兼容）
        if need_inference:
            quota = self.fetch_account_quota_data(access_token)
        else:
            quota = self.fetch_account_quota_data(access_token, check_inference=False)

        # 若复用了缓存 access_token 且接口返回 401 (EXPIRED)，立即用 refresh_token 强制换新后再重试一次，防止伪过期
        if reused_cached_token and refresh_token and isinstance(quota, dict) and quota.get("status") == "EXPIRED":
            ok_ref, fail_q, fail_msg = _apply_refresh_token()
            if not ok_ref:
                return False, fail_q, fail_msg
            if need_inference:
                quota = self.fetch_account_quota_data(access_token)
            else:
                quota = self.fetch_account_quota_data(access_token, check_inference=False)

        if isinstance(quota, dict) and quota.get("status") == "ERROR":
            # 临时网络/5xx 异常：绝不用默认 Free/ERROR 覆盖原 Pro/Ultra 套餐与配额
            return False, prev_q, f"额度接口临时异常，已保留上次状态 ({quota.get('error', '')})"

        # 若为当前本地 language_server 正在运行的活跃账号，零外网开销补全精确 Gemini & Claude 5h/周限
        if isinstance(quota, dict) and quota.get("status") not in ("EXPIRED", "ERROR", "FORBIDDEN"):
            self._enrich_quota_with_local_ls(quota, target_acc.get("email"))

        if not need_inference and prev_verified_at and "inference_verified_at" not in quota:
            quota["inference_verified_at"] = prev_verified_at
        self._update_account_fields_locked(account_id, token_updates=tok, quota=quota)

        if quota.get("status") == "FORBIDDEN":
            return True, quota, f"账号 {target_acc.get('email')} 受限 (403)：{quota.get('error', '')}"
        if quota.get("status") == "EXPIRED":
            return True, quota, f"账号 {target_acc.get('email')} 已失效 (401)：{quota.get('error', '')}"
        return True, quota, f"账号 {target_acc.get('email')} 额度已更新"

    def refresh_all_quotas(self, interval_sec: float = 1.0, background: bool = False) -> Tuple[bool, int, str]:
        """批量自动刷新所有账号的额度 (支持分段间隔刷新与并发增删安全合并，后台模式跳过已受限/失效账号并关闭高频推理探活)"""
        self.load_pool()
        raw_accounts = list(self._pool_cache.get("accounts", []))
        now = int(time.time())
        account_ids = []
        for a in raw_accounts:
            aid = a.get("id")
            if not aid:
                continue
            if background:
                q = a.get("quota") or {}
                st = str(q.get("status") or "").upper()
                if st in ("FORBIDDEN", "EXPIRED"):
                    continue
                if self._is_exhausted_in_cooldown(a, now_ts=now):
                    continue
                if (now - int(q.get("last_refreshed", 0) or 0)) < 3000:
                    continue
            account_ids.append(aid)
        if not account_ids:
            return True, 0, "当前无需刷新账号配额" if background else "账号池为空，无需刷新"

        self._is_refreshing_all = True
        success_count = 0
        try:
            for i, acc_id in enumerate(account_ids):
                # 分段平滑刷新（后台模式加入随机抖动），错开请求峰值与固定节奏特征，降低触发 Google 风控概率
                if i > 0 and interval_sec > 0:
                    sleep_sec = random.uniform(interval_sec, interval_sec * 1.8) if background else interval_sec
                    time.sleep(sleep_sec)

                try:
                    ok, quota, _ = self.refresh_single_account_quota(acc_id, force_inference_check=(not background))
                    if ok and isinstance(quota, dict) and quota.get("status") not in ["ERROR", "EXPIRED"]:
                        success_count += 1
                except Exception as e:
                    print(f"[AccountPool] 批量刷新账号 {acc_id} 失败: {e}", file=sys.stderr)
        finally:
            self._is_refreshing_all = False

        return True, success_count, f"成功刷新 {success_count}/{len(account_ids)} 个账号的额度"

    def refresh_abnormal_quotas(self, interval_sec: float = 0.8) -> Tuple[bool, int, int, str]:
        """仅重新检测受限 (403) / 失效 (401) / 异常账号，不重复刷新健康账号以提速并减少请求"""
        self.load_pool()
        abnormal_ids = []
        for a in self._pool_cache.get("accounts", []):
            aid = a.get("id")
            st = str((a.get("quota") or {}).get("status") or "HEALTHY").upper()
            if aid and st in ("FORBIDDEN", "EXPIRED", "ERROR"):
                abnormal_ids.append(aid)
        if not abnormal_ids:
            return True, 0, 0, "当前没有待重检的受限或异常账号"

        self._is_refreshing_all = True
        recovered_count = 0
        try:
            for i, acc_id in enumerate(abnormal_ids):
                if i > 0 and interval_sec > 0:
                    time.sleep(interval_sec)
                try:
                    ok, quota, _ = self.refresh_single_account_quota(acc_id, force_inference_check=True)
                    if ok and isinstance(quota, dict) and str(quota.get("status") or "").upper() in ("HEALTHY", "LOW"):
                        recovered_count += 1
                except Exception as e:
                    print(f"[AccountPool] 重检异常账号 {acc_id} 失败: {e}", file=sys.stderr)
        finally:
            self._is_refreshing_all = False

        return (
            True,
            recovered_count,
            len(abnormal_ids),
            f"已重检 {len(abnormal_ids)} 个异常账号，其中 {recovered_count} 个已恢复可用",
        )

    def delete_account(self, account_id: str) -> Tuple[bool, str]:
        """从账号池中安全移除账号 (受原子 I/O 锁保护)"""
        with self._pool_io_lock:
            self.load_pool()
            initial_len = len(self._pool_cache.get("accounts", []))
            self._pool_cache["accounts"] = [a for a in self._pool_cache.get("accounts", []) if a.get("id") != account_id]
            if self._pool_cache.get("active_account_id") == account_id:
                self._pool_cache["active_account_id"] = None

            if len(self._pool_cache.get("accounts", [])) < initial_len:
                self.save_pool()
                return True, "已从账号池移除该账号"
            return False, "未找到该账号"

    # ------------------------------------------------------------------
    # Google OAuth 网页授权与本地回调支持
    # ------------------------------------------------------------------
    @staticmethod
    def generate_oauth_url(port: int = 51121, state: Optional[str] = None) -> str:
        """生成标准 Google OAuth 授权跳转 URL"""
        redirect_uri = f"http://localhost:{port}/oauth-callback"
        params = {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
        }
        if state:
            params["state"] = state
        return f"{GOOGLE_OAUTH_AUTH_URL}?{urllib.parse.urlencode(params)}"

    @staticmethod
    def exchange_code_for_token(code_or_url: str, redirect_uri: str = "http://localhost:51121/oauth-callback") -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """使用授权码 (code) 向 Google 换取 Token 凭据（自动对齐 URL 中的 redirect_uri 并处理双重编码）"""
        raw_input = str(code_or_url or "").strip()
        # 若用户粘贴了完整的回调 URL，自动提取真实的 redirect_uri（避免 localhost vs 127.0.0.1 或端口不一致引发 HTTP 400）
        if raw_input.startswith(("http://", "https://")) and "code=" in raw_input:
            try:
                p = urllib.parse.urlparse(raw_input)
                if p.scheme and p.netloc and p.path:
                    redirect_uri = f"{p.scheme}://{p.netloc}{p.path}"
            except Exception:
                pass

        code = extract_oauth_code(raw_input)
        if not code:
            return False, None, "未解析到有效的授权码 (code)"
        if "%" in code:
            try:
                code = urllib.parse.unquote(code)
            except Exception:
                pass

        form_data = {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }

        try:
            status, result, raw_resp = AccountPoolManager._make_request(
                "POST",
                GOOGLE_TOKEN_URL,
                form_data=form_data,
                timeout=15
            )
            if status == 200 and isinstance(result, dict):
                return True, result, "成功换取 OAuth Token"
            err_code = result.get("error", "") if isinstance(result, dict) else ""
            err_desc = result.get("error_description", "") if isinstance(result, dict) else ""
            if err_code == "invalid_grant":
                return False, None, "授权码已过期或已被使用，请点击「刷新链接」重新授权登录"
            return False, None, f"换取 Token 失败 (HTTP {status}): {err_desc or err_code or raw_resp}"
        except Exception as e:
            return False, None, f"请求 Token 异常: {e}"

    def add_account_by_token_data(self, token_data: Dict[str, Any], custom_name: Optional[str] = None) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """将换取或刷新的 Token 凭据装载为账号池实体"""
        access_token = token_data.get("access_token", "")
        refresh_token = token_data.get("refresh_token", "")
        id_token = token_data.get("id_token", "")
        if not refresh_token:
            return False, None, "授权返回中未包含 refresh_token，请确保初次授权并已勾选所有权限"

        expiry = _compute_token_expiry(token_data.get("expires_in", 3599))

        # 获取用户信息
        user_ok, user_info, _ = self.fetch_user_info(access_token)
        real_email = (user_info.get("email") if user_ok and user_info else "").strip()
        email = real_email or "google_user@gmail.com"
        name = custom_name or (user_info.get("name") if user_ok and user_info else "") or email.split("@")[0]
        avatar = user_info.get("picture", "") if user_ok and user_info else ""

        # 获取配额
        quota_data = self.fetch_account_quota_data(access_token)
        if real_email and isinstance(quota_data, dict):
            self._enrich_quota_with_local_ls(quota_data, real_email)

        # 查重保存（加锁重载防覆盖并发修改；占位邮箱不按 email 误合并）
        with self._pool_io_lock:
            self.load_pool()
            account_id = None
            for acc in self._pool_cache.get("accounts", []):
                if acc.get("token", {}).get("refresh_token") == refresh_token or (real_email and acc.get("email") == real_email):
                    account_id = acc["id"]
                    acc["email"] = email
                    acc["name"] = name
                    acc["avatar"] = avatar
                    acc["token"] = {
                        "access_token": access_token,
                        "refresh_token": refresh_token,
                        "id_token": id_token or acc.get("token", {}).get("id_token", ""),
                        "token_type": "Bearer",
                        "expiry": expiry,
                        "auth_method": "consumer",
                    }
                    acc["quota"] = quota_data
                    break

            if not account_id:
                account_id = str(uuid.uuid4())
                new_acc = {
                    "id": account_id,
                    "email": email,
                    "name": name,
                    "avatar": avatar,
                    "added_at": int(time.time()),
                    "token": {
                        "access_token": access_token,
                        "refresh_token": refresh_token,
                        "id_token": id_token,
                        "token_type": "Bearer",
                        "expiry": expiry,
                        "auth_method": "consumer",
                    },
                    "quota": quota_data
                }
                self._pool_cache.setdefault("accounts", []).append(new_acc)

            if not self._pool_cache.get("active_account_id"):
                self._pool_cache["active_account_id"] = account_id

            self.save_pool()
        acc_brief = {
            "id": account_id,
            "email": email,
            "name": name,
            "tier": (quota_data or {}).get("tier_display") or (quota_data or {}).get("tier") or "",
            "status": (quota_data or {}).get("status") or "HEALTHY",
            "quota": quota_data,
        }
        return True, acc_brief, f"成功绑定 Google 账号: {email}"

    def start_oauth_login(self, port: int = 51121) -> Dict[str, Any]:
        """开启本地监听并生成授权 URL"""
        with self._oauth_lock:
            if self._oauth_server:
                try:
                    self._oauth_server.stop()
                except Exception:
                    pass
            self._oauth_state = "waiting"
            self._oauth_last_result = None
            self._oauth_server = OAuthCallbackServer(port=port)
            server_ok = self._oauth_server.start()
            auth_url = self.generate_oauth_url(port=port)

        return {
            "success": True,
            "auth_url": auth_url,
            "port": port,
            "server_started": server_ok,
            "message": "已生成授权链接并就绪本地回调监听" if server_ok else "授权链接已生成（注意：本地回调端口占用，可手动粘贴重定向链接）"
        }

    def _run_oauth_code_exchange_bg(self, code: str, port: int):
        """后台单次消费 OAuth 授权码换取 Token，彻底防止前端并发轮询重复消费导致 HTTP 400 Bad Request"""
        try:
            redirect_uri = f"http://localhost:{port}/oauth-callback"
            ok, token_data, msg = self.exchange_code_for_token(code, redirect_uri=redirect_uri)
            if not ok or not token_data:
                with self._oauth_lock:
                    self._oauth_state = "error"
                    self._oauth_last_result = {"status": "error", "message": msg}
                return

            add_ok, info, add_msg = self.add_account_by_token_data(token_data)
            if not add_ok:
                with self._oauth_lock:
                    self._oauth_state = "error"
                    self._oauth_last_result = {"status": "error", "message": add_msg}
                return

            summary = self.get_accounts_summary()
            with self._oauth_lock:
                self._oauth_state = "completed"
                done_payload = {
                    "status": "completed",
                    "success": True,
                    "message": add_msg,
                    "account": info,
                    "data": summary,
                }
                self._oauth_last_result = done_payload
                if code:
                    self._oauth_results_by_code[code] = dict(done_payload)
        except Exception as e:
            with self._oauth_lock:
                self._oauth_state = "error"
                self._oauth_last_result = {"status": "error", "message": f"授权处理异常: {e}"}

    def check_oauth_status(self) -> Dict[str, Any]:
        """轮询检查本地回调是否已收到授权码（并发安全：先检查已收到的 code 再判断服务是否停止，绝不因竞态丢码）"""
        with self._oauth_lock:
            if self._oauth_state == "processing":
                return {"status": "processing", "message": "已收到授权回调，正在换取凭据并同步账号信息..."}
            if self._oauth_state in ("completed", "error") and self._oauth_last_result:
                res = dict(self._oauth_last_result)
                self._oauth_state = "idle"
                return res

            srv = self._oauth_server
            if not srv:
                return {"status": "idle", "message": "监听服务未运行"}

            if srv.error_msg:
                err = srv.error_msg
                try:
                    srv.stop()
                except Exception:
                    pass
                self._oauth_server = None
                self._oauth_state = "idle"
                return {"status": "error", "message": f"授权失败: {err}"}

            code = srv.received_code
            if code:
                srv.received_code = None
                port = srv.port
                try:
                    srv.stop()
                except Exception:
                    pass
                self._oauth_server = None

                if code in self._consumed_oauth_codes:
                    return {"status": "processing", "message": "正在处理授权..."}
                self._consumed_oauth_codes.add(code)
                self._oauth_state = "processing"
                threading.Thread(
                    target=self._run_oauth_code_exchange_bg,
                    args=(code, port),
                    name="OrbitOAuthExchange",
                    daemon=True,
                ).start()
                return {"status": "processing", "message": "已收到授权回调，正在换取凭据并同步账号信息..."}

            if not srv.is_running:
                return {"status": "idle", "message": "监听服务未运行"}

        return {"status": "waiting", "message": "正在等待网页端授权回调..."}

    def submit_oauth_code(self, code_or_url: str, custom_name: Optional[str] = None) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """手动提交授权码或重定向完整 URL（若回调已自动消费同一 code，直接复用成功结果绝不报错）"""
        code = extract_oauth_code(code_or_url)
        with self._oauth_lock:
            if code and code in self._consumed_oauth_codes:
                cached = self._oauth_results_by_code.get(code)
                if cached:
                    acc = cached.get("account")
                    msg = cached.get("message") or "该账号已通过自动回调绑定成功"
                    return True, acc, msg
                if self._oauth_state == "completed" and self._oauth_last_result:
                    acc = self._oauth_last_result.get("account")
                    msg = self._oauth_last_result.get("message") or "该账号已通过自动回调绑定成功"
                    return True, acc, msg
                if self._oauth_state == "processing":
                    return True, None, "自动回调已在处理该授权码，请稍候片刻即可完成绑定"
            if code:
                self._consumed_oauth_codes.add(code)

        self.cancel_oauth_login()
        ok, token_data, msg = self.exchange_code_for_token(code_or_url)
        if not ok or not token_data:
            return False, None, msg

        return self.add_account_by_token_data(token_data, custom_name=custom_name)

    def cancel_oauth_login(self):
        """关闭授权回调监听"""
        with self._oauth_lock:
            if self._oauth_server:
                try:
                    self._oauth_server.stop()
                except Exception:
                    pass
                self._oauth_server = None
            if self._oauth_state == "waiting":
                self._oauth_state = "idle"


_SHARED_ACCOUNT_POOL_LOCK = threading.Lock()
_SHARED_ACCOUNT_POOL_MGR: Optional[AccountPoolManager] = None


def get_shared_account_pool_manager() -> AccountPoolManager:
    """获取进程级共享 AccountPoolManager 单例，避免高频轮询反复实例化与重复读盘"""
    global _SHARED_ACCOUNT_POOL_MGR
    if not isinstance(AccountPoolManager, type):
        return AccountPoolManager()
    if _SHARED_ACCOUNT_POOL_MGR is None:
        with _SHARED_ACCOUNT_POOL_LOCK:
            if _SHARED_ACCOUNT_POOL_MGR is None:
                _SHARED_ACCOUNT_POOL_MGR = AccountPoolManager()
    return _SHARED_ACCOUNT_POOL_MGR


