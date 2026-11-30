"""
Antigravity Orbit 远程网页控制引擎 (Remote Web Control Engine)
提供：
1. HMAC-SHA256 会话鉴权与防爆破限速 (RemoteAuthManager)
2. 会话列表/增量对话流读取与 CDP 实时操控 Antigravity (RemoteController)
3. Cloudflare Quick Tunnel 一键公网 HTTPS 隧道与自动安装 (CloudflareTunnelManager)
"""

import os
import re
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
        self._audit_events: List[Dict[str, Any]] = []
        self._server_salt = self._load_or_create_salt()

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

    def rotate_salt(self) -> str:
        """轮换签名密钥，立即使所有已登录远程设备会话失效"""
        new_salt = secrets.token_hex(32)
        with self._lock:
            self._server_salt = new_salt
            self._audit_events.append({
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "client": "localhost",
                "event": "revoke_all",
                "detail": "已手动下线全部远程设备",
            })
            self._audit_events = self._audit_events[-20:]
        try:
            salt_file = get_canonical_config_file().parent / ".remote_salt"
            salt_file.parent.mkdir(parents=True, exist_ok=True)
            salt_file.write_text(new_salt, encoding="utf-8")
        except Exception:
            pass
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
        cmd = [str(bin_path), "tunnel", "--url", f"http://127.0.0.1:{int(port)}", "--no-autoupdate"]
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
                err_tail = ""
                try:
                    lines = [ln.strip() for ln in log_file.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
                    if lines:
                        err_tail = lines[-1][-180:]
                except Exception:
                    pass
                with self._lock:
                    self._last_error = err_tail or f"cloudflared 提前退出 (code={proc.returncode})"
                return {"success": False, "message": self._last_error}
            time.sleep(0.35)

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
    def _call_ls_rpc(cls, service_method: str, payload: Dict[str, Any], timeout: float = 2.0) -> Tuple[int, Optional[Dict[str, Any]], str]:
        """通用调用本机 language_server ConnectRPC (支持 HTTPS/HTTP 自动回退，零 CDP 依赖)"""
        try:
            import ssl

            ls_info = cls._get_cached_ls_info()
            if not ls_info or not ls_info.get("port") or not ls_info.get("csrf"):
                return 0, None, "未检测到运行中的 Antigravity language_server"

            port = int(ls_info["port"])
            csrf = str(ls_info["csrf"])
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
                "x-codeium-csrf-token": csrf,
            }
            ctx = ssl._create_unverified_context()
            opener_no_proxy = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx),
            )
            last_err = ""
            for scheme in ("https", "http"):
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
                    return he.code, None, raw[:240]
                except Exception as ex:
                    last_err = str(ex)
                    continue
            return 0, None, last_err or "连接 language_server 失败"
        except Exception as e:
            return 0, None, str(e)

    @classmethod
    def _call_ls_conversation_service(cls, method: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """调用本机 language_server 的 product.v1.ConversationService"""
        code, data, _ = cls._call_ls_rpc(f"product.v1.ConversationService/{method}", payload, timeout=1.5)
        if code == 200 and isinstance(data, dict):
            return data
        return None

    @classmethod
    def _load_db_workspace_map(cls) -> Dict[str, Tuple[str, str]]:
        """从 conversation_summaries.db 构建 conversation_id -> (project_name, workspace_path) 映射"""
        mapping: Dict[str, Tuple[str, str]] = {}
        if not DB_PATH.exists():
            return mapping
        try:
            con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)
            cur = con.cursor()
            cur.execute("SELECT conversation_id, workspace_uris FROM conversation_summaries;")
            for cid, raw_uris in cur.fetchall():
                if cid:
                    mapping[str(cid)] = cls._decode_workspace_project(raw_uris)
            con.close()
        except Exception:
            pass
        return mapping

    @classmethod
    def list_conversations(cls, limit: int = 40, only_archived: bool = False) -> List[Dict[str, Any]]:
        """读取主会话列表（支持筛选未归档或已归档会话，精准剔除子代理）"""
        ws_map = cls._load_db_workspace_map()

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
                proj_name, ws_path = ws_map.get(cid, ("", ""))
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
                    "project_name": proj_name or "默认工程",
                    "project_id": str(meta.get("projectId") or ""),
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
            con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)
            cur = con.cursor()
            try:
                cur.execute(
                    "SELECT conversation_id, title, status, not_fully_idle, workspace_uris, last_modified_time, parent_conversation_id, nesting_depth, agent_name "
                    "FROM conversation_summaries ORDER BY rowid DESC LIMIT ?;",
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
            con.close()
        except Exception:
            return []

        result = []
        for row in rows:
            if has_hierarchy:
                conv_id, title, status, not_fully_idle, workspace_uris, updated_at, parent_id, depth, agent_name = row
                if (parent_id and str(parent_id).strip()) or int(depth or 0) > 0 or (agent_name and str(agent_name).strip()):
                    continue
            else:
                conv_id, title, status, not_fully_idle, workspace_uris = row
                updated_at = ""

            clean_title = (title or "").strip()
            # 无标题的通常是浏览器/工具子代理会话，跳过
            if not conv_id or not clean_title:
                continue
            proj_name, ws_path = cls._decode_workspace_project(workspace_uris)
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
                "project_name": proj_name or "默认工程",
                "project_id": "",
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

    @classmethod
    def get_conversation_messages(
        cls,
        conv_id: str,
        after_step: int = -1,
        max_messages: int = 24,
        before_step: Optional[int] = None,
    ) -> Dict[str, Any]:
        """分页/增量读取指定会话的 transcript.jsonl 步骤流（首次只加载最近 24 条以极大提升响应速度）"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return {"success": False, "message": "无效的会话 ID", "messages": [], "max_step": after_step}

        t_path = BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not t_path.exists():
            return {"success": True, "messages": [], "max_step": after_step, "is_running": False, "has_more": False}

        all_msgs: List[Dict[str, Any]] = []
        max_step = int(after_step)
        pending_prompt: Optional[Dict[str, Any]] = None
        last_raw_obj: Optional[Dict[str, Any]] = None
        try:
            with open(t_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()

            for raw in lines:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except Exception:
                    continue
                s_idx = obj.get("step_index")
                if s_idx is None:
                    continue
                s_idx = int(s_idx)
                last_raw_obj = obj
                if s_idx > max_step:
                    max_step = s_idx
                if after_step >= 0 and s_idx <= after_step:
                    continue
                if before_step is not None and s_idx >= before_step:
                    continue

                src = obj.get("source") or ""
                mtype = obj.get("type") or ""
                content = (obj.get("content") or "").strip()
                status = obj.get("status") or ""

                role = ""
                if src == "USER" or mtype == "USER_INPUT":
                    m_req = re.search(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", content)
                    if m_req:
                        content = m_req.group(1).strip()
                    else:
                        content = re.sub(
                            r"<(?:ADDITIONAL_METADATA|SYSTEM_MESSAGE|CONTEXT_SUMMARY|BROWSER_HOST_FACTS)>[\s\S]*?</(?:ADDITIONAL_METADATA|SYSTEM_MESSAGE|CONTEXT_SUMMARY|BROWSER_HOST_FACTS)>",
                            "",
                            content,
                        ).strip()
                    if not content or content.startswith("The following is a <SYSTEM_MESSAGE>"):
                        continue
                    role = "user"
                elif status == "ERROR" or mtype == "ERROR_MESSAGE":
                    if not content:
                        continue
                    role = "error"
                elif src == "MODEL" and mtype == "PLANNER_RESPONSE":
                    content = re.sub(r"<thought>[\s\S]*?</thought>", "", content).strip()
                    content = re.sub(r"\[([^\]]+)\]\(file:///[^)]+\)", r"`\1`", content)
                    content = re.sub(r"!\[[^\]]*\]\(file:///[^)]+\)", "", content).strip()
                    if not content:
                        continue
                    role = "assistant"
                else:
                    continue

                all_msgs.append({
                    "step": s_idx,
                    "role": role,
                    "text": content[:8000],
                    "created_at": obj.get("created_at") or "",
                })

            has_more = False
            limit_n = max(5, min(100, int(max_messages)))
            if len(all_msgs) > limit_n:
                has_more = True
                messages = all_msgs[-limit_n:]
            else:
                messages = all_msgs
            earliest_step = messages[0]["step"] if messages else None

            # 检测最新一步是否为等待用户选择的 ask_question 或待确认的 RequestFeedback
            if isinstance(last_raw_obj, dict):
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
                                pending_prompt = {
                                    "type": "ask_question",
                                    "question": str(q0.get("question") or "请选择一项继续"),
                                    "options": opts[:8],
                                }
                                break
                        except Exception:
                            pass
                    elif tc_name in ("write_file", "edit_file") and isinstance(tc_args, dict):
                        args_s = json.dumps(tc_args, ensure_ascii=False)
                        if '"RequestFeedback": true' in args_s or '"RequestFeedback":true' in args_s:
                            pending_prompt = {
                                "type": "feedback",
                                "question": "已生成待确认方案，是否继续执行？",
                                "options": ["继续执行", "需要调整"],
                            }
                            break
        except Exception as e:
            return {"success": False, "message": f"读取会话记录失败: {e}", "messages": [], "max_step": max_step, "has_more": False}

        # 检查是否仍在运行
        is_running = False
        try:
            if DB_PATH.exists():
                con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.5)
                cur = con.cursor()
                cur.execute("SELECT status, not_fully_idle FROM conversation_summaries WHERE conversation_id = ?;", (cid,))
                r = cur.fetchone()
                con.close()
                if r:
                    is_running = bool(r[0] == "CASCADE_RUN_STATUS_RUNNING" or r[1])
        except Exception:
            pass

        return {
            "success": True,
            "conv_id": cid,
            "messages": messages,
            "max_step": max_step,
            "earliest_step": earliest_step,
            "has_more": has_more,
            "is_running": is_running,
            "pending_prompt": pending_prompt,
        }

    @classmethod
    def export_conversation_markdown(cls, conv_id: str) -> Dict[str, Any]:
        """将指定对话导出为干净可读的 Markdown 文本"""
        cid = str(conv_id or "").strip()
        if not cid or "/" in cid or "\\" in cid or ".." in cid:
            return {"success": False, "message": "无效的会话 ID"}

        title = f"Conversation {cid[:8]}"
        proj_name = "默认工程"
        try:
            if DB_PATH.exists():
                con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)
                cur = con.cursor()
                cur.execute("SELECT title, workspace_uris FROM conversation_summaries WHERE conversation_id = ?;", (cid,))
                row = cur.fetchone()
                con.close()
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
            appdata = os.environ.get("APPDATA")
            if appdata:
                port_candidates.append(Path(appdata) / "Antigravity" / "DevToolsActivePort")
            port_candidates.append(Path.home() / "AppData" / "Roaming" / "Antigravity" / "DevToolsActivePort")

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

            # 优先选择可见的主应用页面 (非 devtools / 非嵌入 iframe)
            for t in targets:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    url = str(t.get("url") or "")
                    if "devtools://" not in url and "127.0.0.1:49222" not in url:
                        return t["webSocketDebuggerUrl"]
            for t in targets:
                if t.get("webSocketDebuggerUrl"):
                    return t["webSocketDebuggerUrl"]
        except Exception:
            pass
        return None

    @classmethod
    def send_message(
        cls,
        text: str,
        conv_id: str = "",
        conv_title: str = "",
        model: str = "",
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """优先通过本机 language_server 原生 SendUserCascadeMessage RPC 发送消息（零 CDP 依赖），必要时回退 CDP"""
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
            if model and str(model).strip() and str(model).strip() not in ("pro", "flash", "flash_lite"):
                rpc_payload["cascadeConfig"] = {
                    "plannerConfig": {
                        "requestedModel": {"model": str(model).strip()}
                    }
                }
            code, _, err = cls._call_ls_rpc(
                "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
                rpc_payload,
                timeout=6.0,
            )
            if code == 200:
                return {"success": True, "message": "已发送给 Antigravity"}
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
    def list_models(cls) -> Dict[str, Any]:
        """读取当前账号在 Antigravity language_server 中真实的模型列表与默认选中模型（与客户端 1:1 对齐）"""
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
            for c in cfgs:
                if not isinstance(c, dict):
                    continue
                label = str(c.get("label") or "").strip()
                moa = c.get("modelOrAlias") or {}
                mid = str(moa.get("model") or moa.get("alias") or "").strip()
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
                models.append({
                    "id": mid,
                    "label": label,
                    "remaining_pct": rem_pct,
                    "tag": str(c.get("tagTitle") or ""),
                })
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
        """列出可用项目（合并活跃会话中的 projectId 与本地已发现项目）"""
        projects: List[Dict[str, Any]] = []
        seen_names = set()
        for c in cls.list_conversations(limit=50):
            pname = (c.get("project_name") or "").strip()
            pid = (c.get("project_id") or "").strip()
            if pname and pname not in seen_names:
                seen_names.add(pname)
                projects.append({
                    "id": pid,
                    "name": pname,
                    "path": c.get("workspace_path") or "",
                })
        return {"success": True, "projects": projects}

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

        payload: Dict[str, Any] = {}
        if title and str(title).strip():
            payload["title"] = str(title).strip()
        if project_id and str(project_id).strip():
            payload["projectId"] = str(project_id).strip()
        if model and str(model).strip():
            payload["model"] = str(model).strip()
        if msg:
            payload["prompt"] = [{"text": msg}]

        resp = cls._call_ls_conversation_service("CreateConversation", payload)
        if isinstance(resp, dict) and isinstance(resp.get("conversation"), dict):
            conv = resp["conversation"]
            cid = str(conv.get("id") or "")
            ann = conv.get("annotations") or {}
            st = conv.get("state") or {}
            c_title = (ann.get("title") or st.get("summary") or msg[:28] or "新对话").strip()
            return {
                "success": True,
                "conversation_id": cid,
                "title": c_title,
                "message": "已创建新对话",
            }
        return {"success": False, "message": "创建新对话失败：未能连接到本机 Antigravity 服务"}

    @classmethod
    def switch_model_via_cdp(cls, model_label: str) -> Dict[str, Any]:
        """尝试通过 CDP 同步切换 Antigravity 当前窗口的模型选择器（无 CDP 时仍作为新对话默认模型生效）"""
        lbl = str(model_label or "").strip()
        if not lbl:
            return {"success": False, "message": "未指定模型"}
        ws_url = cls._get_cdp_page_ws()
        if not ws_url:
            return {"success": True, "synced_cdp": False, "message": f"已选定模型：{lbl}（新建对话时生效）"}

        from core.localization import LocalizationManager
        js = f"""
        (async () => {{
            const target = {json.dumps(lbl.lower(), ensure_ascii=False)};
            const isVis = (el) => {{
                if (!el) return false;
                const r = el.getBoundingClientRect();
                return r.width > 16 && r.height > 12;
            }};
            const btns = Array.from(document.querySelectorAll('button, [role="button"]')).filter(isVis);
            const trigger = btns.find(b => {{
                const t = (b.innerText || '').toLowerCase();
                return t.includes('gemini') || t.includes('claude') || t.includes('gpt') || t.includes('flash') || t.includes('pro');
            }});
            if (!trigger) return {{ ok: false }};
            trigger.click();
            await new Promise(r => setTimeout(r, 220));
            const opts = Array.from(document.querySelectorAll('[role="menuitem"], [role="option"], button, li')).filter(isVis);
            const pick = opts.find(o => (o.innerText || '').toLowerCase().includes(target));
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
                resp = json.loads(ws.recv())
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
        from core.account_pool import AccountPoolManager
        mgr = AccountPoolManager()
        summary = mgr.get_accounts_summary()
        items = []
        for a in summary.get("accounts", []):
            q = a.get("quota") or {}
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
            })
        return {"success": True, "accounts": items}

    @classmethod
    def get_overview(cls, port: int = 49222) -> Dict[str, Any]:
        from core.localization import LocalizationManager
        from core.account_pool import AccountPoolManager

        ag_running = False
        try:
            ag_running = LocalizationManager.is_running()
        except Exception:
            pass
        cdp_ready = cls._get_cdp_page_ws() is not None

        mgr = AccountPoolManager()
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
            "tunnel": get_tunnel_manager().get_status(port=port),
        }
