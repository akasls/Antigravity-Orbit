import os
import socket
import sys
import json
import mimetypes
import threading
import http.server
import urllib.parse
from pathlib import Path
from datetime import datetime
from .config import LOG_FILE, RESOURCE_DIR, BASE_DIR

if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _resolve_web_root() -> Path:
    """解析前端静态资源目录 core/web (兼容源码与打包模式)"""
    for cand in (
        RESOURCE_DIR / "core" / "web",
        BASE_DIR / "core" / "web",
        Path(__file__).resolve().parent / "web",
    ):
        if cand.exists() and cand.is_dir():
            return cand.resolve()
    return (Path(__file__).resolve().parent / "web").resolve()


def is_orbit_daemon_running(port: int = 49222) -> bool:
    """准确检测本地 Orbit 守护服务是否已在运行（兼容 Windows 0.0.0.0 绑定与 /ping 探活）"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/ping", timeout=0.6) as resp:
            if 200 <= resp.status < 500:
                return True
    except Exception:
        pass
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.4)
    try:
        if s.connect_ex(("127.0.0.1", int(port))) == 0:
            return True
    except Exception:
        pass
    finally:
        try:
            s.close()
        except Exception:
            pass
    for host in ("127.0.0.1", "0.0.0.0"):
        b = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            b.bind((host, int(port)))
        except socket.error:
            return True
        finally:
            try:
                b.close()
            except Exception:
                pass
    return False


_CLIENT_DISCONNECT_ERRORS = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)


class _ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = not sys.platform.startswith("win")
    daemon_threads = True
    request_queue_size = 64

    def server_bind(self):
        if sys.platform.startswith("win"):
            so_excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if so_excl is not None:
                try:
                    self.socket.setsockopt(socket.SOL_SOCKET, so_excl, 1)
                except Exception:
                    pass
        super().server_bind()

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, _CLIENT_DISCONNECT_ERRORS):
            return
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) in (10053, 10054, 10058):
            return
        super().handle_error(request, client_address)


class SingleInstanceLock:
    def __init__(self, port: int = 49222, notify_callback=None, api_bridge=None):
        self.port = port
        self.notify_callback = notify_callback
        self.api_bridge = api_bridge
        self.sock = None
        self.httpd = None
        self.server_thread = None

    def acquire(self) -> bool:
        if self.notify_callback or self.api_bridge:
            try:
                callback = self.notify_callback
                api_obj = self.api_bridge
                web_root = _resolve_web_root()
                remote_root = (web_root / "remote").resolve()
                server_port = self.port

                class _OrbitHttpHandler(http.server.BaseHTTPRequestHandler):
                    timeout = 30  # 防止公网/移动端半开连接无限阻塞工作线程

                    def _read_json_body(self, max_bytes: int = 5 * 1024 * 1024) -> dict | None:
                        try:
                            length = int(self.headers.get("Content-Length", 0) or 0)
                        except (TypeError, ValueError):
                            self._send_json(400, {"success": False, "error": "无效的 Content-Length", "message": "无效的 Content-Length"})
                            return None
                        if length < 0:
                            self._send_json(400, {"success": False, "error": "无效的 Content-Length", "message": "无效的 Content-Length"})
                            return None
                        if length > max_bytes:
                            self._send_json(413, {"success": False, "error": "请求体超过大小限制", "message": "请求体超过大小限制"})
                            return None
                        raw_body = self.rfile.read(length).decode("utf-8", errors="replace") if length > 0 else "{}"
                        if not raw_body.strip():
                            return {}
                        try:
                            parsed_body = json.loads(raw_body)
                            return parsed_body if isinstance(parsed_body, dict) else {}
                        except Exception:
                            self._send_json(400, {"success": False, "error": "JSON 请求体格式无效", "message": "JSON 请求体格式无效"})
                            return None

                    def _is_external_request(self) -> bool:
                        client_ip = (self.client_address[0] if self.client_address else "") or ""
                        if client_ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                            return True
                        if self.headers.get("CF-Connecting-IP") or self.headers.get("CF-Ray") or self.headers.get("X-Forwarded-For"):
                            return True
                        host_hdr = (self.headers.get("Host") or "").strip().lower()
                        if host_hdr:
                            if host_hdr.startswith("["):
                                end_br = host_hdr.find("]")
                                if end_br == -1:
                                    return True
                                host_only = host_hdr[:end_br + 1]
                                rest = host_hdr[end_br + 1:]
                                if rest and not (rest.startswith(":") and rest[1:].isdigit()):
                                    return True
                            else:
                                host_part, sep, port_part = host_hdr.partition(":")
                                if sep and not port_part.isdigit():
                                    return True
                                host_only = host_part
                            if host_only not in ("127.0.0.1", "localhost", "[::1]"):
                                return True
                        return False

                    def _get_client_key(self) -> str:
                        client_ip = (self.client_address[0] if self.client_address else "") or "local"
                        # 仅本机回环（cloudflared 隧道反代）来源才信任转发头，局域网直连强制以真实 IP 限流防伪造头绕过
                        if client_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                            fwd = (
                                self.headers.get("CF-Connecting-IP")
                                or (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
                            )
                            if fwd:
                                return fwd
                        return client_ip

                    def _check_remote_auth(self) -> tuple[bool, str]:
                        from core.config import load_config
                        from core.remote_control import get_auth_manager
                        cfg = load_config()
                        custom = cfg.get("customization", {})
                        if not custom.get("remote_access_enabled", False):
                            return False, "远程网页控制未开启"
                        pw = str(custom.get("remote_access_password", "")).strip()
                        if not pw:
                            return False, "尚未配置远程访问密码"
                        auth = get_auth_manager()
                        tok = auth.extract_token_from_headers(self.headers)
                        if not auth.verify_session_token(tok, pw):
                            return False, "未登录或会话已过期"
                        return True, ""

                    def _drain_request_body(self, max_bytes: int = 65536):
                        """在提前返回 401/403/200 前排空小体积 POST 请求体，防止 Windows TCP 发送 RST (WinError 10053)"""
                        try:
                            length = int(self.headers.get("Content-Length", 0) or 0)
                            if 0 < length <= max_bytes:
                                self.rfile.read(length)
                        except Exception:
                            pass

                    def _send_cors_headers(self):
                        if not self._is_external_request():
                            self.send_header("Access-Control-Allow-Origin", "*")
                            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                            self.send_header("Access-Control-Allow-Headers", "Content-Type, x-codeium-csrf-token, Authorization")

                    def _safe_write(self, data: bytes) -> bool:
                        try:
                            self.wfile.write(data)
                            return True
                        except _CLIENT_DISCONNECT_ERRORS:
                            return False
                        except OSError as exc:
                            if getattr(exc, "winerror", None) in (10053, 10054, 10058):
                                return False
                            raise

                    def _send_json(self, status_code: int, payload: dict, extra_headers: dict | None = None):
                        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                        try:
                            self.send_response(status_code)
                            self.send_header("Content-Type", "application/json; charset=utf-8")
                            self.send_header("Cache-Control", "no-store")
                            self._send_cors_headers()
                            if extra_headers:
                                for hk, hv in extra_headers.items():
                                    self.send_header(hk, hv)
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            self._safe_write(body)
                        except _CLIENT_DISCONNECT_ERRORS:
                            return
                        except OSError as exc:
                            if getattr(exc, "winerror", None) in (10053, 10054, 10058):
                                return
                            raise

                    def _serve_static_file(self, base_dir: Path, rel_path: str):
                        target = (base_dir / rel_path).resolve()
                        try:
                            target.relative_to(base_dir)
                        except ValueError:
                            self.send_response(403)
                            self.end_headers()
                            return
                        if target.exists() and target.is_file():
                            content = target.read_bytes()
                            ctype, _ = mimetypes.guess_type(str(target))
                            if not ctype:
                                ctype = "application/octet-stream"
                            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                                ctype += "; charset=utf-8"
                            try:
                                self.send_response(200)
                                self.send_header("Content-Type", ctype)
                                self.send_header("Cache-Control", "no-store")
                                self._send_cors_headers()
                                self.send_header("Content-Length", str(len(content)))
                                self.end_headers()
                                self._safe_write(content)
                            except _CLIENT_DISCONNECT_ERRORS:
                                return
                            except OSError as exc:
                                if getattr(exc, "winerror", None) in (10053, 10054, 10058):
                                    return
                                raise
                            return
                        self.send_response(404)
                        self.end_headers()

                    def do_OPTIONS(self):
                        self.send_response(204)
                        self._send_cors_headers()
                        self.end_headers()

                    def do_GET(self):
                        parsed = urllib.parse.urlparse(self.path)
                        req_path = parsed.path
                        qs = urllib.parse.parse_qs(parsed.query)
                        is_ext = self._is_external_request()

                        # 外部隧道/局域网访问根路径时直接跳转 /remote/
                        if is_ext and req_path == "/":
                            self.send_response(302)
                            self.send_header("Location", "/remote/")
                            self.end_headers()
                            return

                        # 远程控制静态页面: /remote, /remote/*
                        if req_path == "/remote":
                            self.send_response(302)
                            self.send_header("Location", "/remote/")
                            self.end_headers()
                            return
                        if req_path.startswith("/remote/"):
                            rel = req_path[8:].lstrip("/") or "index.html"
                            self._serve_static_file(remote_root, rel)
                            return

                        # 远程控制鉴权状态与受保护 GET 接口
                        if req_path == "/api/remote/auth_status":
                            from core.config import load_config
                            from core.remote_control import get_auth_manager, RemoteController
                            custom = load_config().get("customization", {})
                            enabled = bool(custom.get("remote_access_enabled", False))
                            pw = str(custom.get("remote_access_password", "")).strip()
                            auth = get_auth_manager()
                            tok = auth.extract_token_from_headers(self.headers)
                            authed = bool(enabled and pw and auth.verify_session_token(tok, pw))
                            force_ag = (qs.get("refresh") or [""])[0].strip().lower() in ("1", "true", "yes")
                            ag_running = RemoteController.is_antigravity_online(force_refresh=force_ag)
                            self._send_json(200, {
                                "enabled": enabled,
                                "configured": bool(pw),
                                "authenticated": authed,
                                "antigravity_running": ag_running,
                            })
                            return

                        if req_path.startswith("/api/remote/"):
                            ok_auth, err_auth = self._check_remote_auth()
                            if not ok_auth:
                                self._send_json(401, {"success": False, "error": err_auth})
                                return
                            from core.remote_control import RemoteController
                            if req_path == "/api/remote/overview":
                                self._send_json(200, RemoteController.get_overview(port=server_port))
                                return
                            if req_path == "/api/remote/conversations":
                                only_arch = (qs.get("archived") or [""])[0].strip().lower() in ("1", "true", "yes")
                                convs = RemoteController.list_conversations(limit=40, only_archived=only_arch)
                                payload = {"success": True, "conversations": convs}
                                if not only_arch:
                                    payload.update(RemoteController.get_remote_ui_state(conversations=convs))
                                self._send_json(200, payload)
                                return
                            if req_path == "/api/remote/ui_state":
                                self._send_json(200, {"success": True, **RemoteController.get_remote_ui_state()})
                                return
                            if req_path == "/api/remote/models":
                                self._send_json(200, RemoteController.list_models())
                                return
                            if req_path == "/api/remote/projects":
                                self._send_json(200, RemoteController.list_projects())
                                return
                            if req_path == "/api/remote/prompts":
                                from core.prompt_manager import PromptManager
                                self._send_json(200, {"success": True, "templates": PromptManager.get_custom_templates()})
                                return
                            if req_path == "/api/remote/accounts":
                                self._send_json(200, RemoteController.list_accounts())
                                return
                            if req_path == "/api/remote/export_markdown":
                                cid = (qs.get("conv_id") or [""])[0]
                                self._send_json(200, RemoteController.export_conversation_markdown(cid))
                                return
                            if req_path == "/api/remote/artifacts":
                                cid = (qs.get("conv_id") or [""])[0]
                                self._send_json(200, RemoteController.list_conversation_artifacts(cid))
                                return
                            if req_path == "/api/remote/artifact_content":
                                cid = (qs.get("conv_id") or [""])[0]
                                rel = (qs.get("rel") or [""])[0]
                                self._send_json(200, RemoteController.read_conversation_artifact(cid, rel))
                                return
                            if req_path == "/api/remote/brain_asset":
                                cid = (qs.get("conv_id") or [""])[0]
                                rel = (qs.get("rel") or [""])[0]
                                blob, mime_or_err = RemoteController.read_brain_asset(cid, rel)
                                if blob is None:
                                    status_c = 403 if mime_or_err == "forbidden" else 404
                                    self._send_json(status_c, {"success": False, "error": mime_or_err})
                                    return
                                self.send_response(200)
                                self.send_header("Content-Type", mime_or_err)
                                self.send_header("Content-Length", str(len(blob)))
                                self.send_header("Cache-Control", "private, max-age=300")
                                self.send_header("X-Content-Type-Options", "nosniff")
                                self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                                self.end_headers()
                                self._safe_write(blob)
                                return
                            if req_path == "/api/remote/messages":
                                cid = (qs.get("conv_id") or [""])[0]
                                after_s = (qs.get("after_step") or ["-1"])[0]
                                before_s = (qs.get("before_step") or [""])[0]
                                limit_s = (qs.get("limit") or ["24"])[0]
                                try:
                                    after_step = int(after_s)
                                except Exception:
                                    after_step = -1
                                try:
                                    before_step = int(before_s) if before_s.strip() else None
                                except Exception:
                                    before_step = None
                                try:
                                    limit_n = int(limit_s)
                                except Exception:
                                    limit_n = 24
                                self._send_json(200, RemoteController.get_conversation_messages(cid, after_step=after_step, max_messages=limit_n, before_step=before_step))
                                return
                            if req_path == "/api/remote/screenshot":
                                self._send_json(200, RemoteController.capture_screenshot_via_cdp())
                                return
                            if req_path == "/api/remote/usage_stats":
                                from core.monitor import AntigravityMonitor
                                days_s = (qs.get("days") or ["7"])[0]
                                ref_s = (qs.get("refresh") or ["0"])[0].strip().lower()
                                try:
                                    days_n = max(1, min(90, int(days_s)))
                                except Exception:
                                    days_n = 7
                                data = AntigravityMonitor.compute_usage_stats(days=days_n, force_refresh=(ref_s in ("1", "true", "yes")))
                                self._send_json(200, {"success": True, **data})
                                return
                            self._send_json(404, {"success": False, "error": "未知远程接口"})
                            return

                        # 安全隔离：外部/隧道请求严禁访问本机免密管理面板与内部接口
                        if is_ext:
                            self._send_json(403, {"success": False, "error": "外部访问仅允许通过 /remote 认证进入"})
                            return

                        if req_path == "/ping":
                            self._send_json(200, {"status": "ok", "pid": os.getpid(), "embedded_api": api_obj is not None})
                            return

                        if req_path == "/usage_summary":
                            try:
                                from core.monitor import AntigravityMonitor
                                q_cid = (qs.get("conv_id") or [""])[0].strip()
                                q_title = (qs.get("title") or [""])[0].strip()
                                stats = AntigravityMonitor.compute_usage_stats(days=7)
                                cur_task = AntigravityMonitor.compute_conversation_usage(conv_id=q_cid, title_hint=q_title)
                                active_acc = {}
                                pool_info = {"total": 0, "healthy": 0}
                                if api_obj is not None and hasattr(api_obj, "_account_mgr"):
                                    summ = api_obj._account_mgr.get_accounts_summary()
                                    pool_info = {"total": summ.get("total", 0), "healthy": summ.get("healthy", 0)}
                                    accs = summ.get("accounts") or []
                                    act = next((a for a in accs if a.get("is_active")), None)
                                    if act:
                                        q = act.get("quota") or {}
                                        active_acc = {
                                            "email": act.get("email", ""),
                                            "tier": q.get("tier_display") or q.get("tier") or "",
                                            "claude_5h": q.get("claude_5h_percent", q.get("five_hour_percent", 100)),
                                            "gemini_5h": q.get("gemini_5h_percent", q.get("five_hour_percent", 100)),
                                            "status": q.get("status", "HEALTHY"),
                                        }
                                self._send_json(200, {
                                    "success": True,
                                    "today": stats.get("today", {}),
                                    "period": stats.get("period", {}),
                                    "current_task": cur_task,
                                    "active_account": active_acc,
                                    "pool": pool_info,
                                })
                            except Exception as err:
                                self._send_json(500, {"success": False, "error": str(err)})
                            return

                        if req_path == "/export/cpa.zip" and api_obj is not None:
                            try:
                                zip_bytes = api_obj._account_mgr.build_cpa_export_zip()
                                self.send_response(200)
                                self.send_header("Content-Type", "application/zip")
                                self.send_header("Content-Disposition", 'attachment; filename="antigravity_cpa_accounts.zip"')
                                self.send_header("Cache-Control", "no-store")
                                self._send_cors_headers()
                                self.send_header("Content-Length", str(len(zip_bytes)))
                                self.end_headers()
                                self._safe_write(zip_bytes)
                            except Exception as err:
                                self._send_json(500, {"success": False, "error": str(err)})
                            return

                        # 嵌入式设置面板静态资源服务: /ui, /ui/, /ui/app.css, /ui/app.js 以及相对根路径 /app.css, /app.js
                        if req_path == "/ui" or req_path.startswith("/ui/") or req_path in ("/app.css", "/app.js", "/index.html"):
                            if req_path.startswith("/ui"):
                                rel = req_path[3:].lstrip("/")
                            else:
                                rel = req_path.lstrip("/")
                            if not rel:
                                rel = "index.html"
                            self._serve_static_file(web_root, rel)
                            return

                        self.send_response(404)
                        self.end_headers()

                    def do_POST(self):
                        parsed = urllib.parse.urlparse(self.path)
                        req_path = parsed.path
                        is_ext = self._is_external_request()

                        # 远程控制登录 / 登出 / 受保护控制动作
                        if req_path == "/api/remote/login":
                            try:
                                req_json = self._read_json_body(max_bytes=64 * 1024)
                                if req_json is None:
                                    return
                                input_pw = str(req_json.get("password") or "")
                                from core.config import load_config
                                from core.remote_control import get_auth_manager
                                custom = load_config().get("customization", {})
                                if not custom.get("remote_access_enabled", False):
                                    self._send_json(403, {"success": False, "message": "本机未开启远程网页控制开关"})
                                    return
                                conf_pw = str(custom.get("remote_access_password", "")).strip()
                                auth = get_auth_manager()
                                ok_pw, msg_pw = auth.verify_password(input_pw, conf_pw, client_key=self._get_client_key())
                                if not ok_pw:
                                    self._send_json(401, {"success": False, "message": msg_pw})
                                    return
                                tok = auth.issue_session_token(conf_pw)
                                is_https = (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"
                                cookie_val = f"{auth.COOKIE_NAME}={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={auth.SESSION_TTL_SEC}"
                                if is_https:
                                    cookie_val += "; Secure"
                                from core.remote_control import RemoteController
                                ag_running = RemoteController.is_antigravity_online(force_refresh=True)
                                self._send_json(
                                    200,
                                    {"success": True, "message": "登录成功", "token": tok, "antigravity_running": ag_running},
                                    extra_headers={"Set-Cookie": cookie_val},
                                )
                            except Exception as err:
                                self._send_json(500, {"success": False, "message": str(err)})
                            return

                        if req_path == "/api/remote/logout":
                            self._drain_request_body()
                            from core.remote_control import RemoteAuthManager
                            self._send_json(
                                200,
                                {"success": True},
                                extra_headers={"Set-Cookie": f"{RemoteAuthManager.COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"},
                            )
                            return

                        if req_path.startswith("/api/remote/"):
                            ok_auth, err_auth = self._check_remote_auth()
                            if not ok_auth:
                                self._drain_request_body()
                                self._send_json(401, {"success": False, "message": err_auth})
                                return
                            try:
                                req_json = self._read_json_body(max_bytes=25 * 1024 * 1024)
                                if req_json is None:
                                    return
                                from core.remote_control import RemoteController
                                if req_path == "/api/remote/send":
                                    res = RemoteController.send_message(
                                        req_json.get("text", ""),
                                        conv_id=req_json.get("conv_id", ""),
                                        conv_title=req_json.get("conv_title", ""),
                                        model=req_json.get("model", ""),
                                        attachments=req_json.get("attachments"),
                                    )
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/new_chat":
                                    res = RemoteController.create_conversation(
                                        prompt=req_json.get("prompt", ""),
                                        project_id=req_json.get("project_id", ""),
                                        model=req_json.get("model", "pro"),
                                        title=req_json.get("title", ""),
                                        attachments=req_json.get("attachments"),
                                    )
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/upload":
                                    res = RemoteController.save_uploaded_file(
                                        filename=req_json.get("filename", "upload.bin"),
                                        content_b64=req_json.get("content_b64", ""),
                                        mime_type=req_json.get("mime_type", ""),
                                    )
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/switch_model":
                                    res = RemoteController.switch_model_via_cdp(req_json.get("label", ""))
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/action":
                                    act = str(req_json.get("action") or "").strip().lower()
                                    if act == "stop":
                                        res = RemoteController.cancel_conversation(req_json.get("conv_id", ""))
                                    else:
                                        res = RemoteController.trigger_action_via_cdp(act)
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/switch_account":
                                    if api_obj is not None and hasattr(api_obj, "_account_mgr"):
                                        mgr = api_obj._account_mgr
                                    else:
                                        from core.account_pool import get_shared_account_pool_manager
                                        mgr = get_shared_account_pool_manager()
                                    target_id = str(req_json.get("account_id") or "").strip()
                                    force_sw = bool(req_json.get("force", False))
                                    if target_id:
                                        ok_sw, desc = mgr.switch_account(target_id, force_reload=force_sw)
                                        summary = mgr.get_accounts_summary()
                                        picked = next((a for a in summary.get("accounts", []) if a.get("id") == target_id), None)
                                        self._send_json(200, {
                                            "success": ok_sw,
                                            "email": (picked or {}).get("email", ""),
                                            "message": desc,
                                            "pending_reload": bool(summary.get("pending_reload")),
                                            "pending_account_email": str(summary.get("pending_account_email") or ""),
                                            "pending_account_id": str(summary.get("pending_account_id") or ""),
                                        })
                                    else:
                                        ok_sw, new_acc, desc = mgr.auto_switch_on_low_quota(
                                            force=True,
                                            allow_interrupt=force_sw,
                                            mark_exhausted=False,
                                        )
                                        summary = mgr.get_accounts_summary()
                                        self._send_json(200, {
                                            "success": ok_sw,
                                            "email": (new_acc or {}).get("email", ""),
                                            "message": desc,
                                            "pending_reload": bool(summary.get("pending_reload")),
                                            "pending_account_email": str(summary.get("pending_account_email") or ""),
                                            "pending_account_id": str(summary.get("pending_account_id") or ""),
                                        })
                                    return
                                if req_path == "/api/remote/pending_switch":
                                    if api_obj is not None and hasattr(api_obj, "_account_mgr"):
                                        mgr = api_obj._account_mgr
                                    else:
                                        from core.account_pool import get_shared_account_pool_manager
                                        mgr = get_shared_account_pool_manager()
                                    p_act = str(req_json.get("action") or "").strip().lower()
                                    if p_act == "cancel":
                                        mgr.set_pending_reload(False)
                                        self._send_json(200, {"success": True, "message": "已取消预约切号", "pending_reload": False})
                                        return
                                    if p_act == "force":
                                        p_aid = mgr.get_pending_account_id()
                                        p_email = mgr.get_pending_account_email()
                                        if p_aid:
                                            mgr.set_pending_reload(False)
                                            ok_f, desc_f = mgr.switch_account(p_aid, reload_session=True, force_reload=True)
                                            self._send_json(200, {"success": ok_f, "email": p_email, "message": desc_f, "pending_reload": False})
                                            return
                                        if mgr.has_pending_reload():
                                            from core.localization import LocalizationManager
                                            ok_f, desc_f = LocalizationManager.reload_language_server(force=True, expected_email=p_email)
                                            mgr.set_pending_reload(False)
                                            self._send_json(200, {"success": ok_f, "email": p_email, "message": desc_f, "pending_reload": False})
                                            return
                                        self._send_json(200, {"success": False, "message": "当前没有等待中的预约切号", "pending_reload": False})
                                        return
                                    self._send_json(400, {"success": False, "message": "未知预约操作"})
                                    return
                                if req_path == "/api/remote/update_conversation":
                                    res = RemoteController.update_conversation(
                                        conv_id=req_json.get("conv_id", ""),
                                        title=req_json.get("title"),
                                        archived=req_json.get("archived"),
                                    )
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/delete_conversation":
                                    res = RemoteController.delete_conversation(conv_id=req_json.get("conv_id", ""))
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/ui_state":
                                    res = RemoteController.update_remote_ui_state(req_json)
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/launch_antigravity":
                                    self._send_json(200, RemoteController.launch_antigravity())
                                    return
                                if req_path == "/api/remote/queue/delete":
                                    res = RemoteController.delete_queued_message(
                                        conv_id=req_json.get("conv_id", ""),
                                        queue_id=req_json.get("queue_id", ""),
                                        step_index=req_json.get("step_index"),
                                    )
                                    self._send_json(200, res)
                                    return
                                if req_path == "/api/remote/queue/send_all":
                                    res = RemoteController.flush_queued_messages(conv_id=req_json.get("conv_id", ""))
                                    self._send_json(200, res)
                                    return
                                self._send_json(404, {"success": False, "message": "未知远程接口"})
                            except Exception as err:
                                self._send_json(500, {"success": False, "message": str(err)})
                            return

                        # 安全隔离：外部/隧道请求严禁调用本机免密 /api/* 或 /notify
                        if is_ext:
                            self._drain_request_body()
                            self._send_json(403, {"success": False, "error": "外部访问仅允许调用受鉴权的 /api/remote/* 接口"})
                            return

                        if req_path == "/notify" and callback:
                            try:
                                data = self._read_json_body(max_bytes=5 * 1024 * 1024)
                                if data is None:
                                    return
                                proj = str(data.get("project_name") or "").strip() or "默认工程"
                                status = data.get("status", "正常完成")
                                summary = data.get("summary", "")
                                conv_id_arg = str(data.get("conv_id") or "").strip()
                                if proj == "默认工程" or not conv_id_arg:
                                    try:
                                        from core.config import DB_PATH
                                        if DB_PATH.exists():
                                            from contextlib import closing as _closing
                                            import sqlite3 as _sqlite3
                                            import urllib.parse as _up
                                            with _closing(_sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.0)) as _con:
                                                _cur = _con.cursor()
                                                _cols = {r[1] for r in _cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                                                _where = "WHERE COALESCE(parent_conversation_id, '') = ''" if "parent_conversation_id" in _cols else ""
                                                _cid_col = "conversation_id" if "conversation_id" in _cols else ("id" if "id" in _cols else "''")
                                                _row = _cur.execute(
                                                    f"SELECT {_cid_col}, title, workspace_uris FROM conversation_summaries {_where} ORDER BY last_modified_time DESC LIMIT 1;"
                                                ).fetchone()
                                            if _row:
                                                _cid, _t, _uris = str(_row[0] or ""), _row[1] or "", _row[2] or ""
                                                if not conv_id_arg and _cid:
                                                    conv_id_arg = _cid
                                                if proj == "默认工程":
                                                    _pname = ""
                                                    if _uris:
                                                        try:
                                                            _ul = json.loads(_uris)
                                                            if _ul and isinstance(_ul, list):
                                                                _clean = _up.unquote(_ul[0]).replace("file:///", "").replace("/", os.sep)
                                                                _pname = os.path.basename(os.path.normpath(_clean))
                                                        except Exception:
                                                            pass
                                                    if _pname and _t and _pname != _t:
                                                        proj = f"{_pname} ({_t})"
                                                    elif _pname or _t:
                                                        proj = _pname or _t
                                    except Exception:
                                        pass
                                try:
                                    callback(proj, status, summary, conv_id=conv_id_arg)
                                except TypeError:
                                    callback(proj, status, summary)
                                self._send_json(200, {"success": True})
                            except Exception as err:
                                self._send_json(500, {"success": False, "error": str(err)})
                            return

                        # 嵌入式 Orbit API 网关: POST /api/<method_name>
                        if req_path.startswith("/api/"):
                            req_json = self._read_json_body(max_bytes=5 * 1024 * 1024)
                            if req_json is None:
                                return
                            if api_obj is None:
                                self._send_json(503, {"success": False, "error": "OrbitApi 尚未初始化"})
                                return
                            method_name = req_path[5:].strip("/")
                            if not method_name or method_name.startswith("_") or not hasattr(api_obj, method_name):
                                self._send_json(404, {"success": False, "error": f"未知接口: {method_name}"})
                                return
                            fn = getattr(api_obj, method_name)
                            if not callable(fn):
                                self._send_json(404, {"success": False, "error": f"接口不可调用: {method_name}"})
                                return
                            try:
                                args = req_json.get("args", []) if isinstance(req_json, dict) else []
                                kwargs = req_json.get("kwargs", {}) if isinstance(req_json, dict) else {}
                                if not isinstance(args, list):
                                    args = [args]
                                if not isinstance(kwargs, dict):
                                    kwargs = {}
                                result = fn(*args, **kwargs)
                                self._send_json(200, {"ok": True, "result": result})
                            except Exception as err:
                                self._send_json(500, {"ok": False, "error": str(err)})
                            return

                        self.send_response(404)
                        self.end_headers()

                    def log_message(self, format, *args):
                        pass

                bind_host = "127.0.0.1"
                try:
                    from core.config import load_config
                    custom = load_config().get("customization", {})
                    if custom.get("remote_access_enabled", False) and custom.get("remote_allow_lan", False):
                        bind_host = "0.0.0.0"
                except Exception:
                    pass

                self.httpd = _ThreadingHTTPServer((bind_host, self.port), _OrbitHttpHandler)
                self.server_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
                self.server_thread.start()
                return True
            except OSError:
                return False
            except Exception as err:
                Logger.log(f"[单实例服务] HTTP 服务初始化异常: {err}", echo=False)
                return False
        else:
            try:
                self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.sock.bind(("127.0.0.1", self.port))
                self.sock.listen(1)
                return True
            except socket.error:
                return False

    def release(self):
        try:
            from core.remote_control import get_tunnel_manager
            get_tunnel_manager().stop(persist=False)
        except Exception:
            pass
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass

class Logger:
    MAX_LOG_BYTES = 2 * 1024 * 1024   # 超过 2MB 时自动截断，防止长期运行无限膨胀
    KEEP_LOG_BYTES = 512 * 1024       # 截断后保留最新 512KB 日志
    _io_lock = threading.Lock()

    @classmethod
    def _rotate_if_needed(cls, log_path: Path):
        try:
            if not log_path.exists():
                return
            size = log_path.stat().st_size
            if size <= cls.MAX_LOG_BYTES:
                return
            with open(log_path, "rb") as f:
                f.seek(max(0, size - cls.KEEP_LOG_BYTES))
                tail = f.read()
            nl = tail.find(b"\n")
            if 0 <= nl < len(tail) - 1:
                tail = tail[nl + 1:]
            with open(log_path, "wb") as f:
                f.write(tail)
        except Exception:
            pass

    @staticmethod
    def log(msg: str, echo: bool = True):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted = f"[{timestamp}] {msg}"
        if echo:
            print(formatted)
        try:
            log_path = Path(LOG_FILE)
            with Logger._io_lock:
                Logger._rotate_if_needed(log_path)
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(formatted + "\n")
        except Exception:
            pass

def extract_remote_url(summary: str) -> tuple[str, str]:
    """从通知摘要末尾剥离「远程查看: URL」行，返回 (净化后的正文, url)"""
    import re
    raw = str(summary or "")
    m = re.search(r"(?:\r?\n)*远程查看:\s*(https?://[^\s]+)\s*$", raw)
    if not m:
        return raw, ""
    url = m.group(1).strip()
    cleaned = raw[:m.start()].rstrip()
    return cleaned, url


def is_public_button_url(url: str) -> bool:
    """判断 URL 是否适合作为 Telegram / 飞书外链按钮地址（排除 localhost 与私有局域网 IP）"""
    if not url or not url.startswith(("https://", "http://")):
        return False
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if not host or host in ("localhost", "127.0.0.1", "::1"):
            return False
        if host.startswith(("192.168.", "10.", "169.254.")):
            return False
        if host.startswith("172."):
            parts = host.split(".")
            if len(parts) >= 2 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
                return False
        return True
    except Exception:
        return False


def format_notification(project_name: str, status: str, summary: str) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if len(summary) > 800:
        summary = summary[:800] + "\n\n... (回复内容较长，已自动截断)"

    if "远程" in status and "地址" in status:
        title = "【Antigravity Orbit 远程地址已更新】"
    elif "安全告警" in status:
        title = "【Antigravity Orbit 安全告警】"
    elif "账号受限" in status or "账号异常" in status or "403" in status:
        title = "【Antigravity 账号受限预警】"
    elif "凭据" in status or "失效" in status:
        title = "【Antigravity 账号凭据预警】"
    elif "额度" in status and "恢复" in status:
        title = "【反重力账号额度已恢复】"
    elif "额度" in status or "耗尽" in status:
        title = "【反重力任务中断：额度已耗尽】"
    elif "切换" in status:
        title = "【反重力账号已自动切换】"
    elif "失败" in status or "超限" in status or "异常" in status:
        title = "【反重力任务执行失败】"
    elif "重试" in status:
        title = "【反重力任务自动重试中】"
    elif "提交信息" in status or "用户输入" in status or "等待" in status:
        title = "【反重力等待您提交信息】"
    else:
        title = "【反重力任务已完成】"

    lines = [
        title,
        f"工程: {project_name}",
        f"状态: {status}",
        f"时间: {now_str}",
        "",
        "摘要:",
        summary
    ]
    return "\n".join(lines)
