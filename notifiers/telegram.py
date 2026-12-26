import os
import json
import sqlite3
import threading
import time
import urllib.request
import urllib.error
from .base import BaseNotifier
from core.utils import Logger, format_notification, extract_remote_url, is_public_button_url


def _normalize_proxy_dict(proxy_url: str) -> dict | None:
    if not proxy_url or not str(proxy_url).strip():
        return None
    p = str(proxy_url).strip()
    if p.isdigit():
        p = f"http://127.0.0.1:{p}"
    elif "://" not in p:
        p = f"http://{p}"
    if p.startswith("socks5://"):
        p = "socks5h://" + p[len("socks5://"):]
    return {"http": p, "https": p}


class TelegramNotifier(BaseNotifier):
    def __init__(self, config=None, chat_id: str = "", proxy: str = ""):
        if isinstance(config, dict):
            super().__init__("telegram", config)
            self.bot_token = config.get("bot_token", "").strip()
            self.chat_id = config.get("chat_id", "").strip()
            self.proxy = config.get("proxy", "").strip()
        else:
            cfg = {"bot_token": str(config or "").strip(), "chat_id": str(chat_id or "").strip(), "proxy": str(proxy or "").strip()}
            super().__init__("telegram", cfg)
            self.bot_token = cfg["bot_token"]
            self.chat_id = cfg["chat_id"]
            self.proxy = cfg["proxy"]

    def _get_proxies(self) -> list[str]:
        proxies = []
        if self.proxy:
            proxies.append(self.proxy)
        # 尝试环境常用代理
        for env_key in ["HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"]:
            val = os.environ.get(env_key)
            if val and val not in proxies:
                proxies.append(val)
        return proxies

    def _post_once(self, url: str, payload: dict, proxy_url: str = "") -> tuple[bool, str]:
        """执行单次 Telegram sendMessage 请求 (优先使用 requests 以原生支持 SOCKS5/HTTP 代理)"""
        try:
            import requests
            proxies = None
            if proxy_url:
                p = proxy_url.strip()
                if p.isdigit():
                    p = f"http://127.0.0.1:{p}"
                elif "://" not in p:
                    p = f"http://{p}"
                if p.startswith("socks5://"):
                    p = "socks5h://" + p[len("socks5://"):]
                proxies = {"http": p, "https": p}
            resp = requests.post(url, json=payload, proxies=proxies, timeout=10)
            if resp.status_code == 200:
                return True, f"通过代理 ({proxy_url}) 发送成功" if proxy_url else "直连发送成功"
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
        except ImportError:
            pass
        except Exception as e:
            return False, str(e)

        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            if proxy_url:
                handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
                opener = urllib.request.build_opener(handler)
                with opener.open(req, timeout=10) as resp:
                    if resp.status == 200:
                        return True, f"通过代理 ({proxy_url}) 发送成功"
                    return False, f"HTTP {resp.status}"
            else:
                with urllib.request.urlopen(req, timeout=8) as resp:
                    if resp.status == 200:
                        return True, "直连发送成功"
                    return False, f"HTTP {resp.status}"
        except Exception as e:
            return False, str(e)

    def _send_payload(self, text: str, reply_markup: dict | None = None) -> tuple[bool, str]:
        if not self.bot_token or not self.chat_id:
            return False, "Telegram 配置不完整：缺少 bot_token 或 chat_id"

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": True
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup

        last_error = ""
        # 若用户显式配置了代理，优先走用户代理 (避免直连超时后二次重试导致重复发送)
        if self.proxy:
            ok, msg = self._post_once(url, payload, self.proxy)
            if ok:
                return True, msg
            last_error = f"代理 ({self.proxy}) 失败: {msg}"

        # 尝试直连
        ok, msg = self._post_once(url, payload, "")
        if ok:
            return True, msg
        last_error = f"直连失败: {msg}"

        # 尝试环境变量代理 (跳过已尝试过的 self.proxy)
        for proxy_url in self._get_proxies():
            if proxy_url == self.proxy:
                continue
            ok, msg = self._post_once(url, payload, proxy_url)
            if ok:
                return True, msg
            last_error = f"代理 ({proxy_url}) 失败: {msg}"

        return False, last_error or "未知网络连接错误"

    def send(self, project_name: str, status: str, summary: str) -> bool:
        clean_summary, remote_url = extract_remote_url(summary)
        reply_markup = None
        if remote_url and is_public_button_url(remote_url):
            text = format_notification(project_name, status, clean_summary)
            reply_markup = {
                "inline_keyboard": [[{"text": "打开远程会话", "url": remote_url}]]
            }
        else:
            text = format_notification(project_name, status, summary)

        ok, msg = self._send_payload(text, reply_markup=reply_markup)
        if ok:
            Logger.log(f"[{self.name}] 通知发送成功: {msg}")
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


