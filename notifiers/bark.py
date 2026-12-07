import json
import urllib.parse
import urllib.request
from .base import BaseNotifier
from core.utils import Logger, format_notification, extract_remote_url


class BarkNotifier(BaseNotifier):
    """iOS Bark 原生锁屏/响铃推送通道（支持点击通知直达远程会话页面）"""

    def __init__(self, config=None):
        if isinstance(config, dict):
            super().__init__("bark", config)
            self.server_url = str(config.get("server_url") or config.get("push_url") or "").strip()
            self.device_key = str(config.get("device_key") or "").strip()
            self.sound = str(config.get("sound") or "").strip()
        else:
            raw = str(config or "").strip()
            super().__init__("bark", {"server_url": raw})
            self.server_url = raw
            self.device_key = ""
            self.sound = ""

    def _build_endpoint(self) -> str:
        raw = self.server_url.rstrip("/")
        if not raw:
            return ""
        if not raw.startswith(("http://", "https://")):
            raw = "https://" + raw
        parsed = urllib.parse.urlparse(raw)
        path_parts = [p for p in parsed.path.split("/") if p]
        if self.device_key:
            # 标准 /push 端点在 JSON 中携带 device_key（若用户同时在 server_url 末尾填了 key，自动剥离避免拼出 /<KEY>/push）
            if not path_parts:
                return f"{parsed.scheme}://{parsed.netloc}/push"
            if path_parts[-1] == "push":
                return raw
            if path_parts[-1] == self.device_key:
                prefix = "/" + "/".join(path_parts[:-1]) if len(path_parts) > 1 else ""
                return f"{parsed.scheme}://{parsed.netloc}{prefix}/push"
            return f"{raw}/push"
        # 未单独填 device_key 时，允许用户在 server_url 直接填 https://api.day.app/<KEY>
        if not path_parts:
            return ""
        return raw

    def _send_payload(self, title: str, body: str, url: str = "") -> tuple[bool, str]:
        endpoint = self._build_endpoint()
        if not endpoint:
            return False, "Bark 配置不完整：请填写推送地址（如 https://api.day.app/你的Key）"

        parsed = urllib.parse.urlparse(endpoint)
        path_parts = [p for p in parsed.path.split("/") if p]

        # 若 endpoint 以 /push 结尾走 JSON POST；否则支持把 Key 放在 URL 里 + JSON POST
        payload: dict = {
            "title": title,
            "body": body,
            "group": "Antigravity Orbit",
        }
        if self.sound:
            payload["sound"] = self.sound
        if url:
            payload["url"] = url

        if endpoint.endswith("/push"):
            if not self.device_key:
                return False, "Bark 配置不完整：缺少 device_key"
            payload["device_key"] = self.device_key
            post_url = endpoint
        else:
            # https://api.day.app/<KEY> -> 拆出 key 并 POST /push 以支持复杂长正文
            key_from_path = path_parts[-1]
            prefix = "/" + "/".join(path_parts[:-1]) if len(path_parts) > 1 else ""
            post_url = f"{parsed.scheme}://{parsed.netloc}{prefix}/push"
            payload["device_key"] = self.device_key or key_from_path

        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            req = urllib.request.Request(post_url, data=data_bytes, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("code") == 200:
                    return True, "Bark 消息发送成功"
                return False, f"Bark 返回错误: {data.get('message') or data}"
        except Exception as e:
            return False, f"Bark 网络请求失败: {e}"

    def send(self, project_name: str, status: str, summary: str) -> bool:
        clean_summary, remote_url = extract_remote_url(summary)
        body_txt = format_notification(project_name, status, clean_summary)
        title = f"Antigravity · {project_name} ({status})"
        ok, msg = self._send_payload(title, body_txt, url=remote_url)
        if ok:
            Logger.log(f"[{self.name}] 通知发送成功")
        else:
            Logger.log(f"[{self.name}] 通知发送失败: {msg}")
        return ok

    def test(self) -> tuple[bool, str]:
        return self._send_payload(
            "Antigravity Orbit",
            "配置测试成功：任务完成或等待确认时将通过 Bark 实时提醒您。",
        )
