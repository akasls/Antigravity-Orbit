import base64
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request
from .base import BaseNotifier
from core.utils import Logger, format_notification, extract_remote_url


class DingTalkNotifier(BaseNotifier):
    """钉钉自定义群机器人推送通道（支持可选加签 Secret 与 Markdown 链接直达）"""

    def __init__(self, config=None):
        if isinstance(config, dict):
            super().__init__("dingtalk", config)
            self.webhook_url = str(config.get("webhook_url") or config.get("webhook") or "").strip()
            self.secret = str(config.get("secret") or "").strip()
        else:
            url = str(config or "").strip()
            super().__init__("dingtalk", {"webhook_url": url})
            self.webhook_url = url
            self.secret = ""

    def _signed_url(self) -> str:
        if not self.webhook_url or not self.secret:
            return self.webhook_url
        ts = str(int(round(time.time() * 1000)))
        str_to_sign = f"{ts}\n{self.secret}"
        hmac_code = hmac.new(self.secret.encode("utf-8"), str_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        sep = "&" if "?" in self.webhook_url else "?"
        return f"{self.webhook_url}{sep}timestamp={ts}&sign={sign}"

    def _post_body(self, payload: dict) -> tuple[bool, str]:
        if not self.webhook_url:
            return False, "钉钉配置不完整：缺少 webhook_url"
        url = self._signed_url()
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("errcode") == 0:
                    return True, "钉钉消息发送成功"
                return False, f"钉钉返回错误: {data.get('errmsg')}"
        except Exception as e:
            return False, f"钉钉网络请求失败: {e}"

    def send(self, project_name: str, status: str, summary: str) -> bool:
        clean_summary, remote_url = extract_remote_url(summary)
        if remote_url:
            body_md = clean_summary if len(clean_summary) <= 800 else (clean_summary[:800] + "\n\n... (回复内容较长，已自动截断)")
            md_text = (
                f"### {project_name} · {status}\n\n"
                f"{body_md}\n\n"
                f"[打开远程会话]({remote_url})"
            )
            ok, msg = self._post_body({
                "msgtype": "markdown",
                "markdown": {"title": f"{project_name} · {status}", "text": md_text},
            })
        else:
            ok, msg = self._post_body({
                "msgtype": "text",
                "text": {"content": format_notification(project_name, status, summary)},
            })

        if ok:
            Logger.log(f"[{self.name}] 通知发送成功")
        else:
            Logger.log(f"[{self.name}] 通知发送失败: {msg}")
        return ok

    def test(self) -> tuple[bool, str]:
        return self._post_body({
            "msgtype": "text",
            "text": {
                "content": (
                    "【Antigravity Orbit】配置测试成功\n"
                    "--------------------------------\n"
                    "当反重力执行完任务或需要您确认时，通知将自动发送至此。"
                )
            },
        })