class TelegramCommandPoller:
    """
    轻量级安全 Telegram 双向指令轮询器：
    - 仅响应与已配置 chat_id 完全一致的私聊/群组指令，拒绝任何第三方消息；
    - 首次启动自动跳过历史积压消息，防止重启重复执行旧指令；
    - 支持 /status、/remote、/launch、/tunnel、/accounts、/stats、/switch、/kick、/setpass、/help。
    """

    def __init__(self, bot_token: str, chat_id: str, proxy: str = ""):
        self.bot_token = str(bot_token or "").strip()
        self.chat_id = str(chat_id or "").strip()
        self.proxy = str(proxy or "").strip()
        self._offset = 0
        self._initialized_offset = False
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def is_authorized(self, incoming_chat_id) -> bool:
        if not self.chat_id or incoming_chat_id is None:
            return False
        return str(incoming_chat_id).strip() == self.chat_id

    def matches_config(self, bot_token: str, chat_id: str, proxy: str = "") -> bool:
        return (
            self.bot_token == str(bot_token or "").strip()
            and self.chat_id == str(chat_id or "").strip()
            and self.proxy == str(proxy or "").strip()
        )

    def _get_running_tasks_count(self) -> int:
        try:
            from core.config import DB_PATH
            if not DB_PATH.exists():
                return 0
            con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)
            cur = con.cursor()
            try:
                cur.execute(
                    "SELECT COUNT(*) FROM conversation_summaries "
                    "WHERE (status = 'CASCADE_RUN_STATUS_RUNNING' OR not_fully_idle = 1) "
                    "AND (parent_conversation_id IS NULL OR parent_conversation_id = '') "
                    "AND (nesting_depth IS NULL OR nesting_depth = 0);"
                )
            except sqlite3.OperationalError:
                cur.execute(
                    "SELECT COUNT(*) FROM conversation_summaries "
                    "WHERE status = 'CASCADE_RUN_STATUS_RUNNING' OR not_fully_idle = 1;"
                )
            row = cur.fetchone()
            con.close()
            return int(row[0] or 0) if row else 0
        except Exception:
            return 0

    def _format_status(self) -> str:
        from core.localization import LocalizationManager
        from core.account_pool import get_shared_account_pool_manager

        ag_running = False
        try:
            ag_running = LocalizationManager.is_running()
        except Exception:
            pass

        running_tasks = self._get_running_tasks_count()

        mgr = get_shared_account_pool_manager()
        summary = mgr.get_accounts_summary()
        accounts = summary.get("accounts", [])
        active = next((a for a in accounts if a.get("is_active")), None)

        def _acc_status(a: dict) -> str:
            q = a.get("quota") or {}
            return str(a.get("status") or q.get("status") or "HEALTHY").upper()

        healthy_backups = sum(
            1 for a in accounts
            if not a.get("is_active") and _acc_status(a) in ("HEALTHY", "LOW", "LOW_QUOTA", "WARNING")
        )

        lines = [
            "【Antigravity Orbit 运行状态】",
            f"• 客户端状态：{'运行中' if ag_running else '未运行'}",
            f"• 进行中主任务：{running_tasks} 个",
            f"• 账号池总数：{len(accounts)} 个（健康备用 {healthy_backups} 个）",
        ]
        if active:
            q = active.get("quota") or {}
            claude_pct = q.get("claude_5h_percent", q.get("claude_5h_pct", q.get("five_hour_percent", q.get("five_hour_pct", -1))))
            gemini_pct = q.get("gemini_5h_percent", q.get("gemini_5h_pct", -1))
            status_map = {
                "HEALTHY": "正常",
                "LOW": "紧张",
                "LOW_QUOTA": "紧张",
                "WARNING": "紧张",
                "EXHAUSTED": "耗尽",
                "FORBIDDEN": "受限 (403)",
                "RESTRICTED": "受限 (403)",
                "EXPIRED": "已失效",
                "ERROR": "异常",
            }
            raw_active_st = _acc_status(active)
            fi_act = active.get("forbidden_info") or q.get("forbidden_info") or {}
            act_tag = str(fi_act.get("short_tag") or fi_act.get("badge") or "").strip() if isinstance(fi_act, dict) else ""
            if raw_active_st in ("FORBIDDEN", "RESTRICTED") and act_tag:
                st_label = f"{act_tag} (403)"
            else:
                st_label = status_map.get(raw_active_st, raw_active_st)
            c_str = f"{int(claude_pct)}%" if isinstance(claude_pct, (int, float)) and claude_pct >= 0 else "--"
            g_str = f"{int(gemini_pct)}%" if isinstance(gemini_pct, (int, float)) and gemini_pct >= 0 else "--"
            lines.append(f"• 当前账号：{active.get('email', '未知')} [{st_label}]")
            lines.append(f"• 5h 配额：Claude {c_str} / Gemini {g_str}")
        else:
            lines.append("• 当前账号：无活跃账号")
        if summary.get("pending_reload"):
            p_email = str(summary.get("pending_account_email") or "新账号").strip()
            lines.append(f"• 预约切号：等待切换至 {p_email}（任务完成后自动生效，可用 /switch force 强切或 /switch cancel 取消）")

        return "\n".join(lines)

    def _format_accounts(self) -> str:
        from core.account_pool import get_shared_account_pool_manager

        mgr = get_shared_account_pool_manager()
        summary = mgr.get_accounts_summary()
        accounts = summary.get("accounts", [])
        if not accounts:
            return "【账号池列表】\n当前账号池为空。"

        status_map = {
            "HEALTHY": "正常",
            "LOW": "紧张",
            "LOW_QUOTA": "紧张",
            "WARNING": "紧张",
            "EXHAUSTED": "耗尽",
            "FORBIDDEN": "受限",
            "RESTRICTED": "受限",
            "EXPIRED": "失效",
            "ERROR": "异常",
        }
        lines = [f"【账号池列表（共 {len(accounts)} 个）】"]
        for idx, acc in enumerate(accounts[:25], 1):
            email = acc.get("email") or acc.get("name") or "未知"
            marker = "★ " if acc.get("is_active") else ""
            q = acc.get("quota") or {}
            raw_st = str(acc.get("status") or q.get("status") or "HEALTHY").upper()
            fi = acc.get("forbidden_info") or q.get("forbidden_info") or {}
            fi_tag = str(fi.get("short_tag") or fi.get("badge") or "").strip() if isinstance(fi, dict) else ""
            if raw_st in ("FORBIDDEN", "RESTRICTED") and fi_tag:
                st_label = fi_tag
            else:
                st_label = status_map.get(raw_st, raw_st)
            tier = acc.get("tier") or q.get("tier") or "Free"
            c_pct = q.get("claude_5h_percent", q.get("claude_5h_pct", q.get("five_hour_percent", q.get("five_hour_pct", -1))))
            g_pct = q.get("gemini_5h_percent", q.get("gemini_5h_pct", -1))
            c_str = f"C:{int(c_pct)}%" if isinstance(c_pct, (int, float)) and c_pct >= 0 else "C:--"
            g_str = f"G:{int(g_pct)}%" if isinstance(g_pct, (int, float)) and g_pct >= 0 else "G:--"
            lines.append(f"{idx}. {marker}{email} [{st_label} | {tier}] {c_str} {g_str}")
        if len(accounts) > 25:
            lines.append(f"... 其余 {len(accounts) - 25} 个账号未展开")
        if summary.get("pending_reload"):
            p_email = str(summary.get("pending_account_email") or "新账号").strip()
            lines.append(f"\n⏳ 已预约切号：{p_email}（任务空闲后自动生效；/switch force 强切，/switch cancel 取消）")
        return "\n".join(lines)

    def _handle_switch(self, target: str = "") -> str:
        from core.account_pool import get_shared_account_pool_manager

        mgr = get_shared_account_pool_manager()
        arg = str(target or "").strip()
        if arg.lower() == "cancel":
            if not mgr.has_pending_reload():
                return "【无需操作】当前没有排队中的预约切号。"
            mgr.set_pending_reload(False)
            return "【已取消预约】已取消排队中的预约切号。"
        if arg.lower() == "force":
            p_aid = mgr.get_pending_account_id()
            p_email = mgr.get_pending_account_email()
            if p_aid:
                mgr.set_pending_reload(False)
                ok_f, desc_f = mgr.switch_account(p_aid, reload_session=True, force_reload=True)
                return (f"【已强制切号】{p_email}\n{desc_f}") if ok_f else f"【强制切号失败】{desc_f}"
            if not mgr.has_pending_reload():
                return "【无需操作】当前没有排队中的预约切号。"
            from core.localization import LocalizationManager
            ok_f, desc_f = LocalizationManager.reload_language_server(force=True, expected_email=p_email)
            mgr.set_pending_reload(False)
            return f"【已强制切号】{desc_f}" if ok_f else f"【强制切号失败】{desc_f}"
        if not arg:
            ok, new_acc, desc = mgr.auto_switch_on_low_quota(
                force=True,
                allow_interrupt=False,
                mark_exhausted=False,
            )
            if ok and new_acc:
                if mgr.has_pending_reload():
                    return f"【已预约切号】目标账号：{new_acc.get('email', '未知')}\n{desc}\n（发送 /switch force 立即强切，/switch cancel 取消）"
                return f"【切号成功】已切换至：{new_acc.get('email', '未知')}\n{desc}"
            return f"【切号未执行】{desc}"

        summary = mgr.get_accounts_summary()
        accounts = summary.get("accounts", [])
        if not accounts:
            return "【切号失败】当前账号池为空。"

        matched = None
        if arg.isdigit():
            idx = int(arg)
            if 1 <= idx <= len(accounts):
                matched = accounts[idx - 1]
            else:
                return f"【切号失败】序号 {idx} 超出范围（1 ~ {len(accounts)}），请先发送 /accounts 查看序号。"
        else:
            needle = arg.lower()
            exact = [a for a in accounts if str(a.get("email") or "").strip().lower() == needle]
            if len(exact) == 1:
                matched = exact[0]
            else:
                partial = [
                    a for a in accounts
                    if needle in str(a.get("email") or "").lower()
                    or needle in str(a.get("name") or "").lower()
                ]
                if len(partial) == 1:
                    matched = partial[0]
                elif len(partial) > 1:
                    cands = "\n".join(
                        f"• {a.get('email') or a.get('name') or '未知'}" for a in partial[:8]
                    )
                    return f"【切号未执行】匹配到多个账号，请输入更精确的邮箱或 /accounts 中的序号：\n{cands}"
                else:
                    return f"【切号失败】未找到包含「{arg}」的账号，请发送 /accounts 查看列表。"

        email = matched.get("email") or matched.get("name") or matched.get("id", "未知")
        if matched.get("is_active"):
            return f"【无需切换】当前活跃账号已是：{email}"
        ok, desc = mgr.switch_account(matched["id"])
        if ok:
            if mgr.has_pending_reload():
                return f"【已预约切号】目标账号：{email}\n{desc}\n（发送 /switch force 立即强切，/switch cancel 取消）"
            return f"【切号成功】已切换至：{email}\n{desc}"
        return f"【切号失败】{desc}"

    def _handle_launch(self) -> str:
        from core.remote_control import RemoteController

        res = RemoteController.launch_antigravity() or {}
        msg = str(res.get("message") or "").strip()
        if res.get("success"):
            return f"【客户端唤醒】{msg or '已触发启动 Antigravity 客户端'}"
        return f"【启动失败】{msg or '未能启动 Antigravity 客户端'}"

    def _handle_tunnel(self, action_arg: str = "") -> tuple[str, dict | None]:
        from core.config import load_config
        from core.remote_control import get_tunnel_manager

        cfg = load_config()
        custom = cfg.get("customization", {}) or {}
        port = int(cfg.get("lock_port", 49222) or 49222)
        action = str(action_arg or "").strip().lower()

        tm = get_tunnel_manager()
        if action in ("", "status"):
            st = tm.get_status(port=port) or {}
            if st.get("running") and (st.get("remote_url") or st.get("tunnel_remote_url")):
                return self._get_remote_access_info()
            return (
                "【公网隧道状态】当前未运行。\n"
                "发送 /tunnel on 一键启动公网隧道；发送 /tunnel restart 重启换新域名。",
                None,
            )

        if action in ("off", "stop"):
            res = tm.stop() or {}
            return f"【公网隧道已停止】{res.get('message') or '公网隧道已关闭'}", None

        if action in ("on", "start", "restart"):
            if not custom.get("remote_access_enabled", False) or not str(custom.get("remote_access_password") or "").strip():
                return (
                    "【无法启动隧道】请先在 Orbit 设置中开启远程控制并设置访问密码（也可先发送 /setpass <新密码>）。",
                    None,
                )
            if action == "restart":
                try:
                    tm.stop()
                except Exception:
                    pass
            res = tm.start(port=port, auto_download=True) or {}
            if res.get("success"):
                remote_url = str(res.get("remote_url") or "").strip()
                tag = "已重启并分配公网地址" if action == "restart" else ("已复用在线公网隧道" if res.get("reused") else "公网隧道已启动")
                reply = f"【{tag}】\n• 公网访问地址：{remote_url or '已就绪'}\n（发送 /remote 可随时查看完整地址与密码）"
                markup = None
                if remote_url and is_public_button_url(remote_url):
                    markup = {"inline_keyboard": [[{"text": "打开远程控制台", "url": remote_url}]]}
                return reply, markup
            return f"【隧道启动失败】{res.get('message') or '请检查网络或 cloudflared 状态'}", None

        return "用法：/tunnel [on | off | restart | status]", None

    def _handle_kick(self) -> str:
        from core.remote_control import get_auth_manager

        get_auth_manager().rotate_salt(
            client_key="telegram",
            detail="通过 Telegram /kick 强制下线全部远程设备",
        )
        return "【安全下线成功】已轮换远程会话密钥，全部已登录的远程网页设备已立即失效，需重新验证密码登录。"

    def _handle_setpass(self, new_password: str = "") -> str:
        from core.config import load_config, save_config
        from core.remote_control import get_auth_manager

        pw = str(new_password or "").strip()
        if not pw:
            return "用法：/setpass <新密码>（至少 4 位字符，修改后将自动踢出全部已登录旧设备）"
        if len(pw) < 4:
            return "【修改失败】远程访问密码至少需要 4 位字符。"
        if len(pw) > 128:
            return "【修改失败】远程访问密码长度不能超过 128 位。"

        cfg = load_config()
        cfg.setdefault("customization", {})["remote_access_password"] = pw
        save_config(cfg)
        get_auth_manager().rotate_salt(
            client_key="telegram",
            detail="通过 Telegram /setpass 重置访问密码并下线旧设备",
        )
        return (
            "【访问密码已更新】远程访问密码已立即生效，且已强制下线全部旧设备。\n"
            "安全提示：建议在聊天记录中手动删除您刚发送的 /setpass 消息；后续可通过 /remote 查看最新密码。"
        )

    def _format_stats(self) -> str:
        from core.monitor import AntigravityMonitor
        st = AntigravityMonitor.compute_usage_stats(days=7)
        t = st.get("today", {})
        w = st.get("period", {})
        return (
            "【Antigravity 本地用量统计】\n"
            f"• 今日完成轮次：{t.get('turns', 0)} 轮 | 耗时 {t.get('duration_str', '0s')}\n"
            f"• 今日 Token：输入 {t.get('input_str', '0')} (缓存命中 {t.get('cache_hit_pct', 0)}%) | 输出 {t.get('output_str', '0')}\n"
            f"• 近 7 天完成：{w.get('turns', 0)} 轮 | 耗时 {w.get('duration_str', '0s')}\n"
            f"• 近 7 天 Token：输入 {w.get('input_str', '0')} (缓存命中 {w.get('cache_hit_pct', 0)}%) | 输出 {w.get('output_str', '0')}"
        )

    def _get_remote_access_info(self) -> tuple[str, dict | None]:
        from core.config import load_config
        from core.remote_control import get_tunnel_manager, RemoteController

        cfg = load_config()
        custom = cfg.get("customization", {}) or {}
        port = int(cfg.get("lock_port", 49222) or 49222)
        enabled = bool(custom.get("remote_access_enabled", False))
        password = str(custom.get("remote_access_password") or "").strip()
        allow_lan = bool(custom.get("remote_allow_lan", False))

        st = get_tunnel_manager().get_status(port=port) or {}
        remote_url = str(st.get("remote_url") or "").strip()
        custom_public_url = str(st.get("custom_public_url") or "").strip()
        tunnel_remote_url = str(st.get("tunnel_remote_url") or "").strip()
        tunnel_running = bool(st.get("running", False))
        lan_url = str(st.get("lan_url") or "").strip()
        local_url = str(st.get("local_url") or f"http://127.0.0.1:{port}/remote").strip()
        tunnel_err = str(st.get("error") or "").strip()

        ag_online = False
        try:
            ag_online = bool(RemoteController.is_antigravity_online())
        except Exception:
            pass

        lines = [
            "【Antigravity Orbit 远程控制访问信息】",
            f"• 远程访问：{'已开启' if enabled else '未开启（请先在 Orbit 设置中开启远程控制）'}",
            f"• 客户端状态：{'运行中' if ag_online else '未启动'}",
        ]

        if custom_public_url:
            lines.append(f"• 固定公网地址：{custom_public_url}")
            if tunnel_remote_url and tunnel_remote_url != custom_public_url:
                lines.append(f"• 临时隧道地址：{tunnel_remote_url}")
        elif tunnel_remote_url:
            lines.append(f"• 公网访问地址：{tunnel_remote_url}")
        elif tunnel_err:
            lines.append(f"• 公网访问地址：未就绪（{tunnel_err}）")
        elif tunnel_running:
            lines.append("• 公网访问地址：隧道正在分配域名，请稍后重试 /remote")
        else:
            lines.append("• 公网访问地址：未启动（可在 Orbit 设置中开启公网隧道）")

        if lan_url:
            lan_hint = "已开启监听" if (enabled and allow_lan) else "未开启局域网监听"
            lines.append(f"• 局域网地址：{lan_url}（{lan_hint}）")

        lines.append(f"• 本机地址：{local_url}")

        if password:
            lines.append(f"• 访问密码：{password}")
        else:
            lines.append("• 访问密码：未设置（请先在 Orbit 设置中配置远程访问密码）")

        btn_url = remote_url or tunnel_remote_url
        reply_markup = None
        if btn_url and is_public_button_url(btn_url):
            reply_markup = {
                "inline_keyboard": [[{"text": "打开远程控制台", "url": btn_url}]]
            }

        return "\n".join(lines), reply_markup

    def _format_help(self) -> str:
        return (
            "【Antigravity Orbit 远程指令】\n"
            "/status - 查看客户端、任务与当前账号配额\n"
            "/remote - 获取最新远程访问地址与登录密码\n"
            "/launch - 远程一键启动本机反重力客户端\n"
            "/tunnel [on|off|restart] - 启停/重启公网隧道\n"
            "/accounts - 查看账号池列表与 403 精细状态\n"
            "/switch [序号|邮箱] - 智能切号或指定切换目标账号\n"
            "/stats - 查看今日与近 7 天本地 Token 与耗时统计\n"
            "/kick - 立即强制下线全部已登录远程设备\n"
            "/setpass <新密码> - 重置远程访问密码并踢出旧设备\n"
            "/help - 显示本帮助信息"
        )

    def handle_command_with_markup(self, text: str) -> tuple[str | None, dict | None]:
        raw = str(text or "").strip()
        if not raw or not raw.startswith("/"):
            return None, None
        cmd_token = raw.split()[0]
        cmd = cmd_token.split("@")[0].lower()
        arg = raw[len(cmd_token):].strip()
        try:
            if cmd == "/status":
                return self._format_status(), None
            if cmd in ("/remote", "/url", "/access"):
                return self._get_remote_access_info()
            if cmd in ("/launch", "/start_ag"):
                return self._handle_launch(), None
            if cmd == "/tunnel":
                return self._handle_tunnel(arg)
            if cmd == "/accounts":
                return self._format_accounts(), None
            if cmd == "/stats":
                return self._format_stats(), None
            if cmd == "/switch":
                return self._handle_switch(arg), None
            if cmd in ("/kick", "/logout_all"):
                return self._handle_kick(), None
            if cmd == "/setpass":
                return self._handle_setpass(arg), None
            if cmd in ("/help", "/start"):
                return self._format_help(), None
            return "未知指令，请发送 /help 查看可用指令。", None
        except Exception as e:
            return f"指令执行异常：{e}", None

    def handle_command(self, text: str) -> str | None:
        reply, _ = self.handle_command_with_markup(text)
        return reply

    def _fetch_updates(self, timeout_sec: int = 15) -> list[dict]:
        import requests
        url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
        params = {
            "timeout": timeout_sec,
            "allowed_updates": json.dumps(["message"]),
        }
        if self._offset > 0:
            params["offset"] = self._offset

        proxy_candidates = []
        if self.proxy:
            proxy_candidates.append(self.proxy)
        proxy_candidates.append("")
        for env_key in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
            val = os.environ.get(env_key)
            if val and val not in proxy_candidates:
                proxy_candidates.append(val)

        for p_url in proxy_candidates:
            try:
                resp = requests.get(
                    url,
                    params=params,
                    proxies=_normalize_proxy_dict(p_url),
                    timeout=timeout_sec + 8,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("ok") and isinstance(data.get("result"), list):
                        return data["result"]
                continue
            except Exception:
                continue
        return None

    def _sync_bot_commands(self) -> bool:
        """向 Telegram 注册机器人命令菜单，方便输入框键入 / 时一键补全"""
        if not self.bot_token:
            return False
        url = f"https://api.telegram.org/bot{self.bot_token}/setMyCommands"
        payload = {
            "commands": [
                {"command": "status", "description": "查看客户端、任务与当前账号配额"},
                {"command": "remote", "description": "获取最新远程访问地址与登录密码"},
                {"command": "launch", "description": "远程启动本机反重力客户端"},
                {"command": "tunnel", "description": "查看或启停公网隧道 (on/off/restart)"},
                {"command": "accounts", "description": "查看账号池列表与各账号状态"},
                {"command": "switch", "description": "智能切号或指定序号/邮箱切号"},
                {"command": "stats", "description": "查看今日与近 7 天本地用量统计"},
                {"command": "kick", "description": "强制下线全部已登录远程设备"},
                {"command": "setpass", "description": "重置远程访问密码并踢出旧设备"},
                {"command": "help", "description": "显示可用远程指令帮助"},
            ]
        }
        notifier = TelegramNotifier(self.bot_token, self.chat_id, self.proxy)
        proxy_candidates = []
        if self.proxy:
            proxy_candidates.append(self.proxy)
        proxy_candidates.append("")
        for p in notifier._get_proxies():
            if p not in proxy_candidates:
                proxy_candidates.append(p)
        for p_url in proxy_candidates:
            ok, _ = notifier._post_once(url, payload, p_url)
            if ok:
                return True
        return False

    def poll_once(self, timeout_sec: int = 15) -> int:
        if not self.bot_token or not self.chat_id:
            return 0
        # 首次轮询用短超时快速跳过历史消息，防止重启重放旧指令
        eff_timeout = 0 if not self._initialized_offset else timeout_sec
        updates = self._fetch_updates(timeout_sec=eff_timeout)
        if updates is None:
            return 0
        if not self._initialized_offset:
            self._initialized_offset = True
            if updates:
                max_id = max(int(u.get("update_id", 0)) for u in updates)
                self._offset = max_id + 1
            return 0

        handled = 0
        notifier = TelegramNotifier(self.bot_token, self.chat_id, self.proxy)
        for upd in updates:
            uid = int(upd.get("update_id", 0))
            if uid >= self._offset:
                self._offset = uid + 1
            msg = upd.get("message") or {}
            chat = msg.get("chat") or {}
            if not self.is_authorized(chat.get("id")):
                continue
            text = msg.get("text") or ""
            reply, reply_markup = self.handle_command_with_markup(text)
            if reply:
                handled += 1
                cmd_verb = (text.strip().split()[0] if text.strip() else "")[:32]
                Logger.log(f"[Telegram指令] 收到 {cmd_verb}，已回复结果")
                notifier._send_payload(reply, reply_markup=reply_markup)
        return handled

    def _run_loop(self):
        Logger.log("[Telegram指令] 双向远程指令监听已启动 (/status /remote /launch /tunnel /accounts /switch /kick /setpass /help)")
        try:
            self._sync_bot_commands()
        except Exception:
            pass
        while self._running:
            try:
                self.poll_once(timeout_sec=15)
            except Exception as e:
                Logger.log(f"[Telegram指令] 轮询异常: {e}", echo=False)
                time.sleep(5.0)
            if not self._running:
                break
            time.sleep(0.5)
        Logger.log("[Telegram指令] 双向远程指令监听已停止", echo=False)

    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, name="OrbitTelegramPoller", daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            self._running = False
