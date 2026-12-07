import json
import urllib.request
from .base import BaseNotifier
from core.utils import Logger, format_notification, extract_remote_url

class WeComNotifier(BaseNotifier):
    def __init__(self, config=None):
        if isinstance(config, dict):
            super().__init__("wecom", config)
            self.webhook_url = str(config.get("webhook_url") or config.get("webhook") or "").strip()
        else:
            url = str(config or "").strip()
            super().__init__("wecom", {"webhook_url": url})
            self.webhook_url = url

    def _post_body(self, payload: dict) -> tuple[bool, str]:
        if not self.webhook_url:
            return False, "企业微信配置不完整：缺少 webhook_url"

        url = self.webhook_url
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("errcode") == 0:
                    return True, "企业微信消息发送成功"
                return False, f"企业微信返回错误: {data.get('errmsg')}"
        except Exception as e:
            return False, f"企业微信网络请求失败: {e}"

    def _send_payload(self, text: str) -> tuple[bool, str]:
        return self._post_body({
            "msgtype": "text",
            "text": {
                "content": text
            }
        })

    def send(self, project_name: str, status: str, summary: str) -> bool:
        clean_summary, remote_url = extract_remote_url(summary)
        if remote_url:
            body_md = clean_summary if len(clean_summary) <= 800 else (clean_summary[:800] + "\n\n... (回复内容较长，已自动截断)")
            md_txt = (
                f"### {project_name} · {status}\n"
                f"{body_md}\n\n"
                f"[打开远程会话]({remote_url})"
            )
            ok, msg = self._post_body({
                "msgtype": "markdown",
                "markdown": {"content": md_txt},
            })
        else:
            text = format_notification(project_name, status, summary)
            ok, msg = self._send_payload(text)
        if ok:
            Logger.log(f"[{self.name}] 通知发送成功")
        else:
            Logger.log(f"[{self.name}] 通知发送失败: {msg}")
        return ok

    def test(self) -> tuple[bool, str]:
        test_text = (
            "【Antigravity Orbit】配置测试成功\n"
            "--------------------------------\n"
            "当反重力执行完任务或需要您确认时，通知将自动发送至此。"
        )
        return self._send_payload(test_text)
