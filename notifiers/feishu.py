import json
import urllib.request
from datetime import datetime
from .base import BaseNotifier
from core.utils import Logger, format_notification, extract_remote_url

class FeishuNotifier(BaseNotifier):
    def __init__(self, config=None):
        if isinstance(config, dict):
            super().__init__("feishu", config)
            self.webhook_url = str(config.get("webhook_url") or config.get("webhook") or "").strip()
        else:
            url = str(config or "").strip()
            super().__init__("feishu", {"webhook_url": url})
            self.webhook_url = url

    def _post_body(self, payload: dict) -> tuple[bool, str]:
        if not self.webhook_url:
            return False, "飞书配置不完整：缺少 webhook_url"

        url = self.webhook_url
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("code") == 0 or data.get("StatusCode") == 0:
                    return True, "飞书消息发送成功"
                return False, f"飞书返回错误: {data.get('msg')}"
        except Exception as e:
            return False, f"飞书网络请求失败: {e}"

    def _send_payload(self, text: str) -> tuple[bool, str]:
        return self._post_body({
            "msg_type": "text",
            "content": {
                "text": text
            }
        })

    def _build_card_payload(self, project_name: str, status: str, clean_summary: str, remote_url: str) -> dict:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        body_txt = clean_summary
        if len(body_txt) > 800:
            body_txt = body_txt[:800] + "\n\n... (回复内容较长，已自动截断)"

        if "远程" in status and "地址" in status:
            title = "Antigravity Orbit 远程地址已更新"
            template = "blue"
        elif "安全告警" in status:
            title = "Antigravity Orbit 安全告警"
            template = "red"
        elif "账号受限" in status or "账号异常" in status or "403" in status:
            title = "Antigravity 账号受限预警"
            template = "orange"
        elif "凭据" in status or "失效" in status:
            title = "Antigravity 账号凭据预警"
            template = "orange"
        elif "额度" in status and "恢复" in status:
            title = "反重力账号额度已恢复"
            template = "green"
        elif "额度" in status or "耗尽" in status:
            title = "反重力任务中断：额度已耗尽"
            template = "red"
        elif "切换" in status:
            title = "反重力账号已自动切换"
            template = "blue"
        elif "重试" in status:
            title = "反重力任务自动重试中"
            template = "orange"
        elif "失败" in status or "超限" in status or "异常" in status:
            title = "反重力任务执行失败"
            template = "red"
        elif "提交信息" in status or "用户输入" in status or "等待" in status:
            title = "反重力等待您提交信息"
            template = "orange"
        else:
            title = "反重力任务已完成"
            template = "blue"

        md_content = (
            f"**工程**: {project_name}\n"
            f"**状态**: {status}\n"
            f"**时间**: {now_str}\n\n"
            f"{body_txt}"
        )
        return {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": template,
                },
                "elements": [
                    {"tag": "markdown", "content": md_content},
                    {
                        "tag": "action",
                        "actions": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "打开远程会话"},
                                "type": "primary",
                                "url": remote_url,
                            }
                        ],
                    },
                ],
            },
        }

    def send(self, project_name: str, status: str, summary: str) -> bool:
        clean_summary, remote_url = extract_remote_url(summary)
        if remote_url:
            card_payload = self._build_card_payload(project_name, status, clean_summary, remote_url)
            ok, msg = self._post_body(card_payload)
            if ok:
                Logger.log(f"[{self.name}] 通知发送成功")
                return True
            Logger.log(f"[{self.name}] 交互卡片发送失败，自动回退纯文本: {msg}", echo=False)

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
