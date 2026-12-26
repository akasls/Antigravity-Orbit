"""
Antigravity Orbit - 前后端双向通讯 API 网关 (API Bridge for pywebview)
提供 JavaScript 经由 window.pywebview.api 调用的所有系统与业务方法
"""

import os
import sys
import json
import time
import socket
import platform
import threading
import subprocess
import urllib.parse
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import (
    APP_VERSION,
    CONFIG_FILE,
    LOG_FILE,
    BASE_DIR,
    load_config,
    save_config,
    deep_merge,
    normalize_proxy_settings,
)
from core.localization import LocalizationManager
from core.autostart import AutostartManager
from core.storage import StorageManager
from core.skills_optimizer import SkillsOptimizer
from core.prompt_manager import PromptManager
from core.account_pool import AccountPoolManager, get_shared_account_pool_manager


class OrbitApi:
    """提供给前端 JS 调用的核心原生 API 接口"""

    def __init__(self, window_holder=None):
        self._window_holder = window_holder
        self._account_mgr = get_shared_account_pool_manager()

    def get_initial_data(self) -> dict:
        """获取所有初始配置、运行状态、提示词及模板数据 (秒级返回)"""
        cfg = load_config()
        custom = cfg.get("customization", {})
        channels = cfg.get("channels", {})

        # 客户端检测状态
        loc = LocalizationManager.get_status(fast=True)
        port = cfg.get("lock_port", 49222)
        daemon_running, daemon_pid = self._check_daemon_running(port)
        daemon_auto = AutostartManager.is_enabled()
        app_auto = AutostartManager.is_app_autostart_enabled()

        # 若检测到反重力客户端已安装但补丁因官方自动更新而丢失，后台立即执行免重启无感自愈恢复
        if loc.get("installed") and not loc.get("is_localized"):
            threading.Thread(
                target=LocalizationManager.auto_heal_if_updated,
                args=(cfg,),
                daemon=True
            ).start()

        # 确保用户设定的 skills 裁剪配置被优先尊重并自动同步应用到物理磁盘 (杜绝重新安装后被反向覆盖关闭)
        prune_cfg = custom.get("prune_guide_skills")
        if prune_cfg is None:
            prune_cfg = True
            custom["prune_guide_skills"] = True
            cfg["customization"]["prune_guide_skills"] = True
            try:
                save_config(cfg)
            except Exception:
                pass

        try:
            SkillsOptimizer.set_pruned(bool(prune_cfg))
        except Exception:
            pass

        skills_opt = SkillsOptimizer.get_status()

        # 存储分析 (启动时免全盘递归扫描，由前端异步按需懒加载)
        storage_info = None

        # 提示词与模板 (用户自定义提示词库)
        prompt_content = PromptManager.read_system_prompt()
        templates = PromptManager.get_custom_templates()

        # 运行日志最新 30 行
        logs = self._get_recent_logs()

        # 账号池与凭据数据
        account_pool = None
        try:
            account_pool = self._account_mgr.get_accounts_summary()
            # 如果账号池为空，自动尝试静默快速导入当前客户端账号 (零网络阻塞)
            if account_pool.get("total", 0) == 0:
                self._account_mgr.import_current_client_account(fetch_network=False)
                account_pool = self._account_mgr.get_accounts_summary()
        except Exception as e:
            account_pool = {"total": 0, "healthy": 0, "low_or_exhausted": 0, "accounts": [], "error": str(e)}

        return {
            "config": cfg,
            "status": {
                "app_version": APP_VERSION,
                "auto_update_status": self._get_auto_update_status_safe(),
                "installed": loc.get("installed", False),
                "install_dir": loc.get("install_dir", ""),
                "client_version": loc.get("client_version", ""),
                "is_localized": loc.get("is_localized", False),
                "asar_patched": loc.get("asar_patched", False),
                "has_backup": loc.get("has_backup", False),
                "lang": loc.get("lang", "zh-CN"),
                "daemon_running": daemon_running,
                "daemon_pid": daemon_pid,
                "daemon_port": port,
                "daemon_autostart": daemon_auto,
                "app_autostart": app_auto,
                "storage": storage_info,
            },
            "account_pool": account_pool,
            "prompt": {
                "content": prompt_content,
                "templates": templates,
            },
            "logs": logs,
        }

    def _check_daemon_running(self, port: int) -> tuple[bool, str]:
        from .utils import is_orbit_daemon_running
        pid_file = BASE_DIR / ".daemon.pid"
        pid = None
        if pid_file.exists():
            try:
                pid = pid_file.read_text(encoding="utf-8").strip()
            except Exception:
                pass
        if is_orbit_daemon_running(port):
            return True, pid or "活跃"
        return False, ""

    def _get_recent_logs(self) -> str:
        if LOG_FILE.exists():
            try:
                lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
                return "\n".join(lines[-40:]) if lines else "暂无运行日志"
            except Exception as e:
                return f"读取日志异常: {e}"
        return "日志文件尚未生成 (守护服务启动后将自动记录)"

    def refresh_status(self) -> dict:
        """异步刷新状态接口"""
        return self.get_initial_data()

    def save_and_apply(self, new_cfg: dict) -> dict:
        """保存配置并实时生效 (支持正在运行中的客户端秒级动态生效代理与补丁)"""
        try:
            cfg = load_config()
            deep_merge(cfg, new_cfg)

            # 自动维护并规范化代理地址（兼容误贴协议头、IPv6 及协议别名）
            custom = cfg.get("customization", {})
            if isinstance(custom, dict):
                normalize_proxy_settings(custom)

            save_config(cfg)

            # 更新 Skills 裁剪
            try:
                SkillsOptimizer.set_pruned(custom.get("prune_guide_skills", False))
            except Exception:
                pass

            lang = custom.get("language", "zh-CN")
            is_tw = (lang == "zh-TW")
            is_en = (lang == "en")

            # 核心机制：
            # 1. 代理、自愈、推送、自启动等后台服务配置写入后即刻生效；
            # 2. 若 Antigravity 正在运行中：通过 CDP 实时触发 Electron session 动态更新代理与前端运行时补丁，免杀进程秒级生效；
            #    若同时检测到 app.asar 未含补丁（如刚经历了自动更新），后台免杀进程静默写回 app.asar。
            # 3. 若 Antigravity 处于未运行状态：静默注入最新补丁到 app.asar。
            is_running = LocalizationManager.is_running()
            if is_running:
                try:
                    LocalizationManager.sync_electron_session_proxy_via_cdp()
                except Exception:
                    pass
                try:
                    LocalizationManager.hot_inject_runtime_via_cdp(cfg)
                except Exception:
                    pass
                st = LocalizationManager.get_status(fast=True)
                if st.get("installed") and not st.get("asar_patched"):
                    threading.Thread(
                        target=LocalizationManager.install,
                        kwargs={"tw": is_tw, "en": is_en, "no_kill": True, "stream_output": False, "stage_only": True},
                        daemon=True
                    ).start()
            else:
                LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False)

            return {
                "success": True,
                "message": "配置已保存！专属网络代理与优化设置已即时生效。"
            }
        except Exception as e:
            return {"success": False, "message": f"处理配置异常: {e}"}

    def restore_english(self) -> dict:
        """还原官方英文原版"""
        try:
            ok, msg = LocalizationManager.restore(stream_output=False)
            return {
                "success": ok,
                "message": "已成功恢复 Antigravity 官方原版英文备份！" if ok else f"还原失败: {msg}"
            }
        except Exception as e:
            return {"success": False, "message": f"还原异常: {e}"}

    def launch_antigravity(self) -> dict:
        """唤醒或拉起 Antigravity 客户端"""
        try:
            ok, msg = LocalizationManager.launch_antigravity()
            return {"success": ok, "message": msg}
        except Exception as e:
            return {"success": False, "message": f"启动客户端异常: {e}"}

    def restart_antigravity(self) -> dict:
        """重启 Antigravity 客户端并同步最新补丁 (若正在执行任务则自动转为免重启热注入，防止掉线)"""
        try:
            cfg = load_config()
            custom = cfg.get("customization", {})
            lang = custom.get("language", "zh-CN")
            is_tw = (lang == "zh-TW")
            is_en = (lang == "en")

            if LocalizationManager.is_any_task_running():
                LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False, stage_only=True)
                LocalizationManager.hot_inject_runtime_via_cdp(cfg)
                LocalizationManager.sync_electron_session_proxy_via_cdp()
                return {
                    "success": True,
                    "message": "检测到反重力正在执行任务，为防止掉线已自动转为【免重启热注入】并暂存磁盘补丁！"
                }

            # 两阶段原子重启：
            # 1) 在反重力仍运行时完成解包+补丁+打包到 app.asar.new（避免杀进程后长达 10 秒的黑屏空窗期与竞态覆盖）
            st_ok, st_msg = LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False, stage_only=True)
            if not st_ok:
                return {"success": False, "message": f"补丁打包失败，未关闭客户端: {st_msg}"}

            # 2) 异步在 200ms 后执行 <1 秒的关闭 -> 原子替换 app.asar -> ShellExecuteW 自动拉起（确保嵌入式弹窗先收到成功响应）
            def _do_atomic_restart():
                try:
                    time.sleep(0.2)
                    LocalizationManager.kill_running_antigravity()
                    time.sleep(0.4)
                    c_ok, _ = LocalizationManager.commit_staged_asar()
                    if not c_ok:
                        LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False)
                    time.sleep(0.2)
                    LocalizationManager.launch_antigravity()
                except Exception:
                    pass

            threading.Thread(target=_do_atomic_restart, daemon=False).start()
            return {
                "success": True,
                "message": "最新补丁已打包就绪，正在原子替换并自动重启 Antigravity 客户端..."
            }
        except Exception as e:
            return {"success": False, "message": f"重启异常: {e}"}

    def save_and_restart(self, new_cfg: dict) -> dict:
        """保存「性能汉化」各项设定，并应用生效 (若检测到任务运行中则免重启热注入，绝不掉线)"""
        try:
            cfg = load_config()
            deep_merge(cfg, new_cfg)

            custom = cfg.get("customization", {})
            if isinstance(custom, dict):
                normalize_proxy_settings(custom)

            save_config(cfg)

            # 更新 Skills 裁剪
            try:
                SkillsOptimizer.set_pruned(custom.get("prune_guide_skills", False))
            except Exception:
                pass

            lang = custom.get("language", "zh-CN")
            is_tw = (lang == "zh-TW")
            is_en = (lang == "en")

            # 零中断保护：若反重力当前有对话任务正在运行，严禁强杀进程，直接免杀暂存写盘 + CDP 实时热注入
            if LocalizationManager.is_any_task_running():
                LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False, stage_only=True)
                LocalizationManager.hot_inject_runtime_via_cdp(cfg)
                LocalizationManager.sync_electron_session_proxy_via_cdp()
                return {
                    "success": True,
                    "message": "配置已保存！检测到反重力正在执行任务，已免重启热注入汉化与代理（零掉线），底层补丁已暂存就绪！"
                }

            # 两阶段原子重启：先在反重力运行期间把补丁完整打包到 app.asar.new，再毫秒级关停 -> 替换 -> 自动拉起
            st_ok, st_msg = LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False, stage_only=True)
            if not st_ok:
                return {"success": False, "message": f"配置已保存，但补丁打包失败（未关闭客户端）: {st_msg}"}

            def _do_atomic_restart():
                try:
                    time.sleep(0.2)
                    LocalizationManager.kill_running_antigravity()
                    time.sleep(0.4)
                    c_ok, _ = LocalizationManager.commit_staged_asar()
                    if not c_ok:
                        LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False)
                    time.sleep(0.2)
                    LocalizationManager.launch_antigravity()
                except Exception:
                    pass

            threading.Thread(target=_do_atomic_restart, daemon=False).start()
            return {
                "success": True,
                "message": "性能与汉化配置已保存并打包就绪，正在自动重启 Antigravity 客户端生效..."
            }
        except Exception as e:
            return {"success": False, "message": f"保存并重启异常: {e}"}

    def reset_antigravity_full(self) -> dict:
        """彻底初始化 Antigravity 客户端：终止进程、恢复官方原版英文、清空冗余死缓存、重置所有个性化补丁为默认"""
        try:
            # 1. 终止运行中客户端 (若当前有活跃任务则跳过强杀，保护任务不掉线)
            if not LocalizationManager.is_any_task_running():
                LocalizationManager.kill_running_antigravity()
                time.sleep(0.8)

            # 2. 还原官方原生英文备份
            LocalizationManager.restore(stream_output=False)

            # 3. 深度清理磁盘死缓存
            StorageManager.clean_storage(clean_cache=True, clean_temp_logs=True, vacuum_db=True)

            # 4. 仅重置 Antigravity 外观/性能/代理相关字段为默认，保留远程密码、自动切号与通知偏好
            cfg = load_config()
            cust = cfg.setdefault("customization", {})
            cust.update({
                "language": "zh-CN",
                "show_quota_badge": False,
                "clean_ui": False,
                "clean_sidebar_and_menu": True,
                "hide_feedback_button": False,
                "hide_model_menu_footer": False,
                "compact_ui_mode": False,
                "disable_auto_update": True,
                "opt_gpu": False,
                "opt_max_heap": False,
                "opt_nosleep": False,
                "opt_telemetry": False,
                "enable_gpu_acceleration": False,
                "disable_background_throttling": False,
                "expand_v8_memory": False,
                "disable_telemetry": False,
                "hide_ide_buttons": False,
                "start_maximized": False,
                "prune_guide_skills": False,
                "proxy_enabled": False,
                "proxy_type": "socks5",
                "proxy_host": "127.0.0.1",
                "proxy_port": 10808,
                "proxy_bypass": "localhost, 127.0.0.1, *.local",
                "proxy_url": "",
            })
            save_config(cfg)
            try:
                SkillsOptimizer.set_pruned(False)
            except Exception:
                pass

            return {
                "success": True,
                "message": "已完成 Antigravity 彻底初始化！官方原版英文已恢复，死缓存已清空，设置已复位。"
            }
        except Exception as e:
            return {"success": False, "message": f"彻底初始化失败: {e}"}

    def control_daemon(self, action: str, port: int = 49222) -> dict:
        """启停后台常驻守护监听"""
        try:
            if action == "start":
                running, _ = self._check_daemon_running(port)
                if running:
                    return {"success": True, "message": f"守护服务已在运行中 (端口 {port})"}

                system = platform.system().lower()
                main_py = PROJECT_ROOT / "main.py"
                py_exe = sys.executable

                if system == "windows":
                    if getattr(sys, "frozen", False):
                        cmd = [str(sys.executable), "run"]
                    else:
                        pyw = Path(py_exe).parent / "pythonw.exe"
                        launcher = str(pyw) if pyw.exists() else py_exe
                        cmd = [launcher, str(main_py), "run"]

                    subprocess.Popen(
                        cmd,
                        cwd=str(PROJECT_ROOT),
                        creationflags=subprocess.CREATE_NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200),
                        close_fds=True,
                    )
                else:
                    subprocess.Popen([py_exe, str(main_py), "run"], cwd=str(PROJECT_ROOT), start_new_session=True)

                time.sleep(0.5)
                return {"success": True, "message": "守护监听服务已成功启动！"}

            elif action == "stop":
                pid_file = BASE_DIR / ".daemon.pid"
                stopped = False
                if pid_file.exists():
                    try:
                        pid = int(pid_file.read_text(encoding="utf-8").strip())
                        if platform.system().lower() == "windows":
                            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
                        else:
                            os.kill(pid, 15)
                        stopped = True
                    except Exception:
                        pass
                    try:
                        pid_file.unlink()
                    except Exception:
                        pass
                time.sleep(0.3)
                return {"success": True, "message": "守护服务已停止！" if stopped else "守护服务未运行"}

            return {"success": False, "message": f"未知动作: {action}"}
        except Exception as e:
            return {"success": False, "message": f"守护操作失败: {e}"}

    def toggle_daemon_autostart(self, enable: bool) -> dict:
        """切换后台守护服务系统自启"""
        if enable:
            ok, msg = AutostartManager.enable()
        else:
            ok, msg = AutostartManager.disable()
        return {"success": ok, "message": msg}

    def toggle_app_autostart(self, enable: bool) -> dict:
        """切换 Orbit 客户端开机自启 (静默驻留托盘)"""
        cfg = load_config()
        cfg["app_autostart"] = enable
        save_config(cfg)

        if enable:
            ok, msg = AutostartManager.enable_app_autostart()
        else:
            ok, msg = AutostartManager.disable_app_autostart()
        return {"success": ok, "message": msg}

    def get_storage_breakdown(self) -> dict:
        """异步按需获取磁盘垃圾与缓存分析"""
        try:
            return {"success": True, "data": StorageManager.get_storage_breakdown()}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def clean_storage(self) -> dict:
        """执行安全深度瘦身"""
        try:
            freed, details = StorageManager.clean_storage(clean_cache=True, clean_temp_logs=True, vacuum_db=True)
            from core.storage import format_bytes
            size_str = format_bytes(freed)
            latest = StorageManager.get_storage_breakdown()
            return {
                "success": True,
                "message": f"深度瘦身完成！共成功释放磁盘空间 {size_str}。",
                "data": latest
            }
        except Exception as e:
            return {"success": False, "message": f"瘦身异常: {e}"}

    def save_system_prompt(self, content: str) -> dict:
        """保存全局系统提示词"""
        ok, msg = PromptManager.save_system_prompt(content)
        return {"success": ok, "message": msg}

    def restore_prompt_backup(self) -> dict:
        """从 .bak 备份恢复提示词"""
        ok, msg = PromptManager.restore_backup()
        content = PromptManager.read_system_prompt() if ok else ""
        return {"success": ok, "message": msg, "content": content}

    def get_custom_prompts(self) -> dict:
        """获取所有自定义提示词"""
        templates = PromptManager.get_custom_templates()
        return {"success": True, "templates": templates}

    def save_custom_prompt(self, title: str, content: str, prompt_id: str = None) -> dict:
        """保存自定义提示词"""
        ok, msg, tpl = PromptManager.save_custom_template(title, content, prompt_id)
        return {"success": ok, "message": msg, "template": tpl}

    def delete_custom_prompt(self, prompt_id: str) -> dict:
        """删除自定义提示词"""
        ok, msg = PromptManager.delete_custom_template(prompt_id)
        return {"success": ok, "message": msg}

    def apply_custom_prompt(self, prompt_id: str) -> dict:
        """一键应用自定义提示词到全局系统提示词 (AGENTS.md)"""
        ok, msg, content = PromptManager.apply_custom_template(prompt_id)
        return {"success": ok, "message": msg, "content": content}

    def get_prompt_projects(self) -> dict:
        """获取最近使用的本地项目列表，用于按项目绑定 AGENTS.md"""
        try:
            projects = PromptManager.list_known_projects()
            return {"success": True, "projects": projects}
        except Exception as e:
            return {"success": False, "projects": [], "message": str(e)}

    def get_project_prompt(self, project_path: str) -> dict:
        """读取指定项目根目录的 AGENTS.md"""
        try:
            content = PromptManager.read_project_prompt(project_path)
            return {"success": True, "content": content}
        except Exception as e:
            return {"success": False, "content": "", "message": str(e)}

    def save_project_prompt(self, project_path: str, content: str) -> dict:
        """保存指定项目根目录的 AGENTS.md"""
        ok, msg = PromptManager.save_project_prompt(project_path, content)
        return {"success": ok, "message": msg}

    def restore_project_prompt(self, project_path: str) -> dict:
        """从备份恢复指定项目根目录的 AGENTS.md"""
        ok, msg = PromptManager.restore_project_backup(project_path)
        content = PromptManager.read_project_prompt(project_path) if ok else ""
        return {"success": ok, "message": msg, "content": content}

    def apply_template_to_project(self, prompt_id: str, project_path: str) -> dict:
        """一键将自定义提示词应用到指定项目的 AGENTS.md"""
        ok, msg, content = PromptManager.apply_custom_template_to_project(prompt_id, project_path)
        return {"success": ok, "message": msg, "content": content}

    def export_orbit_backup(self, include_secrets: bool = False) -> dict:
        """导出 Orbit 完整配置、自定义提示词库与全局 AGENTS.md 为可迁移 JSON"""
        try:
            import copy
            from datetime import datetime
            from core.config import APP_VERSION

            cfg = copy.deepcopy(load_config())
            if not include_secrets:
                cust = cfg.get("customization", {})
                if isinstance(cust, dict) and cust.get("remote_access_password"):
                    cust["remote_access_password"] = "__REDACTED__"
                ch = cfg.get("channels", {})
                tg = ch.get("telegram", {})
                if isinstance(tg, dict) and tg.get("bot_token"):
                    tg["bot_token"] = "__REDACTED__"
                for key in ("feishu", "wecom", "dingtalk", "webhook"):
                    item = ch.get(key, {})
                    if isinstance(item, dict):
                        for secret_f in ("webhook_url", "webhook", "secret", "headers_json"):
                            if item.get(secret_f):
                                item[secret_f] = "__REDACTED__"
                bark = ch.get("bark", {})
                if isinstance(bark, dict):
                    for secret_f in ("server_url", "device_key"):
                        if bark.get(secret_f):
                            bark[secret_f] = "__REDACTED__"

            payload = {
                "schema": "orbit_backup_v1",
                "app_version": APP_VERSION,
                "exported_at": datetime.now().isoformat(timespec="seconds"),
                "redacted": not bool(include_secrets),
                "config": cfg,
                "custom_templates": PromptManager.get_custom_templates(),
                "global_agents_md": PromptManager.read_system_prompt(),
            }
            content_str = json.dumps(payload, ensure_ascii=False, indent=2)
            tag = "full" if include_secrets else "redacted"
            filename = f"orbit-backup-{tag}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
            return {
                "success": True,
                "filename": filename,
                "content": content_str,
                "redacted": not bool(include_secrets),
            }
        except Exception as e:
            return {"success": False, "message": f"导出配置备份失败: {e}"}

    def import_orbit_backup(self, backup_json_str: str) -> dict:
        """导入 Orbit 配置备份（深度合并配置、跳过脱敏占位符、合并提示词模板并恢复全局 AGENTS.md）"""
        try:
            from core.config import deep_merge

            if isinstance(backup_json_str, dict):
                data = backup_json_str
            else:
                data = json.loads(str(backup_json_str or "").strip())

            if not isinstance(data, dict) or data.get("schema") != "orbit_backup_v1":
                return {"success": False, "message": "无效的备份文件格式（需要 orbit_backup_v1）"}

            restored_parts = []

            # 1. 合并 config.json（跳过 __REDACTED__ 占位符以防覆盖本机已有凭据）
            in_cfg = data.get("config")
            if isinstance(in_cfg, dict) and in_cfg:
                import copy
                clean_in = copy.deepcopy(in_cfg)
                in_cust = clean_in.get("customization", {})
                if isinstance(in_cust, dict) and in_cust.get("remote_access_password") == "__REDACTED__":
                    in_cust.pop("remote_access_password", None)
                in_ch = clean_in.get("channels", {})
                if isinstance(in_ch, dict):
                    tg = in_ch.get("telegram", {})
                    if isinstance(tg, dict) and tg.get("bot_token") == "__REDACTED__":
                        tg.pop("bot_token", None)
                    for key in ("feishu", "wecom", "dingtalk", "webhook"):
                        item = in_ch.get(key, {})
                        if isinstance(item, dict):
                            for secret_f in ("webhook_url", "webhook", "secret", "headers_json"):
                                if item.get(secret_f) == "__REDACTED__":
                                    item.pop(secret_f, None)
                    bark = in_ch.get("bark", {})
                    if isinstance(bark, dict):
                        for secret_f in ("server_url", "device_key"):
                            if bark.get(secret_f) == "__REDACTED__":
                                bark.pop(secret_f, None)

                current_cfg = load_config()
                deep_merge(current_cfg, clean_in)
                save_config(current_cfg)
                restored_parts.append("核心配置")

            # 2. 合并自定义提示词模板（按 id 去重更新，不丢失已有模板）
            in_tpls = data.get("custom_templates")
            if isinstance(in_tpls, list) and in_tpls:
                existing_tpls = PromptManager.get_custom_templates()
                existing_by_id = {t.get("id"): idx for idx, t in enumerate(existing_tpls) if isinstance(t, dict) and t.get("id")}
                added_or_updated = 0
                for tpl in in_tpls:
                    if not isinstance(tpl, dict) or not tpl.get("title"):
                        continue
                    tid = tpl.get("id")
                    if tid and tid in existing_by_id:
                        existing_tpls[existing_by_id[tid]] = tpl
                    else:
                        existing_tpls.append(tpl)
                    added_or_updated += 1
                PromptManager.PROMPT_DIR.mkdir(parents=True, exist_ok=True)
                PromptManager.TEMPLATES_FILE.write_text(
                    json.dumps(existing_tpls, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                restored_parts.append(f"{added_or_updated} 条提示词模板")

            # 3. 恢复全局 AGENTS.md（仅当备份中包含该字段时）
            if "global_agents_md" in data and isinstance(data["global_agents_md"], str):
                PromptManager.save_system_prompt(data["global_agents_md"])
                restored_parts.append("全局 AGENTS.md")

            summary_str = "、".join(restored_parts) if restored_parts else "无变更项"
            return {
                "success": True,
                "message": f"配置备份导入成功！已恢复：{summary_str}",
                "config": load_config(),
                "templates": PromptManager.get_custom_templates(),
                "global_agents_md": PromptManager.read_system_prompt(),
            }
        except json.JSONDecodeError:
            return {"success": False, "message": "备份文件 JSON 解析失败，请检查文件是否完整"}
        except Exception as e:
            return {"success": False, "message": f"导入配置备份失败: {e}"}

    # ------------------------------------------------------------------
    # 在线检查更新与一键升级 API
    # ------------------------------------------------------------------
    @staticmethod
    def _get_auto_update_status_safe() -> dict:
        try:
            from core.monitor import AntigravityMonitor
            return AntigravityMonitor.get_auto_update_status()
        except Exception:
            return {}

    def _build_git_proxy_env(self) -> dict:
        env = os.environ.copy()
        proxy_url = self._account_mgr._get_proxy_url()
        if proxy_url:
            env["HTTPS_PROXY"] = proxy_url
            env["HTTP_PROXY"] = proxy_url
            env["ALL_PROXY"] = proxy_url
            env["https_proxy"] = proxy_url
            env["http_proxy"] = proxy_url
            env["all_proxy"] = proxy_url
        return env

    @staticmethod
    def _parse_semver_tuple(ver_str: str) -> tuple:
        parts = []
        for token in str(ver_str or "").strip().lstrip("vV").split("."):
            num = "".join(ch for ch in token if ch.isdigit())
            parts.append(int(num) if num else 0)
        while len(parts) < 3:
            parts.append(0)
        return tuple(parts[:3])

    def check_orbit_update(self) -> dict:
        """检查 GitHub 仓库是否有新版本/新提交可供更新（支持 Git 源码库与非 Git ZIP 安装，强制注入代理并防本地领先误报）"""
        repo_dir = Path(__file__).resolve().parent.parent
        is_git_repo = (repo_dir / ".git").exists()
        local_commit = ""
        local_full = ""
        if is_git_repo:
            try:
                r_loc = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                if r_loc.returncode == 0:
                    local_full = r_loc.stdout.strip()
                    local_commit = local_full[:7]
            except Exception:
                pass

        proxy_url = self._account_mgr._get_proxy_url()
        git_env = self._build_git_proxy_env()
        remote_full = ""
        remote_commit = ""
        remote_message = ""
        remote_date = ""
        remote_version = ""

        # 1. 优先通过 git ls-remote 获取 GitHub origin/main 实时最新 SHA（零 CDN 缓存延迟、无 REST API 限流）
        if is_git_repo:
            try:
                r_ls = subprocess.run(
                    ["git", "ls-remote", "origin", "refs/heads/main"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    env=git_env,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                if r_ls.returncode == 0 and "refs/heads/main" in (r_ls.stdout or ""):
                    remote_full = r_ls.stdout.strip().split()[0].strip()
                    remote_commit = remote_full[:7]
            except Exception:
                pass

        # 2. 补充拉取 GitHub REST API 提交摘要/日期（非 Git 环境也作为远端 SHA 来源）
        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
        try:
            import requests
            resp = requests.get(
                "https://api.github.com/repos/akasls/Antigravity-Orbit/commits/main",
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "Antigravity-Orbit",
                    "Cache-Control": "no-cache",
                },
                proxies=proxies,
                timeout=8,
            )
            if resp.status_code == 200:
                data = resp.json()
                sha_full = str(data.get("sha") or "").strip()
                sha = sha_full[:7]
                if not remote_commit and sha:
                    remote_full = sha_full
                    remote_commit = sha
                if sha and remote_commit and (sha.startswith(remote_commit) or remote_commit.startswith(sha)):
                    commit_obj = data.get("commit") or {}
                    remote_message = str(commit_obj.get("message") or "").splitlines()[0].strip()
                    remote_date = str((commit_obj.get("committer") or {}).get("date") or "")[:10]
        except Exception:
            pass

        # 3. 非 Git ZIP 安装或发现远端不同 SHA 时，额外读取远端 core/config.py 的 APP_VERSION 以便友好展示版本号
        if (not is_git_repo) or (remote_commit and local_commit and remote_commit != local_commit):
            try:
                import re as _re
                import requests
                r_cfg = requests.get(
                    "https://raw.githubusercontent.com/akasls/Antigravity-Orbit/main/core/config.py",
                    headers={"User-Agent": "Antigravity-Orbit", "Cache-Control": "no-cache"},
                    proxies=proxies,
                    timeout=6,
                )
                if r_cfg.status_code == 200:
                    m_ver = _re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', r_cfg.text)
                    if m_ver:
                        remote_version = m_ver.group(1).strip()
            except Exception:
                pass

        if not remote_commit and not remote_version:
            return {
                "success": False,
                "has_update": False,
                "app_version": APP_VERSION,
                "local_commit": local_commit,
                "is_git_repo": is_git_repo,
                "auto_update_status": self._get_auto_update_status_safe(),
                "message": "无法连接 GitHub 检查更新，请检查网络或代理设置",
            }

        # 精准判断是否有远端更新：
        # - Git 仓库：若 remote_full 已是本地 HEAD 的祖先（含相等或本地领先未推送），均判定为无需拉取；
        # - 非 Git ZIP 安装：对比语义化版本号 remote_version > APP_VERSION。
        has_update = False
        local_ahead = False
        if is_git_repo and local_commit and remote_commit:
            if not (remote_commit.startswith(local_commit) or local_commit.startswith(remote_commit)):
                # 检查远端提交是否已存在于本地历史中且为 HEAD 祖先（例如开发者本地有未推送提交），避免误报“有新版本”
                check_ref = remote_full or remote_commit
                try:
                    r_cat = subprocess.run(
                        ["git", "cat-file", "-t", check_ref],
                        cwd=str(repo_dir),
                        capture_output=True,
                        text=True,
                        timeout=4,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    )
                    if r_cat.returncode == 0 and (r_cat.stdout or "").strip() == "commit":
                        r_anc = subprocess.run(
                            ["git", "merge-base", "--is-ancestor", check_ref, "HEAD"],
                            cwd=str(repo_dir),
                            capture_output=True,
                            text=True,
                            timeout=4,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                        )
                        if r_anc.returncode == 0:
                            local_ahead = True
                            has_update = False
                        else:
                            has_update = True
                    else:
                        has_update = True
                except Exception:
                    has_update = True
        elif not is_git_repo and remote_version:
            has_update = self._parse_semver_tuple(remote_version) > self._parse_semver_tuple(APP_VERSION)

        ver_tag = f"v{remote_version} · {remote_commit}" if (remote_version and remote_commit) else (f"v{remote_version}" if remote_version else remote_commit)
        summary_suffix = f"：{remote_message}" if remote_message else ""
        if has_update:
            msg = (
                f"发现新版本 ({ver_tag}){summary_suffix}"
                if is_git_repo
                else f"发现新版本 ({ver_tag})，当前为非 Git 安装，请前往 GitHub 下载最新包"
            )
        elif local_ahead:
            msg = f"当前本地版本领先远端 (v{APP_VERSION} · {local_commit})"
        else:
            msg = f"当前已是最新版本 (v{APP_VERSION} · {local_commit or remote_commit})"

        return {
            "success": True,
            "has_update": has_update,
            "is_git_repo": is_git_repo,
            "local_ahead": local_ahead,
            "app_version": APP_VERSION,
            "remote_version": remote_version or APP_VERSION,
            "local_commit": local_commit or "unknown",
            "remote_commit": remote_commit,
            "remote_message": remote_message,
            "remote_date": remote_date,
            "auto_update_status": self._get_auto_update_status_safe(),
            "message": msg,
        }

    def apply_orbit_update(self) -> dict:
        """一键 git pull 拉取最新代码并平滑重启 Orbit 无头后台服务"""
        repo_dir = Path(__file__).resolve().parent.parent
        if not (repo_dir / ".git").exists():
            return {"success": False, "updated": False, "message": "当前目录非 Git 源码仓库，请前往 GitHub 下载最新版"}
        try:
            env = self._build_git_proxy_env()
            res = subprocess.run(
                ["git", "pull", "--ff-only", "origin", "main"],
                cwd=str(repo_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            out = (res.stdout or "").strip()
            err = (res.stderr or "").strip()
            if res.returncode != 0:
                hint = ""
                low_e = (err + " " + out).lower()
                if "local changes" in low_e or "would be overwritten" in low_e or "not possible to fast-forward" in low_e:
                    hint = "（检测到本地存在未提交修改或分叉，请先清理本地改动后再更新）"
                return {"success": False, "updated": False, "message": f"拉取更新失败：{(err or out)[:200]}{hint}"}

            already = "Already up to date" in out or "已经是最新的" in out
            if not already:
                # 若客户端此前已注入补丁，尝试同步热注入或后台暂存更新 app.asar
                patch_note = ""
                try:
                    cfg = load_config()
                    st_loc = LocalizationManager.get_status(fast=True)
                    if st_loc.get("installed") and st_loc.get("is_localized"):
                        custom = cfg.get("customization", {})
                        lang = custom.get("language", "zh-CN")
                        is_tw = (lang == "zh-TW")
                        is_en = (lang == "en")
                        if LocalizationManager.is_cdp_alive():
                            LocalizationManager.hot_inject_runtime_via_cdp(cfg)
                        st_ok, _ = LocalizationManager.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False, stage_only=True)
                        if st_ok:
                            if not LocalizationManager.is_running():
                                LocalizationManager.commit_staged_asar()
                                patch_note = "，客户端补丁已同步写入"
                            else:
                                patch_note = "，新版客户端补丁已后台暂存（下次重启反重力自动生效）"
                except Exception:
                    pass

                # 延迟 1.2 秒在独立子进程中平滑重启守护服务，确保当前 HTTP 响应先安全送达前端
                self._spawn_daemon_restart(delay_sec=1.2)
                return {
                    "success": True,
                    "updated": True,
                    "message": f"最新代码已拉取完成{patch_note}，后台服务正在平滑重启生效（约 2 秒后自动刷新）",
                }
            return {"success": True, "updated": False, "message": "当前代码已是最新，无需更新"}
        except Exception as e:
            return {"success": False, "updated": False, "message": f"在线更新异常: {e}"}

    @staticmethod
    def _spawn_daemon_restart(delay_sec: float = 0.8):
        """在独立脱离进程中平滑重启 Orbit 后台守护服务（同时兼容源码模式与 PyInstaller 打包后的 .exe）"""
        repo_dir = Path(__file__).resolve().parent.parent
        py_exe = sys.executable
        is_frozen = bool(getattr(sys, "frozen", False))
        popen_kw = {"cwd": str(repo_dir), "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            # Windows 下避免同时传入互斥的 CREATE_NO_WINDOW 与 DETACHED_PROCESS
            popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        else:
            popen_kw["start_new_session"] = True

        if is_frozen:
            wait_int = max(1, int(round(float(delay_sec))))
            frozen_cwd = str(Path(py_exe).resolve().parent)
            popen_kw["cwd"] = frozen_cwd
            if os.name == "nt":
                # Windows 传入原始命令行字符串，避免 list2cmdline 将内层引号转义为 \" 导致 cmd.exe 报错 rc=1；
                # 使用 set "ORBIT_INTERNAL_RESTART=1"& 避免值末尾带空格导致 != "1"
                raw_cmd = (
                    f'cmd /c "ping 127.0.0.1 -n {wait_int + 1} >nul & '
                    f'set "ORBIT_INTERNAL_RESTART=1"& "{py_exe}" stop & '
                    f'set "ORBIT_INTERNAL_RESTART="& ping 127.0.0.1 -n 2 >nul & "{py_exe}" start"'
                )
                subprocess.Popen(raw_cmd, **popen_kw)
            else:
                sh_str = f'sleep {float(delay_sec):.2f}; ORBIT_INTERNAL_RESTART=1 "$1" stop; sleep 0.8; "$1" start'
                subprocess.Popen(["/bin/sh", "-c", sh_str, "_", py_exe], **popen_kw)
            return

        restart_script = (
            f"import os, time, subprocess; time.sleep({float(delay_sec):.2f}); "
            "env_stop = os.environ.copy(); env_stop['ORBIT_INTERNAL_RESTART'] = '1'; "
            f"subprocess.run([{py_exe!r}, 'main.py', 'stop'], cwd={str(repo_dir)!r}, env=env_stop); "
            "time.sleep(0.8); "
            f"subprocess.run([{py_exe!r}, 'main.py', 'start'], cwd={str(repo_dir)!r})"
        )
        subprocess.Popen([py_exe, "-c", restart_script], **popen_kw)

    def restart_orbit_daemon(self) -> dict:
        """重启 Orbit 后台守护服务以立即生效端口/网卡绑定等底层配置"""
        try:
            self._spawn_daemon_restart(delay_sec=0.8)
            return {"success": True, "message": "正在平滑重启 Orbit 后台服务（约 2 秒后恢复）..."}
        except Exception as e:
            return {"success": False, "message": f"重启后台服务异常: {e}"}

    def revoke_remote_sessions(self) -> dict:
        """轮换远程鉴权密钥，一键下线所有已登录远程设备"""
        try:
            from core.remote_control import get_auth_manager
            get_auth_manager().rotate_salt()
            return {"success": True, "message": "已下线全部远程设备，旧登录会话已全部作废"}
        except Exception as e:
            return {"success": False, "message": f"操作失败: {e}"}

    def get_remote_security_status(self) -> dict:
        """读取远程控制台登录与试探安全审计记录"""
        try:
            from core.remote_control import get_auth_manager
            return get_auth_manager().get_security_status()
        except Exception as e:
            return {"success": False, "events": [], "message": str(e)}

    def get_usage_stats(self, days: int = 7, force_refresh: bool = False) -> dict:
        """获取本地 Token 消耗、按日趋势与按模型统计"""
        try:
            from core.monitor import AntigravityMonitor
            data = AntigravityMonitor.compute_usage_stats(days=int(days), force_refresh=bool(force_refresh))
            return {"success": True, **data}
        except Exception as e:
            return {"success": False, "message": str(e)}

    # ------------------------------------------------------------------
    # 远程网页控制与 Cloudflare 公网隧道管理 API
    # ------------------------------------------------------------------
    def get_remote_tunnel_status(self) -> dict:
        """获取远程网页控制地址与 Cloudflare 公网隧道状态"""
        try:
            from core.remote_control import get_tunnel_manager
            cfg = load_config()
            port = int(cfg.get("lock_port", 49222))
            st = get_tunnel_manager().get_status(port=port)
            return {"success": True, **st}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def start_remote_tunnel(self) -> dict:
        """一键启动 Cloudflare Quick Tunnel 公网 HTTPS 隧道"""
        try:
            from core.remote_control import get_tunnel_manager
            cfg = load_config()
            port = int(cfg.get("lock_port", 49222))
            return get_tunnel_manager().start(port=port, auto_download=True)
        except Exception as e:
            return {"success": False, "message": f"启动公网隧道异常: {e}"}

    def stop_remote_tunnel(self) -> dict:
        """停止 Cloudflare 公网隧道"""
        try:
            from core.remote_control import get_tunnel_manager
            return get_tunnel_manager().stop()
        except Exception as e:
            return {"success": False, "message": f"停止公网隧道异常: {e}"}

    def test_notifier(self, channel: str, params: dict) -> dict:
        """测试通知渠道 (调用各 Notifier 标准 test() 方法并返回真实回执)"""
        try:
            if channel == "telegram":
                from notifiers import TelegramNotifier
                token = (params.get("bot_token") or "").strip()
                chat_id = (params.get("chat_id") or "").strip()
                proxy = (params.get("proxy") or "").strip()
                if not token or not chat_id:
                    return {"success": False, "message": "请先填写 Bot Token 与 Chat ID"}
                n = TelegramNotifier({"bot_token": token, "chat_id": chat_id, "proxy": proxy})
                ok, detail = n.test()
                return {"success": ok, "message": f"Telegram 测试通知发送成功！({detail})" if ok else f"发送失败: {detail}"}

            elif channel == "feishu":
                from notifiers import FeishuNotifier
                url = (params.get("webhook_url") or "").strip()
                if not url:
                    return {"success": False, "message": "请先填写飞书 Webhook 地址"}
                n = FeishuNotifier({"webhook_url": url})
                ok, detail = n.test()
                return {"success": ok, "message": "飞书测试通知已送达！" if ok else f"发送失败: {detail}"}

            elif channel == "wecom":
                from notifiers import WeComNotifier
                url = (params.get("webhook_url") or "").strip()
                if not url:
                    return {"success": False, "message": "请先填写企业微信 Webhook 地址"}
                n = WeComNotifier({"webhook_url": url})
                ok, detail = n.test()
                return {"success": ok, "message": "企业微信测试通知已送达！" if ok else f"发送失败: {detail}"}

            elif channel == "bark":
                from notifiers import BarkNotifier
                n = BarkNotifier(params)
                ok, detail = n.test()
                return {"success": ok, "message": "Bark 测试通知已送达！" if ok else f"发送失败: {detail}"}

            elif channel == "dingtalk":
                from notifiers import DingTalkNotifier
                url = (params.get("webhook_url") or "").strip()
                if not url:
                    return {"success": False, "message": "请先填写钉钉 Webhook 地址"}
                n = DingTalkNotifier(params)
                ok, detail = n.test()
                return {"success": ok, "message": "钉钉测试通知已送达！" if ok else f"发送失败: {detail}"}

            elif channel == "webhook":
                from notifiers import WebhookNotifier
                url = (params.get("webhook_url") or "").strip()
                if not url:
                    return {"success": False, "message": "请先填写自定义 Webhook 地址"}
                n = WebhookNotifier(params)
                ok, detail = n.test()
                return {"success": ok, "message": f"自定义 Webhook 测试成功！({detail})" if ok else f"发送失败: {detail}"}

            return {"success": False, "message": f"未知通知渠道: {channel}"}
        except Exception as e:
            return {"success": False, "message": f"测试通道异常: {e}"}

    def clear_logs(self) -> dict:
        """清空日志"""
        try:
            if LOG_FILE.exists():
                LOG_FILE.write_text("", encoding="utf-8")
            return {"success": True, "message": "运行日志已清空"}
        except Exception as e:
            return {"success": False, "message": f"清空日志失败: {e}"}

    # ------------------------------------------------------------------
    # 账号池与多账号极速切号 API
    # ------------------------------------------------------------------
    def get_account_pool(self) -> dict:
        """获取账号池全量数据"""
        try:
            return {"success": True, "data": self._account_mgr.get_accounts_summary()}
        except Exception as e:
            return {"success": False, "message": f"获取账号池失败: {e}"}

    def import_current_account(self) -> dict:
        """一键从系统凭据导入当前反重力账号"""
        try:
            ok, info, msg = self._account_mgr.import_current_client_account()
            pool = self._account_mgr.get_accounts_summary()
            return {"success": ok, "message": msg, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"导入账号失败: {e}"}

    def add_account(self, token_input: str, custom_name: str = "") -> dict:
        """手动添加/导入账号 (Refresh Token 或 JSON)"""
        try:
            ok, info, msg = self._account_mgr.add_account_by_token(token_input, custom_name or None)
            pool = self._account_mgr.get_accounts_summary()
            return {"success": ok, "message": msg, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"添加账号异常: {e}"}

    def switch_account(self, account_id: str, restart_app: bool = False) -> dict:
        """一键热切换当前反重力账号 (免关窗，平滑热重载后台服务)"""
        try:
            reload_session = not restart_app
            ok, msg = self._account_mgr.switch_account(account_id, reload_session=reload_session)
            if not ok:
                return {"success": False, "message": msg}

            restart_msg = ""
            if restart_app:
                LocalizationManager.kill_running_antigravity()
                time.sleep(0.8)
                r_ok, r_msg = LocalizationManager.launch_antigravity()
                restart_msg = "，已全量重启反重力客户端！" if r_ok else f"，重启客户端提示: {r_msg}"

            pool = self._account_mgr.get_accounts_summary()
            return {"success": True, "message": f"{msg}{restart_msg}", "data": pool}
        except Exception as e:
            return {"success": False, "message": f"切换账号异常: {e}"}

    def cancel_pending_switch(self) -> dict:
        """取消当前排队等待的预约切号"""
        try:
            self._account_mgr.set_pending_reload(False)
            pool = self._account_mgr.get_accounts_summary()
            return {"success": True, "message": "已取消预约切号", "data": pool}
        except Exception as e:
            return {"success": False, "message": f"取消预约失败: {e}"}

    def force_pending_switch(self) -> dict:
        """立即强制执行当前预约的切号（不等待任务结束）"""
        try:
            pending_aid = self._account_mgr.get_pending_account_id()
            pending_email = self._account_mgr.get_pending_account_email()
            if pending_aid:
                self._account_mgr.set_pending_reload(False)
                ok, msg = self._account_mgr.switch_account(
                    pending_aid,
                    reload_session=True,
                    force_reload=True,
                )
                pool = self._account_mgr.get_accounts_summary()
                return {"success": ok, "message": msg, "data": pool}
            if self._account_mgr.has_pending_reload():
                ok, msg = LocalizationManager.reload_language_server(force=True, expected_email=pending_email)
                self._account_mgr.set_pending_reload(False)
                pool = self._account_mgr.get_accounts_summary()
                return {"success": ok, "message": msg, "data": pool}
            return {"success": False, "message": "当前没有等待中的预约切号"}
        except Exception as e:
            return {"success": False, "message": f"强制切换异常: {e}"}

    def auto_switch_account(self, threshold_pct: float = 10.0, force: bool = False, allow_interrupt: bool = False) -> dict:
        """根据当前额度自动挑选最优账号进行热切换（默认不打断运行中任务且不误标当前账号耗尽）"""
        try:
            ok, best_acc, msg = self._account_mgr.auto_switch_on_low_quota(
                threshold_pct=threshold_pct,
                force=force,
                allow_interrupt=bool(allow_interrupt),
                mark_exhausted=False,
            )
            pool = self._account_mgr.get_accounts_summary()
            return {
                "success": ok,
                "message": msg,
                "switched_account": best_acc.get("email") if best_acc else None,
                "data": pool
            }
        except Exception as e:
            return {"success": False, "message": f"自动热切换失败: {e}"}

    def get_auto_switch_config(self) -> dict:
        """获取低额度自动热切换配置"""
        try:
            cfg = load_config()
            custom = cfg.get("customization", {})
            return {
                "success": True,
                "enabled": custom.get("auto_switch_on_low_quota", True),
                "threshold": custom.get("low_quota_threshold_pct", 10),
                "cooldown": custom.get("auto_switch_cooldown_sec", 60)
            }
        except Exception as e:
            return {"success": False, "message": str(e), "enabled": True, "threshold": 10, "cooldown": 60}

    def set_auto_switch_config(self, enabled: bool, threshold: int = 10) -> dict:
        """设置低额度自动热切换开关与阈值"""
        try:
            cfg = load_config()
            if "customization" not in cfg:
                cfg["customization"] = {}
            cfg["customization"]["auto_switch_on_low_quota"] = bool(enabled)
            cfg["customization"]["low_quota_threshold_pct"] = int(threshold)
            save_config(cfg)
            return {"success": True, "message": "自动热切号配置已更新并保存"}
        except Exception as e:
            return {"success": False, "message": f"保存配置失败: {e}"}

    def translate_sidebar_titles_now(self) -> dict:
        """立即将侧边栏中现有英文对话标题批量转为中文"""
        try:
            cfg = load_config()
            lang = str(cfg.get("customization", {}).get("language") or "zh-CN")
            from core.remote_control import RemoteController
            return RemoteController.sync_chinese_conversation_titles(
                limit=40,
                force_existing=True,
                traditional=(lang == "zh-TW"),
            )
        except Exception as e:
            return {"success": False, "converted": 0, "message": f"转换标题失败: {e}"}

    def refresh_account_quota(self, account_id: str) -> dict:
        """刷新指定账号额度"""
        try:
            ok, quota, msg = self._account_mgr.refresh_single_account_quota(account_id)
            pool = self._account_mgr.get_accounts_summary()
            return {"success": ok, "message": msg, "quota": quota, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"刷新额度失败: {e}"}

    def refresh_all_quotas(self, interval_sec: float = 1.0) -> dict:
        """全量批量自动刷新所有账号额度 (支持分段间隔刷新，防止并发风控)"""
        try:
            ok, count, msg = self._account_mgr.refresh_all_quotas(interval_sec=interval_sec)
            pool = self._account_mgr.get_accounts_summary()
            return {"success": ok, "message": msg, "count": count, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"批量刷新失败: {e}"}

    def refresh_abnormal_quotas(self, interval_sec: float = 0.8) -> dict:
        """仅批量重检受限/失效/异常账号"""
        try:
            ok, recovered, total, msg = self._account_mgr.refresh_abnormal_quotas(interval_sec=interval_sec)
            pool = self._account_mgr.get_accounts_summary()
            return {"success": ok, "message": msg, "recovered": recovered, "total": total, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"重检异常账号失败: {e}"}

    def delete_account(self, account_id: str) -> dict:
        """移除账号"""
        try:
            ok, msg = self._account_mgr.delete_account(account_id)
            pool = self._account_mgr.get_accounts_summary()
            return {"success": ok, "message": msg, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"删除账号失败: {e}"}

    def start_oauth_login(self, open_browser: bool = False) -> dict:
        """启动 Google OAuth 网页授权监听并返回授权 URL (默认不自动打开浏览器，由用户自行复制打开)"""
        try:
            res = self._account_mgr.start_oauth_login(port=51121)
            auth_url = res.get("auth_url")
            if open_browser and auth_url:
                try:
                    webbrowser.open(auth_url)
                except Exception:
                    pass
            return res
        except Exception as e:
            return {"success": False, "message": f"启动授权失败: {e}"}

    def check_oauth_status(self) -> dict:
        """轮询检查 OAuth 回调状态"""
        try:
            return self._account_mgr.check_oauth_status()
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def submit_oauth_code(self, code_or_url: str, custom_name: str = "") -> dict:
        """手动提交网页授权重定向链接或授权码"""
        try:
            ok, info, msg = self._account_mgr.submit_oauth_code(code_or_url, custom_name=custom_name or None)
            pool = self._account_mgr.get_accounts_summary()
            acc_brief = None
            if isinstance(info, dict):
                q = info.get("quota") or {}
                acc_brief = {
                    "id": info.get("id", ""),
                    "email": info.get("email", ""),
                    "name": info.get("name", ""),
                    "tier": q.get("tier_display") or q.get("tier") or info.get("tier") or "",
                    "status": q.get("status") or info.get("status") or "HEALTHY",
                }
            return {"success": ok, "message": msg, "account": acc_brief, "data": pool}
        except Exception as e:
            return {"success": False, "message": f"提交授权失败: {e}"}

    def cancel_oauth_login(self) -> dict:
        """取消 OAuth 授权监听"""
        try:
            self._account_mgr.cancel_oauth_login()
            return {"success": True}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def test_proxy(self, a: str = "127.0.0.1", b=10808, c: str = "socks5") -> dict:
        """真实探测指定代理节点连通性并测试访问 Google (支持 IPv4/IPv6、自动清洗协议头、校验握手与双探测点)"""
        if str(a).lower() in ("http", "https", "socks5", "socks5h", "socks"):
            p_type = str(a).lower()
            host = str(b).strip()
            port = int(c)
        else:
            host = str(a).strip()
            port = int(b)
            p_type = str(c).lower()

        if "://" in host:
            try:
                u = urllib.parse.urlparse(host)
                if u.scheme:
                    p_type = u.scheme.lower()
                if u.hostname:
                    host = u.hostname
                if u.port:
                    port = int(u.port)
            except Exception:
                pass
        host = host.strip("[]/ ") or "127.0.0.1"
        if p_type == "socks":
            p_type = "socks5"

        import socket
        import time

        # 1. TCP 端口物理连通性（支持 IPv4 / IPv6 / 主机名）
        try:
            sock = socket.create_connection((host, port), timeout=2.5)
        except Exception as e:
            return {
                "success": False,
                "message": f"无法连接到代理目标端口 {host}:{port} ({e})。请确认代理工具 (如 Clash/v2rayN/NekoBox/Hiddify/Surge) 是否正在运行。"
            }

        # 2. 若配置为 SOCKS5，校验底层 SOCKS5 握手协议 (杜绝将 HTTP 端口误设为 SOCKS5)
        if p_type in ("socks5", "socks5h"):
            try:
                sock.settimeout(2.0)
                sock.sendall(b"\x05\x01\x00")
                reply = sock.recv(2)
                if len(reply) < 2 or reply[0] != 0x05 or reply[1] != 0x00:
                    sock.close()
                    return {
                        "success": False,
                        "message": f"端口 {host}:{port} 未响应 SOCKS5 握手协议 (可能为 HTTP/HTTPS 专有代理端口，请将代理类型切换为 HTTP 测试)。"
                    }
            except Exception as e:
                sock.close()
                return {
                    "success": False,
                    "message": f"SOCKS5 协议握手失败: {e}"
                }
        try:
            sock.close()
        except Exception:
            pass

        # 3. 真实通过代理访问 Google / GStatic 204 测试跨境网络连通性与节点质量
        scheme = "socks5h" if p_type in ("socks5", "socks5h") else "http"
        host_fmt = f"[{host}]" if (":" in host and not host.startswith("[")) else host
        proxy_addr = f"{scheme}://{host_fmt}:{port}"
        probe_urls = (
            "https://www.google.com/generate_204",
            "https://connectivitycheck.gstatic.com/generate_204",
        )
        start_t = time.time()
        google_err = None

        try:
            import requests
            for probe_url in probe_urls:
                try:
                    resp = requests.get(
                        probe_url,
                        proxies={"http": proxy_addr, "https": proxy_addr},
                        timeout=4.5,
                    )
                    latency_ms = int((time.time() - start_t) * 1000)
                    if resp.status_code in (200, 204):
                        return {
                            "success": True,
                            "message": f"代理连通成功！Google 延迟: {latency_ms}ms ({p_type.upper()} {host}:{port})",
                            "latency_ms": latency_ms,
                        }
                    google_err = f"状态码: {resp.status_code}"
                except Exception as e:
                    google_err = str(e)
        except Exception as e:
            google_err = str(e)

        # urllib 兜底测试（仅 HTTP/HTTPS）
        if p_type in ("http", "https"):
            for probe_url in probe_urls:
                try:
                    import urllib.request
                    u_addr = f"http://{host_fmt}:{port}"
                    opener = urllib.request.build_opener(
                        urllib.request.ProxyHandler({"http": u_addr, "https": u_addr})
                    )
                    resp = opener.open(probe_url, timeout=3.5)
                    latency_ms = int((time.time() - start_t) * 1000)
                    if resp.status in (200, 204):
                        return {
                            "success": True,
                            "message": f"代理连通成功！Google 延迟: {latency_ms}ms ({p_type.upper()} {host}:{port})",
                            "latency_ms": latency_ms,
                        }
                except Exception as e:
                    if not google_err:
                        google_err = str(e)

        return {
            "success": False,
            "message": f"本地代理端口已连通，但无法通过该代理访问 Google ({google_err or '连接超时'})，请检查代理节点是否有效。"
        }

    def detect_local_proxy(self) -> dict:
        """跨平台自动扫描并探测本机常用代理端口与系统代理 (兼容 Windows/macOS/Linux 及 Clash/v2rayN/NekoBox/Hiddify/Surge/v2rayA/Karing)"""
        candidates = []
        import urllib.request
        import socket

        def _add_cand(h: str, p: int, pt: str):
            item = (str(h).strip("[]/ ") or "127.0.0.1", int(p), str(pt).lower())
            if item[1] > 0 and item not in candidates:
                candidates.append(item)

        # 1. 优先提取系统代理 (Windows 注册表 / macOS 系统设置 / Linux gsettings) 与环境变量代理
        raw_env_urls = []
        try:
            sys_proxies = urllib.request.getproxies() or {}
            for proto in ("http", "https", "socks", "socks5", "all"):
                p_val = sys_proxies.get(proto, "")
                if p_val:
                    raw_env_urls.append((proto, p_val))
        except Exception:
            pass
        for env_k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
            v = os.environ.get(env_k, "").strip()
            if v:
                raw_env_urls.append((env_k.lower(), v))

        for proto_hint, p_val in raw_env_urls:
            try:
                parsed = urllib.parse.urlparse(p_val if "://" in p_val else f"http://{p_val}")
                h = parsed.hostname or "127.0.0.1"
                p = parsed.port
                if p:
                    sch = (parsed.scheme or "").lower()
                    if "socks" in sch or "socks" in proto_hint:
                        _add_cand(h, p, "socks5")
                        _add_cand(h, p, "http")
                    else:
                        _add_cand(h, p, "http")
                        _add_cand(h, p, "socks5")
            except Exception:
                pass

        # 2. 补充全平台主流代理客户端常见端口（混合端口优先 HTTP 兼容性最高，纯 SOCKS5 端口自动兜底）
        default_candidates = [
            ("127.0.0.1", 10808, "http"),    # v2rayN 6/7+ 混合端口
            ("127.0.0.1", 10808, "socks5"),  # v2rayN SOCKS5
            ("127.0.0.1", 7897, "http"),     # Clash Verge Rev / Mihomo 混合端口
            ("127.0.0.1", 7897, "socks5"),
            ("127.0.0.1", 7890, "http"),     # Clash / FlClash 混合端口
            ("127.0.0.1", 7890, "socks5"),
            ("127.0.0.1", 7891, "socks5"),   # Clash 独立 SOCKS5 端口
            ("127.0.0.1", 7898, "http"),     # FlClash / Mihomo 备用端口
            ("127.0.0.1", 10809, "http"),    # v2rayN 旧版 HTTP 端口
            ("127.0.0.1", 2080, "socks5"),   # NekoBox / NekoRay / Sing-box
            ("127.0.0.1", 2081, "http"),     # NekoBox HTTP
            ("127.0.0.1", 12334, "http"),    # Hiddify 混合端口
            ("127.0.0.1", 12334, "socks5"),
            ("127.0.0.1", 2334, "http"),     # Hiddify 备用端口
            ("127.0.0.1", 3067, "http"),     # Karing 混合端口
            ("127.0.0.1", 6152, "http"),     # Surge macOS HTTP
            ("127.0.0.1", 6153, "socks5"),   # Surge macOS SOCKS5
            ("127.0.0.1", 20171, "http"),    # v2rayA Linux HTTP
            ("127.0.0.1", 20170, "socks5"),  # v2rayA Linux SOCKS5
            ("127.0.0.1", 1087, "http"),     # ShadowsocksX-NG macOS HTTP
            ("127.0.0.1", 1086, "socks5"),   # ShadowsocksX-NG macOS SOCKS5
            ("127.0.0.1", 1080, "socks5"),   # 通用 SOCKS5
            ("127.0.0.1", 8118, "http"),     # Privoxy HTTP
        ]
        for h, p, pt in default_candidates:
            _add_cand(h, p, pt)

        # 快速 TCP 存活预筛选（避免对未监听端口重复做协议握手和超时等待）
        open_ports_cache = {}
        for host, port, p_type in candidates:
            hp = (host, port)
            if hp not in open_ports_cache:
                try:
                    s = socket.create_connection(hp, timeout=0.18)
                    s.close()
                    open_ports_cache[hp] = True
                except Exception:
                    open_ports_cache[hp] = False
            if not open_ports_cache[hp]:
                continue

            try:
                if p_type == "socks5":
                    sock = socket.create_connection(hp, timeout=0.4)
                    try:
                        sock.settimeout(0.4)
                        sock.sendall(b"\x05\x01\x00")
                        rep = sock.recv(2)
                        if len(rep) < 2 or rep[0] != 0x05 or rep[1] != 0x00:
                            continue
                    finally:
                        sock.close()

                test_res = self.test_proxy(host, port, p_type)
                if test_res.get("success"):
                    lat = test_res.get("latency_ms", 0)
                    return {
                        "detected": True,
                        "host": host,
                        "port": port,
                        "type": p_type,
                        "latency_ms": lat,
                        "message": f"成功探测到可用代理: {host}:{port} ({p_type.upper()}, 延迟 {lat}ms)"
                    }
            except Exception:
                continue

        return {"detected": False, "message": "未扫描到本机运行的可用代理服务 (请确认 Clash/v2rayN/NekoBox/Hiddify/Surge 等代理已开启)"}

    def export_accounts_data(self, format_type: str = "cockpit") -> dict:
        """导出账号池所有凭据为 JSON 格式 (支持 cockpit / cpa / full)"""
        try:
            data = self._account_mgr.export_accounts(format_type=format_type)
            json_str = json.dumps(data, ensure_ascii=False, indent=2)
            count = len(data) if isinstance(data, list) else len(data.get("accounts", []))
            if format_type == "cpa":
                fmt_desc = "CPA 兼容格式"
            elif format_type == "full":
                fmt_desc = "完整备份格式"
            else:
                fmt_desc = "Cockpit 兼容格式"
            resp = {
                "success": True,
                "json_str": json_str,
                "count": count,
                "format": format_type,
                "message": f"成功导出 {count} 个账号数据 ({fmt_desc})"
            }
            if format_type == "cpa":
                resp["files"] = self._account_mgr.build_cpa_export_files()
            return resp
        except Exception as e:
            return {"success": False, "message": f"导出账号失败: {e}", "json_str": ""}

    def open_config_dir(self) -> dict:
        """在系统文件资源管理器中打开 Orbit 配置与数据目录"""
        try:
            from core.config import get_canonical_config_file
            cfg_file = get_canonical_config_file()
            cfg_dir = cfg_file.parent
            cfg_dir.mkdir(parents=True, exist_ok=True)
            if platform.system().lower() == "windows":
                os.startfile(str(cfg_dir))
            elif platform.system().lower() == "darwin":
                subprocess.Popen(["open", str(cfg_dir)])
            else:
                subprocess.Popen(["xdg-open", str(cfg_dir)])
            return {"success": True, "message": f"已打开目录: {cfg_dir}"}
        except Exception as e:
            return {"success": False, "message": f"打开配置目录失败: {e}"}

    def trigger_auto_switch(self, force: bool = False) -> dict:
        """触发低额度/429 无感内存热切换至健康备用账号 (供前端自愈引擎与外部调用，零中断续跑任务)"""
        try:
            cfg = load_config()
            custom = cfg.get("customization", {})
            thresh = float(custom.get("low_quota_threshold_pct", 10))
            ok, acc, msg = self._account_mgr.auto_switch_on_low_quota(threshold_pct=thresh, force=bool(force))
            return {
                "success": True,
                "switched": bool(ok),
                "email": (acc.get("email") if isinstance(acc, dict) else "") if ok else "",
                "message": msg,
            }
        except Exception as e:
            return {"success": False, "switched": False, "email": "", "message": f"自动热切换异常: {e}"}

    def open_external(self, url: str) -> dict:
        """在系统默认浏览器中打开外部链接"""
        try:
            webbrowser.open(url)
            return {"success": True}
        except Exception as e:
            return {"success": False, "message": str(e)}

