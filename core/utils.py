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


class _ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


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

                class _OrbitHttpHandler(http.server.BaseHTTPRequestHandler):
                    def _send_cors_headers(self):
                        self.send_header("Access-Control-Allow-Origin", "*")
                        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                        self.send_header("Access-Control-Allow-Headers", "Content-Type, x-codeium-csrf-token")

                    def _send_json(self, status_code: int, payload: dict):
                        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                        self.send_response(status_code)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self._send_cors_headers()
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                    def do_OPTIONS(self):
                        self.send_response(204)
                        self._send_cors_headers()
                        self.end_headers()

                    def do_GET(self):
                        parsed = urllib.parse.urlparse(self.path)
                        req_path = parsed.path

                        if req_path == "/ping":
                            self._send_json(200, {"status": "ok", "pid": os.getpid(), "embedded_api": api_obj is not None})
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
                                self.wfile.write(zip_bytes)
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
                            target = (web_root / rel).resolve()
                            try:
                                target.relative_to(web_root)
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
                                self.send_response(200)
                                self.send_header("Content-Type", ctype)
                                self.send_header("Cache-Control", "no-store")
                                self._send_cors_headers()
                                self.send_header("Content-Length", str(len(content)))
                                self.end_headers()
                                self.wfile.write(content)
                                return

                        self.send_response(404)
                        self.end_headers()

                    def do_POST(self):
                        parsed = urllib.parse.urlparse(self.path)
                        req_path = parsed.path

                        if req_path == "/notify" and callback:
                            try:
                                length = int(self.headers.get("Content-Length", 0))
                                body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                                data = json.loads(body)
                                proj = data.get("project_name", "默认工程")
                                status = data.get("status", "正常完成")
                                summary = data.get("summary", "")
                                callback(proj, status, summary)
                                self._send_json(200, {"success": True})
                            except Exception as err:
                                self._send_json(500, {"success": False, "error": str(err)})
                            return

                        # 嵌入式 Orbit API 网关: POST /api/<method_name>
                        if req_path.startswith("/api/"):
                            length = int(self.headers.get("Content-Length", 0))
                            raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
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
                                req_json = json.loads(raw_body) if raw_body.strip() else {}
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

                self.httpd = _ThreadingHTTPServer(("127.0.0.1", self.port), _OrbitHttpHandler)
                self.server_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
                self.server_thread.start()
                return True
            except Exception:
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
    @staticmethod
    def log(msg: str, echo: bool = True):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted = f"[{timestamp}] {msg}"
        if echo:
            print(formatted)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(formatted + "\n")
        except Exception:
            pass

def format_notification(project_name: str, status: str, summary: str) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if len(summary) > 800:
        summary = summary[:800] + "\n\n... (回复内容较长，已自动截断)"
    
    # 动态匹配标题图标与状态
    if "额度" in status or "耗尽" in status:
        icon = "⚠️"
        title = "【反重力任务中断：额度已耗尽】"
    elif "失败" in status or "超限" in status or "异常" in status:
        icon = "❌"
        title = "【反重力任务执行失败】"
    elif "重试" in status:
        icon = "🔄"
        title = "【反重力任务自动重试中】"
    elif "提交信息" in status or "用户输入" in status or "等待" in status:
        icon = "✋"
        title = "【反重力等待您提交信息】"
    else:
        icon = "🔔"
        title = "【反重力任务已完成】"

    lines = [
        f"{icon}{title}",
        f"📁 工程: {project_name}",
        f"⚡ 状态: {status}",
        f"🕒 时间: {now_str}",
        "",
        "📝 回复摘要 / 详情:",
        summary
    ]
    return "\n".join(lines)
