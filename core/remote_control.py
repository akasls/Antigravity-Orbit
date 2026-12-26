"""
Antigravity Orbit 远程网页控制引擎 (Remote Web Control Engine)
提供：
1. HMAC-SHA256 会话鉴权与防爆破限速 (RemoteAuthManager)
2. 会话列表/增量对话流读取与 CDP 实时操控 Antigravity (RemoteController)
3. Cloudflare Quick Tunnel 一键公网 HTTPS 隧道与自动安装 (CloudflareTunnelManager)
"""

import os
import re
import sys
import hmac
import json
import time
import base64
import shutil
import socket
import hashlib
import secrets
import sqlite3
import platform
import threading
import subprocess
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import BRAIN_DIR, DB_PATH, load_config, get_canonical_config_file
from .utils import Logger


# ------------------------------------------------------------------
# 1. 安全鉴权与防爆破限速
# ------------------------------------------------------------------
class RemoteAuthManager:
    COOKIE_NAME = "orbit_remote_session"
    SESSION_TTL_SEC = 7 * 86400
    MAX_FAILED_ATTEMPTS = 5
    LOCKOUT_SEC = 60

    def __init__(self):
        self._lock = threading.Lock()
        self._failed_attempts: Dict[str, List[float]] = {}
        self._audit_events: List[Dict[str, Any]] = self._load_audit_events()
        self._server_salt = self._load_or_create_salt()
        self._alert_callback = None

    def set_alert_callback(self, callback):
        """注册远程安全告警回调（由监控守护进程注入，避免测试或离线调用误触发外部推送）"""
        with self._lock:
            self._alert_callback = callback

    @staticmethod
    def get_audit_file() -> Path:
        return get_canonical_config_file().parent / "remote_audit.json"

    @classmethod
    def _load_audit_events(cls) -> List[Dict[str, Any]]:
        try:
            f = cls.get_audit_file()
            if not f.exists():
                return []
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, list):
                valid = [e for e in data if isinstance(e, dict) and e.get("event")]
                return valid[-20:]
        except Exception:
            pass
        return []

    @classmethod
    def _save_audit_events(cls, events: List[Dict[str, Any]]):
        try:
            f = cls.get_audit_file()
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(
                json.dumps(events[-20:], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @staticmethod
    def _load_or_create_salt() -> str:
        try:
            salt_file = get_canonical_config_file().parent / ".remote_salt"
            if salt_file.exists():
                val = salt_file.read_text(encoding="utf-8").strip()
                if len(val) >= 32:
                    return val
            val = secrets.token_hex(32)
            salt_file.parent.mkdir(parents=True, exist_ok=True)
            salt_file.write_text(val, encoding="utf-8")
            return val
        except Exception:
            return secrets.token_hex(32)

    def rotate_salt(self, client_key: str = "localhost", detail: str = "已手动下线全部远程设备") -> str:
        """轮换签名密钥，立即使所有已登录远程设备会话失效"""
        new_salt = secrets.token_hex(32)
        with self._lock:
            self._server_salt = new_salt
            self._audit_events.append({
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "client": str(client_key or "localhost"),
                "event": "revoke_all",
                "detail": str(detail or "已手动下线全部远程设备"),
            })
            self._audit_events = self._audit_events[-20:]
            snapshot = list(self._audit_events)
        try:
            salt_file = get_canonical_config_file().parent / ".remote_salt"
            salt_file.parent.mkdir(parents=True, exist_ok=True)
            salt_file.write_text(new_salt, encoding="utf-8")
        except Exception:
            pass
        self._save_audit_events(snapshot)
        Logger.log("[RemoteAuth] 已轮换远程会话密钥，全部旧设备已下线")
        return new_salt

    def _record_audit(self, client_key: str, event: str, detail: str):
        with self._lock:
            self._audit_events.append({
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "client": str(client_key or "unknown"),
                "event": event,
                "detail": detail,
            })
            self._audit_events = self._audit_events[-20:]
            snapshot = list(self._audit_events)
        self._save_audit_events(snapshot)

    def get_security_status(self) -> Dict[str, Any]:
        with self._lock:
            events = list(reversed(self._audit_events))
        return {"success": True, "events": events[:8]}

    def _get_signing_key(self, password: str) -> bytes:
        return hashlib.sha256(f"{self._server_salt}:{password}".encode("utf-8")).digest()

    def issue_session_token(self, password: str) -> str:
        exp = int(time.time()) + self.SESSION_TTL_SEC
        nonce = secrets.token_hex(8)
        payload = f"{exp}.{nonce}"
        sig = hmac.new(self._get_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str, password: str) -> bool:
        if not token or not password:
            return False
        parts = str(token).strip().split(".")
        if len(parts) != 3:
            return False
        exp_str, nonce, sig = parts
        if not exp_str.isdigit():
            return False
        if int(exp_str) < int(time.time()):
            return False
        payload = f"{exp_str}.{nonce}"
        expected = hmac.new(self._get_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)

    def verify_password(self, input_password: str, configured_password: str, client_key: str = "default") -> Tuple[bool, str]:
        if not configured_password:
            return False, "尚未在 Orbit 设置中配置远程访问密码"
        now = time.time()
        with self._lock:
            hist = [ts for ts in self._failed_attempts.get(client_key, []) if now - ts < self.LOCKOUT_SEC]
            if len(hist) >= self.MAX_FAILED_ATTEMPTS:
                self._failed_attempts[client_key] = hist
                wait_sec = max(1, int(self.LOCKOUT_SEC - (now - hist[0])))
                return False, f"密码错误次数过多，请在 {wait_sec} 秒后重试"

        if hmac.compare_digest(str(input_password or ""), str(configured_password)):
            with self._lock:
                self._failed_attempts.pop(client_key, None)
            self._record_audit(client_key, "login_ok", "密码校验通过")
            return True, "登录成功"

        with self._lock:
            hist = [ts for ts in self._failed_attempts.get(client_key, []) if now - ts < self.LOCKOUT_SEC]
            hist.append(now)
            self._failed_attempts[client_key] = hist
            remain = max(0, self.MAX_FAILED_ATTEMPTS - len(hist))
        self._record_audit(client_key, "login_fail", f"密码错误（剩余 {remain} 次）")
        if remain == 0:
            Logger.log(f"[RemoteAuth] 安全告警：来源 {client_key} 连续输错密码 {self.MAX_FAILED_ATTEMPTS} 次，已触发 60 秒锁定")
            try:
                from core.localization import LocalizationManager
                LocalizationManager.show_desktop_floating_toast(
                    f"远程安全提醒：{client_key} 连续输错访问密码，已临时锁定 60 秒"
                )
            except Exception:
                pass
            cb = None
            with self._lock:
                cb = self._alert_callback
            if callable(cb):
                def _fire_alert():
                    try:
                        cb(str(client_key or "unknown"), self.MAX_FAILED_ATTEMPTS, self.LOCKOUT_SEC)
                    except Exception:
                        pass
                threading.Thread(target=_fire_alert, name="OrbitRemoteSecAlert", daemon=True).start()
        return False, f"访问密码错误（剩余尝试次数：{remain}）"

    @classmethod
    def extract_token_from_headers(cls, headers) -> str:
        auth_hdr = headers.get("Authorization") or ""
        if auth_hdr.lower().startswith("bearer "):
            return auth_hdr[7:].strip()
        cookie_hdr = headers.get("Cookie") or ""
        for item in cookie_hdr.split(";"):
            k, _, v = item.strip().partition("=")
            if k.strip() == cls.COOKIE_NAME:
                return v.strip()
        return ""


_AUTH_MANAGER = RemoteAuthManager()


def get_auth_manager() -> RemoteAuthManager:
    return _AUTH_MANAGER


def _normalize_custom_public_url(raw: str) -> str:
    """规范化用户自定义的固定公网访问地址（自动补全 https:// 与 /remote）"""
    val = str(raw or "").strip()
    if not val:
        return ""
    if not val.startswith(("http://", "https://")):
        val = "https://" + val
    val = val.rstrip("/")
    if not val.endswith("/remote"):
        val = f"{val}/remote"
    return val


# ------------------------------------------------------------------
# 2. Cloudflare Quick Tunnel 一键公网 HTTPS 隧道管理（独立常驻，重启不换域名）
# ------------------------------------------------------------------
class CloudflareTunnelManager:
    DOWNLOAD_URL_WIN = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    URL_REGEX = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
    RATE_LIMIT_MESSAGE = "Cloudflare 临时隧道接口触发 429 频控限流，已自动退避等待恢复，建议配置固定自定义公网域名避免限流"

    @staticmethod
    def _is_rate_limit_log(text: str) -> bool:
        low = str(text or "").lower()
        return (
            "status 429" in low
            or "429 too many requests" in low
            or "too many requests" in low
            or "http 429" in low
            or ("rate limit" in low and "429" in low)
        )

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._external_pid: int = 0
        self._public_url: str = ""
        self._last_error: str = ""
        self._port: int = 49222

    @classmethod
    def get_state_file(cls) -> Path:
        return get_canonical_config_file().parent / "remote_tunnel.json"

    @classmethod
    def get_log_file(cls) -> Path:
        return get_canonical_config_file().parent / "cloudflared.log"

    @staticmethod
    def _is_pid_cloudflared(pid: int) -> bool:
        if not pid or pid <= 0:
            return False
        try:
            import psutil
            if not psutil.pid_exists(pid):
                return False
            p = psutil.Process(pid)
            if not p.is_running() or p.status() == psutil.STATUS_ZOMBIE:
                return False
            name = (p.name() or "").lower()
            return "cloudflared" in name
        except Exception:
            return False

    def _save_state(self, pid: int, port: int, url: str):
        try:
            st_file = self.get_state_file()
            st_file.parent.mkdir(parents=True, exist_ok=True)
            st_file.write_text(
                json.dumps({"pid": int(pid), "port": int(port), "url": str(url), "updated_at": time.time()}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _clear_state(self):
        try:
            st_file = self.get_state_file()
            if st_file.exists():
                st_file.unlink()
        except Exception:
            pass

    def _try_adopt_existing(self, port: int = 49222) -> bool:
        """若之前独立运行的 cloudflared 仍在存活，直接接管复用原进程与原公网 URL（服务重启不换域名）"""
        try:
            st_file = self.get_state_file()
            if not st_file.exists():
                return False
            data = json.loads(st_file.read_text(encoding="utf-8"))
            pid = int(data.get("pid") or 0)
            url = str(data.get("url") or "").strip()
            saved_port = int(data.get("port") or 0)
            if saved_port != int(port) or not url or not self._is_pid_cloudflared(pid):
                return False
            with self._lock:
                self._external_pid = pid
                self._public_url = url
                self._port = int(port)
                self._last_error = ""
            return True
        except Exception:
            return False

    @classmethod
    def get_local_bin_path(cls) -> Path:
        exe_name = "cloudflared.exe" if platform.system().lower() == "windows" else "cloudflared"
        return get_canonical_config_file().parent / "bin" / exe_name

    @classmethod
    def find_cloudflared(cls) -> Optional[Path]:
        found = shutil.which("cloudflared")
        if found:
            return Path(found)
        local_bin = cls.get_local_bin_path()
        if local_bin.exists() and local_bin.is_file() and local_bin.stat().st_size > 1_000_000:
            return local_bin
        return None

    @classmethod
    def download_cloudflared(cls) -> Tuple[bool, str]:
        if platform.system().lower() != "windows":
            return False, "请先通过系统包管理器安装 cloudflared（例如 brew install cloudflared）"
        target = cls.get_local_bin_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".exe.tmp")
        try:
            import requests
            from core.account_pool import AccountPoolManager

            proxy_url = AccountPoolManager._get_proxy_url()
            proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
            Logger.log(f"[RemoteTunnel] 正在下载 cloudflared 官方二进制 ({'经代理' if proxy_url else '直连'})...")
            with requests.get(cls.DOWNLOAD_URL_WIN, proxies=proxies, stream=True, timeout=60, allow_redirects=True) as resp:
                if resp.status_code != 200:
                    return False, f"下载 cloudflared 失败: HTTP {resp.status_code}"
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
            if tmp.stat().st_size < 1_000_000:
                tmp.unlink(missing_ok=True)
                return False, "下载的 cloudflared 文件不完整，请检查网络后重试"
            os.replace(str(tmp), str(target))
            Logger.log(f"[RemoteTunnel] cloudflared 已就绪: {target}")
            return True, "cloudflared 已自动下载就绪"
        except Exception as e:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            return False, f"自动下载 cloudflared 失败: {e}"

    def is_running(self, port: int = 49222) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            ext_pid = self._external_pid
        if ext_pid > 0:
            if self._is_pid_cloudflared(ext_pid):
                return True
            with self._lock:
                self._external_pid = 0
                self._public_url = ""
        return self._try_adopt_existing(port=port)

    def start(self, port: int = 49222, auto_download: bool = True) -> Dict[str, Any]:
        cfg = load_config()
        custom = cfg.get("customization", {})
        if not custom.get("remote_access_enabled", False):
            return {"success": False, "message": "请先开启「启用远程网页控制」并设置访问密码后再启动公网隧道"}
        if not str(custom.get("remote_access_password", "")).strip():
            return {"success": False, "message": "安全保护：启动公网隧道前必须先设置远程访问密码"}

        # 1. 优先复用已存活的独立 cloudflared 进程，确保服务重启/更新后公网 URL 保持不变
        if self.is_running(port=int(port)):
            with self._lock:
                if self._public_url:
                    return {
                        "success": True,
                        "reused": True,
                        "url_changed": False,
                        "message": "公网隧道已在运行中（已复用原公网地址）",
                        "url": self._public_url,
                        "remote_url": f"{self._public_url}/remote",
                    }

        prev_url = ""
        try:
            st_file = self.get_state_file()
            if st_file.exists():
                prev_url = str(json.loads(st_file.read_text(encoding="utf-8")).get("url") or "").strip()
        except Exception:
            pass

        bin_path = self.find_cloudflared()
        if not bin_path and auto_download:
            dl_ok, dl_msg = self.download_cloudflared()
            if not dl_ok:
                return {"success": False, "message": dl_msg}
            bin_path = self.find_cloudflared()

        if not bin_path:
            return {"success": False, "message": "未找到 cloudflared，请先安装或点击一键启动自动下载"}

        self._terminate_processes()
        log_file = self.get_log_file()
        log_file.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(bin_path),
            "tunnel",
            "--protocol",
            "http2",
            "--url",
            f"http://127.0.0.1:{int(port)}",
            "--no-autoupdate",
        ]
        log_fp = open(log_file, "wb")
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": log_fp,
            "stdin": subprocess.DEVNULL,
        }
        if platform.system().lower() == "windows":
            # 独立进程组 + 无控制台窗口，确保 Orbit 重启时 cloudflared 继续存活不换域名
            detached_flag = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            new_group_flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | new_group_flag | detached_flag
        else:
            kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except Exception as e:
            try:
                log_fp.close()
            except Exception:
                pass
            return {"success": False, "message": f"启动 cloudflared 失败: {e}"}
        finally:
            try:
                log_fp.close()
            except Exception:
                pass

        with self._lock:
            self._proc = proc
            self._external_pid = proc.pid
            self._public_url = ""
            self._last_error = ""
            self._port = int(port)

        # 等待公网地址写入日志（最多 18 秒）
        deadline = time.time() + 18.0
        while time.time() < deadline:
            try:
                txt = log_file.read_text(encoding="utf-8", errors="ignore")
                m = self.URL_REGEX.search(txt)
                if m:
                    pub = m.group(0)
                    with self._lock:
                        self._public_url = pub
                        self._last_error = ""
                    self._save_state(proc.pid, int(port), pub)
                    Logger.log(f"[RemoteTunnel] 公网 HTTPS 隧道已建立: {pub}/remote")
                    try:
                        c = load_config()
                        c.setdefault("customization", {})["remote_tunnel_enabled"] = True
                        from core.config import save_config
                        save_config(c)
                    except Exception:
                        pass
                    return {
                        "success": True,
                        "reused": False,
                        "url_changed": bool(prev_url and prev_url != pub),
                        "message": "Cloudflare 公网 HTTPS 隧道已启动！",
                        "url": pub,
                        "remote_url": f"{pub}/remote",
                    }
            except Exception:
                pass
            if proc.poll() is not None:
                raw_log = ""
                err_tail = ""
                try:
                    raw_log = log_file.read_text(encoding="utf-8", errors="ignore")
                    lines = [ln.strip() for ln in raw_log.splitlines() if ln.strip()]
                    if lines:
                        err_tail = lines[-1][-180:]
                except Exception:
                    pass
                if self._is_rate_limit_log(raw_log):
                    with self._lock:
                        self._last_error = self.RATE_LIMIT_MESSAGE
                    return {"success": False, "rate_limited": True, "message": self.RATE_LIMIT_MESSAGE}
                with self._lock:
                    self._last_error = err_tail or f"cloudflared 提前退出 (code={proc.returncode})"
                return {"success": False, "message": self._last_error}
            time.sleep(0.35)

        raw_timeout_log = ""
        try:
            raw_timeout_log = log_file.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            pass
        # 超时后主动终止残留的 cloudflared 子进程，避免产生孤儿进程占用内存与端口
        if proc.poll() is None:
            self._terminate_processes()
        if self._is_rate_limit_log(raw_timeout_log):
            with self._lock:
                self._last_error = self.RATE_LIMIT_MESSAGE
            return {"success": False, "rate_limited": True, "message": self.RATE_LIMIT_MESSAGE}
        return {
            "success": False,
            "message": self._last_error or "等待 Cloudflare 分配公网域名超时，请检查网络连接",
        }

    def _terminate_processes(self):
        with self._lock:
            proc = self._proc
            ext_pid = self._external_pid
            self._proc = None
            self._external_pid = 0
            self._public_url = ""
            self._last_error = ""
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if ext_pid > 0 and self._is_pid_cloudflared(ext_pid):
            try:
                import psutil
                p = psutil.Process(ext_pid)
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    import psutil
                    psutil.Process(ext_pid).kill()
                except Exception:
                    pass

    def stop(self, persist: bool = True) -> Dict[str, Any]:
        # 服务重启/退出时 (persist=False) 保持独立 cloudflared 存活，避免公网 URL 变更
        if not persist:
            return {"success": True, "message": "保持公网隧道后台常驻以维持原访问地址"}

        self._terminate_processes()
        self._clear_state()
        Logger.log("[RemoteTunnel] 公网隧道已停止")
        try:
            c = load_config()
            if c.get("customization", {}).get("remote_tunnel_enabled"):
                c.setdefault("customization", {})["remote_tunnel_enabled"] = False
                from core.config import save_config
                save_config(c)
        except Exception:
            pass
        return {"success": True, "message": "公网隧道已停止"}

    def get_status(self, port: int = 49222) -> Dict[str, Any]:
        running = self.is_running(port=int(port))
        with self._lock:
            url = self._public_url if running else ""
            err = self._last_error if not url else ""
        lan_ip = RemoteController.get_lan_ip()
        cfg_custom = load_config().get("customization", {})
        custom_url = _normalize_custom_public_url(cfg_custom.get("remote_custom_public_url", ""))
        tunnel_remote_url = f"{url}/remote" if url else ""
        remote_url = custom_url or tunnel_remote_url
        lan_url = f"http://{lan_ip}:{port}/remote" if lan_ip else ""
        qr_target = remote_url or (lan_url if (cfg_custom.get("remote_access_enabled") and cfg_custom.get("remote_allow_lan")) else "")
        qr_svg = generate_qr_svg(qr_target) if qr_target else ""
        return {
            "running": running,
            "installed": self.find_cloudflared() is not None,
            "url": url,
            "tunnel_remote_url": tunnel_remote_url,
            "custom_public_url": custom_url,
            "remote_url": remote_url,
            "local_url": f"http://127.0.0.1:{port}/remote",
            "lan_url": lan_url,
            "qr_target_url": qr_target,
            "qr_svg": qr_svg,
            "error": err,
        }


def generate_qr_svg(text: str) -> str:
    """使用本机 qrcode 库纯本地生成高清内联 SVG 二维码（零外网请求、零临时文件）"""
    val = str(text or "").strip()
    if not val:
        return ""
    try:
        import qrcode
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=1,
            border=2,
        )
        qr.add_data(val)
        qr.make(fit=True)
        matrix = qr.get_matrix()
        size = len(matrix)
        rects = []
        for r_idx, row in enumerate(matrix):
            for c_idx, cell in enumerate(row):
                if cell:
                    rects.append(f"M{c_idx},{r_idx}h1v1h-1z")
        path_d = "".join(rects)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
            f'width="140" height="140" shape-rendering="crispEdges">'
            f'<rect width="{size}" height="{size}" fill="#ffffff"/>'
            f'<path d="{path_d}" fill="#18181b"/>'
            f'</svg>'
        )
    except Exception:
        return ""


