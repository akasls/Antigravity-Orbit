from .base import BaseNotifier
from .telegram import TelegramNotifier
from .feishu import FeishuNotifier
from .wecom import WeComNotifier
from .bark import BarkNotifier
from .dingtalk import DingTalkNotifier
from .webhook import WebhookNotifier


def get_active_notifiers(config: dict) -> list[BaseNotifier]:
    active = []
    channels = config.get("channels", {})

    tg_cfg = channels.get("telegram", {})
    if tg_cfg.get("enabled"):
        active.append(TelegramNotifier(tg_cfg))

    fs_cfg = channels.get("feishu", {})
    if fs_cfg.get("enabled"):
        active.append(FeishuNotifier(fs_cfg))

    wc_cfg = channels.get("wecom", {})
    if wc_cfg.get("enabled"):
        active.append(WeComNotifier(wc_cfg))

    bark_cfg = channels.get("bark", {})
    if bark_cfg.get("enabled"):
        active.append(BarkNotifier(bark_cfg))

    dt_cfg = channels.get("dingtalk", {})
    if dt_cfg.get("enabled"):
        active.append(DingTalkNotifier(dt_cfg))

    wh_cfg = channels.get("webhook", {})
    if wh_cfg.get("enabled"):
        active.append(WebhookNotifier(wh_cfg))

    return active
