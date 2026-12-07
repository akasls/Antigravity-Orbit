import json
import urllib.request
from datetime import datetime
from .base import BaseNotifier
from core.utils import Logger, format_notification, extract_remote_url


class WebhookNotifier(BaseNotifier):
    """通用 JSON Webhook 通知通道（可对接 n8n、自建服务、PushDeer 等任意 HTTP 回调）"""

    def __init__(self, config=None):
        if isinstance(config, dict):
            super().__init__("webhook", config)
            self.webhook_url = str(config.get("webhook_url") or config.get("url") or "").strip()
            self.headers_json = str(config.get("headers_json") or "").strip()
        else:
            url = str(config or "").strip()
            super().__init__("webhook", {"webhook_url": url})
            self.webhook_url = url
            self.headers_json = ""

    def _validate_headers_json(self) -> str:
        if not self.headers_json:
            return ""
        try:
            parsed = json.loads(self.headers_json)
            if not isinstance(parsed, dict):
                return "自定义 Headers 必须是 JSON 对象（如 {\"Authorization\": \"Bearer xxx\"}）"
        except Exception as e:
            return f"自定义 Headers JSON 格式无效: {e}"
        return ""

    def _build_headers(self) -> dict:
        headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "Antigravity-Orbit"}
        if self.headers_json:
            try:
                parsed = json.loads(self.headers_json)
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        if k and v is not None:
                            headers[str(k)] = str(v)
            except Exception:
                pass
        return headers

    def _post_payload(self, payload: dict) -> tuple[bool, str]:
        if not self.webhook_url:
            return False, "自定义 Webhook 配置不完整：缺少 URL"
        if not self.webhook_url.startswith(("http://", "https://")):
            return False, "自定义 Webhook URL 必须以 http:// 或 https:// 开头"
        hdr_err = self._validate_headers_json()
        if hdr_err:
            return False, hdr_err
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            req = urllib.request.Request(self.webhook_url, data=body, headers=self._build_headers(), method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                if 200 <= resp.status < 300:
                    return True, f"Webhook 推送成功 (HTTP {resp.status})"
                return False, f"Webhook 返回状态码: HTTP {resp.status}"
        except Exception as e:
            return False, f"Webhook 网络请求失败: {e}"

    def send(self, project_name: str, status: str, summary: str) -> bool:
        clean_summary, remote_url = extract_remote_url(summary)
        payload = {
            "source": "Antigravity Orbit",
            "project": project_name,
            "status": status,
            "summary": clean_summary,
            "remote_url": remote_url,
            "formatted_text": format_notification(project_name, status, summary),
            "timestamp": datetime.now().isoformat(),
        }
        ok, msg = self._post_payload(payload)
        if ok:
            Logger.log(f"[{self.name}] 通知发送成功")
        else:
            Logger.log(f"[{self.name}] 通知发送失败: {msg}")
        return ok

    def test(self) -> tuple[bool, str]:
        return self._post_payload({
            "source": "Antigravity Orbit",
            "event": "test",
            "project": "Antigravity Orbit",
            "status": "配置测试",
            "summary": "配置测试成功：任务完成或需要您确认时将通过自定义 Webhook 推送 JSON 事件。",
            "remote_url": "",
            "timestamp": datetime.now().isoformat(),
        })