_TUNNEL_MANAGER = CloudflareTunnelManager()


def get_tunnel_manager() -> CloudflareTunnelManager:
    return _TUNNEL_MANAGER


# ------------------------------------------------------------------
# 3. 会话读取与 Electron CDP 远程操控
# ------------------------------------------------------------------
class RemoteController:
    _ls_cache_lock = threading.Lock()
    _ls_cache_ts: float = 0.0
    _ls_cache_info: Optional[Dict[str, Any]] = None
    _ui_state_lock = threading.Lock()
    _queue_lock = threading.Lock()
    _queue_cond = threading.Condition(_queue_lock)
    _pending_send_queue: Dict[str, List[Dict[str, Any]]] = {}
    _queue_worker_started: bool = False
    _queue_loaded_path: str = ""
    _traj_sum_cache_lock = threading.Lock()
    _traj_sum_cache_ts: float = 0.0
    _traj_sum_cache_data: Optional[Dict[str, Any]] = None
    _transcript_cache_lock = threading.Lock()
    _transcript_cache: Dict[str, Dict[str, Any]] = {}
    _TRANSCRIPT_CACHE_MAX = 16
    _title_state_lock = threading.Lock()
    _CJK_RE = re.compile(r"[\u4e00-\u9fff]")
    _TITLE_PLACEHOLDER_SET = {
        "new conversation", "untitled conversation", "untitled", "new chat", "conversation",
    }

    @staticmethod
    def _get_antigravity_app_storage_path() -> Optional[Path]:
        """定位 Antigravity 桌面端 app_storage.json（跨平台）"""
        candidates: List[Path] = []
        sys_name = platform.system().lower()
        if sys_name == "windows":
            appdata = os.environ.get("APPDATA")
            if appdata:
                candidates.append(Path(appdata) / "Antigravity" / "app_storage.json")
            candidates.append(Path.home() / "AppData" / "Roaming" / "Antigravity" / "app_storage.json")
        elif sys_name == "darwin":
            candidates.append(Path.home() / "Library" / "Application Support" / "Antigravity" / "app_storage.json")
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            if xdg:
                candidates.append(Path(xdg) / "Antigravity" / "app_storage.json")
            candidates.append(Path.home() / ".config" / "Antigravity" / "app_storage.json")
        for p in candidates:
            try:
                if p.exists() and p.is_file():
                    return p
            except Exception:
                continue
        return None

    @staticmethod
    def _normalize_section_token(raw: str) -> str:
        val = str(raw or "").strip()
        if not val:
            return ""
        if val.lower().startswith("file://"):
            unq = urllib.parse.unquote(val)
            if unq.lower().startswith("file:///"):
                local_path = unq[8:] if (os.name == "nt" and len(unq) > 9 and unq[9] == ":") else unq[7:]
            else:
                local_path = unq[7:] if len(unq) > 7 else ""
            if local_path:
                return "uri:" + os.path.normcase(os.path.normpath(local_path))
        return "raw:" + val.lower()

    @classmethod
    def _read_desktop_collapsed_sections(cls) -> Tuple[set, float]:
        """读取桌面端 Antigravity 的项目折叠集合及 app_storage.json 更新时间"""
        tokens = set()
        mtime = 0.0
        p = cls._get_antigravity_app_storage_path()
        if not p:
            return tokens, mtime
        try:
            mtime = float(p.stat().st_mtime)
            raw_obj = json.loads(p.read_text(encoding="utf-8", errors="ignore") or "{}")
            if not isinstance(raw_obj, dict):
                return tokens, mtime
            sec = raw_obj.get("sidebar_collapsed_sections")
            if isinstance(sec, str):
                sec = json.loads(sec) if sec.strip() else []
            if isinstance(sec, list):
                for item in sec:
                    tok = cls._normalize_section_token(str(item or ""))
                    if tok:
                        tokens.add(tok)
        except Exception:
            pass
        return tokens, mtime

    @staticmethod
    def _is_project_collapsed_in_desktop(
        proj_name: str,
        project_ids: set,
        ws_paths: set,
        desktop_tokens: set,
    ) -> bool:
        if not desktop_tokens:
            return False
        for pid in project_ids:
            if pid and f"raw:{pid.strip().lower()}" in desktop_tokens:
                return True
        for ws in ws_paths:
            if ws:
                norm_ws = "uri:" + os.path.normcase(os.path.normpath(ws))
                if norm_ws in desktop_tokens:
                    return True
        clean_name = str(proj_name or "").strip().lower()
        if clean_name and f"raw:{clean_name}" in desktop_tokens:
            return True
        return False

    @staticmethod
    def _get_remote_ui_state_file() -> Path:
        return get_canonical_config_file().parent / ".remote_ui_state.json"

    @classmethod
    def _load_ui_state_unlocked(cls) -> Dict[str, Any]:
        p = cls._get_remote_ui_state_file()
        try:
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8", errors="ignore") or "{}")
                if isinstance(data, dict):
                    return {
                        "project_overrides": data.get("project_overrides") if isinstance(data.get("project_overrides"), dict) else {},
                        "read_mtimes": data.get("read_mtimes") if isinstance(data.get("read_mtimes"), dict) else {},
                        "pending_send_queue": data.get("pending_send_queue") if isinstance(data.get("pending_send_queue"), dict) else {},
                    }
        except Exception:
            pass
        return {"project_overrides": {}, "read_mtimes": {}, "pending_send_queue": {}}

    @classmethod
    def _save_ui_state_unlocked(cls, state_data: Dict[str, Any]) -> None:
        p = cls._get_remote_ui_state_file()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            rm = state_data.get("read_mtimes") or {}
            if isinstance(rm, dict) and len(rm) > 600:
                sorted_items = sorted(rm.items(), key=lambda kv: int(kv[1] or 0), reverse=True)[:500]
                state_data["read_mtimes"] = dict(sorted_items)
            tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")
            tmp.write_text(json.dumps(state_data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(str(tmp), str(p))
        except Exception:
            pass

    @classmethod
    def _group_project_meta(cls, conversations: List[Dict[str, Any]]) -> Dict[str, Tuple[set, set]]:
        grouped: Dict[str, Tuple[set, set]] = {}
        for c in conversations:
            if not isinstance(c, dict):
                continue
            pname = str(c.get("project_name") or "未关联工程").strip() or "未关联工程"
            if pname not in grouped:
                grouped[pname] = (set(), set())
            pid = str(c.get("project_id") or "").strip()
            ws = str(c.get("workspace_path") or "").strip()
            if pid:
                grouped[pname][0].add(pid)
            if ws:
                grouped[pname][1].add(ws)
        return grouped

    @classmethod
    def get_remote_ui_state(cls, conversations: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """聚合 Antigravity 桌面端项目折叠状态、网页端覆盖记录与跨端已读时间戳"""
        convs = conversations if conversations is not None else cls.list_conversations(limit=40)
        grouped = cls._group_project_meta(convs)
        desktop_tokens, app_mtime = cls._read_desktop_collapsed_sections()

        with cls._ui_state_lock:
            ui_state = cls._load_ui_state_unlocked()
            overrides = ui_state.get("project_overrides", {})
            read_mtimes = ui_state.get("read_mtimes", {})
            dirty = False

            collapsed_projects: List[str] = []
            seen_names = set(grouped.keys()) | set(overrides.keys())
            for pname in sorted(seen_names):
                pids, wps = grouped.get(pname, (set(), set()))
                desktop_now = cls._is_project_collapsed_in_desktop(pname, pids, wps, desktop_tokens)
                ov = overrides.get(pname)
                if isinstance(ov, dict):
                    ov_ts = float(ov.get("ts") or 0.0)
                    prev_desk = bool(ov.get("desktop_collapsed", False))
                    if app_mtime > ov_ts and desktop_now != prev_desk:
                        # 桌面端在网页端之后显式切换了该项目折叠状态 -> 以桌面端最新状态为准
                        overrides.pop(pname, None)
                        dirty = True
                        eff_collapsed = desktop_now
                    else:
                        eff_collapsed = bool(ov.get("collapsed", desktop_now))
                else:
                    eff_collapsed = desktop_now

                if eff_collapsed:
                    collapsed_projects.append(pname)

            if dirty:
                ui_state["project_overrides"] = overrides
                cls._save_ui_state_unlocked(ui_state)

            clean_read = {}
            for k, v in read_mtimes.items():
                try:
                    clean_read[str(k)] = int(v or 0)
                except Exception:
                    continue

            return {
                "collapsed_projects": collapsed_projects,
                "read_mtimes": clean_read,
                "desktop_synced": bool(app_mtime > 0),
            }

    @classmethod
    def update_remote_ui_state(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        """更新远程网页端项目折叠状态或已读基线并持久化至服务端"""
        if not isinstance(payload, dict):
            return {"success": False, "message": "无效请求体"}
        action = str(payload.get("action") or "").strip().lower()
        convs = cls.list_conversations(limit=40)
        grouped = cls._group_project_meta(convs)
        desktop_tokens, _ = cls._read_desktop_collapsed_sections()

        with cls._ui_state_lock:
            ui_state = cls._load_ui_state_unlocked()
            overrides = ui_state.setdefault("project_overrides", {})
            read_mtimes = ui_state.setdefault("read_mtimes", {})
            changed = False

            if action == "toggle_project":
                pname = str(payload.get("project_name") or "").strip()
                if pname:
                    collapsed = bool(payload.get("collapsed"))
                    pids, wps = grouped.get(pname, (set(), set()))
                    desktop_now = cls._is_project_collapsed_in_desktop(pname, pids, wps, desktop_tokens)
                    if collapsed == desktop_now:
                        if pname in overrides:
                            overrides.pop(pname, None)
                            changed = True
                    else:
                        overrides[pname] = {
                            "collapsed": collapsed,
                            "ts": time.time(),
                            "desktop_collapsed": desktop_now,
                        }
                        changed = True
            elif action == "mark_read":
                cid = str(payload.get("conv_id") or "").strip()
                try:
                    mt = max(0, int(payload.get("mtime") or 0))
                except Exception:
                    mt = 0
                if cid and mt > int(read_mtimes.get(cid) or 0):
                    read_mtimes[cid] = mt
                    changed = True
            elif action == "mark_read_batch":
                items = payload.get("read_mtimes")
                if isinstance(items, dict):
                    for cid_raw, mt_raw in items.items():
                        cid = str(cid_raw or "").strip()
                        if not cid:
                            continue
                        try:
                            mt = max(0, int(mt_raw or 0))
                        except Exception:
                            continue
                        if mt > int(read_mtimes.get(cid) or 0):
                            read_mtimes[cid] = mt
                            changed = True
            else:
                return {"success": False, "message": f"未知 action: {action}"}

            if changed:
                cls._save_ui_state_unlocked(ui_state)

        return {"success": True, **cls.get_remote_ui_state(conversations=convs)}

    @classmethod
    def _get_cached_ls_info(cls, ttl_sec: float = 30.0) -> Optional[Dict[str, Any]]:
        """缓存本机 language_server 进程与端口信息 (10s TTL)，避免每次 HTTP 请求都扫描 psutil 导致卡顿"""
        now = time.time()
        with cls._ls_cache_lock:
            if cls._ls_cache_info is not None and (now - cls._ls_cache_ts) < ttl_sec:
                return cls._ls_cache_info
        from core.localization import LocalizationManager
        info = LocalizationManager.get_live_language_server_info()
        with cls._ls_cache_lock:
            cls._ls_cache_info = info
            cls._ls_cache_ts = time.time()
        return info

    @staticmethod
    def get_lan_ip() -> str:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.3)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return ""

    @staticmethod
    def _decode_workspace_project(raw_uris: Any) -> Tuple[str, str]:
        if not raw_uris:
            return "", ""
        try:
            uris = json.loads(raw_uris) if isinstance(raw_uris, str) else raw_uris
            if isinstance(uris, list) and uris:
                decoded = urllib.parse.unquote(str(uris[0]))
                if decoded.startswith("file:///"):
                    local_path = decoded[8:] if (os.name == "nt" and len(decoded) > 9 and decoded[9] == ":") else decoded[7:]
                else:
                    local_path = decoded.replace("file://", "")
                norm = os.path.normpath(local_path)
                return Path(norm).name or norm, norm
        except Exception:
            pass
        return "", ""

    @classmethod
    def _invalidate_ls_cache(cls):
        with cls._ls_cache_lock:
            cls._ls_cache_info = None
            cls._ls_cache_ts = 0.0

    @classmethod
    def _call_ls_rpc(cls, service_method: str, payload: Dict[str, Any], timeout: float = 2.0) -> Tuple[int, Optional[Dict[str, Any]], str]:
        """通用调用本机 language_server ConnectRPC (支持 HTTPS/HTTP 自动回退，连接/鉴权失败自动失效缓存重连一次)"""
        try:
            import ssl

            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            ctx = ssl._create_unverified_context()
            opener_no_proxy = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx),
            )
            last_code = 0
            last_err = ""
            for attempt in range(2):
                ls_info = cls._get_cached_ls_info(ttl_sec=0.0 if attempt > 0 else 30.0)
                if not ls_info or not ls_info.get("port") or not ls_info.get("csrf"):
                    return 0, None, "未检测到运行中的 Antigravity language_server"

                port = int(ls_info["port"])
                csrf = str(ls_info["csrf"])
                headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                    "x-codeium-csrf-token": csrf,
                }
                attempt_code = 0
                attempt_err = ""
                pref_scheme = str(ls_info.get("scheme") or "").strip().lower()
                schemes = ("http", "https") if pref_scheme == "http" else ("https", "http")
                for scheme in schemes:
                    url = f"{scheme}://127.0.0.1:{port}/{service_method}"
                    try:
                        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                        with opener_no_proxy.open(req, timeout=timeout) as resp:
                            raw = resp.read().decode("utf-8", errors="ignore")
                            data = json.loads(raw) if raw.strip() else {}
                            return resp.status, data, ""
                    except urllib.error.HTTPError as he:
                        raw = ""
                        try:
                            raw = he.read().decode("utf-8", errors="ignore")
                        except Exception:
                            pass
                        attempt_code = he.code
                        attempt_err = raw[:240]
                        break
                    except Exception as ex:
                        attempt_err = str(ex)
                        continue
                last_code = attempt_code
                last_err = attempt_err
                # 连接失败或 CSRF/鉴权失效 (401/403) 时立即清理过期缓存，重扫一次 language_server 进程再试
                if attempt == 0 and attempt_code in (0, 401, 403):
                    cls._invalidate_ls_cache()
                    continue
                return attempt_code, None, attempt_err or "连接 language_server 失败"
            return last_code, None, last_err or "连接 language_server 失败"
        except Exception as e:
            return 0, None, str(e)

    @classmethod
    def _call_ls_conversation_service(cls, method: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """调用本机 language_server 的 product.v1.ConversationService"""
        code, data, _ = cls._call_ls_rpc(f"product.v1.ConversationService/{method}", payload, timeout=1.5)
        if code == 200 and isinstance(data, dict):
            return data
        return None

    @staticmethod
    def _resolve_project_display(proj_name: str, project_id: str = "") -> str:
        name = str(proj_name or "").strip()
        if name:
            return name
        if str(project_id or "").strip().lower() == "outside-of-project":
            return "未关联工程"
        return "未关联工程"

    @classmethod
    def _load_db_project_maps(cls) -> Tuple[Dict[str, Tuple[str, str]], Dict[str, Tuple[str, str]]]:
        """从 conversation_summaries.db 同时构建 conversation_id 与 project_id -> (project_name, workspace_path) 映射"""
        cid_map: Dict[str, Tuple[str, str]] = {}
        pid_map: Dict[str, Tuple[str, str]] = {}
        if not DB_PATH.exists():
            return cid_map, pid_map
        try:
            with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)) as con:
                cur = con.cursor()
                try:
                    cur.execute("SELECT conversation_id, project_id, workspace_uris FROM conversation_summaries;")
                    rows = cur.fetchall()
                    has_pid = True
                except sqlite3.OperationalError:
                    cur.execute("SELECT conversation_id, workspace_uris FROM conversation_summaries;")
                    rows = cur.fetchall()
                    has_pid = False
                for row in rows:
                    if has_pid:
                        cid, pid, raw_uris = row
                    else:
                        cid, raw_uris = row
                        pid = ""
                    decoded = cls._decode_workspace_project(raw_uris)
                    if cid:
                        cid_map[str(cid)] = decoded
                    pid_s = str(pid or "").strip()
                    if pid_s and pid_s.lower() != "outside-of-project" and decoded[0] and pid_s not in pid_map:
                        pid_map[pid_s] = decoded
        except Exception:
            pass
        return cid_map, pid_map

    @classmethod
    def _load_db_workspace_map(cls) -> Dict[str, Tuple[str, str]]:
        """从 conversation_summaries.db 构建 conversation_id -> (project_name, workspace_path) 映射"""
        cid_map, _ = cls._load_db_project_maps()
        return cid_map

    @classmethod
    def list_conversations(cls, limit: int = 40, only_archived: bool = False) -> List[Dict[str, Any]]:
        """读取主会话列表（支持筛选未归档或已归档会话，精准剔除子代理）"""
        ws_map, pid_map = cls._load_db_project_maps()

        # 1. 优先调用本机 language_server 官方接口，支持 includeArchived 参数精准区分归档状态
        ls_resp = cls._call_ls_conversation_service(
            "ListConversations",
            {"pageSize": min(100, max(20, int(limit) * (2 if only_archived else 1))), "includeArchived": bool(only_archived)},
        )
        if isinstance(ls_resp, dict) and isinstance(ls_resp.get("conversations"), list):
            result: List[Dict[str, Any]] = []
            for c in ls_resp["conversations"]:
                if not isinstance(c, dict):
                    continue
                cid = str(c.get("id") or "").strip()
                if not cid:
                    continue
                ann = c.get("annotations") or {}
                is_arch = bool(ann.get("archived"))
                if only_archived and not is_arch:
                    continue
                if not only_archived and is_arch:
                    continue
                meta = c.get("metadata") or {}
                if meta.get("parentConversationId"):
                    continue
                st = c.get("state") or {}
                title = (ann.get("title") or st.get("summary") or "").strip()
                if not title:
                    continue
                proj_id = str(meta.get("projectId") or "").strip()
                proj_name, ws_path = ws_map.get(cid, ("", ""))
                if not proj_name and proj_id and proj_id.lower() != "outside-of-project":
                    proj_name, ws_path = pid_map.get(proj_id, ("", ""))
                run_state = str(st.get("runState") or "")
                is_running = run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
                t_path = BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl"
                mtime = 0
                try:
                    if t_path.exists():
                        mtime = int(t_path.stat().st_mtime)
                except Exception:
                    pass
                result.append({
                    "id": cid,
                    "title": title,
                    "project_name": cls._resolve_project_display(proj_name, proj_id),
                    "project_id": proj_id,
                    "workspace_path": ws_path,
                    "status": "running" if is_running else "idle",
                    "is_running": is_running,
                    "archived": is_arch,
                    "updated_at": str(st.get("updateTime") or ""),
                    "mtime": mtime,
                })
                if len(result) >= limit:
                    break
            return result

        if only_archived:
            return []

        # 2. 兜底：language_server 未运行时从本地 SQLite 读取（过滤子代理与无标题内部会话）
        if not DB_PATH.exists():
            return []
        rows = []
        try:
            with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)) as con:
                cur = con.cursor()
                try:
                    cur.execute(
                        "SELECT conversation_id, title, status, not_fully_idle, workspace_uris, last_modified_time, parent_conversation_id, nesting_depth, agent_name, project_id "
                        "FROM conversation_summaries ORDER BY COALESCE(last_modified_time, '') DESC, rowid DESC LIMIT ?;",
                        (max(1, min(200, int(limit) * 3)),),
                    )
                    has_hierarchy = True
                except sqlite3.OperationalError:
                    cur.execute(
                        "SELECT conversation_id, title, status, not_fully_idle, workspace_uris "
                        "FROM conversation_summaries ORDER BY rowid DESC LIMIT ?;",
                        (max(1, min(200, int(limit) * 2)),),
                    )
                    has_hierarchy = False
                rows = cur.fetchall()
        except Exception:
            return []

        result = []
        for row in rows:
            if has_hierarchy:
                conv_id, title, status, not_fully_idle, workspace_uris, updated_at, parent_id, depth, agent_name, row_proj_id = row
                if (parent_id and str(parent_id).strip()) or int(depth or 0) > 0 or (agent_name and str(agent_name).strip()):
                    continue
            else:
                conv_id, title, status, not_fully_idle, workspace_uris = row
                updated_at = ""
                row_proj_id = ""

            clean_title = (title or "").strip()
            # 无标题的通常是浏览器/工具子代理会话，跳过
            if not conv_id or not clean_title:
                continue
            proj_id_s = str(row_proj_id or "").strip()
            proj_name, ws_path = cls._decode_workspace_project(workspace_uris)
            if not proj_name and proj_id_s and proj_id_s.lower() != "outside-of-project":
                proj_name, ws_path = pid_map.get(proj_id_s, ("", ""))
            is_running = bool(status == "CASCADE_RUN_STATUS_RUNNING" or not_fully_idle)
            t_path = BRAIN_DIR / str(conv_id) / ".system_generated" / "logs" / "transcript.jsonl"
            mtime = 0
            try:
                if t_path.exists():
                    mtime = int(t_path.stat().st_mtime)
            except Exception:
                pass
            result.append({
                "id": str(conv_id),
                "title": clean_title,
                "project_name": cls._resolve_project_display(proj_name, proj_id_s),
                "project_id": proj_id_s,
                "workspace_path": ws_path,
                "status": "running" if is_running else "idle",
                "is_running": is_running,
                "updated_at": str(updated_at or ""),
                "mtime": mtime,
            })
            if len(result) >= limit:
                break

        result.sort(key=lambda x: (1 if x["is_running"] else 0, x["mtime"]), reverse=True)
        return result

    _BRAIN_IMAGE_MIME = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }

    @classmethod
    def _brain_asset_url_if_inside(cls, conv_id: str, raw_ref: str) -> Optional[str]:
        """若本地路径或 file:/// URI 指向当前会话 brain/<conv_id>/ 内的合法图片，返回鉴权访问 URL"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return None
        s = str(raw_ref or "").strip()
        if not s:
            return None
        if s.lower().startswith("file:///"):
            s = urllib.parse.unquote(s[8:])
            # macOS/Linux file:///Users/... 需保留前导 /
            if os.name != "nt" and not s.startswith("/"):
                s = "/" + s
        elif s.lower().startswith("file://"):
            s = urllib.parse.unquote(s[7:])
        try:
            conv_root = (BRAIN_DIR / cid).resolve()
            target = Path(s).resolve()
            if target.suffix.lower() not in cls._BRAIN_IMAGE_MIME:
                return None
            if not target.is_relative_to(conv_root):
                return None
            rel = target.relative_to(conv_root).as_posix()
            return f"/api/remote/brain_asset?conv_id={urllib.parse.quote(cid)}&rel={urllib.parse.quote(rel)}"
        except Exception:
            return None

    @classmethod
    def _parse_transcript_line(
        cls,
        raw_line: str,
        conv_id: str = "",
    ) -> Tuple[Optional[int], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        raw = raw_line.strip()
        if not raw:
            return None, None, None
        try:
            obj = json.loads(raw)
        except Exception:
            return None, None, None
        if not isinstance(obj, dict):
            return None, None, None
        s_idx = obj.get("step_index")
        if s_idx is None:
            return None, None, None
        try:
            s_idx = int(s_idx)
        except Exception:
            return None, None, None

        src = obj.get("source") or ""
        mtype = obj.get("type") or ""
        raw_content = (obj.get("content") or "").strip()
        content = raw_content
        status = obj.get("status") or ""

        role = ""
        if src == "USER" or mtype == "USER_INPUT":
            # 提取用户上传的图片附件路径（位于 <ADDITIONAL_METADATA> 中）
            uploaded_img_md: List[str] = []
            if conv_id and "<ADDITIONAL_METADATA>" in raw_content:
                m_meta = re.search(r"<ADDITIONAL_METADATA>([\s\S]*?)</ADDITIONAL_METADATA>", raw_content)
                if m_meta:
                    for line_m in m_meta.group(1).splitlines():
                        mm = re.match(r"^\s*-\s+(.+?\.(?:png|jpe?g|gif|webp|svg))\s*$", line_m.strip(), re.IGNORECASE)
                        if mm:
                            u = cls._brain_asset_url_if_inside(conv_id, mm.group(1).strip())
                            if u:
                                uploaded_img_md.append(f"![附件图片]({u})")
            raw_content = content
            m_req = re.search(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", raw_content)
            if m_req:
                content = m_req.group(1).strip()
            else:
                if raw_content.lstrip().startswith("The following is a <SYSTEM_MESSAGE>") or raw_content.lstrip().startswith("<SYSTEM_MESSAGE>"):
                    return s_idx, obj, None
                content = re.sub(
                    r"<(?:ADDITIONAL_METADATA|SYSTEM_MESSAGE|CONTEXT_SUMMARY|BROWSER_HOST_FACTS)>[\s\S]*?</(?:ADDITIONAL_METADATA|SYSTEM_MESSAGE|CONTEXT_SUMMARY|BROWSER_HOST_FACTS)>",
                    "",
                    raw_content,
                ).strip()
            if uploaded_img_md:
                content = (content + "\n\n" + "\n".join(uploaded_img_md)).strip()
            if not content or content.startswith("The following is a <SYSTEM_MESSAGE>"):
                return s_idx, obj, None
            role = "user"
        elif mtype == "ERROR_MESSAGE" or (
            status == "ERROR"
            and mtype not in ("GENERIC", "VIEW_FILE", "READ_FILE", "EDIT_FILE", "WRITE_FILE", "CODE_ACTION", "RUN_COMMAND", "TOOL_RESULT")
            and not content.startswith("Created At:")
            and "Encountered error in step execution:" not in content
        ):
            if not content:
                return s_idx, obj, None
            role = "error"
        elif src == "MODEL" and mtype == "PLANNER_RESPONSE":
            content = re.sub(r"<thought>[\s\S]*?</thought>", "", content).strip()

            def _repl_img(match: re.Match) -> str:
                alt = (match.group(1) or "图片").strip() or "图片"
                ref = (match.group(2) or "").strip()
                asset_url = cls._brain_asset_url_if_inside(conv_id, ref)
                if asset_url:
                    return f"![{alt}]({asset_url})"
                return ""

            # 先处理内嵌图片（保留本会话 brain 内图片为安全鉴权链接，剔除其它本地路径图片）
            content = re.sub(r"!\[([^\]]*)\]\((file:///[^)]+|/[^)]+|[A-Za-z]:[/\\][^)]+)\)", _repl_img, content)
            # 再将剩余本地文件链接转为行内代码标签
            content = re.sub(r"\[([^\]]+)\]\(file:///[^)]+\)", r"`\1`", content).strip()
            if not content:
                return s_idx, obj, None
            role = "assistant"
        else:
            return s_idx, obj, None

        return s_idx, obj, {
            "step": s_idx,
            "role": role,
            "text": content[:8000],
            "created_at": obj.get("created_at") or "",
        }

    @staticmethod
    def _extract_pending_prompt(last_raw_obj: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not isinstance(last_raw_obj, dict):
            return None
        tcs = last_raw_obj.get("tool_calls") or []
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            tc_name = tc.get("name") or ""
            tc_args = tc.get("args") or {}
            if tc_name == "ask_question" and isinstance(tc_args, dict):
                raw_q = tc_args.get("questions")
                try:
                    q_list = json.loads(raw_q) if isinstance(raw_q, str) else raw_q
                    if isinstance(q_list, list) and q_list:
                        q0 = q_list[0] if isinstance(q_list[0], dict) else {}
                        opts = [str(o) for o in (q0.get("options") or []) if o]
                        return {
                            "type": "ask_question",
                            "question": str(q0.get("question") or "请选择一项继续"),
                            "options": opts[:8],
                        }
                except Exception:
                    pass
            elif tc_name in ("write_file", "edit_file") and isinstance(tc_args, dict):
                def _has_rf(obj: Any) -> bool:
                    if isinstance(obj, str):
                        s = obj.strip()
                        if (len(s) >= 2 and s[0] in '{["' and s[-1] in '}]"') or s in ("true", "false"):
                            try:
                                obj = json.loads(s)
                            except Exception:
                                return False
                    if isinstance(obj, dict):
                        for k, v in obj.items():
                            if k == "RequestFeedback":
                                if v is True or (isinstance(v, str) and v.strip().lower() == "true"):
                                    return True
                            if _has_rf(v):
                                return True
                    return False

                if _has_rf(tc_args):
                    return {
                        "type": "feedback",
                        "question": "已生成待确认方案，是否继续执行？",
                        "options": ["继续执行", "需要调整"],
                    }
        return None

    @staticmethod
    def _unquote_tool_arg(raw_val: Any) -> str:
        if raw_val is None:
            return ""
        if isinstance(raw_val, str):
            s = raw_val.strip()
            if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
                try:
                    decoded = json.loads(s)
                    if isinstance(decoded, str):
                        return decoded.strip()
                except Exception:
                    pass
            return s
        return str(raw_val).strip()

    @staticmethod
    def _parse_iso_ts(raw_ts: Any) -> int:
        s = str(raw_ts or "").strip()
        if not s:
            return 0
        try:
            from datetime import datetime
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            return int(datetime.fromisoformat(s).timestamp())
        except Exception:
            return 0

    @classmethod
    def _new_turn_progress(cls, started_ts: int = 0) -> Dict[str, Any]:
        return {
            "started_ts": int(started_ts or 0),
            "last_activity_ts": int(started_ts or 0),
            "turn_steps": 0,
            "focus": "",
            "current_action": "",
            "steps": [],
            "recent_actions": [],
            "subagent_roles": [],
            "bg_commands": 0,
        }

    @classmethod
    def _update_turn_progress(cls, prog: Dict[str, Any], obj: Dict[str, Any], parsed_msg: Optional[Dict[str, Any]]) -> None:
        if not isinstance(obj, dict):
            return
        src = obj.get("source") or ""
        mtype = obj.get("type") or ""
        ts = cls._parse_iso_ts(obj.get("created_at"))

        # 新的真实用户输入 -> 重置本轮进度追踪
        if parsed_msg and parsed_msg.get("role") == "user":
            prog["started_ts"] = ts or int(time.time())
            prog["last_activity_ts"] = prog["started_ts"]
            prog["turn_steps"] = 0
            prog["focus"] = ""
            prog["current_action"] = ""
            prog["steps"] = []
            prog["recent_actions"] = []
            prog["subagent_roles"] = []
            prog["bg_commands"] = 0
            return

        if src == "USER" or mtype == "USER_INPUT":
            return

        prog["turn_steps"] = int(prog.get("turn_steps") or 0) + 1
        if ts > int(prog.get("last_activity_ts") or 0):
            prog["last_activity_ts"] = ts
        if not prog.get("started_ts") and ts > 0:
            prog["started_ts"] = ts

        tcs = obj.get("tool_calls")
        if not isinstance(tcs, list):
            return

        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            name = str(tc.get("name") or "").strip()
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            if not name:
                continue

            if name == "update_steps":
                raw_steps = args.get("steps")
                parsed_steps = None
                try:
                    parsed_steps = json.loads(raw_steps) if isinstance(raw_steps, str) else raw_steps
                except Exception:
                    parsed_steps = None
                if isinstance(parsed_steps, list):
                    clean_steps = []
                    for st_item in parsed_steps[:12]:
                        if not isinstance(st_item, dict):
                            continue
                        title = str(st_item.get("title") or "").strip()
                        st_val = str(st_item.get("status") or "pending").strip().lower()
                        if title:
                            clean_steps.append({"title": title[:120], "status": st_val})
                    if clean_steps:
                        prog["steps"] = clean_steps
                continue

            if name == "update_focus":
                foc = cls._unquote_tool_arg(args.get("focus"))
                if foc:
                    prog["focus"] = foc[:140]
                continue

            label = ""
            kind = "tool"
            if name in ("read_file", "view_file", "view_file_outline", "view_code_item"):
                p_val = cls._unquote_tool_arg(args.get("Path") or args.get("AbsolutePath"))
                base = Path(p_val.replace("\\", "/")).name if p_val else ""
                label = f"读取 {base}" if base else "读取文件"
                kind = "read"
            elif name in ("edit_file", "replace_file_content", "multi_replace_file_content"):
                p_val = cls._unquote_tool_arg(args.get("Path") or args.get("TargetFile"))
                base = Path(p_val.replace("\\", "/")).name if p_val else ""
                label = f"编辑 {base}" if base else "编辑代码"
                kind = "edit"
            elif name in ("write_file", "write_to_file"):
                p_val = cls._unquote_tool_arg(args.get("Path") or args.get("TargetFile"))
                base = Path(p_val.replace("\\", "/")).name if p_val else ""
                label = f"写入 {base}" if base else "写入文件"
                kind = "write"
            elif name == "run_command":
                summary = cls._unquote_tool_arg(args.get("toolSummary"))
                if not summary:
                    cmd = cls._unquote_tool_arg(args.get("CommandLine"))
                    summary = (cmd[:36] + "...") if len(cmd) > 36 else cmd
                label = f"执行命令：{summary}" if summary else "执行终端命令"
                kind = "cmd"
                prog["bg_commands"] = int(prog.get("bg_commands") or 0) + 1
            elif name in ("invoke_subagent", "send_message"):
                role_s = cls._unquote_tool_arg(args.get("Role") or args.get("TypeName"))
                label = f"运行子代理：{role_s}" if role_s else "调度子代理"
                kind = "agent"
                if name == "invoke_subagent":
                    roles = prog.setdefault("subagent_roles", [])
                    r_lbl = (role_s or "子代理")[:40]
                    if r_lbl not in roles:
                        roles.append(r_lbl)
                        if len(roles) > 6:
                            del roles[:-6]
            elif name in ("search_web", "read_url_content"):
                q_s = cls._unquote_tool_arg(args.get("query") or args.get("Url"))
                label = f"联网检索：{q_s[:32]}" if q_s else "联网检索"
                kind = "web"
            elif name in ("grep_search", "find_by_name", "list_dir"):
                label = "检索项目代码"
                kind = "read"
            elif name in ("ask_question",):
                label = "等待用户确认"
                kind = "wait"
            else:
                label = f"执行 {name}"
                kind = "tool"

            if label:
                prog["current_action"] = label
                rec = prog.setdefault("recent_actions", [])
                if not rec or rec[-1].get("label") != label:
                    rec.append({"label": label[:80], "kind": kind, "ts": ts})
                    if len(rec) > 6:
                        del rec[:-6]

    @classmethod
    def _load_transcript_cached(cls, cid: str, t_path: Path) -> Tuple[List[Dict[str, Any]], int, Optional[Dict[str, Any]], Dict[str, Any]]:
        """按 (path, mtime_ns, size) 缓存并用字节偏移增量解析 transcript.jsonl（同步提取本轮实时进度与步骤清单）"""
        st = t_path.stat()
        path_str = str(t_path)
        mtime_ns = int(st.st_mtime_ns)
        size = int(st.st_size)

        with cls._transcript_cache_lock:
            entry = cls._transcript_cache.get(cid)
            if (
                entry
                and entry["path"] == path_str
                and entry["mtime_ns"] == mtime_ns
                and entry["size"] == size
                and "turn_progress" in entry
            ):
                entry["ts"] = time.time()
                return (
                    list(entry.get("ret_msgs", entry["all_msgs"])),
                    int(entry.get("ret_max_step", entry["max_step"])),
                    entry.get("ret_pending_prompt", entry["pending_prompt"]),
                    cls._clone_turn_progress(entry.get("ret_progress", entry["turn_progress"])),
                )

            # 增量追加场景：同一文件体积增大且已有合法偏移，仅 seek 读新增完整行
            can_inc = (
                entry is not None
                and entry["path"] == path_str
                and size > entry["size"]
                and 0 <= entry["offset"] <= size
                and "turn_progress" in entry
            )
            if can_inc:
                all_msgs = list(entry["all_msgs"])
                max_step = int(entry["max_step"])
                last_raw_obj = entry["last_raw_obj"]
                turn_progress = cls._clone_turn_progress(entry["turn_progress"])
                start_off = int(entry["offset"])
            else:
                all_msgs = []
                max_step = -1
                last_raw_obj = None
                turn_progress = cls._new_turn_progress()
                start_off = 0

        with open(t_path, "rb") as f:
            if start_off > 0:
                f.seek(start_off)
            chunk = f.read()

        if chunk:
            last_nl = chunk.rfind(b"\n")
            if last_nl >= 0:
                complete_bytes = chunk[: last_nl + 1]
                new_offset = start_off + last_nl + 1
                trailing_bytes = chunk[last_nl + 1 :]
            else:
                complete_bytes = b""
                new_offset = start_off
                trailing_bytes = chunk

            if complete_bytes:
                for line_str in complete_bytes.decode("utf-8", errors="replace").splitlines():
                    s_idx, obj, parsed_msg = cls._parse_transcript_line(line_str, conv_id=cid)
                    if s_idx is not None:
                        last_raw_obj = obj
                        if s_idx > max_step:
                            max_step = s_idx
                        if parsed_msg is not None:
                            all_msgs.append(parsed_msg)
                        cls._update_turn_progress(turn_progress, obj, parsed_msg)

            # 兼容文件末尾无换行符的完整 JSON 行：仅合入本次返回快照，绝不写入缓存态（缓存 offset 停在 trailing 之前，防止下次增量读取重复追加）
            ret_msgs = list(all_msgs)
            ret_max_step = max_step
            ret_last_raw_obj = last_raw_obj
            ret_progress = cls._clone_turn_progress(turn_progress)
            if trailing_bytes.strip():
                s_idx, obj, parsed_msg = cls._parse_transcript_line(trailing_bytes.decode("utf-8", errors="replace"), conv_id=cid)
                if s_idx is not None:
                    ret_last_raw_obj = obj
                    if s_idx > ret_max_step:
                        ret_max_step = s_idx
                    if parsed_msg is not None:
                        ret_msgs.append(parsed_msg)
                    cls._update_turn_progress(ret_progress, obj, parsed_msg)
        else:
            new_offset = start_off
            ret_msgs = list(all_msgs)
            ret_max_step = max_step
            ret_last_raw_obj = last_raw_obj
            ret_progress = cls._clone_turn_progress(turn_progress)

        cached_pending_prompt = cls._extract_pending_prompt(last_raw_obj)
        ret_pending_prompt = cls._extract_pending_prompt(ret_last_raw_obj)

        with cls._transcript_cache_lock:
            cls._transcript_cache[cid] = {
                "path": path_str,
                "mtime_ns": mtime_ns,
                "size": size,
                "offset": new_offset,
                "all_msgs": all_msgs,
                "max_step": max_step,
                "last_raw_obj": last_raw_obj,
                "pending_prompt": cached_pending_prompt,
                "turn_progress": cls._clone_turn_progress(turn_progress),
                "ret_msgs": list(ret_msgs),
                "ret_max_step": ret_max_step,
                "ret_pending_prompt": ret_pending_prompt,
                "ret_progress": cls._clone_turn_progress(ret_progress),
                "ts": time.time(),
            }
            if len(cls._transcript_cache) > cls._TRANSCRIPT_CACHE_MAX:
                oldest_cid = min(cls._transcript_cache.items(), key=lambda kv: kv[1].get("ts", 0))[0]
                if oldest_cid != cid:
                    cls._transcript_cache.pop(oldest_cid, None)

        return ret_msgs, ret_max_step, ret_pending_prompt, ret_progress

    @staticmethod
    def _clone_turn_progress(tp: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "started_ts": int(tp.get("started_ts") or 0),
            "last_activity_ts": int(tp.get("last_activity_ts") or 0),
            "turn_steps": int(tp.get("turn_steps") or 0),
            "focus": str(tp.get("focus") or ""),
            "current_action": str(tp.get("current_action") or ""),
            "steps": [dict(s) for s in (tp.get("steps") or [])],
            "recent_actions": [dict(a) for a in (tp.get("recent_actions") or [])],
            "subagent_roles": list(tp.get("subagent_roles") or []),
            "bg_commands": int(tp.get("bg_commands") or 0),
        }

    @staticmethod
    def _count_running_child_subagents(cid: str) -> int:
        """检查 SQLite 数据库中当前主会话下是否有正在运行的子代理"""
        if not cid:
            return 0
        try:
            if not DB_PATH.exists():
                return 0
            with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.0)) as con:
                cur = con.cursor()
                cols = {r[1] for r in cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                cnt = 0
                if "parent_conversation_id" in cols:
                    row = cur.execute(
                        "SELECT COUNT(*) FROM conversation_summaries WHERE parent_conversation_id = ? AND (status = 'CASCADE_RUN_STATUS_RUNNING' OR COALESCE(not_fully_idle, 0) != 0);",
                        (cid,),
                    ).fetchone()
                    cnt = int(row[0] or 0) if row else 0
            return cnt
        except Exception:
            return 0

    _artifact_count_cache: Dict[str, Tuple[int, float, int]] = {}

    @classmethod
    def _get_cached_artifact_count(cls, conv_id: str) -> int:
        """按目录 mtime_ns + 6s 短 TTL 缓存产物数量，避免 2.2s 远程轮询反复 os.walk 与读盘"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return 0
        conv_dir = BRAIN_DIR / cid
        try:
            st = conv_dir.stat()
            mtime_ns = st.st_mtime_ns
        except Exception:
            return 0
        now_ts = time.time()
        cached = cls._artifact_count_cache.get(cid)
        if cached and cached[0] == mtime_ns and (now_ts - cached[1]) < 6.0:
            return cached[2]
        cnt = len((cls.list_conversation_artifacts(cid).get("artifacts") or []))
        if len(cls._artifact_count_cache) > 128:
            cls._artifact_count_cache.clear()
        cls._artifact_count_cache[cid] = (mtime_ns, now_ts, cnt)
        return cnt

    @classmethod
    def list_conversation_artifacts(cls, conv_id: str) -> Dict[str, Any]:
        """列出指定会话目录下生成的交付件 Markdown 文档（严格限定于 brain/<conv_id>/ 内）"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return {"success": False, "message": "无效的会话 ID", "artifacts": []}
        conv_dir = BRAIN_DIR / cid
        if not conv_dir.exists() or not conv_dir.is_dir():
            return {"success": True, "conv_id": cid, "artifacts": []}
        skip_dirs = {".system_generated", ".user_uploaded", "scratch", "browser_sandbox"}
        items: List[Dict[str, Any]] = []
        try:
            conv_root = conv_dir.resolve()
            for root_s, dirs, files in os.walk(conv_root):
                dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
                root_p = Path(root_s)
                # 限制深度不超过 2 层，防止误扫嵌套大目录
                try:
                    depth = len(root_p.relative_to(conv_root).parts)
                except Exception:
                    depth = 99
                if depth > 2:
                    dirs[:] = []
                    continue
                for fname in files:
                    if not fname.lower().endswith(".md") or fname.endswith(".resolved.md"):
                        continue
                    fp = root_p / fname
                    try:
                        st = fp.stat()
                        rel = fp.relative_to(conv_root).as_posix()
                        title = fp.stem
                        # 尝试读取首行 # 标题以更友好展示
                        with open(fp, "r", encoding="utf-8", errors="replace") as f:
                            for _ in range(8):
                                ln = f.readline()
                                if not ln:
                                    break
                                ln_s = ln.strip()
                                if ln_s.startswith("#"):
                                    t_clean = ln_s.lstrip("#").strip()
                                    if t_clean:
                                        title = t_clean[:80]
                                        break
                        items.append({
                            "name": fname,
                            "rel_path": rel,
                            "title": title,
                            "size": int(st.st_size),
                            "mtime": int(st.st_mtime),
                        })
                    except Exception:
                        continue
            items.sort(key=lambda x: x.get("mtime", 0), reverse=True)
            return {"success": True, "conv_id": cid, "artifacts": items[:30]}
        except Exception as e:
            return {"success": False, "message": f"读取交付件列表失败: {e}", "artifacts": []}

    @classmethod
    def read_conversation_artifact(cls, conv_id: str, rel_path: str) -> Dict[str, Any]:
        """安全读取指定会话内的单个 Markdown 交付件正文"""
        cid = str(conv_id or "").strip()
        rel = str(rel_path or "").strip().replace("\\", "/")
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return {"success": False, "message": "无效的会话 ID"}
        if not rel or ".." in rel.split("/") or rel.startswith("/"):
            return {"success": False, "message": "非法的交付件路径"}
        try:
            conv_root = (BRAIN_DIR / cid).resolve()
            target = (conv_root / rel).resolve()
            if not target.is_relative_to(conv_root):
                return {"success": False, "message": "禁止越界访问"}
            if not target.exists() or not target.is_file():
                return {"success": False, "message": "交付件不存在"}
            if target.suffix.lower() not in (".md", ".txt"):
                return {"success": False, "message": "仅支持预览 Markdown 或文本交付件"}
            if target.stat().st_size > 256 * 1024:
                raw = target.read_bytes()[: 256 * 1024].decode("utf-8", errors="replace") + "\n\n... (文件过大，已截断预览前 256KB)"
            else:
                raw = target.read_text(encoding="utf-8", errors="replace")
            return {
                "success": True,
                "conv_id": cid,
                "name": target.name,
                "rel_path": target.relative_to(conv_root).as_posix(),
                "content": raw,
            }
        except Exception as e:
            return {"success": False, "message": f"读取交付件失败: {e}"}

    @classmethod
    def read_brain_asset(cls, conv_id: str, rel_path: str) -> Tuple[Optional[bytes], str]:
        """安全读取指定会话 brain/<conv_id>/ 内的图片资产（严格防路径穿越与类型白名单）"""
        cid = str(conv_id or "").strip()
        rel = str(rel_path or "").strip().replace("\\", "/")
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return None, "invalid conv_id"
        if not rel or ".." in rel.split("/") or rel.startswith("/"):
            return None, "invalid rel_path"
        try:
            conv_root = (BRAIN_DIR / cid).resolve()
            target = (conv_root / rel).resolve()
            if not target.is_relative_to(conv_root):
                return None, "forbidden"
            if not target.exists() or not target.is_file():
                return None, "not found"
            mime = cls._BRAIN_IMAGE_MIME.get(target.suffix.lower())
            if not mime:
                return None, "unsupported media type"
            if target.stat().st_size > 15 * 1024 * 1024:
                return None, "asset too large"
            return target.read_bytes(), mime
        except Exception as e:
            return None, str(e)

    @classmethod
    def get_conversation_messages(
        cls,
        conv_id: str,
        after_step: int = -1,
        max_messages: int = 24,
        before_step: Optional[int] = None,
    ) -> Dict[str, Any]:
        """分页/增量读取指定会话的 transcript.jsonl 步骤流（带增量字节偏移缓存与本轮实时进度）"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return {"success": False, "message": "无效的会话 ID", "messages": [], "max_step": after_step}

        t_path = BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not t_path.exists():
            ls_running, ls_queued, running_status_text = cls._get_ls_trajectory_state(cid)
            is_running = ls_running if ls_running is not None else cls._is_db_conversation_running(cid)
            return {
                "success": True,
                "conv_id": cid,
                "messages": [],
                "max_step": after_step,
                "earliest_step": None,
                "has_more": False,
                "is_running": is_running,
                "running_status_text": running_status_text if is_running else "",
                "task_progress": None,
                "pending_prompt": None,
                "queued_messages": cls.list_queued_messages(cid, ls_queued=ls_queued),
                "artifact_count": len((cls.list_conversation_artifacts(cid).get("artifacts") or [])),
            }

        try:
            cached_msgs, file_max_step, pending_prompt, turn_progress = cls._load_transcript_cached(cid, t_path)
            max_step = max(int(after_step), int(file_max_step))

            filtered_msgs = []
            for m in cached_msgs:
                s_idx = m["step"]
                if after_step >= 0 and s_idx <= after_step:
                    continue
                if before_step is not None and s_idx >= before_step:
                    continue
                filtered_msgs.append(m)

            has_more = False
            limit_n = max(5, min(5000, int(max_messages)))
            if len(filtered_msgs) > limit_n:
                has_more = True
                if after_step >= 0:
                    # 增量轮询：顺序截取前 limit_n 条并将 max_step 仅推进至本批最后一条，绝不跳过中间消息
                    messages = filtered_msgs[:limit_n]
                    max_step = messages[-1]["step"]
                else:
                    messages = filtered_msgs[-limit_n:]
            else:
                messages = filtered_msgs
            earliest_step = messages[0]["step"] if messages else None
        except Exception as e:
            return {"success": False, "message": f"读取会话记录失败: {e}", "messages": [], "max_step": int(after_step), "has_more": False}

        # 检查实时运行状态、当前执行步骤提示与排队消息（优先实时 language_server，兜底本地 SQLite 与 Orbit 队列）
        ls_running, ls_queued, ls_status_text = cls._get_ls_trajectory_state(cid)
        if ls_running is not None:
            is_running = ls_running
        else:
            is_running = cls._is_db_conversation_running(cid)

        queued_messages = cls.list_queued_messages(cid, ls_queued=ls_queued)
        artifact_count = cls._get_cached_artifact_count(cid)

        best_status = ""
        task_progress_payload = None
        if is_running:
            steps_list = turn_progress.get("steps") or []
            done_cnt = sum(1 for s in steps_list if s.get("status") == "done")
            focus_txt = str(turn_progress.get("focus") or "").strip()
            cur_act = str(turn_progress.get("current_action") or "").strip()
            running_subagents = cls._count_running_child_subagents(cid)
            if focus_txt:
                best_status = focus_txt
            elif ls_status_text and ls_status_text != "思考中...":
                best_status = ls_status_text
            elif cur_act:
                best_status = f"正在{cur_act}..."
            else:
                best_status = "思考中..."

            task_progress_payload = {
                "started_ts": int(turn_progress.get("started_ts") or 0),
                "last_activity_ts": int(turn_progress.get("last_activity_ts") or 0),
                "turn_steps": int(turn_progress.get("turn_steps") or 0),
                "focus": focus_txt,
                "current_action": cur_act,
                "ls_status": ls_status_text if (ls_status_text and ls_status_text != "思考中...") else "",
                "steps": steps_list,
                "done_steps": done_cnt,
                "total_steps": len(steps_list),
                "recent_actions": turn_progress.get("recent_actions") or [],
                "running_subagents": running_subagents,
                "subagent_roles": list(turn_progress.get("subagent_roles") or []),
                "bg_commands": int(turn_progress.get("bg_commands") or 0),
            }

        return {
            "success": True,
            "conv_id": cid,
            "messages": messages,
            "max_step": max_step,
            "earliest_step": earliest_step,
            "has_more": has_more,
            "is_running": is_running,
            "running_status_text": best_status,
            "task_progress": task_progress_payload,
            "pending_prompt": pending_prompt,
            "queued_messages": queued_messages,
            "artifact_count": artifact_count,
        }

    @classmethod
    def export_conversation_markdown(cls, conv_id: str) -> Dict[str, Any]:
        """将指定对话导出为干净可读的 Markdown 文本"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return {"success": False, "message": "无效的会话 ID"}

        title = f"Conversation {cid[:8]}"
        proj_name = "未关联工程"
        try:
            if DB_PATH.exists():
                with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)) as con:
                    cur = con.cursor()
                    cur.execute("SELECT title, workspace_uris FROM conversation_summaries WHERE conversation_id = ?;", (cid,))
                    row = cur.fetchone()
                if row:
                    if row[0] and str(row[0]).strip():
                        title = str(row[0]).strip()
                    p_name, _ = cls._decode_workspace_project(row[1])
                    if p_name:
                        proj_name = p_name
        except Exception:
            pass

        msg_res = cls.get_conversation_messages(cid, after_step=-1, max_messages=500)
        if not msg_res.get("success"):
            return {"success": False, "message": msg_res.get("message") or "读取会话记录失败"}

        lines = [
            f"# {title}",
            "",
            f"- **Project**: {proj_name}",
            f"- **Conversation ID**: `{cid}`",
            f"- **Exported At**: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "---",
            "",
        ]
        for m in msg_res.get("messages", []):
            role = m.get("role")
            label = "User" if role == "user" else ("Error" if role == "error" else "Assistant")
            ts = str(m.get("created_at") or "").strip()
            header = f"## {label}" + (f" ({ts})" if ts else "")
            lines.append(header)
            lines.append("")
            lines.append(str(m.get("text") or "").strip())
            lines.append("")

        safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", title).strip(". ")[:60] or cid[:8]
        return {
            "success": True,
            "filename": f"{safe_title}.md",
            "markdown": "\n".join(lines),
        }

    @classmethod
    def _get_cdp_page_ws(cls) -> Optional[str]:
        """获取正在运行的 Antigravity 主窗口 CDP WebSocket 地址"""
        try:
            port_candidates = []
            if sys.platform == "win32":
                appdata = os.environ.get("APPDATA")
                if appdata:
                    port_candidates.append(Path(appdata) / "Antigravity" / "DevToolsActivePort")
                port_candidates.append(Path.home() / "AppData" / "Roaming" / "Antigravity" / "DevToolsActivePort")
            elif sys.platform == "darwin":
                port_candidates.append(Path.home() / "Library" / "Application Support" / "Antigravity" / "DevToolsActivePort")
            else:
                xdg = os.environ.get("XDG_CONFIG_HOME")
                if xdg:
                    port_candidates.append(Path(xdg) / "Antigravity" / "DevToolsActivePort")
                port_candidates.append(Path.home() / ".config" / "Antigravity" / "DevToolsActivePort")

            cdp_port = None
            for pf in port_candidates:
                if pf.exists():
                    lines = pf.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if lines and lines[0].strip().isdigit():
                        cdp_port = int(lines[0].strip())
                        break
            if not cdp_port:
                return None

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{cdp_port}/json", timeout=2.0) as resp:
                targets = json.loads(resp.read().decode("utf-8", errors="ignore"))

            from core.localization import LocalizationManager
            hub_targets = LocalizationManager._filter_hub_cdp_targets(targets)
            if hub_targets:
                return hub_targets[0]["webSocketDebuggerUrl"]
            for t in targets:
                url = str(t.get("url") or "").strip().lower()
                if t.get("webSocketDebuggerUrl") and not url.startswith("data:") and not url.startswith("about:"):
                    return t["webSocketDebuggerUrl"]
        except Exception:
            pass
        return None

    @staticmethod
    def _is_db_conversation_running(cid: str) -> bool:
        try:
            if DB_PATH.exists():
                with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.5)) as con:
                    cur = con.cursor()
                    cur.execute("SELECT status, not_fully_idle FROM conversation_summaries WHERE conversation_id = ?;", (cid,))
                    r = cur.fetchone()
                if r:
                    return bool(r[0] == "CASCADE_RUN_STATUS_RUNNING" or r[1])
        except Exception:
            pass
        return False

    @classmethod
    def _invalidate_trajectory_cache(cls) -> None:
        with cls._traj_sum_cache_lock:
            cls._traj_sum_cache_ts = 0.0
            cls._traj_sum_cache_data = None

    @classmethod
    def _get_cached_trajectory_summaries(cls, ttl_sec: float = 1.5, force: bool = False) -> Optional[Dict[str, Any]]:
        now = time.time()
        if not force:
            with cls._traj_sum_cache_lock:
                if cls._traj_sum_cache_data is not None and (now - cls._traj_sum_cache_ts) < ttl_sec:
                    return cls._traj_sum_cache_data
        code, data, _ = cls._call_ls_rpc(
            "exa.language_server_pb.LanguageServerService/GetAllCascadeTrajectories",
            {},
            timeout=1.5,
        )
        if code == 200 and isinstance(data, dict) and isinstance(data.get("trajectorySummaries"), dict):
            sums = data["trajectorySummaries"]
            with cls._traj_sum_cache_lock:
                cls._traj_sum_cache_data = sums
                cls._traj_sum_cache_ts = time.time()
            return sums
        return None

    @staticmethod
    def _format_running_step_status(steps: List[Dict[str, Any]]) -> str:
        """从最新活跃步骤提取人类可读的实时执行进度描述"""
        if not steps:
            return "思考中..."
        active_step = None
        for step in reversed(steps):
            if not isinstance(step, dict):
                continue
            st = str(step.get("status") or "")
            if st in (
                "CORTEX_STEP_STATUS_RUNNING",
                "CORTEX_STEP_STATUS_GENERATING",
                "CORTEX_STEP_STATUS_PENDING",
                "CORTEX_STEP_STATUS_WAITING",
            ):
                active_step = step
                break
        if active_step is None:
            for step in reversed(steps):
                if isinstance(step, dict) and step.get("status") != "CORTEX_STEP_STATUS_QUEUED":
                    active_step = step
                    break
        if not active_step:
            return "思考中..."
        stype = str(active_step.get("type") or "").upper()
        if any(k in stype for k in ("RUN_COMMAND", "COMMAND_STATUS", "SEND_COMMAND_INPUT")):
            return "正在执行终端命令..."
        if any(k in stype for k in ("EDIT_FILE", "WRITE_FILE", "REPLACE_FILE", "FILE_CHANGE", "CODE_ACTION")):
            return "正在编写与修改代码..."
        if any(k in stype for k in ("VIEW_FILE", "READ_FILE", "VIEW_CODE_ITEM")):
            return "正在阅读文件..."
        if any(k in stype for k in ("GREP_SEARCH", "FIND_BY_NAME", "LIST_DIRECTORY")):
            return "正在检索项目文件..."
        if any(k in stype for k in ("SUBAGENT", "WAIT_FOR_AGENT", "AGENT_")):
            return "正在运行子代理..."
        if any(k in stype for k in ("BROWSER", "SEARCH_WEB", "READ_URL")):
            return "正在检索网页/运行浏览器..."
        if "PLANNER_RESPONSE" in stype:
            return "正在思考与生成回复..."
        return "思考中..."

    @classmethod
    def _get_ls_trajectory_state(cls, cid: str, force_refresh: bool = False) -> Tuple[Optional[bool], List[Dict[str, Any]], str]:
        """读取本机 language_server 指定会话的实时运行状态、原生排队消息与当前步骤进度文本"""
        ls_running: Optional[bool] = None
        ls_queued: List[Dict[str, Any]] = []
        running_status_text = "思考中..."
        if not cid:
            return ls_running, ls_queued, running_status_text
        try:
            sums = cls._get_cached_trajectory_summaries(ttl_sec=1.5, force=force_refresh)
            if not isinstance(sums, dict):
                return ls_running, ls_queued, running_status_text
            summary = sums.get(cid)
            if not isinstance(summary, dict):
                return ls_running, ls_queued, running_status_text
            st_str = str(summary.get("status") or "")
            ls_running = st_str in ("CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_CANCELLING")
            if not ls_running and not force_refresh:
                return ls_running, ls_queued, running_status_text
            step_count = int(summary.get("stepCount") or 0)
            step_offset = max(0, step_count - 20)
            s_code, s_data, _ = cls._call_ls_rpc(
                "exa.language_server_pb.LanguageServerService/GetCascadeTrajectorySteps",
                {"cascadeId": cid, "stepOffset": step_offset},
                timeout=1.5,
            )
            if s_code == 200 and isinstance(s_data, dict):
                steps = s_data.get("steps") or []
                if ls_running:
                    running_status_text = cls._format_running_step_status(steps)
                for idx, step in enumerate(steps):
                    if not isinstance(step, dict):
                        continue
                    if step.get("status") != "CORTEX_STEP_STATUS_QUEUED":
                        continue
                    ui = step.get("userInput") or {}
                    items = ui.get("items") or []
                    texts = [str(it.get("text") or "") for it in items if isinstance(it, dict) and it.get("text")]
                    txt = "\n".join(texts).strip() or str(ui.get("messageText") or "").strip()
                    if not txt:
                        continue
                    meta = step.get("metadata") or {}
                    src_info = meta.get("sourceTrajectoryStepInfo") or {}
                    raw_idx = src_info.get("stepIndex")
                    step_idx = int(raw_idx) if raw_idx is not None else (step_offset + idx)
                    ls_queued.append({
                        "id": f"ls:{step_idx}",
                        "source": "ls",
                        "step_index": step_idx,
                        "text": txt[:2000],
                        "created_at": str(meta.get("createdAt") or ""),
                    })
        except Exception:
            pass
        return ls_running, ls_queued, running_status_text

    @classmethod
    def _ensure_queue_loaded(cls) -> None:
        """从 .remote_ui_state.json 恢复未投递的 Orbit 排队队列（兼容守护进程重启）"""
        state_path = str(cls._get_remote_ui_state_file())
        with cls._queue_lock:
            if cls._queue_loaded_path == state_path:
                return
        with cls._ui_state_lock:
            ui_state = cls._load_ui_state_unlocked()
            disk_q = ui_state.get("pending_send_queue")
        cleaned: Dict[str, List[Dict[str, Any]]] = {}
        if isinstance(disk_q, dict):
            for k, v in disk_q.items():
                if not isinstance(v, list):
                    continue
                valid_items = [
                    dict(it) for it in v
                    if isinstance(it, dict) and it.get("id") and it.get("text") and isinstance(it.get("rpc_payload"), dict)
                ]
                if valid_items:
                    cleaned[str(k)] = valid_items
        has_any = False
        with cls._queue_lock:
            if cls._queue_loaded_path != state_path:
                cls._pending_send_queue = cleaned
                cls._queue_loaded_path = state_path
                has_any = bool(cleaned)
        if has_any:
            cls._ensure_queue_worker()

    @classmethod
    def _persist_queue_snapshot(cls, snapshot: Dict[str, List[Dict[str, Any]]]) -> None:
        with cls._ui_state_lock:
            ui_state = cls._load_ui_state_unlocked()
            ui_state["pending_send_queue"] = snapshot
            cls._save_ui_state_unlocked(ui_state)

    @classmethod
    def _snapshot_queue_unlocked(cls) -> Dict[str, List[Dict[str, Any]]]:
        return {cid: [dict(it) for it in items] for cid, items in cls._pending_send_queue.items() if items}

    @classmethod
    def list_queued_messages(
        cls,
        cid: str,
        ls_queued: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        cls._ensure_queue_loaded()
        if ls_queued is None:
            _, ls_queued, _ = cls._get_ls_trajectory_state(cid)
        items = list(ls_queued or [])
        with cls._queue_lock:
            local_q = list(cls._pending_send_queue.get(cid) or [])
        for it in local_q:
            items.append({
                "id": it["id"],
                "source": "orbit",
                "step_index": -1,
                "text": it["text"][:2000],
                "created_at": it["created_at"],
            })
        return items

    @classmethod
    def _ensure_queue_worker(cls) -> None:
        with cls._queue_lock:
            if cls._queue_worker_started:
                cls._queue_cond.notify_all()
                return
            cls._queue_worker_started = True
            t = threading.Thread(target=cls._queue_worker_loop, name="OrbitRemoteQueueWorker", daemon=True)
            t.start()

    @classmethod
    def _enqueue_local_message(cls, cid: str, text: str, rpc_payload: Dict[str, Any]) -> Dict[str, Any]:
        cls._ensure_queue_loaded()
        item = {
            "id": f"orbit:{int(time.time() * 1000)}_{secrets.token_hex(3)}",
            "text": text,
            "rpc_payload": dict(rpc_payload),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "retries": 0,
        }
        with cls._queue_lock:
            cls._pending_send_queue.setdefault(cid, []).append(item)
            snapshot = cls._snapshot_queue_unlocked()
            cls._queue_cond.notify_all()
        cls._persist_queue_snapshot(snapshot)
        cls._ensure_queue_worker()
        return item

    @classmethod
    def _queue_worker_loop(cls) -> None:
        while True:
            with cls._queue_lock:
                while not any(cls._pending_send_queue.values()):
                    cls._queue_cond.wait(timeout=5.0)
                pending_cids = [cid for cid, q in cls._pending_send_queue.items() if q]

            for cid in pending_cids:
                try:
                    ls_running, _, _ = cls._get_ls_trajectory_state(cid, force_refresh=True)
                    running = ls_running if ls_running is not None else cls._is_db_conversation_running(cid)
                    if running:
                        continue
                    with cls._queue_lock:
                        if not hasattr(cls, "_inflight_queue_cids"):
                            cls._inflight_queue_cids = set()
                        if cid in cls._inflight_queue_cids:
                            continue
                        q = cls._pending_send_queue.get(cid)
                        if not q:
                            continue
                        head = dict(q[0])
                        cls._inflight_queue_cids.add(cid)
                    code = 0
                    err = ""
                    try:
                        code, _, err = cls._call_ls_rpc(
                            "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
                            head["rpc_payload"],
                            timeout=6.0,
                        )
                    finally:
                        snapshot = None
                        with cls._queue_lock:
                            cls._inflight_queue_cids.discard(cid)
                            q = cls._pending_send_queue.get(cid)
                            if q and q[0]["id"] == head["id"]:
                                if code == 200:
                                    q.pop(0)
                                    if not q:
                                        cls._pending_send_queue.pop(cid, None)
                                    snapshot = cls._snapshot_queue_unlocked()
                                elif code >= 400:
                                    err_l = (err or "").lower()
                                    if not any(k in err_l for k in ("busy", "running", "active", "progress", "locked")):
                                        q[0]["retries"] = int(q[0].get("retries") or 0) + 1
                                        if q[0]["retries"] >= 3:
                                            q.pop(0)
                                            if not q:
                                                cls._pending_send_queue.pop(cid, None)
                                        snapshot = cls._snapshot_queue_unlocked()
                        if snapshot is not None:
                            cls._invalidate_trajectory_cache()
                            cls._persist_queue_snapshot(snapshot)
                except Exception:
                    continue

            with cls._queue_lock:
                cls._queue_cond.wait(timeout=1.2)

    @classmethod
    def delete_queued_message(cls, conv_id: str, queue_id: str = "", step_index: Optional[int] = None) -> Dict[str, Any]:
        """取消或删除指定会话中的排队消息（兼容 Orbit 本地队列与 Antigravity 原生队列）"""
        cls._ensure_queue_loaded()
        cid = str(conv_id or "").strip()
        qid = str(queue_id or "").strip()
        if not cid:
            return {"success": False, "message": "缺少会话 ID"}

        if qid.startswith("orbit:"):
            removed = False
            snapshot = None
            with cls._queue_lock:
                q = cls._pending_send_queue.get(cid) or []
                new_q = [it for it in q if it.get("id") != qid]
                removed = len(new_q) != len(q)
                if removed:
                    if new_q:
                        cls._pending_send_queue[cid] = new_q
                    else:
                        cls._pending_send_queue.pop(cid, None)
                    snapshot = cls._snapshot_queue_unlocked()
            if snapshot is not None:
                cls._persist_queue_snapshot(snapshot)
            return {
                "success": removed,
                "message": "已取消排队消息" if removed else "排队消息不存在或已发送",
                "queued_messages": cls.list_queued_messages(cid),
            }

        idx = step_index
        if idx is None and qid.startswith("ls:"):
            try:
                idx = int(qid.split(":", 1)[1])
            except Exception:
                idx = None
        if idx is None or int(idx) < 0:
            return {"success": False, "message": "无效的排队消息标识"}

        code, _, err = cls._call_ls_rpc(
            "exa.language_server_pb.LanguageServerService/DeleteQueuedUserInputStep",
            {"cascadeId": cid, "stepIndex": int(idx)},
            timeout=4.0,
        )
        cls._invalidate_trajectory_cache()
        if code == 200:
            return {
                "success": True,
                "message": "已取消排队消息",
                "queued_messages": cls.list_queued_messages(cid),
            }
        return {
            "success": False,
            "message": f"取消排队失败: {err[:120] or f'HTTP {code}'}",
            "queued_messages": cls.list_queued_messages(cid),
        }

    @classmethod
    def flush_queued_messages(cls, conv_id: str) -> Dict[str, Any]:
        """立即触发发送指定会话当前队列中的所有排队消息"""
        cls._ensure_queue_loaded()
        cid = str(conv_id or "").strip()
        if not cid:
            return {"success": False, "message": "缺少会话 ID"}

        ls_running, ls_queued, _ = cls._get_ls_trajectory_state(cid, force_refresh=True)
        did_any = False
        last_err = ""

        if ls_queued:
            code, _, err = cls._call_ls_rpc(
                "exa.language_server_pb.LanguageServerService/SendAllQueuedMessages",
                {"cascadeId": cid},
                timeout=4.0,
            )
            if code == 200:
                did_any = True
            elif err:
                last_err = err[:120]

        head = None
        already_inflight = False
        with cls._queue_lock:
            if not hasattr(cls, "_inflight_queue_cids"):
                cls._inflight_queue_cids = set()
            local_q = list(cls._pending_send_queue.get(cid) or [])
            if local_q and not ls_running:
                if cid in cls._inflight_queue_cids:
                    already_inflight = True
                else:
                    head = dict(local_q[0])
                    cls._inflight_queue_cids.add(cid)
        if head is not None:
            code = 0
            err = ""
            try:
                code, _, err = cls._call_ls_rpc(
                    "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
                    head["rpc_payload"],
                    timeout=6.0,
                )
            finally:
                snapshot = None
                with cls._queue_lock:
                    cls._inflight_queue_cids.discard(cid)
                    if code == 200:
                        q = cls._pending_send_queue.get(cid) or []
                        if q and q[0]["id"] == head["id"]:
                            q.pop(0)
                            if not q:
                                cls._pending_send_queue.pop(cid, None)
                            snapshot = cls._snapshot_queue_unlocked()
                if snapshot is not None:
                    cls._persist_queue_snapshot(snapshot)
            if code == 200:
                did_any = True
            elif err:
                last_err = err[:120]
        elif already_inflight:
            did_any = True

        cls._invalidate_trajectory_cache()
        if did_any:
            return {"success": True, "message": "已触发发送排队消息", "queued_messages": cls.list_queued_messages(cid)}
        if local_q and ls_running:
            return {"success": False, "message": "当前任务仍在运行，Orbit 队列消息将在空闲后自动发送", "queued_messages": cls.list_queued_messages(cid)}
        return {"success": False, "message": last_err or "当前没有可发送的排队消息", "queued_messages": cls.list_queued_messages(cid)}

    @classmethod
    def send_message(
        cls,
        text: str,
        conv_id: str = "",
        conv_title: str = "",
        model: str = "",
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """优先通过本机 language_server 原生 SendUserCascadeMessage RPC 发送消息（支持任务进行中自动排队与 Orbit 兜底队列），必要时回退 CDP"""
        msg = str(text or "").strip()
        att_list = attachments if isinstance(attachments, list) else []
        if att_list:
            att_lines = [f"- {a.get('name', 'file')}: {a['saved_path']}" for a in att_list if isinstance(a, dict) and a.get("saved_path")]
            if att_lines:
                att_block = "[附件文件]\n" + "\n".join(att_lines)
                msg = f"{msg}\n\n{att_block}" if msg else att_block

        if not msg:
            return {"success": False, "message": "消息内容不能为空"}

        cid = str(conv_id or "").strip()
        if cid:
            rpc_payload: Dict[str, Any] = {
                "cascadeId": cid,
                "items": [{"text": msg}],
            }
            req_moa = cls._resolve_model_or_alias(model)
            if req_moa:
                rpc_payload["cascadeConfig"] = {
                    "plannerConfig": {
                        "requestedModel": req_moa
                    }
                }

            cls._ensure_queue_loaded()
            # 若 Orbit 队列中已有未发出的消息，直接按 FIFO 顺序追加入队避免插队乱序
            with cls._queue_lock:
                has_local_q = bool(cls._pending_send_queue.get(cid))
            if has_local_q:
                cls._enqueue_local_message(cid, msg, rpc_payload)
                return {
                    "success": True,
                    "queued": True,
                    "queue_source": "orbit",
                    "message": "已加入排队队列，将按顺序自动发送",
                    "queued_messages": cls.list_queued_messages(cid),
                }

            ls_running, _, _ = cls._get_ls_trajectory_state(cid, force_refresh=True)
            is_running = ls_running if ls_running is not None else cls._is_db_conversation_running(cid)

            if is_running:
                queued_payload = dict(rpc_payload)
                queued_payload["deliveryStrategy"] = "MESSAGE_DELIVERY_STRATEGY_WHEN_IDLE"
                code, _, err = cls._call_ls_rpc(
                    "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
                    queued_payload,
                    timeout=6.0,
                )
                cls._invalidate_trajectory_cache()
                if code == 200:
                    return {
                        "success": True,
                        "queued": True,
                        "queue_source": "ls",
                        "message": "任务进行中，已加入排队队列",
                        "queued_messages": cls.list_queued_messages(cid),
                    }
                # 兜底尝试默认 UNSPECIFIED 策略
                if code >= 400:
                    code2, _, err2 = cls._call_ls_rpc(
                        "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
                        rpc_payload,
                        timeout=6.0,
                    )
                    cls._invalidate_trajectory_cache()
                    if code2 == 200:
                        return {
                            "success": True,
                            "queued": True,
                            "queue_source": "ls",
                            "message": "任务进行中，已加入排队队列",
                            "queued_messages": cls.list_queued_messages(cid),
                        }
                    code, err = code2, err2
                # 若 language_server 仍拒绝运行中直发或暂不可达，无缝转入 Orbit 服务端排队并在空闲时自动投递
                cls._enqueue_local_message(cid, msg, rpc_payload)
                return {
                    "success": True,
                    "queued": True,
                    "queue_source": "orbit",
                    "message": "任务进行中，已加入排队队列（空闲时自动发送）",
                    "queued_messages": cls.list_queued_messages(cid),
                }

            code, _, err = cls._call_ls_rpc(
                "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
                rpc_payload,
                timeout=6.0,
            )
            cls._invalidate_trajectory_cache()
            if code == 200:
                return {
                    "success": True,
                    "queued": False,
                    "message": "已发送给 Antigravity",
                    "queued_messages": cls.list_queued_messages(cid),
                }
            if code >= 400 and any(k in (err or "").lower() for k in ("busy", "running", "active", "progress")):
                cls._enqueue_local_message(cid, msg, rpc_payload)
                return {
                    "success": True,
                    "queued": True,
                    "queue_source": "orbit",
                    "message": "任务进行中，已加入排队队列（空闲时自动发送）",
                    "queued_messages": cls.list_queued_messages(cid),
                }
            # 如果 language_server 明确报错且不是连接失败，返回清晰错误
            if code >= 400 and err:
                return {"success": False, "message": f"发送失败 (HTTP {code}): {err[:140]}"}

        # 兜底尝试 CDP 发送
        return cls.send_message_via_cdp(msg, conv_title=conv_title)

    @classmethod
    def cancel_conversation(cls, conv_id: str) -> Dict[str, Any]:
        """通过本机 language_server 原生 CancelCascadeInvocation 停止正在运行的任务（零 CDP 依赖）"""
        cid = str(conv_id or "").strip()
        if cid:
            code, _, err = cls._call_ls_rpc(
                "exa.language_server_pb.LanguageServerService/CancelCascadeInvocation",
                {"cascadeId": cid},
                timeout=4.0,
            )
            if code == 200:
                return {"success": True, "message": "已停止当前任务"}
        return cls.trigger_action_via_cdp("stop")

    @classmethod
    def update_conversation(cls, conv_id: str, title: Optional[str] = None, archived: Optional[bool] = None) -> Dict[str, Any]:
        """重命名或归档对话（调用官方 ConversationService/UpdateConversation）"""
        cid = str(conv_id or "").strip()
        if not cid:
            return {"success": False, "message": "缺少会话 ID"}
        ann: Dict[str, Any] = {}
        if title is not None and str(title).strip():
            ann["title"] = str(title).strip()
        if archived is not None:
            ann["archived"] = bool(archived)
        if not ann:
            return {"success": False, "message": "未提供要更新的字段"}
        resp = cls._call_ls_conversation_service("UpdateConversation", {"conversationId": cid, "annotations": ann})
        if isinstance(resp, dict):
            if archived is True:
                return {"success": True, "message": "已归档对话"}
            if archived is False:
                return {"success": True, "message": "已恢复归档对话"}
            return {"success": True, "message": "对话已更新"}
        return {"success": False, "message": "更新对话失败：未能连接到本机 Antigravity 服务"}

    @staticmethod
    def _get_chinese_title_state_file() -> Path:
        return get_canonical_config_file().parent / "chinese_titles_state.json"

    @classmethod
    def _load_chinese_title_state(cls) -> Dict[str, Dict[str, Any]]:
        fp = cls._get_chinese_title_state_file()
        try:
            if fp.exists():
                data = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    @classmethod
    def _save_chinese_title_state(cls, state: Dict[str, Dict[str, Any]]) -> None:
        fp = cls._get_chinese_title_state_file()
        try:
            fp.parent.mkdir(parents=True, exist_ok=True)
            # 最多保留最近 400 条记录，防止状态文件无限增长
            if len(state) > 400:
                items = sorted(state.items(), key=lambda kv: float((kv[1] or {}).get("ts") or 0), reverse=True)[:400]
                state = dict(items)
            tmp = fp.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(str(tmp), str(fp))
        except Exception:
            pass

    @classmethod
    def _is_english_sidebar_title(cls, title: str) -> bool:
        t = str(title or "").strip()
        if not t or len(t) < 2:
            return False
        if t.lower() in cls._TITLE_PLACEHOLDER_SET:
            return False
        if cls._CJK_RE.search(t):
            return False
        return bool(re.search(r"[A-Za-z]{2,}", t))

    @classmethod
    def _extract_chinese_title_from_transcript(cls, conv_id: str) -> str:
        """离线兜底：从会话首条含中文的用户消息中提炼简洁中文标题"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return ""
        t_path = BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not t_path.exists():
            return ""
        try:
            with open(t_path, "r", encoding="utf-8", errors="replace") as f:
                for idx, line in enumerate(f):
                    if idx >= 40:
                        break
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        obj = json.loads(s)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    src_val = str(obj.get("source") or "").upper()
                    typ_val = str(obj.get("type") or "").upper()
                    if src_val != "USER" and typ_val != "USER_INPUT":
                        continue
                    txt = str(obj.get("content") or obj.get("text") or "").strip()
                    if not txt:
                        continue
                    # 优先提取 <USER_REQUEST> 标签内的真实用户需求文本，剔除附加元数据/摘要包装块
                    req_m = re.search(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", txt, re.IGNORECASE)
                    if req_m:
                        txt = req_m.group(1).strip()
                    else:
                        txt = re.sub(r"<(?:ADDITIONAL_METADATA|CONTEXT_SUMMARY|SYSTEM_MESSAGE)>[\s\S]*?</(?:ADDITIONAL_METADATA|CONTEXT_SUMMARY|SYSTEM_MESSAGE)>", " ", txt, flags=re.IGNORECASE).strip()
                    if not txt or not cls._CJK_RE.search(txt):
                        continue
                    # 剥离斜杠指令、附件区块、URL、Markdown 标记与多余空白
                    txt = re.split(r"\[附件文件\]|\n\n", txt)[0]
                    txt = re.sub(r"https?://\S+", "", txt)
                    txt = re.sub(r"(?:^|\s)/[a-zA-Z0-9_-]+\b", " ", txt)
                    txt = re.sub(r"[#*`>_\[\](){}]", " ", txt)
                    txt = re.sub(r"\s+", " ", txt).strip(" ，。！？：；、,.:;!?-\"'\n\r\t")
                    # 去掉常见寒暄前缀
                    txt = re.sub(r"^(?:请帮我|帮我|麻烦帮我|请|我想让你|我想|能不能帮我|可以帮我)", "", txt).strip(" ，。！？：；、")
                    if txt and cls._CJK_RE.search(txt):
                        first_clause = re.split(r"[。！？\n]", txt)[0].strip()
                        cand = first_clause if len(first_clause) >= 4 else txt
                        return cand[:24].rstrip(" ，、：；-")
        except Exception:
            pass
        return ""

    @classmethod
    def translate_title_to_chinese(cls, raw_title: str, conv_id: str = "", traditional: bool = False) -> str:
        """将英文对话标题生成为简洁自然的中文标题（零配额消耗：优先免密翻译接口，离线自动回退首条中文用户消息提炼）"""
        src = str(raw_title or "").strip()
        if not cls._is_english_sidebar_title(src):
            return ""

        tl = "zh-TW" if traditional else "zh-CN"
        zh_title = ""

        # 1. 优先通过免费翻译接口将官方英文摘要标题精准转为简洁中文（零模型配额消耗，自动遵循 Orbit HTTP/SOCKS5 代理或系统代理）
        try:
            q = urllib.parse.quote(src)
            url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl={tl}&dt=t&q={q}"
            raw = ""
            p_url = ""
            p_type = ""
            try:
                cfg = load_config()
                custom = cfg.get("customization", {})
                if custom.get("proxy_enabled"):
                    p_type = str(custom.get("proxy_type") or "socks5").strip().lower()
                    p_host = str(custom.get("proxy_host") or "127.0.0.1").strip()
                    p_port = int(custom.get("proxy_port") or 10808)
                    if p_host and p_port > 0:
                        if p_type in ("socks5", "socks5h", "socks"):
                            p_url = f"socks5h://{p_host}:{p_port}"
                        elif p_type in ("http", "https"):
                            p_url = f"{p_type}://{p_host}:{p_port}"
            except Exception:
                p_url = ""

            if p_url and p_url.startswith("socks"):
                try:
                    import requests as _req
                    r = _req.get(url, headers={"User-Agent": "Mozilla/5.0"}, proxies={"http": p_url, "https": p_url}, timeout=3.5)
                    if r.status_code == 200:
                        raw = r.text
                except Exception:
                    raw = ""

            if not raw:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
                if p_url and p_url.startswith(("http://", "https://")):
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": p_url, "https": p_url}))
                    resp_ctx = opener.open(req, timeout=3.5)
                else:
                    resp_ctx = urllib.request.urlopen(req, timeout=3.5)
                with resp_ctx as resp:
                    raw = resp.read().decode("utf-8", errors="ignore")

            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, list) and parsed and isinstance(parsed[0], list):
                    segs = [str(seg[0]) for seg in parsed[0] if isinstance(seg, list) and seg and seg[0]]
                    cand = "".join(segs).strip()
                    cand = re.sub(r"\s+", " ", cand).strip(" \"'“”‘’。！!.?;；，,")
                    if cand and cls._CJK_RE.search(cand):
                        zh_title = cand[:28].rstrip(" ，、：；-")
        except Exception:
            zh_title = ""

        # 2. 离线兜底：从该对话首条中文用户消息提炼简洁标题
        if not zh_title and conv_id:
            zh_title = cls._extract_chinese_title_from_transcript(conv_id)

        return zh_title

    @classmethod
    def sync_chinese_conversation_titles(
        cls,
        limit: int = 30,
        force_existing: bool = False,
        traditional: bool = False,
    ) -> Dict[str, Any]:
        """扫描侧边栏英文对话标题并自动更新为中文标题（force_existing=False 时不重复覆盖手动改名会话）"""
        with cls._title_state_lock:
            convs = cls.list_conversations(limit=max(10, min(60, int(limit))), only_archived=False)
            if not convs:
                return {"success": True, "converted": 0, "skipped": 0, "items": [], "message": "当前暂无需要转换的对话标题"}

            state = cls._load_chinese_title_state()
            converted_items: List[Dict[str, str]] = []
            skipped = 0
            dirty = False

            for c in convs:
                cid = str(c.get("id") or "").strip()
                raw_title = str(c.get("title") or "").strip()
                if not cid or not cls._is_english_sidebar_title(raw_title):
                    skipped += 1
                    continue

                prev = state.get(cid)
                if not force_existing and isinstance(prev, dict):
                    # 若该会话已被处理过（无论原英文相同还是用户后续手动改回英文），自动巡检阶段不再反复覆盖
                    skipped += 1
                    continue

                zh_title = cls.translate_title_to_chinese(raw_title, conv_id=cid, traditional=traditional)
                if not zh_title or zh_title == raw_title:
                    skipped += 1
                    continue

                upd = cls.update_conversation(cid, title=zh_title)
                if upd.get("success"):
                    state[cid] = {"src": raw_title, "zh": zh_title, "ts": time.time()}
                    dirty = True
                    converted_items.append({"id": cid, "from": raw_title, "to": zh_title})
                else:
                    skipped += 1

            if dirty:
                cls._save_chinese_title_state(state)

            cnt = len(converted_items)
            msg = f"已将 {cnt} 个英文对话标题转为中文" if cnt > 0 else "所有侧边栏对话标题均已是中文或无需转换"
            return {"success": True, "converted": cnt, "skipped": skipped, "items": converted_items, "message": msg}

    @classmethod
    def delete_conversation(cls, conv_id: str) -> Dict[str, Any]:
        """删除对话（调用官方 ConversationService/DeleteConversation）"""
        cid = str(conv_id or "").strip()
        if not cid:
            return {"success": False, "message": "缺少会话 ID"}
        resp = cls._call_ls_conversation_service("DeleteConversation", {"conversationId": cid})
        if resp is not None:
            return {"success": True, "message": "已删除对话"}
        return {"success": False, "message": "删除对话失败：未能连接到本机 Antigravity 服务"}

    @classmethod
    def get_remote_conv_url(cls, conv_id: str = "", port: int = 49222) -> str:
        """生成带会话直达参数的远程网页链接（优先公网隧道，其次局域网，其次本机）"""
        cfg = load_config()
        custom = cfg.get("customization", {})
        if not custom.get("remote_access_enabled", False):
            return ""
        st = get_tunnel_manager().get_status(port=port)
        base = st.get("remote_url") or (st.get("lan_url") if custom.get("remote_allow_lan") else "") or st.get("local_url") or ""
        if not base:
            return ""
        base = base.rstrip("/") + "/"
        if conv_id:
            return f"{base}?conv={urllib.parse.quote(str(conv_id))}"
        return base

    @classmethod
    def send_message_via_cdp(
        cls,
        text: str,
        conv_title: str = "",
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """通过 Electron CDP 向 Antigravity 活跃输入框发送提示词（支持附带已上传文件路径）"""
        msg = str(text or "").strip()
        att_list = attachments if isinstance(attachments, list) else []
        if att_list:
            att_lines = []
            for a in att_list:
                if isinstance(a, dict) and a.get("saved_path"):
                    att_lines.append(f"- {a.get('name', 'file')}: {a['saved_path']}")
            if att_lines:
                att_block = "[附件文件]\n" + "\n".join(att_lines)
                msg = f"{msg}\n\n{att_block}" if msg else att_block

        if not msg:
            return {"success": False, "message": "消息内容不能为空"}

        ws_url = cls._get_cdp_page_ws()
        if not ws_url:
            return {"success": False, "message": "未检测到运行中的 Antigravity CDP 端口，请确认客户端已启动"}

        from core.localization import LocalizationManager

        js = f"""
        (async () => {{
            const text = {json.dumps(msg, ensure_ascii=False)};
            const targetTitle = {json.dumps(str(conv_title or "").strip(), ensure_ascii=False)};

            const isVisible = (el) => {{
                if (!el) return false;
                const r = el.getBoundingClientRect();
                const st = window.getComputedStyle(el);
                return r.width > 20 && r.height > 12 && st.visibility !== 'hidden' && st.display !== 'none';
            }};

            // 可选：如果传入了会话标题，尝试在左侧栏点击切换
            if (targetTitle) {{
                const items = Array.from(document.querySelectorAll('a, button, [role="button"], [role="listitem"], div'));
                const match = items.find(el => {{
                    if (!isVisible(el)) return false;
                    const r = el.getBoundingClientRect();
                    if (r.left > 340 || r.height > 64) return false;
                    return (el.innerText || '').trim() === targetTitle;
                }});
                if (match) {{
                    match.click();
                    await new Promise(r => setTimeout(r, 260));
                }}
            }}

            // 寻找最底部的可见聊天输入框 (支持 ProseMirror / Lexical / contenteditable / textarea)
            const candidates = Array.from(document.querySelectorAll(
                'textarea, [contenteditable="true"], .ProseMirror, [role="textbox"]'
            )).filter(el => isVisible(el) && !el.closest('#orbit-embedded-modal'));

            if (!candidates.length) {{
                return {{ ok: false, error: '未在当前反重力窗口中找到聊天输入框，请先打开一个对话页面' }};
            }}
            candidates.sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom);
            const input = candidates[0];
            input.focus();

            if (input.tagName === 'TEXTAREA' || input.tagName === 'INPUT') {{
                const proto = input.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (setter) setter.call(input, text);
                else input.value = text;
                input.dispatchEvent(new Event('input', {{ bubbles: true }}));
                input.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }} else {{
                try {{
                    const sel = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(input);
                    sel.removeAllRanges();
                    sel.addRange(range);
                    document.execCommand('insertText', false, text);
                }} catch (e) {{
                    input.textContent = text;
                }}
                input.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: text, inputType: 'insertText' }}));
            }}

            await new Promise(r => setTimeout(r, 120));

            // 优先点击发送按钮，兜底触发 Enter
            const composer = input.closest('form') || input.parentElement?.parentElement?.parentElement || document.body;
            const btns = Array.from(composer.querySelectorAll('button')).filter(b => isVisible(b) && !b.disabled);
            const sendBtn = btns.find(b => {{
                const lbl = ((b.getAttribute('aria-label') || '') + ' ' + (b.title || '') + ' ' + (b.innerText || '')).toLowerCase();
                return lbl.includes('send') || lbl.includes('submit') || lbl.includes('发送') || lbl.includes('提交');
            }});
            if (sendBtn) {{
                sendBtn.click();
                return {{ ok: true, method: 'button' }};
            }}

            input.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }}));
            input.dispatchEvent(new KeyboardEvent('keyup', {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }}));
            return {{ ok: true, method: 'enter' }};
        }})()
        """

        res = LocalizationManager._cdp_eval_js(ws_url, js, timeout=5.0)
        if isinstance(res, dict) and res.get("ok"):
            return {"success": True, "message": f"已发送到 Antigravity ({res.get('method', 'cdp')})"}
        err = res.get("error") if isinstance(res, dict) else "CDP 执行未返回结果"
        return {"success": False, "message": err}

    @classmethod
    def _resolve_model_or_alias(cls, model: str) -> Optional[Dict[str, str]]:
        """将前端传入的模型标识（MODEL_PLACEHOLDER_* / MODEL_ALIAS_* / modelId / label）解析为 language_server 要求的精确 ModelOrAlias 对象"""
        val = str(model or "").strip()
        if not val or val.lower() in ("pro", "flash", "flash_lite", "inherit"):
            return None
        val_low = val.lower()
        try:
            info = cls._get_cached_ls_info()
            us = (info or {}).get("user_status") or {}
            cm = us.get("cascadeModelConfigData") or {}
            for c in cm.get("clientModelConfigs") or []:
                if not isinstance(c, dict):
                    continue
                moa = c.get("modelOrAlias") or {}
                m_enum = str(moa.get("model") or "").strip()
                m_alias = str(moa.get("alias") or "").strip()
                m_uid = str(c.get("modelId") or "").strip()
                m_lbl = str(c.get("label") or "").strip()
                if val in (m_enum, m_alias) or val_low in (m_uid.lower(), m_lbl.lower()):
                    if m_enum:
                        return {"model": m_enum}
                    if m_alias:
                        return {"alias": m_alias}
        except Exception:
            pass
        if val.startswith("MODEL_ALIAS_"):
            return {"alias": val}
        return {"model": val}

    @classmethod
    def list_models(cls) -> Dict[str, Any]:
        """读取当前账号在 Antigravity language_server 中真实的模型列表与默认选中模型（与客户端 1:1 对齐，含 Orchestrator 编排模型）"""
        models: List[Dict[str, Any]] = []
        default_model_id = ""
        seen = set()
        try:
            info = cls._get_cached_ls_info()
            us = (info or {}).get("user_status") or {}
            cm = us.get("cascadeModelConfigData") or {}
            def_cfg = cm.get("defaultOverrideModelConfig") or {}
            def_moa = def_cfg.get("modelOrAlias") or {}
            default_model_id = str(def_moa.get("model") or def_moa.get("alias") or "").strip()

            cfgs = cm.get("clientModelConfigs") or []
            sort_order: List[str] = []
            for sort_key in ("clientModelSorts", "agentModelSorts"):
                for sort_block in cm.get(sort_key) or []:
                    if not isinstance(sort_block, dict):
                        continue
                    for grp in sort_block.get("groups") or []:
                        if isinstance(grp, dict):
                            for lbl_item in grp.get("modelLabels") or []:
                                lbl_s = str(lbl_item or "").strip()
                                if lbl_s and lbl_s not in sort_order:
                                    sort_order.append(lbl_s)
            order_rank = {lbl_s: idx for idx, lbl_s in enumerate(sort_order)}

            raw_items: List[Tuple[int, int, Dict[str, Any]]] = []
            for idx, c in enumerate(cfgs):
                if not isinstance(c, dict) or c.get("disabled") is True:
                    continue
                label = str(c.get("label") or "").strip()
                moa = c.get("modelOrAlias") or {}
                m_enum = str(moa.get("model") or "").strip()
                m_alias = str(moa.get("alias") or "").strip()
                m_uid = str(c.get("modelId") or "").strip()
                mid = m_enum or m_alias or m_uid
                if not label or not mid or mid in seen:
                    continue
                seen.add(mid)
                q_info = c.get("quotaInfo") or {}
                rem_pct = None
                if isinstance(q_info, dict) and "remainingFraction" in q_info:
                    try:
                        rem_pct = max(0, min(100, int(round(float(q_info["remainingFraction"]) * 100))))
                    except Exception:
                        pass
                is_orch = ("orchestrator" in label.lower()) or ("orchestrator" in m_uid.lower()) or ("编排" in label)
                item = {
                    "id": mid,
                    "label": label,
                    "remaining_pct": rem_pct,
                    "tag": str(c.get("tagTitle") or ""),
                    "model_id": m_uid,
                    "alias": m_alias,
                    "is_alias": bool(not m_enum and m_alias),
                    "is_orchestrator": is_orch,
                }
                rank = order_rank.get(label, len(sort_order) + idx)
                raw_items.append((rank, idx, item))
            raw_items.sort(key=lambda x: (x[0], x[1]))
            models = [x[2] for x in raw_items]
        except Exception:
            pass

        # 仅当本机 language_server 未启动时才兜底提供标准官方档位
        if not models:
            models = [
                {"id": "pro", "label": "Pro"},
                {"id": "flash", "label": "Flash"},
                {"id": "flash_lite", "label": "Flash Lite"},
            ]
            default_model_id = "pro"
        elif not default_model_id or default_model_id not in seen:
            default_model_id = models[0]["id"]

        return {"success": True, "models": models, "default_model_id": default_model_id}

    @classmethod
    def list_projects(cls) -> Dict[str, Any]:
        """列出可用项目（过滤无工程/空 project_id 项，同一工程优先保留有效 project_id）"""
        projects_by_name: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for c in cls.list_conversations(limit=50):
            pname = (c.get("project_name") or "").strip()
            pid = (c.get("project_id") or "").strip()
            if not pname or pname == "未关联工程" or not pid or pid.lower() == "outside-of-project":
                continue
            if pname not in projects_by_name:
                order.append(pname)
                projects_by_name[pname] = {
                    "id": pid,
                    "name": pname,
                    "path": c.get("workspace_path") or "",
                }
            elif not projects_by_name[pname].get("path") and c.get("workspace_path"):
                projects_by_name[pname]["path"] = c.get("workspace_path") or ""
        return {"success": True, "projects": [projects_by_name[n] for n in order]}

    @classmethod
    def save_uploaded_file(cls, filename: str, content_b64: str, mime_type: str = "") -> Dict[str, Any]:
        """保存远程网页上传的附件文件到本机安全目录，供 Antigravity 对话直接读取"""
        MAX_BYTES = 15 * 1024 * 1024
        raw_name = Path(str(filename or "upload.bin")).name
        safe_base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw_name).strip(". ") or "upload.bin"
        if not content_b64:
            return {"success": False, "message": "文件内容为空"}
        try:
            b64_clean = str(content_b64)
            if "," in b64_clean and b64_clean.startswith("data:"):
                b64_clean = b64_clean.split(",", 1)[1]
            raw_bytes = base64.b64decode(b64_clean, validate=False)
        except Exception as e:
            return {"success": False, "message": f"文件解码失败: {e}"}
        if len(raw_bytes) > MAX_BYTES:
            return {"success": False, "message": "单个文件不能超过 15 MB"}

        upload_dir = get_canonical_config_file().parent / "remote_uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        unique_name = f"{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}_{safe_base}"
        dest = (upload_dir / unique_name).resolve()
        try:
            dest.relative_to(upload_dir.resolve())
        except ValueError:
            return {"success": False, "message": "非法文件名"}

        try:
            dest.write_bytes(raw_bytes)
            return {
                "success": True,
                "name": raw_name,
                "saved_path": str(dest),
                "size": len(raw_bytes),
                "mime": str(mime_type or ""),
            }
        except Exception as e:
            return {"success": False, "message": f"保存上传文件失败: {e}"}

    @classmethod
    def create_conversation(
        cls,
        prompt: str = "",
        project_id: str = "",
        model: str = "pro",
        title: str = "",
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """调用本机 language_server 官方 ConversationService/CreateConversation 新建对话并可选立即发送首条消息"""
        msg = str(prompt or "").strip()
        att_list = attachments if isinstance(attachments, list) else []
        if att_list:
            att_lines = [f"- {a.get('name', 'file')}: {a['saved_path']}" for a in att_list if isinstance(a, dict) and a.get("saved_path")]
            if att_lines:
                att_block = "[附件文件]\n" + "\n".join(att_lines)
                msg = f"{msg}\n\n{att_block}" if msg else att_block

        model_str = str(model or "").strip()
        is_specific_model = bool(model_str and model_str.lower() not in ("pro", "flash", "flash_lite", "inherit"))

        payload: Dict[str, Any] = {}
        if title and str(title).strip():
            payload["title"] = str(title).strip()
        if project_id and str(project_id).strip():
            payload["projectId"] = str(project_id).strip()
        if model_str:
            payload["model"] = model_str
        if msg:
            payload["prompt"] = [{"text": msg}]

        resp = cls._call_ls_conversation_service("CreateConversation", payload)
        used_fallback_send = False
        # 若 CreateConversation 拒绝特定 MODEL_PLACEHOLDER_* / Orchestrator 模型名，则先建空会话再经 SendUserCascadeMessage 携带精确 requestedModel 发送
        if not (isinstance(resp, dict) and isinstance(resp.get("conversation"), dict)) and is_specific_model:
            fallback_payload: Dict[str, Any] = {}
            if title and str(title).strip():
                fallback_payload["title"] = str(title).strip()
            if project_id and str(project_id).strip():
                fallback_payload["projectId"] = str(project_id).strip()
            resp = cls._call_ls_conversation_service("CreateConversation", fallback_payload)
            used_fallback_send = bool(isinstance(resp, dict) and isinstance(resp.get("conversation"), dict) and msg)

        if isinstance(resp, dict) and isinstance(resp.get("conversation"), dict):
            conv = resp["conversation"]
            cid = str(conv.get("id") or "")
            ann = conv.get("annotations") or {}
            st = conv.get("state") or {}
            c_title = (ann.get("title") or st.get("summary") or msg[:28] or "新对话").strip()
            if used_fallback_send and cid and msg:
                cls.send_message(msg, conv_id=cid, conv_title=c_title, model=model_str)
            return {
                "success": True,
                "conversation_id": cid,
                "title": c_title,
                "message": "已创建新对话",
            }
        return {"success": False, "message": "创建新对话失败：未能连接到本机 Antigravity 服务"}

    @classmethod
    def switch_model_via_cdp(cls, model_label: str) -> Dict[str, Any]:
        """尝试通过 CDP 同步切换 Antigravity 当前窗口的模型选择器（无 CDP 时仍作为发送与新对话默认模型生效）"""
        lbl = str(model_label or "").strip()
        if not lbl:
            return {"success": False, "message": "未指定模型"}
        ws_url = cls._get_cdp_page_ws()
        if not ws_url:
            return {"success": True, "synced_cdp": False, "message": f"已选定模型：{lbl}（发送与新建对话时生效）"}

        from core.localization import LocalizationManager
        js = f"""
        (async () => {{
            const rawTarget = {json.dumps(lbl.lower(), ensure_ascii=False)};
            const norm = (s) => String(s || '').toLowerCase()
                .replace(/[()（）\\[\\]【】_\\-·•:,]+/g, ' ')
                .replace(/\\s+/g, ' ')
                .trim();
            const targetNorm = norm(rawTarget);
            const targetTokens = targetNorm.split(' ').filter(Boolean);
            const isVis = (el) => {{
                if (!el) return false;
                const r = el.getBoundingClientRect();
                const st = window.getComputedStyle(el);
                return r.width > 16 && r.height > 12 && st.visibility !== 'hidden' && st.display !== 'none';
            }};
            const btns = Array.from(document.querySelectorAll('button, [role="button"]')).filter(isVis);
            const kwRe = /orchestrator|编排|gemini|claude|gpt|flash|pro|neon|carbon|helium|hydrogen|opus|sonnet/i;
            let trigger = document.querySelector('[data-testid="model-selector-trigger"]');
            if (!isVis(trigger)) trigger = null;
            if (!trigger) {{
                trigger = btns.find(b => {{
                    const aria = (b.getAttribute('aria-label') || '').toLowerCase();
                    return b.hasAttribute('data-model-selected') || aria.includes('select model') || aria.includes('选择模型');
                }}) || null;
            }}
            if (!trigger) {{
                trigger = btns.find(b => kwRe.test(b.innerText || '') || kwRe.test(b.getAttribute('data-model-label') || '')) || null;
            }}
            if (!trigger) return {{ ok: false }};
            trigger.click();
            await new Promise(r => setTimeout(r, 260));
            const opts = Array.from(
                document.querySelectorAll('[role="menuitem"], [role="menuitemradio"], [role="option"], [data-testid*="model-option"], button, li')
            ).filter(o => isVis(o) && o !== trigger && !o.contains(trigger));
            const getOptText = (o) => ((o.getAttribute('data-model-label') || '') + ' ' + (o.innerText || '')).trim();
            const tokenMatches = (normTxt, tok) => {{
                if (normTxt.includes(tok)) return true;
                if (tok === 'orchestrator' && normTxt.includes('编排')) return true;
                if (tok === '编排' && normTxt.includes('orchestrator')) return true;
                return false;
            }};
            const pickBest = (list) => list.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0] || null;
            let pick = pickBest(opts.filter(o => norm(o.getAttribute('data-model-label') || o.innerText) === targetNorm));
            if (!pick) {{
                pick = pickBest(opts.filter(o => {{
                    const txt = getOptText(o).toLowerCase();
                    return txt.includes(rawTarget) || norm(txt).includes(targetNorm);
                }}));
            }}
            if (!pick && targetTokens.length > 0) {{
                pick = pickBest(opts.filter(o => {{
                    const nt = norm(getOptText(o));
                    return nt && nt.length <= 160 && targetTokens.every(tok => tokenMatches(nt, tok));
                }}));
            }}
            if (pick) {{ pick.click(); return {{ ok: true }}; }}
            document.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Escape', bubbles: true }}));
            return {{ ok: false }};
        }})()
        """
        res = LocalizationManager._cdp_eval_js(ws_url, js, timeout=3.5)
        if isinstance(res, dict) and res.get("ok"):
            return {"success": True, "synced_cdp": True, "message": f"已切换模型：{lbl}"}
        return {"success": True, "synced_cdp": False, "message": f"已选定模型：{lbl}"}

    @classmethod
    def trigger_action_via_cdp(cls, action: str) -> Dict[str, Any]:
        """通过 CDP 远程触发 Antigravity 快捷操作：approve / reject / stop / retry / new_chat"""
        act = str(action or "").strip().lower()
        patterns = {
            "approve": ["accept", "allow", "proceed", "approve", "run", "confirm", "允许", "同意", "继续", "确认", "运行"],
            "reject": ["reject", "deny", "decline", "拒绝", "取消授权"],
            "stop": ["stop", "cancel", "abort", "停止", "中止"],
            "retry": ["retry", "try again", "重试", "重新尝试"],
            "new_chat": ["new chat", "new conversation", "start conversation", "新对话", "新建对话"],
        }
        if act not in patterns:
            return {"success": False, "message": f"不支持的远程操作: {act}"}

        ws_url = cls._get_cdp_page_ws()
        if not ws_url:
            return {"success": False, "message": "未检测到运行中的 Antigravity 客户端"}

        from core.localization import LocalizationManager

        kw_list = patterns[act]
        js = f"""
        (() => {{
            const kws = {json.dumps(kw_list, ensure_ascii=False)};
            const isVisible = (el) => {{
                if (!el) return false;
                const r = el.getBoundingClientRect();
                const st = window.getComputedStyle(el);
                return r.width > 12 && r.height > 12 && st.visibility !== 'hidden' && st.display !== 'none';
            }};
            const btns = Array.from(document.querySelectorAll('button, [role="button"]')).filter(b => isVisible(b) && !b.disabled);
            for (const kw of kws) {{
                const hit = btns.find(b => {{
                    const txt = ((b.innerText || '') + ' ' + (b.getAttribute('aria-label') || '') + ' ' + (b.title || '')).trim().toLowerCase();
                    return txt === kw || (txt.length <= 28 && txt.includes(kw));
                }});
                if (hit) {{
                    hit.click();
                    return {{ ok: true, label: (hit.innerText || hit.getAttribute('aria-label') || kw).trim() }};
                }}
            }}
            return {{ ok: false, error: '当前页面未找到对应的可点击按钮' }};
        }})()
        """
        res = LocalizationManager._cdp_eval_js(ws_url, js, timeout=4.0)
        if isinstance(res, dict) and res.get("ok"):
            return {"success": True, "message": f"已触发操作：{res.get('label', act)}"}
        err = res.get("error") if isinstance(res, dict) else "未找到可触发的按钮"
        return {"success": False, "message": err}

    @classmethod
    def capture_screenshot_via_cdp(cls) -> Dict[str, Any]:
        """按需通过 CDP Page.captureScreenshot 抓取当前 Antigravity 画面预览"""
        ws_url = cls._get_cdp_page_ws()
        if not ws_url:
            return {"success": False, "message": "未检测到运行中的 Antigravity 客户端"}
        try:
            import websocket
            ws = websocket.create_connection(ws_url, timeout=5.0, suppress_origin=True)
            try:
                ws.send(json.dumps({
                    "id": 2,
                    "method": "Page.captureScreenshot",
                    "params": {"format": "jpeg", "quality": 65},
                }))
                deadline = time.time() + 5.0
                resp = {}
                while time.time() < deadline:
                    raw_msg = ws.recv()
                    if not raw_msg:
                        break
                    cand_resp = json.loads(raw_msg)
                    if isinstance(cand_resp, dict) and cand_resp.get("id") == 2:
                        resp = cand_resp
                        break
                b64 = (resp.get("result") or {}).get("data")
                if b64:
                    return {"success": True, "mime": "image/jpeg", "data_url": f"data:image/jpeg;base64,{b64}"}
                return {"success": False, "message": "截图返回数据为空"}
            finally:
                ws.close()
        except Exception as e:
            return {"success": False, "message": f"截图失败: {e}"}

    @classmethod
    def list_accounts(cls) -> Dict[str, Any]:
        """列出账号池内全部账号摘要（供远程网页端指定切换任意账号）"""
        from core.account_pool import get_shared_account_pool_manager
        mgr = get_shared_account_pool_manager()
        summary = mgr.get_accounts_summary()
        items = []
        for a in summary.get("accounts", []):
            q = a.get("quota") or {}
            f_info = q.get("forbidden_info") if isinstance(q.get("forbidden_info"), dict) else None
            items.append({
                "id": a.get("id", ""),
                "email": a.get("email", ""),
                "name": a.get("name", ""),
                "is_active": bool(a.get("is_active")),
                "tier": q.get("tier_display") or q.get("tier") or "Free",
                "status": str(q.get("status") or "HEALTHY").upper(),
                "claude_5h_percent": q.get("claude_5h_percent", q.get("five_hour_percent", 0)),
                "gemini_5h_percent": q.get("gemini_5h_percent", q.get("five_hour_percent", 0)),
                "error": str(q.get("error") or ""),
                "forbidden_info": (
                    {
                        "reason_type": str(f_info.get("reason_type") or ""),
                        "short_tag": str(f_info.get("short_tag") or ""),
                        "title": str(f_info.get("title") or ""),
                        "action_url": str(f_info.get("action_url") or ""),
                        "action_label": str(f_info.get("action_label") or ""),
                    }
                    if f_info else None
                ),
            })
        return {
            "success": True,
            "accounts": items,
            "pending_reload": bool(summary.get("pending_reload")),
            "pending_account_email": str(summary.get("pending_account_email") or ""),
            "pending_account_id": str(summary.get("pending_account_id") or ""),
        }

    @classmethod
    def launch_antigravity(cls) -> Dict[str, Any]:
        """由已鉴权的远程控制台一键拉起本机 Antigravity 客户端"""
        if cls.is_antigravity_online(force_refresh=True):
            return {"success": True, "already_running": True, "message": "Antigravity 客户端已在运行中"}
        try:
            from core.localization import LocalizationManager
            ok, msg = LocalizationManager.launch_antigravity()
            with cls._ag_online_lock:
                cls._ag_online_cache_ts = 0.0
            return {"success": bool(ok), "message": msg or ("已触发启动 Antigravity 客户端" if ok else "启动失败")}
        except Exception as e:
            return {"success": False, "message": f"远程启动失败: {e}"}

    _ag_online_lock = threading.Lock()
    _ag_online_cache_ts: float = 0.0
    _ag_online_cache_val: bool = False

    @classmethod
    def is_antigravity_online(cls, force_refresh: bool = False, ttl_sec: float = 2.0) -> bool:
        """检测本机 Antigravity 客户端是否在线运行（带 2s 短缓存避免频繁拉起进程查询）"""
        now = time.time()
        if not force_refresh:
            with cls._ag_online_lock:
                if cls._ag_online_cache_ts > 0 and (now - cls._ag_online_cache_ts) < ttl_sec:
                    return cls._ag_online_cache_val
        running = False
        try:
            from core.localization import LocalizationManager
            running = bool(LocalizationManager.is_running())
        except Exception:
            running = False
        with cls._ag_online_lock:
            cls._ag_online_cache_ts = time.time()
            cls._ag_online_cache_val = running
        return running

    @classmethod
    def get_overview(cls, port: int = 49222) -> Dict[str, Any]:
        from core.account_pool import get_shared_account_pool_manager

        ag_running = cls.is_antigravity_online(force_refresh=True)
        cdp_ready = cls._get_cdp_page_ws() is not None

        mgr = get_shared_account_pool_manager()
        summary = mgr.get_accounts_summary()
        accounts = summary.get("accounts", [])
        active = next((a for a in accounts if a.get("is_active")), None)
        healthy_backups = sum(
            1 for a in accounts
            if not a.get("is_active") and str((a.get("quota") or {}).get("status") or "").upper() in ("HEALTHY", "LOW")
        )
        active_info = None
        if active:
            q = active.get("quota") or {}
            active_info = {
                "email": active.get("email", ""),
                "tier": q.get("tier_display") or q.get("tier") or "Free",
                "status": q.get("status") or "HEALTHY",
                "claude_5h_percent": q.get("claude_5h_percent", q.get("five_hour_percent", 0)),
                "gemini_5h_percent": q.get("gemini_5h_percent", q.get("five_hour_percent", 0)),
            }

        convs = cls.list_conversations(limit=30)
        running_tasks = sum(1 for c in convs if c.get("is_running"))

        return {
            "success": True,
            "antigravity_running": ag_running,
            "cdp_ready": cdp_ready,
            "running_tasks": running_tasks,
            "total_accounts": len(accounts),
            "healthy_backups": healthy_backups,
            "active_account": active_info,
            "pending_reload": bool(summary.get("pending_reload")),
            "pending_account_email": str(summary.get("pending_account_email") or ""),
            "pending_account_id": str(summary.get("pending_account_id") or ""),
            "tunnel": get_tunnel_manager().get_status(port=port),
        }
