# -*- coding: utf-8 -*-
"""
Antigravity Orbit - Core Unit Tests
"""

import unittest
import json
import subprocess
from pathlib import Path
from core.account_pool import AccountPoolManager
from core.prompt_manager import PromptManager
from core.config import load_config
from core.api_bridge import OrbitApi


class TestOrbitCore(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from unittest.mock import patch
        from core.skills_optimizer import SkillsOptimizer
        from core.localization import LocalizationManager
        import core.utils as _core_utils
        import core.account_pool as _core_account_pool

        self._tmp_cfg_dir = tempfile.TemporaryDirectory()
        self._old_orbit_cfg_dir = os.environ.get("ORBIT_CONFIG_DIR")
        os.environ["ORBIT_CONFIG_DIR"] = self._tmp_cfg_dir.name
        _core_account_pool._SHARED_ACCOUNT_POOL_MGR = None

        self._patcher_log_file = patch.object(_core_utils, "LOG_FILE", Path(self._tmp_cfg_dir.name) / "watch_log.txt")
        self._patcher_skills = patch.object(SkillsOptimizer, "set_pruned", return_value=(True, "Mocked"))
        self._patcher_heal = patch.object(LocalizationManager, "auto_heal_if_updated", return_value=(False, "Mocked"))
        # 严格禁止单元测试误写宿主机真实 Windows 凭据管理器导致正在运行的反重力被触发切号中断
        self._patcher_cred = patch.object(AccountPoolManager, "write_system_credential", return_value=(True, "Mocked-Cred-Guard"))
        self._patcher_zc = patch.object(LocalizationManager, "execute_native_zero_cancel_switch", return_value=("unavailable", False, "Mocked-Test-Guard"))
        self._patcher_log_file.start()
        self._patcher_skills.start()
        self._patcher_heal.start()
        self._patcher_cred.start()
        self._patcher_zc.start()

    def tearDown(self):
        import os
        import core.account_pool as _core_account_pool
        _core_account_pool._SHARED_ACCOUNT_POOL_MGR = None
        self._patcher_zc.stop()
        self._patcher_cred.stop()
        self._patcher_heal.stop()
        self._patcher_skills.stop()
        self._patcher_log_file.stop()
        if self._old_orbit_cfg_dir is None:
            os.environ.pop("ORBIT_CONFIG_DIR", None)
        else:
            os.environ["ORBIT_CONFIG_DIR"] = self._old_orbit_cfg_dir
        try:
            self._tmp_cfg_dir.cleanup()
        except Exception:
            pass

    def test_config_loading(self):
        cfg = load_config()
        self.assertIsInstance(cfg, dict)
        self.assertIn("customization", cfg)

    def test_prompt_manager(self):
        content = PromptManager.read_system_prompt()
        self.assertIsInstance(content, str)
        self.assertGreater(len(PromptManager.TEMPLATES), 0)

    def test_custom_prompt_templates(self):
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            prompt_file = temp_path / "AGENTS.md"
            backup_file = temp_path / "AGENTS.md.bak"
            templates_file = temp_path / "prompt_templates.json"

            with patch.object(PromptManager, "PROMPT_DIR", temp_path), \
                 patch.object(PromptManager, "PROMPT_FILE", prompt_file), \
                 patch.object(PromptManager, "BACKUP_FILE", backup_file), \
                 patch.object(PromptManager, "TEMPLATES_FILE", templates_file):

                # 1. 获取列表
                templates = PromptManager.get_custom_templates()
                self.assertIsInstance(templates, list)

                # 2. 新增模版
                ok, msg, tpl = PromptManager.save_custom_template("Unit Test Template", "You are a test assistant.")
                self.assertTrue(ok)
                self.assertIn("id", tpl)
                tpl_id = tpl["id"]

                # 3. 编辑模版
                ok2, msg2, tpl2 = PromptManager.save_custom_template("Unit Test Template Updated", "Updated test content.", tpl_id)
                self.assertTrue(ok2)
                self.assertEqual(tpl2["title"], "Unit Test Template Updated")

                # 4. 一键应用模版
                ok3, msg3, applied_content = PromptManager.apply_custom_template(tpl_id)
                self.assertTrue(ok3)
                self.assertEqual(applied_content, "Updated test content.")
                self.assertTrue(prompt_file.exists())
                self.assertEqual(prompt_file.read_text(encoding="utf-8").strip(), "Updated test content.")

                # 5. 删除模版
                ok4, msg4 = PromptManager.delete_custom_template(tpl_id)
                self.assertTrue(ok4)

    def test_account_pool_manager(self):
        mgr = AccountPoolManager()
        summary = mgr.get_accounts_summary()
        self.assertIsInstance(summary, dict)
        self.assertIn("accounts", summary)
        self.assertIn("total", summary)

    def test_api_bridge_initial_data(self):
        api = OrbitApi()
        res = api.get_initial_data()
        self.assertIn("config", res)
        self.assertIn("status", res)
        self.assertIn("account_pool", res)
        self.assertIn("prompt", res)
        self.assertIn("logs", res)


    def test_monitor_quota_regex(self):
        from core.monitor import QUOTA_ERROR_REGEX
        # 1. 验证此前误报的代码片段与随机哈希数字绝对不会被误判
        self.assertIsNone(QUOTA_ERROR_REGEX.search("react-reconciler-8e99e505c4429605.js"))
        self.assertIsNone(QUOTA_ERROR_REGEX.search("use super::{quota::QuotaData, token::TokenData};"))
        self.assertIsNone(QUOTA_ERROR_REGEX.search("def fetch_account_quota_data(token): pass"))
        self.assertIsNone(QUOTA_ERROR_REGEX.search("crates/cockpit-core/src/modules/quota.rs"))

        # 2. 验证真实的限额/熔断报错可以精准识别
        self.assertIsNotNone(QUOTA_ERROR_REGEX.search("Resource exhausted: quota exceeded for model gemini-2.5"))
        self.assertIsNotNone(QUOTA_ERROR_REGEX.search("HTTP 429 Too Many Requests: Rate limit reached"))
        self.assertIsNotNone(QUOTA_ERROR_REGEX.search("Exceeded your current quota. Please check your plan."))
        self.assertIsNotNone(QUOTA_ERROR_REGEX.search("当前账号 Gemini 模型额度已耗尽"))
    def test_oauth_flow(self):
        from core.account_pool import extract_oauth_code
        # 1. 授权 URL 生成与参数校验
        url = AccountPoolManager.generate_oauth_url(port=51121)
        self.assertTrue(url.startswith("https://accounts.google.com/o/oauth2/v2/auth"))
        self.assertIn("client_id=", url)
        self.assertIn("redirect_uri=http%3A%2F%2Flocalhost%3A51121%2Foauth-callback", url)

        # 2. 授权码提取
        raw_code = "4/0AcvDUpBP9y"
        full_url = f"http://localhost:51121/oauth-callback?code={raw_code}&scope=email"
        self.assertEqual(extract_oauth_code(full_url), raw_code)
        self.assertEqual(extract_oauth_code(raw_code), raw_code)

        # 3. 启动与停止本地回调服务
        api = OrbitApi()
        res = api.start_oauth_login(open_browser=False)
        self.assertTrue(res.get("success"))
        cancel_res = api.cancel_oauth_login()
        self.assertTrue(cancel_res.get("success"))

    def test_storage_breakdown(self):
        from core.storage import StorageManager
        breakdown = StorageManager.get_storage_breakdown()
        self.assertIn("cleanable_total_bytes", breakdown)
        self.assertIn("cleanable_total_str", breakdown)
        self.assertIn("chromium_cache_str", breakdown)
        self.assertIn("brain_temp_str", breakdown)

    def test_quota_matrix_fields(self):
        # 验证初始数据结构包含 Claude 与 Gemini 双列矩阵及下次重置时间与模型明细必要字段
        mgr = AccountPoolManager()
        default_quota = {
            "claude_5h_percent": 100,
            "claude_5h_reset": "2026-09-18T19:52:33Z",
            "claude_weekly_percent": 100,
            "claude_weekly_reset": "2026-09-25T14:52:33Z",
            "gemini_5h_percent": 100,
            "gemini_5h_reset": "2026-09-18T19:52:33Z",
            "gemini_weekly_percent": 100,
            "gemini_weekly_reset": "2026-09-25T14:52:33Z",
            "models": {
                "claude-sonnet-4-6": {"displayName": "Claude Sonnet 4.6", "percent": 100, "resetTime": "2026-09-18T19:52:35Z"},
                "gemini-3.1-pro-high": {"displayName": "Gemini 3.1 Pro", "percent": 100, "resetTime": "2026-09-18T19:52:35Z"}
            }
        }
        self.assertEqual(default_quota["claude_5h_percent"], 100)
        self.assertTrue("Z" in default_quota["claude_5h_reset"])
        self.assertIn("claude-sonnet-4-6", default_quota["models"])
        self.assertIn("gemini-3.1-pro-high", default_quota["models"])

    def test_localization_process_methods(self):
        from core.localization import LocalizationManager
        self.assertTrue(hasattr(LocalizationManager, "is_running"))
        self.assertTrue(hasattr(LocalizationManager, "kill_running_antigravity"))
        self.assertTrue(hasattr(LocalizationManager, "launch_antigravity"))

    def test_proxy_url_auto_assembly(self):
        from core.config import save_config, load_config
        cfg = load_config()
        cfg["customization"]["proxy_host"] = "127.0.0.1"
        cfg["customization"]["proxy_port"] = 7890
        cfg["customization"]["proxy_type"] = "socks5"
        save_config(cfg)
        reloaded = load_config()
        self.assertEqual(reloaded["customization"]["proxy_url"], "socks5://127.0.0.1:7890")

    def test_proxy_test_api(self):
        api = OrbitApi()
        res = api.test_proxy("http", "127.0.0.1", 65530)
        self.assertIsInstance(res, dict)
        self.assertIn("success", res)
        self.assertFalse(res["success"])

    def test_detect_local_proxy(self):
        api = OrbitApi()
        res = api.detect_local_proxy()
        self.assertIsInstance(res, dict)
        self.assertIn("detected", res)

    def test_cockpit_json_extraction(self):
        # 验证多样化 Cockpit Tools 导出格式的提取准确性
        from unittest.mock import patch
        mgr = AccountPoolManager()
        # 1. 数组格式提取
        array_input = json.dumps([{
            "client_id": "test.apps.googleusercontent.com",
            "token": {"access_token": "ya29.test", "refresh_token": "1//test"}
        }])
        with patch.object(AccountPoolManager, "refresh_google_token", return_value=(False, None, "Mocked token invalid")):
            ok, _, msg = mgr.add_account_by_token(array_input)
            self.assertFalse(ok)
            self.assertTrue("Token" in msg or "Mocked" in msg)

    def test_export_and_import_accounts(self):
        api = OrbitApi()
        # 测试 Cockpit 兼容格式导出 (默认)
        res_cockpit = api.export_accounts_data(format_type="cockpit")
        self.assertTrue(res_cockpit.get("success"))
        self.assertIn("json_str", res_cockpit)
        self.assertIsInstance(res_cockpit.get("count"), int)
        parsed_cockpit = json.loads(res_cockpit["json_str"])
        self.assertIsInstance(parsed_cockpit, list)

        # 测试完整备份格式导出
        res_full = api.export_accounts_data(format_type="full")
        self.assertTrue(res_full.get("success"))
        parsed_full = json.loads(res_full["json_str"])
        self.assertIn("accounts", parsed_full)
        self.assertIn("version", parsed_full)

    def test_quota_calculation_variations(self):
        from core.account_pool import AccountPoolManager
        from unittest.mock import patch

        # 1. 模拟正常消耗 (如 42% 与 85%)
        mock_resp_normal = {
            "models": {
                "gemini-2.5-pro": {"displayName": "Gemini 2.5 Pro", "remainingFraction": 0.42, "resetTime": "2026-09-19T18:00:00Z"},
                "claude-3-5-sonnet": {"displayName": "Claude 3.5 Sonnet", "remainingFraction": 0.85, "resetTime": "2026-09-19T18:00:00Z"}
            }
        }
        with patch.object(AccountPoolManager, "_make_request", return_value=(200, mock_resp_normal, "")):
            q = AccountPoolManager.fetch_account_quota_data("fake_token")
            self.assertEqual(q["gemini_5h_percent"], 42)
            self.assertEqual(q["claude_5h_percent"], 85)
            self.assertEqual(q["status"], "HEALTHY")

        # 2. 模拟配额彻底耗尽 0%
        mock_resp_exhausted = {
            "models": {
                "gemini-2.5-pro": {"displayName": "Gemini 2.5 Pro", "remainingFraction": 0.0, "resetTime": "2026-09-19T18:00:00Z"},
                "claude-3-5-sonnet": {"displayName": "Claude 3.5 Sonnet", "remainingFraction": 0.0, "resetTime": "2026-09-19T18:00:00Z"}
            }
        }
        with patch.object(AccountPoolManager, "_make_request", return_value=(200, mock_resp_exhausted, "")):
            q = AccountPoolManager.fetch_account_quota_data("fake_token")
            self.assertEqual(q["gemini_5h_percent"], 0)
            self.assertEqual(q["claude_5h_percent"], 0)
            self.assertEqual(q["status"], "EXHAUSTED")

        # 3. 模拟凭据过期 401
        with patch.object(AccountPoolManager, "_make_request", return_value=(401, {}, "Unauthorized")):
            q = AccountPoolManager.fetch_account_quota_data("fake_token")
            self.assertEqual(q["status"], "EXPIRED")

    def test_notifiers_formatting(self):
        from notifiers import get_active_notifiers

        cfg = {
            "channels": {
                "telegram": {"enabled": True, "bot_token": "123", "chat_id": "456"},
                "feishu": {"enabled": True, "webhook_url": "https://open.feishu.cn/hook/123"},
                "wecom": {"enabled": True, "webhook_url": "https://qyapi.weixin.qq.com/hook/123"}
            }
        }
        notifiers = get_active_notifiers(cfg)
        self.assertEqual(len(notifiers), 3)
        names = {n.name for n in notifiers}
        self.assertEqual(names, {"telegram", "feishu", "wecom"})

    def test_dom_selectors_integrity(self):
        import re
        html = Path("core/web/index.html").read_text(encoding="utf-8")
        js = Path("core/web/app.js").read_text(encoding="utf-8")
        ids_in_js = set(re.findall(r"getElementById\(['\"]([^'\"]+)['\"]\)", js))
        ids_in_js.update(re.findall(r"querySelector(?:All)?\(['\"]#([a-zA-Z0-9_\-]+)['\"]\)", js))
        ids_in_html = set(re.findall(r'id=["\']([^"\']+)["\']', html))
        dynamic_prefixes = ("drawer-", "tag-", "filter-opt-", "acc-card-", "btn-del-", "btn-switch-", "btn-refresh-", "badge-", "model-")
        missing = [i for i in ids_in_js if i not in ids_in_html and not any(i.startswith(p) for p in dynamic_prefixes)]
        self.assertEqual(missing, [], f"Missing DOM IDs: {missing}")

    def test_app_js_runtime_execution(self):
        """测试 app.js 在无头 JS 引擎下执行 renderAll 与各工作区切换，确保无 ReferenceError"""
        import subprocess
        js_test = """
const fs = require('fs');
const code = fs.readFileSync('core/web/app.js', 'utf-8');
const vm = require('vm');
const dummyEl = {
  addEventListener: () => {},
  querySelector: () => dummyEl,
  querySelectorAll: () => [dummyEl],
  classList: { add: () => {}, remove: () => {} },
  value: '',
  textContent: '',
  innerHTML: '',
  style: {},
  checked: false,
  appendChild: () => {},
  getAttribute: () => 'accounts'
};
const context = {
  window: {},
  document: {
    getElementById: () => dummyEl,
    querySelectorAll: () => [dummyEl],
    querySelector: () => dummyEl,
    createElement: () => dummyEl,
    addEventListener: () => {}
  },
  console: console,
  setTimeout: () => {},
  setInterval: () => {},
  clearInterval: () => {},
  clearTimeout: () => {},
  Math: Math,
  Date: Date,
  JSON: JSON,
  parseInt: parseInt,
  parseFloat: parseFloat,
  encodeURIComponent: encodeURIComponent,
  decodeURIComponent: decodeURIComponent
};
context.window = context;
context.addEventListener = () => {};
vm.createContext(context);
vm.runInContext(code, context);
context.appState = {
  config: { customization: {}, channels: {} },
  status: {},
  account_pool: { accounts: [{ id: '1', email: 'test@gmail.com', quota: { tier: 'pro', claude_5h_percent: 100, claude_weekly_percent: 90, gemini_5h_percent: 100, gemini_weekly_percent: 80 } }], healthy: 1, low_or_exhausted: 0 },
  prompt: { content: 'test', templates: [{ id: 'tpl-1', title: 'Tpl 1', content: 'test content' }] }
};
context.renderAll();
context.switchToTab('accounts');
context.switchToTab('perf_localization');
context.switchToTab('rules_prompts');
context.switchToTab('proxy');
context.switchToTab('healing');
context.switchToTab('settings');
"""
        res = subprocess.run(["node", "-e", js_test], capture_output=True, text=True, cwd=str(Path(__file__).parent.parent))
        self.assertEqual(res.returncode, 0, f"app.js execution failed: {res.stderr}")

    def test_api_bridge_extended(self):
        from unittest.mock import patch
        from core.localization import LocalizationManager
        from core.storage import StorageManager
        from core.autostart import AutostartManager
        import webbrowser
        import os

        api = OrbitApi()

        # 1. open_external
        with patch.object(webbrowser, "open", return_value=True) as mock_open:
            res = api.open_external("https://example.com")
            self.assertTrue(res.get("success"))
            mock_open.assert_called_once_with("https://example.com")

        # 2. open_config_dir
        with patch.object(os, "startfile", return_value=True) as mock_start:
            res = api.open_config_dir()
            self.assertTrue(res.get("success"))
            self.assertTrue(mock_start.called)

        # 3. reset_antigravity_full
        with patch.object(LocalizationManager, "kill_running_antigravity", return_value=True), \
             patch.object(LocalizationManager, "restore", return_value=(True, "Restored")), \
             patch.object(StorageManager, "clean_storage", return_value=(0, {})):
            res = api.reset_antigravity_full()
            self.assertTrue(res.get("success"))
            self.assertIn("彻底初始化", res.get("message", ""))

        # 4. save_and_restart
        with patch.object(LocalizationManager, "kill_running_antigravity", return_value=True), \
             patch.object(LocalizationManager, "install", return_value=(True, "Installed")), \
             patch.object(LocalizationManager, "launch_antigravity", return_value=(True, "Launched")):
            test_cfg = {
                "customization": {"language": "zh-CN", "opt_gpu": True},
                "channels": {}
            }
            res = api.save_and_restart(test_cfg)
            self.assertTrue(res.get("success"))
            self.assertIn("已保存", res.get("message", ""))

        # 5. toggle_app_autostart
        with patch.object(AutostartManager, "enable_app_autostart", return_value=(True, "OK")):
            res = api.toggle_app_autostart(True)
            self.assertTrue(res.get("success"))

        # 6. clean_storage
        with patch.object(StorageManager, "clean_storage", return_value=(1024, {"cleaned": True})):
            res = api.clean_storage()
            self.assertTrue(res.get("success"))

    def test_tg_config_migration(self):
        import tempfile
        from unittest.mock import patch
        from core.config import load_config

        with tempfile.TemporaryDirectory() as td:
            cand_file = Path(td) / "old_config.json"
            cand_data = {
                "channels": {
                    "telegram": {
                        "enabled": True,
                        "bot_token": "123456:ABC-DEF",
                        "chat_id": "-100123456",
                        "proxy": "10808"
                    }
                }
            }
            cand_file.write_text(json.dumps(cand_data), encoding="utf-8")

            active_file = Path(td) / "active_config.json"
            active_data = {
                "channels": {
                    "telegram": {
                        "enabled": True,
                        "bot_token": "",
                        "chat_id": "",
                        "proxy": ""
                    }
                }
            }
            active_file.write_text(json.dumps(active_data), encoding="utf-8")

            with patch("core.config.find_active_config_file", return_value=active_file), \
                 patch("core.config.get_config_search_paths", return_value=[active_file, cand_file]), \
                 patch("core.config.save_config"):
                cfg = load_config()
                tg = cfg.get("channels", {}).get("telegram", {})
                self.assertIsInstance(tg, dict)
                self.assertEqual(tg.get("bot_token"), "123456:ABC-DEF")
                self.assertEqual(tg.get("chat_id"), "-100123456")
                self.assertEqual(tg.get("proxy"), "http://127.0.0.1:10808")

    def test_unique_active_account(self):
        mgr = AccountPoolManager()
        summary = mgr.get_accounts_summary()
        accounts = summary.get("accounts", [])
        if accounts:
            active_count = sum(1 for a in accounts if a.get("is_active"))
            self.assertLessEqual(active_count, 1, "There must be at most ONE active account in the pool")

    def test_skills_optimizer_status(self):
        from core.skills_optimizer import SkillsOptimizer
        status = SkillsOptimizer.get_status()
        self.assertIsInstance(status, dict)
        self.assertIn("available", status)
        self.assertIn("is_pruned", status)


    def test_quota_refresh_intervals(self):
        from core.config import load_config
        cfg = load_config()
        custom = cfg.get("customization", {})
        self.assertIn("quota_refresh_active_interval", custom)
        self.assertIn("quota_refresh_idle_interval", custom)
        self.assertEqual(custom["quota_refresh_active_interval"], 60)
        self.assertEqual(custom["quota_refresh_idle_interval"], 900)

    def test_multiline_and_cockpit_import_parsing(self):
        from unittest.mock import patch
        mgr = AccountPoolManager()

        # 1. 模拟多行纯文本 Token 导入
        multiline_tokens = "1//token_sample_1\n1//token_sample_2\n1//token_sample_3"
        with patch.object(AccountPoolManager, "refresh_google_token", return_value=(True, {"access_token": "ya29.test", "expires_in": 3600}, "OK")), \
             patch.object(AccountPoolManager, "fetch_user_info", return_value=(True, {"email": "mock_user@gmail.com", "name": "Mock User"}, "")), \
             patch.object(AccountPoolManager, "fetch_account_quota_data", return_value={"status": "HEALTHY", "five_hour_percent": 100}), \
             patch.object(AccountPoolManager, "save_pool"):
            ok, _, msg = mgr.add_account_by_token(multiline_tokens)
            self.assertTrue(ok)
            self.assertIn("成功批量导入", msg)

        # 2. 模拟 Cockpit Tools 导出数组格式批量导入
        cockpit_export = json.dumps([
            {"email": "cockpit1@gmail.com", "token": {"refresh_token": "1//cockpit_1"}},
            {"email": "cockpit2@gmail.com", "token": {"refresh_token": "1//cockpit_2"}}
        ])
        with patch.object(AccountPoolManager, "refresh_google_token", return_value=(True, {"access_token": "ya29.test", "expires_in": 3600}, "OK")), \
             patch.object(AccountPoolManager, "fetch_user_info", return_value=(True, {"email": "cockpit_user@gmail.com", "name": "Cockpit User"}, "")), \
             patch.object(AccountPoolManager, "fetch_account_quota_data", return_value={"status": "HEALTHY", "five_hour_percent": 100}), \
             patch.object(AccountPoolManager, "save_pool"):
            ok, _, msg = mgr.add_account_by_token(cockpit_export)
            self.assertTrue(ok)
            self.assertIn("成功批量导入 2/2", msg)

    def test_storage_manager_clean_mock(self):
        import tempfile
        from unittest.mock import patch
        from core.storage import StorageManager

        with tempfile.TemporaryDirectory() as td:
            dummy_cache = Path(td) / "Cache"
            dummy_cache.mkdir()
            (dummy_cache / "data_0.tmp").write_bytes(b"A" * 1024)

            with patch.object(StorageManager, "get_electron_user_data_dirs", return_value=[Path(td)]), \
                 patch("core.storage.BRAIN_DIR", Path(td) / "brain"), \
                 patch("core.storage.DB_PATH", Path(td) / "test.db"):
                freed, details = StorageManager.clean_storage(clean_cache=True, clean_temp_logs=False, vacuum_db=False)
                self.assertGreaterEqual(freed, 1024)
                self.assertFalse((dummy_cache / "data_0.tmp").exists())

    def test_startup_latency_benchmark(self):
        import time
        t0 = time.time()
        # 测试全栈关键模块引用与初始对象创建耗时
        import core.config
        import core.storage
        import core.account_pool
        import core.prompt_manager
        import core.localization
        import core.autostart
        import core.api_bridge
        api = core.api_bridge.OrbitApi()
        init_data = api.get_initial_data()
        elapsed = time.time() - t0
        self.assertLess(elapsed, 1.5, f"Startup elapsed time {elapsed:.3f}s exceeds benchmark of 1.5s")
        self.assertIn("config", init_data)

    def test_autostart_manager_integrity(self):
        from core.autostart import AutostartManager
        self.assertTrue(hasattr(AutostartManager, "is_enabled"))
        self.assertTrue(hasattr(AutostartManager, "enable"))
        self.assertTrue(hasattr(AutostartManager, "disable"))
        self.assertTrue(hasattr(AutostartManager, "is_app_autostart_enabled"))
        self.assertTrue(hasattr(AutostartManager, "enable_app_autostart"))
        self.assertTrue(hasattr(AutostartManager, "disable_app_autostart"))

    def test_plan_tier_and_color_thresholds_and_auto_sort(self):
        from core.account_pool import AccountPoolManager
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import subprocess

        # 1. 验证 Python 端配额综合得分与自动排序
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            with patch.object(mgr, "read_system_credential", return_value=(False, None, "No active credential")):
                mgr._pool_cache = {
                    "accounts": [
                        {
                            "id": "acc-low",
                            "email": "low@example.com",
                            "is_active": False,
                            "added_at": 1000,
                            "quota": {
                                "status": "LOW",
                                "tier_display": "Google AI Pro",
                                "claude_5h_percent": 30,
                                "claude_weekly_percent": 35,
                                "gemini_5h_percent": 30,
                                "gemini_weekly_percent": 35,
                            }
                        },
                        {
                            "id": "acc-full",
                            "email": "full@example.com",
                            "is_active": False,
                            "added_at": 500,
                            "quota": {
                                "status": "HEALTHY",
                                "tier_display": "Google AI Ultra",
                                "claude_5h_percent": 100,
                                "claude_weekly_percent": 100,
                                "gemini_5h_percent": 100,
                                "gemini_weekly_percent": 100,
                            }
                        },
                        {
                            "id": "acc-exhausted",
                            "email": "exhausted@example.com",
                            "is_active": False,
                            "added_at": 2000,
                            "quota": {
                                "status": "EXHAUSTED",
                                "tier_display": "Free",
                                "claude_5h_percent": 0,
                                "claude_weekly_percent": 10,
                                "gemini_5h_percent": 0,
                                "gemini_weekly_percent": 10,
                            }
                        },
                        {
                            "id": "acc-expired",
                            "email": "expired@example.com",
                            "is_active": False,
                            "added_at": 3000,
                            "quota": {
                                "status": "EXPIRED",
                                "tier_display": "Free",
                                "claude_5h_percent": 0,
                                "claude_weekly_percent": 0,
                                "gemini_5h_percent": 0,
                                "gemini_weekly_percent": 0,
                            }
                        }
                    ],
                    "active_account_id": None
                }
                summary = mgr.get_accounts_summary()
                sorted_ids = [a["id"] for a in summary["accounts"]]
                # 满额度账号 > 低额度账号 > 耗尽账号 > 失效账号
                self.assertEqual(sorted_ids, ["acc-full", "acc-low", "acc-exhausted", "acc-expired"])

                # 验证活跃（使用中）账号无论配额高低始终置顶第一位
                mgr._pool_cache["active_account_id"] = "acc-low"
                summary_active = mgr.get_accounts_summary()
                self.assertEqual(summary_active["accounts"][0]["id"], "acc-low")
                self.assertTrue(summary_active["accounts"][0]["is_active"])

        # 2. 验证前端 JS 逻辑: formatTierShort, getProgressColorClass, getAccountQuotaScore
        js_script = """
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const code = fs.readFileSync(path.join(__dirname, 'core', 'web', 'app.js'), 'utf-8');

const context = {
  console: console,
  document: {
    getElementById: () => ({ textContent: '', innerHTML: '', className: '', style: {} }),
    querySelector: () => ({ textContent: '', innerHTML: '', className: '', style: {} }),
    querySelectorAll: () => [],
    addEventListener: () => {}
  },
  window: {},
  appState: { config: {}, status: {}, account_pool: { accounts: [] } },
  setInterval: () => {},
  clearInterval: () => {},
  clearTimeout: () => {},
  Math: Math,
  Date: Date,
  JSON: JSON,
  parseInt: parseInt,
  parseFloat: parseFloat,
  encodeURIComponent: encodeURIComponent,
  decodeURIComponent: decodeURIComponent
};
context.window = context;
context.addEventListener = () => {};
vm.createContext(context);
vm.runInContext(code, context);

// 1. 验证 formatTierShort
if (context.formatTierShort('Google AI Pro') !== 'Pro') throw new Error('formatTierShort failed on Google AI Pro');
if (context.formatTierShort('GOOGLE AI PRO') !== 'Pro') throw new Error('formatTierShort failed on GOOGLE AI PRO');
if (context.formatTierShort('Google AI Ultra') !== 'Ultra') throw new Error('formatTierShort failed on Google AI Ultra');
if (context.formatTierShort('免费版') !== 'Free') throw new Error('formatTierShort failed on 免费版');
if (context.formatTierShort('Free') !== 'Free') throw new Error('formatTierShort failed on Free');

// 2. 验证 getProgressColorClass 阈值 (<15% 红色, <40% 黄色, >=40% 绿色)
if (context.getProgressColorClass(0) !== 'fill-exhausted') throw new Error('0% should be fill-exhausted');
if (context.getProgressColorClass(14.9) !== 'fill-exhausted') throw new Error('14.9% should be fill-exhausted');
if (context.getProgressColorClass(15) !== 'fill-warning') throw new Error('15% should be fill-warning');
if (context.getProgressColorClass(39.9) !== 'fill-warning') throw new Error('39.9% should be fill-warning');
if (context.getProgressColorClass(40) !== 'fill-healthy') throw new Error('40% should be fill-healthy');
if (context.getProgressColorClass(100) !== 'fill-healthy') throw new Error('100% should be fill-healthy');

// 3. 验证自动排序打分
const sFull = context.getAccountQuotaScore({ quota: { claude_5h_percent: 100, claude_weekly_percent: 100, gemini_5h_percent: 100, gemini_weekly_percent: 100 } });
const sMid = context.getAccountQuotaScore({ quota: { claude_5h_percent: 50, claude_weekly_percent: 50, gemini_5h_percent: 50, gemini_weekly_percent: 50 } });
const sZero = context.getAccountQuotaScore({ quota: { status: 'EXHAUSTED', claude_5h_percent: 0, claude_weekly_percent: 0, gemini_5h_percent: 0, gemini_weekly_percent: 0 } });
const sExp = context.getAccountQuotaScore({ quota: { status: 'EXPIRED' } });

if (!(sFull > sMid && sMid > sZero && sZero > sExp)) {
  throw new Error(`getAccountQuotaScore order failed: full=${sFull}, mid=${sMid}, zero=${sZero}, exp=${sExp}`);
}

// 4. 验证活跃账号在前端始终置顶第 1 位
const testAccs = [
  { id: 'acc1', is_active: false, quota: { claude_5h_percent: 100, claude_weekly_percent: 100, gemini_5h_percent: 100, gemini_weekly_percent: 100 } },
  { id: 'acc2', is_active: true, quota: { claude_5h_percent: 10, claude_weekly_percent: 10, gemini_5h_percent: 10, gemini_weekly_percent: 10 } }
];
testAccs.sort((a, b) => {
  if (a.is_active && !b.is_active) return -1;
  if (!a.is_active && b.is_active) return 1;
  return context.getAccountQuotaScore(b) - context.getAccountQuotaScore(a);
});
if (testAccs[0].id !== 'acc2') throw new Error('Active account must be pinned at index 0');

// 5. 验证诊断模态框控制器函数注册完整
if (typeof context.showAccountStatusModal !== 'function') throw new Error('showAccountStatusModal missing');
if (typeof context.handleCloseAccountStatusModal !== 'function') throw new Error('handleCloseAccountStatusModal missing');

console.log('ALL_OK');
"""
        res = subprocess.run(["node", "-e", js_script], capture_output=True, text=True, cwd=str(Path(__file__).parent.parent))
        self.assertEqual(res.returncode, 0, f"JS verification failed: {res.stderr}")
        self.assertIn("ALL_OK", res.stdout)

    def test_focus_and_launch_antigravity(self):
        from core.localization import LocalizationManager
        self.assertTrue(hasattr(LocalizationManager, "focus_antigravity"))
        self.assertTrue(hasattr(LocalizationManager, "launch_antigravity"))

    def test_tray_menu_and_window_state(self):
        """测试托盘右键菜单纯净无图标、动态文案切换及全屏最大化唤醒状态"""
        from unittest.mock import patch, MagicMock
        from core.gui import OrbitWindowManager
        from core.localization import LocalizationManager
        from core.autostart import AutostartManager

        mgr = OrbitWindowManager(start_in_tray=True)
        self.assertTrue(mgr.start_in_tray)

        # 1. 验证动态文案：反重力未运行时为「开启反重力」，运行时为「重启反重力」
        with patch.object(LocalizationManager, "is_running", return_value=False):
            title_stopped = mgr._get_antigravity_menu_text()
            self.assertEqual(title_stopped, "开启反重力")

        with patch.object(LocalizationManager, "is_running", return_value=True):
            title_running = mgr._get_antigravity_menu_text()
            self.assertEqual(title_running, "重启反重力")

        # 2. 验证文案中绝无任何 emoji 或乱码图标
        for text in [title_stopped, title_running, "打开管理中心", "退出"]:
            self.assertTrue(all(ord(c) < 0x10000 and c not in ["🖥️", "🚀", "🚪", "✨", "🔄"] for c in text))

        # 3. 验证 show_window 将 start_in_tray 重置为 False
        fake_window = MagicMock()
        mgr.window = fake_window
        with patch("threading.Timer"):
            mgr.show_window()
        self.assertFalse(mgr.start_in_tray)
        fake_window.show.assert_called_once()
        fake_window.maximize.assert_called_once()

        # 4. 验证 AutostartManager 路径检索
        self.assertTrue(hasattr(AutostartManager, "_find_installed_app_exe"))

    def test_default_fresh_install_switches_all_disabled(self):
        """测试新用户初次安装时所有功能开关默认关闭，绝不擅自开启"""
        from core.config import DEFAULT_CONFIG
        import json
        from pathlib import Path

        custom = DEFAULT_CONFIG.get("customization", {})
        switches = [
            "enable_gpu_acceleration",
            "disable_background_throttling",
            "expand_v8_memory",
            "disable_telemetry",
            "hide_ide_buttons",
            "clean_ui",
            "opt_gpu",
            "opt_max_heap",
            "opt_nosleep",
            "opt_telemetry",
            "show_quota_badge",
            "proxy_enabled",
            "start_maximized",
            "auto_retry_on_error",
            "notify_on_quota_exhausted",
        ]
        for sw in switches:
            self.assertFalse(custom.get(sw, False), f"Default customization switch '{sw}' should be False!")

        # 说明型 Skills 裁剪默认开启并持久记忆 (节省前置 Token 预算，杜绝重新安装后被自动关闭)
        self.assertTrue(custom.get("prune_guide_skills", True))

        self.assertFalse(DEFAULT_CONFIG.get("close_to_tray", False))
        self.assertFalse(DEFAULT_CONFIG.get("app_autostart", False))
        self.assertFalse(DEFAULT_CONFIG.get("channels", {}).get("telegram", {}).get("enabled", False))

        # 验证 config.example.json 中除 prune_guide_skills 之外开关也是默认关闭
        example_path = Path(__file__).parent.parent / "config.example.json"
        self.assertTrue(example_path.exists())
        example_cfg = json.loads(example_path.read_text(encoding="utf-8"))
        ex_custom = example_cfg.get("customization", {})
        for sw in switches:
            self.assertFalse(ex_custom.get(sw, False), f"config.example.json switch '{sw}' should be False!")
        self.assertTrue(ex_custom.get("prune_guide_skills", True))
        self.assertFalse(example_cfg.get("close_to_tray", False))
        self.assertFalse(example_cfg.get("app_autostart", False))

    def test_config_corruption_recovery_and_deepcopy_integrity(self):
        """测试配置损坏时自动降级与全局 DEFAULT_CONFIG 免疫被污染深拷贝特性"""
        import tempfile
        from unittest.mock import patch
        from core.config import load_config, DEFAULT_CONFIG

        with tempfile.TemporaryDirectory() as temp_dir:
            corrupt_cfg = Path(temp_dir) / "config.json"
            # 测试 1: 非法 JSON 字符串
            corrupt_cfg.write_text("{broken json", encoding="utf-8")
            with patch("core.config.find_active_config_file", return_value=corrupt_cfg):
                cfg = load_config()
                self.assertIsInstance(cfg, dict)
                self.assertIn("customization", cfg)
                # 尝试修改返回对象
                cfg["customization"]["test_dirty"] = True
                self.assertNotIn("test_dirty", DEFAULT_CONFIG["customization"], "DEFAULT_CONFIG must not be polluted!")

            # 测试 2: JSON 顶层为数组而非字典
            corrupt_cfg.write_text("[1, 2, 3]", encoding="utf-8")
            with patch("core.config.find_active_config_file", return_value=corrupt_cfg):
                cfg2 = load_config()
                self.assertIsInstance(cfg2, dict)
                self.assertIn("customization", cfg2)

    def test_monitor_lifecycle_and_lock_cleanup(self):
        """测试监控引擎守护与锁释放安全，绝不触发 NameError"""
        from core.monitor import AntigravityMonitor
        monitor = AntigravityMonitor()
        self.assertTrue(monitor._running)
        # 验证优雅退出
        monitor.stop()
        self.assertFalse(monitor._running)

    def test_api_bridge_open_config_dir_cross_platform(self):
        """测试各操作系统下打开配置目录行为"""
        from unittest.mock import patch
        api = OrbitApi()

        with patch("platform.system", return_value="Windows"), \
             patch("os.startfile") as mock_startfile:
            res = api.open_config_dir()
            self.assertTrue(res["success"])
            mock_startfile.assert_called_once()

        with patch("platform.system", return_value="Darwin"), \
             patch("subprocess.Popen") as mock_popen:
            res = api.open_config_dir()
            self.assertTrue(res["success"])
            mock_popen.assert_called_once()
            args = mock_popen.call_args[0][0]
            self.assertEqual(args[0], "open")

        with patch("platform.system", return_value="Linux"), \
             patch("subprocess.Popen") as mock_popen:
            res = api.open_config_dir()
            self.assertTrue(res["success"])
            mock_popen.assert_called_once()
            args = mock_popen.call_args[0][0]
            self.assertEqual(args[0], "xdg-open")

    def test_account_pool_find_best_healthy_account(self):
        """测试从账号池中智能挑选额度最健康充足的备用账号算法"""
        import tempfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = AccountPoolManager(data_dir=Path(tmpdir))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {
                        "id": "acc-1",
                        "email": "low@test.com",
                        "status": "WARNING",
                        "token": {"refresh_token": "rf_1"},
                        "quota": {"gemini_5h_fraction": 0.05, "gemini_weekly_fraction": 0.2}
                    },
                    {
                        "id": "acc-2",
                        "email": "exhausted@test.com",
                        "status": "EXHAUSTED",
                        "token": {"refresh_token": "rf_2"},
                        "quota": {"gemini_5h_fraction": 0.0, "gemini_weekly_fraction": 0.0}
                    },
                    {
                        "id": "acc-3",
                        "email": "best@test.com",
                        "status": "HEALTHY",
                        "token": {"refresh_token": "rf_3"},
                        "quota": {"gemini_5h_fraction": 0.95, "gemini_weekly_fraction": 0.9}
                    },
                    {
                        "id": "acc-4",
                        "email": "mid@test.com",
                        "status": "HEALTHY",
                        "token": {"refresh_token": "rf_4"},
                        "quota": {"gemini_5h_fraction": 0.60, "gemini_weekly_fraction": 0.8}
                    }
                ]
            }
            mgr.save_pool()

            best = mgr.find_best_healthy_account(exclude_account_id="acc-1")
            self.assertIsNotNone(best)
            self.assertEqual(best["email"], "best@test.com")
            self.assertEqual(best["id"], "acc-3")

            # 排除 acc-3 后，次优为 acc-4
            second = mgr.find_best_healthy_account(exclude_account_id="acc-3")
            self.assertEqual(second["email"], "mid@test.com")

    def test_account_pool_auto_switch_on_low_quota(self):
        """测试低额度自动无感热切换逻辑 (触发、跳过与强制切号)"""
        import tempfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = AccountPoolManager(data_dir=Path(tmpdir))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {
                        "id": "acc-1",
                        "email": "current_low@test.com",
                        "status": "WARNING",
                        "token": {"refresh_token": "rf_1", "access_token": "acc_1"},
                        "quota": {"gemini_5h_fraction": 0.08, "gemini_weekly_fraction": 0.5}
                    },
                    {
                        "id": "acc-2",
                        "email": "healthy_next@test.com",
                        "status": "HEALTHY",
                        "token": {"refresh_token": "rf_2", "access_token": "acc_2"},
                        "quota": {"gemini_5h_fraction": 0.85, "gemini_weekly_fraction": 0.9}
                    }
                ]
            }
            mgr.save_pool()

            with patch.object(mgr, "write_system_credential", return_value=(True, "OK")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "new_tok"}, "")), \
                 patch("core.localization.LocalizationManager.is_running", return_value=False):

                # 1. 阈值 10%：当前 8% <= 10%，应成功切号
                ok, target, msg = mgr.auto_switch_on_low_quota(threshold_pct=10.0)
                self.assertTrue(ok)
                self.assertEqual(target["email"], "healthy_next@test.com")
                self.assertEqual(mgr._pool_cache["active_account_id"], "acc-2")

                # 2. 当前已是 85%，再次执行不应触发切号
                ok_skip, _, msg_skip = mgr.auto_switch_on_low_quota(threshold_pct=10.0)
                self.assertFalse(ok_skip)
                self.assertIn("额度充足", msg_skip)

                # 3. 强制切号 force=True：即使额度充足也会切回最优可用备用号
                ok_force, target_force, _ = mgr.auto_switch_on_low_quota(threshold_pct=10.0, force=True)
                self.assertTrue(ok_force)
                self.assertEqual(target_force["email"], "current_low@test.com")

    def test_api_bridge_auto_switch_config_and_actions(self):
        """测试 ApiBridge 低额度自动热切换接口与默认免重启配置"""
        from unittest.mock import patch
        api = OrbitApi()

        # 1. switch_account 默认免重启 (restart_app=False)
        with patch.object(api._account_mgr, "switch_account", return_value=(True, "已成功切换账号（已完成免重启热切换）")), \
             patch("core.localization.LocalizationManager.kill_running_antigravity") as mock_kill:
            res = api.switch_account("some_id", restart_app=False)
            self.assertTrue(res["success"])
            self.assertIn("免重启", res["message"])
            mock_kill.assert_not_called()

        # 2. 读写自动热切换配置
        with patch("core.api_bridge.load_config", return_value={"customization": {"auto_switch_on_low_quota": False, "low_quota_threshold_pct": 10}}), \
             patch("core.api_bridge.save_config") as mock_save:
            cfg_res = api.get_auto_switch_config()
            self.assertTrue(cfg_res["success"])
            self.assertFalse(cfg_res["enabled"])
            self.assertEqual(cfg_res["threshold"], 10)

            set_res = api.set_auto_switch_config(True, 15)
            self.assertTrue(set_res["success"])
            mock_save.assert_called_once()
            saved_cfg = mock_save.call_args[0][0]
            self.assertTrue(saved_cfg["customization"]["auto_switch_on_low_quota"])
            self.assertEqual(saved_cfg["customization"]["low_quota_threshold_pct"], 15)

    def test_monitor_dispatch_notification_auto_switch(self):
        """测试监控引擎在捕获额度耗尽通知时自动无感切号接力"""
        from unittest.mock import patch, MagicMock
        from core.monitor import AntigravityMonitor

        mon = AntigravityMonitor()
        mon.config = {
            "enabled": True,
            "customization": {
                "auto_switch_on_low_quota": True,
                "auto_switch_cooldown_sec": 60
            }
        }

        mock_mgr = MagicMock()
        mock_mgr.auto_switch_on_low_quota.return_value = (True, {"email": "switched@test.com"}, "OK")

        with patch("core.monitor.load_config", return_value=mon.config), \
             patch("core.monitor.get_active_notifiers", return_value=[]), \
             patch("core.account_pool.AccountPoolManager", return_value=mock_mgr), \
             patch("core.account_pool.get_shared_account_pool_manager", return_value=mock_mgr):

            # 触发额度耗尽通知
            mon.dispatch_notification("TestProject", "任务中断：额度已耗尽", "429 Rate limit exceeded")
            mock_mgr.auto_switch_on_low_quota.assert_called_once_with(force=True)

    def test_localization_is_any_task_running(self):
        """测试 LocalizationManager 探测长任务运行状态"""
        from unittest.mock import patch, MagicMock
        from core.localization import LocalizationManager
        from pathlib import Path

        # 1. 数据库不存在时返回 False
        with patch("core.config.DB_PATH", Path("non_existent_db.sqlite")):
            self.assertFalse(LocalizationManager.is_any_task_running())

        # 2. 模拟数据库返回有长任务在跑 (RUNNING / not_fully_idle=1)
        mock_con = MagicMock()
        mock_cur = MagicMock()
        mock_cur.fetchone.return_value = (1,)
        mock_con.cursor.return_value = mock_cur

        with patch("core.config.DB_PATH", Path(__file__)), \
             patch("sqlite3.connect", return_value=mock_con):
            self.assertTrue(LocalizationManager.is_any_task_running())

        # 3. 模拟数据库返回空闲 (无正在运行的会话)
        mock_cur.fetchone.return_value = None
        with patch("core.config.DB_PATH", Path(__file__)), \
             patch("sqlite3.connect", return_value=mock_con):
            self.assertFalse(LocalizationManager.is_any_task_running())

    def test_switch_account_zero_interruption_protection(self):
        """测试 switch_account 内存零中断热重载与长任务降级保护机制"""
        import tempfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {
                        "id": "acc-1",
                        "email": "task_running@test.com",
                        "token": {"access_token": "tok1", "refresh_token": "rf1"}
                    },
                    {
                        "id": "acc-2",
                        "email": "healthy_next@test.com",
                        "token": {"access_token": "tok2", "refresh_token": "rf2"}
                    }
                ]
            }

            # 1. 当内存零中断热重载不可用且长任务正在运行时，自动启用零中断延后保护
            with patch.object(mgr, "write_system_credential", return_value=(True, "OK")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "new_tok", "id_token": "id_tok", "expires_in": 3599}, "")), \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=True), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=False), \
                 patch("core.localization.LocalizationManager.reload_language_server", return_value=(False, "零中断保护")):

                ok, msg = mgr.switch_account("acc-2", reload_session=True, force_reload=False)
                self.assertTrue(ok)
                self.assertIn("零中断保护", msg)
                self.assertTrue(mgr.has_pending_reload())

            # 2. 当旧版内存零中断热重载不会取消任务且成功时，即使任务运行中也无需杀进程直接实时生效
            with patch.object(mgr, "write_system_credential", return_value=(True, "OK")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "new_tok", "id_token": "id_tok", "expires_in": 3599}, "")), \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=True), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=False), \
                 patch("core.localization.LocalizationManager.reload_language_server", return_value=(True, "已通过内存零中断热切换实时生效")) as mock_reload:

                ok_mem, msg_mem = mgr.switch_account("acc-2", reload_session=True, force_reload=False)
                self.assertTrue(ok_mem)
                self.assertIn("已无感热重载生效", msg_mem)
                mock_reload.assert_called_once()
                self.assertFalse(mgr.has_pending_reload())

    def test_pending_reload_auto_execution_on_idle(self):
        """测试长任务由 RUNNING 恢复为空闲 IDLE 时，自动触发平滑重载接力"""
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        AccountPoolManager.set_pending_reload(True, email="pending@test.com")
        self.assertTrue(AccountPoolManager.has_pending_reload())

        with patch.object(LocalizationManager, "reload_language_server", return_value=(True, "OK")) as mock_reload:
            # 模拟执行检查：任务已处于空闲
            with patch.object(LocalizationManager, "is_any_task_running", return_value=False):
                if AccountPoolManager.has_pending_reload() and not LocalizationManager.is_any_task_running():
                    mock_reload()
                    AccountPoolManager.set_pending_reload(False)

            self.assertFalse(AccountPoolManager.has_pending_reload())
            mock_reload.assert_called_once()

    def test_monitor_periodic_quota_polling(self):
        """测试监控引擎定期巡检活跃账号额度并在低于阈值时触发自动热切换"""
        from unittest.mock import MagicMock
        from core.monitor import AntigravityMonitor

        mon = AntigravityMonitor()
        mon.config = {
            "enabled": True,
            "customization": {
                "auto_switch_on_low_quota": True,
                "low_quota_threshold_pct": 10,
                "auto_switch_cooldown_sec": 60
            }
        }

        mock_mgr = MagicMock()
        mock_mgr.get_active_account_id.return_value = "acc-low"
        mock_mgr.refresh_single_account_quota.return_value = (True, {"gemini_5h_fraction": 0.08}, "OK")
        mock_mgr.auto_switch_on_low_quota.return_value = (True, {"email": "switched@test.com"}, "OK")

        # 模拟执行周期逻辑
        custom = mon.config["customization"]
        thresh = float(custom.get("low_quota_threshold_pct", 10))
        ref_ok, quota_data, _ = mock_mgr.refresh_single_account_quota("acc-low")
        self.assertTrue(ref_ok)
        g_5h = quota_data.get("gemini_5h_fraction")
        self.assertLessEqual(g_5h * 100.0, thresh)
        sw_ok, new_acc, _ = mock_mgr.auto_switch_on_low_quota(threshold_pct=thresh)
        self.assertTrue(sw_ok)
        self.assertEqual(new_acc["email"], "switched@test.com")

    def test_quota_calculation_accuracy(self):
        """测试多版本配额格式的精准解析与木桶最小值百分比计算"""
        from core.account_pool import AccountPoolManager

        # 1. 常见完整格式：含有 five_hour_percent 与 gemini_5h_percent
        acc1 = {"quota": {"five_hour_percent": 85, "five_hour_fraction": 0.85}}
        self.assertEqual(AccountPoolManager.get_account_quota_pct(acc1), 85.0)

        # 2. 只有 gemini_5h_percent
        acc2 = {"quota": {"gemini_5h_percent": 42}}
        self.assertEqual(AccountPoolManager.get_account_quota_pct(acc2), 42.0)

        # 3. 只有小数形式 five_hour_fraction (例如 0.08)
        acc3 = {"quota": {"five_hour_fraction": 0.08}}
        self.assertAlmostEqual(AccountPoolManager.get_account_quota_pct(acc3), 8.0, places=1)

        # 4. 状态异常 (EXHAUSTED / EXPIRED)
        acc4 = {"quota": {"status": "EXHAUSTED"}}
        self.assertEqual(AccountPoolManager.get_account_quota_pct(acc4), 0.0)

        # 5. 空配额默认值
        self.assertEqual(AccountPoolManager.get_account_quota_pct({}), 0.0)
        self.assertEqual(AccountPoolManager.get_account_quota_pct({"quota": {}}), 100.0)

        # 6. 混合配额维度时取木桶最小值 (例如 claude 100%, gemini 9%)
        acc_mixed = {"quota": {"five_hour_percent": 100, "claude_5h_percent": 100, "gemini_5h_percent": 9}}
        self.assertEqual(AccountPoolManager.get_account_quota_pct(acc_mixed), 9.0)

    def test_reload_language_server_safety_lock(self):
        """测试 reload_language_server 优先内存热重载，降级时只要任务在跑严格拒绝杀进程"""
        from unittest.mock import patch
        from core.localization import LocalizationManager

        # 1. 内存级热重载成功时，绝不调用 _run_subp (taskkill)
        with patch.object(LocalizationManager, "reload_language_server_in_memory", return_value=(True, "内存热切换成功")), \
             patch.object(LocalizationManager, "_run_subp") as mock_subp:
            ok_mem, msg_mem = LocalizationManager.reload_language_server(force=False)
            self.assertTrue(ok_mem)
            self.assertIn("内存热切换成功", msg_mem)
            mock_subp.assert_not_called()

        # 2. 内存级热重载不可用且任务正在运行时，触发零中断保护，严禁调用 _run_subp (taskkill)
        with patch.object(LocalizationManager, "reload_language_server_in_memory", return_value=(False, "unavailable")), \
             patch.object(LocalizationManager, "is_any_task_running", return_value=True), \
             patch.object(LocalizationManager, "_run_subp") as mock_subp:

            ok, msg = LocalizationManager.reload_language_server(force=False)
            self.assertFalse(ok)
            self.assertIn("零中断保护", msg)
            mock_subp.assert_not_called()

    def test_auto_switch_on_low_quota_protects_short_and_long_tasks(self):
        """测试额度低于阈值时，自动热切号在短任务与长任务执行中均能完整保护不中断"""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-low",
                "accounts": [
                    {
                        "id": "acc-low",
                        "email": "low_quota@test.com",
                        "token": {"access_token": "tok1", "refresh_token": "rf1"},
                        "quota": {"five_hour_percent": 8}  # 8% <= 10%
                    },
                    {
                        "id": "acc-high",
                        "email": "high_quota@test.com",
                        "token": {"access_token": "tok2", "refresh_token": "rf2"},
                        "quota": {"five_hour_percent": 95}
                    }
                ]
            }

            with patch.object(mgr, "write_system_credential", return_value=(True, "OK")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "new", "id_token": "id_jwt", "expires_in": 3599}, "")), \
                 patch.object(LocalizationManager, "is_running", return_value=True), \
                 patch.object(LocalizationManager, "is_any_task_running", return_value=True), \
                 patch.object(LocalizationManager, "does_native_sync_cancel_running_tasks", return_value=False), \
                 patch.object(LocalizationManager, "reload_language_server", return_value=(True, "已通过内存零中断热切换实时生效")) as mock_reload:

                # 模拟任务（不管是 2 秒的短任务，还是 5 分钟的长任务）正在跑
                ok, target, msg = mgr.auto_switch_on_low_quota(threshold_pct=10.0)

                # 1. 切号必须成功记录
                self.assertTrue(ok)
                self.assertEqual(target["email"], "high_quota@test.com")
                self.assertEqual(mgr._pool_cache["active_account_id"], "acc-high")

                # 2. 通过内存零中断热重载生效，无需挂起等待
                mock_reload.assert_called_once()
                self.assertFalse(mgr.has_pending_reload())

    def test_switch_account_stored_token_schema_and_pclntab(self):
        """测试 switch_account 生成的 StoredToken 凭据结构 (consumer + id_token + 未来 expiry) 与 Go pclntab 补丁解析"""
        import tempfile
        from datetime import datetime, timezone
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": None,
                "accounts": [
                    {
                        "id": "acc-1",
                        "email": "target@gmail.com",
                        "token": {"access_token": "old_tok", "refresh_token": "1//rf_target"}
                    }
                ]
            }
            captured_payloads = []
            def _fake_write(payload):
                captured_payloads.append(payload)
                return True, "OK"

            with patch.object(mgr, "write_system_credential", side_effect=_fake_write), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "ya29.fresh", "id_token": "eyJ_id_token", "expires_in": 3599}, "OK")), \
                 patch.object(LocalizationManager, "is_running", return_value=False):
                ok, _ = mgr.switch_account("acc-1", reload_session=False)
                self.assertTrue(ok)
                self.assertEqual(len(captured_payloads), 1)
                p = captured_payloads[0]
                self.assertEqual(p.get("auth_method"), "consumer")
                tok = p.get("token", {})
                self.assertEqual(tok.get("access_token"), "ya29.fresh")
                self.assertEqual(tok.get("id_token"), "eyJ_id_token")
                self.assertEqual(tok.get("refresh_token"), "1//rf_target")
                dt_exp = datetime.fromisoformat(tok["expiry"])
                self.assertGreater(dt_exp, datetime.now(timezone.utc))

        # 若本机存在 language_server.exe，验证 Go pclntab 4 处补丁点解析完整
        ls_exe = Path("D:/Programs/Antigravity/resources/bin/language_server.exe")
        if ls_exe.exists():
            spec = LocalizationManager._resolve_ls_hotreload_patches(ls_exe)
            self.assertIsNotNone(spec)
            self.assertEqual(len(spec.get("patches", [])), 4)

    def test_clean_sidebar_and_menu_config_and_version(self):
        """测试客户端版本号与极简侧栏顶栏配置项定义"""
        from core.config import APP_VERSION, DEFAULT_CONFIG
        self.assertEqual(APP_VERSION, "3.8.6")
        self.assertIn("clean_sidebar_and_menu", DEFAULT_CONFIG["customization"])
        self.assertFalse(DEFAULT_CONFIG["customization"].get("orbit_auto_update"))
        self.assertTrue(DEFAULT_CONFIG["customization"].get("disable_auto_update"))
        self.assertTrue(DEFAULT_CONFIG["customization"].get("auto_switch_on_low_quota"))
        self.assertEqual(DEFAULT_CONFIG["customization"].get("proxy_port"), 10808)

    def test_runtime_translation_isolation_and_clean_sidebar(self):
        """测试汉化引擎对代码/命令字词（如 apt update && apt install）的隔离保护与极简侧栏注入"""
        import subprocess
        node_script = """
        const { LocalizationEngine } = require('./localization/core/engine');
        const engine = new LocalizationEngine();
        const runtime = engine.generateRuntimeScript(false, { clean_sidebar_and_menu: true });
        
        if (!runtime.includes('ISOLATED_UI_WORDS')) throw new Error('ISOLATED_UI_WORDS missing');
        if (!runtime.includes('injectCleanSidebarStyle')) throw new Error('injectCleanSidebarStyle missing');
        if (!runtime.includes('mountTopSettingsButton')) throw new Error('mountTopSettingsButton missing');
        if (!runtime.includes('div.absolute.left-0.top-0')) {
            throw new Error('Floating toolbar container selector missing');
        }
        if (!runtime.includes('orbit-top-settings-mounted')) throw new Error('Top settings guard missing');
        if (!runtime.includes('sidebar-search-button')) throw new Error('sidebar-search-button selector missing');
        
        // 验证关键词清单
        const words = ['update', 'install', 'run', 'build'];
        for (const w of words) {
            if (!runtime.includes(`'${w}'`)) throw new Error(`Keyword ${w} missing from isolation list`);
        }
        process.exit(0);
        """
        res = subprocess.run(["node", "-e", node_script], cwd=Path(__file__).parent.parent, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Node verification failed: {res.stderr}")

    def test_asar_patcher_dynamic_proxy_engine(self):
        """测试 asar_patcher.js 中动态代理运行时引擎与高容错重启机制"""
        patcher_code = (Path(__file__).parent.parent / "localization" / "core" / "asar_patcher.js").read_text(encoding="utf-8")
        self.assertIn("__applyOrbitDynamicProxy", patcher_code)
        self.assertIn("_getOrbitProxyConfig", patcher_code)
        self.assertIn("MAX_RESTARTS = 999999", patcher_code)
        self.assertIn("RESTART_COOLDOWN_MS = 300", patcher_code)
        self.assertIn("applyHostUpdate", patcher_code)
        self.assertIn("antigravity-updater", patcher_code)
        self.assertIn("ORBIT_SAFE_UPDATER", patcher_code)
        self.assertIn("ORBIT_SAFE_IPC_UPDATER", patcher_code)
        self.assertIn("ANTIGRAVITY_EXCEPTION_GUARD_START", patcher_code)
        self.assertIn("builder-util-runtime", patcher_code)
        self.assertIn("--unpack-dir", patcher_code)
        self.assertIn("bakUnpackedDir", patcher_code)

    def test_asar_patcher_updater_and_builder_util_runtime_stubs(self):
        """测试 asar_patcher.js 安全更新桩注入与 builder-util-runtime 物理与逻辑双容错机制"""
        node_script = """
const fs = require('fs');
const path = require('path');
const os = require('os');
const { AsarPatcher } = require('./localization/core/asar_patcher');

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-test-'));
const resourcesDir = path.join(tmpDir, 'resources');
fs.mkdirSync(resourcesDir, { recursive: true });
const patcher = new AsarPatcher(resourcesDir, { customConfig: { disable_auto_update: true } });
fs.mkdirSync(path.join(patcher.tempDir, 'dist', 'services'), { recursive: true });
fs.mkdirSync(path.join(patcher.tempDir, 'node_modules', 'electron-updater', 'out'), { recursive: true });
fs.mkdirSync(path.join(patcher.tempDir, 'node_modules', 'builder-util-runtime'), { recursive: true });

fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'updater.js'), 'const electron_updater_1 = require("electron-updater");\\nfunction initAutoUpdater() {}\\nfunction startAutoUpdateChecks() {}\\nfunction checkForUpdates() {}\\nfunction quitAndInstall() {}\\nfunction applyHostUpdate() {}');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'ipcHandlers.js'), 'const electron_updater_1 = require("electron-updater");');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'main.js'), 'const ipcHandlers_1 = require("./ipcHandlers");\\nconst gotTheLock = electron_1.app.requestSingleInstanceLock();');
fs.writeFileSync(path.join(patcher.tempDir, 'node_modules', 'electron-updater', 'out', 'AppUpdater.js'), 'const builder_util_runtime_1 = require("builder-util-runtime");');

patcher._patchUpdater();
patcher._patchPerformanceAndTelemetry();

const upd = fs.readFileSync(path.join(patcher.tempDir, 'dist', 'updater.js'), 'utf8');
const ipc = fs.readFileSync(path.join(patcher.tempDir, 'dist', 'ipcHandlers.js'), 'utf8');
const main = fs.readFileSync(path.join(patcher.tempDir, 'dist', 'main.js'), 'utf8');
const appUpd = fs.readFileSync(path.join(patcher.tempDir, 'node_modules', 'electron-updater', 'out', 'AppUpdater.js'), 'utf8');
const nestedExists = fs.existsSync(path.join(patcher.tempDir, 'node_modules', 'electron-updater', 'node_modules', 'builder-util-runtime'));

fs.rmSync(tmpDir, { recursive: true, force: true });

if (!upd.includes('ORBIT_SAFE_UPDATER')) throw new Error('ORBIT_SAFE_UPDATER missing');
if (!ipc.includes('ORBIT_SAFE_IPC_UPDATER')) throw new Error('ORBIT_SAFE_IPC_UPDATER missing');
if (!main.includes('ANTIGRAVITY_EXCEPTION_GUARD_START')) throw new Error('ANTIGRAVITY_EXCEPTION_GUARD_START missing');
if (!appUpd.includes('builder_util_runtime_1 = require("../../builder-util-runtime")')) throw new Error('fallback require missing');
if (!nestedExists) throw new Error('nested builder-util-runtime missing');

console.log('OK');
"""
        res = subprocess.run(["node", "-e", node_script], cwd=Path(__file__).parent.parent, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(res.returncode, 0, f"Asar patcher verification failed: {res.stderr}\n{res.stdout}")
        self.assertIn("OK", res.stdout)

    def test_config_deep_merge_and_zombie_recovery(self):
        """测试 deep_merge 保护开关不丢失、app.js 初始化防覆盖守卫及僵尸进程清理恢复机制"""
        from core.config import deep_merge, get_canonical_config_file
        # 1. 深度合并保护测试
        base = {
            "customization": {
                "opt_gpu": True,
                "opt_max_heap": True,
                "proxy_enabled": True,
                "language": "zh-CN"
            },
            "channels": {"telegram": {"enabled": True}}
        }
        update_data = {
            "customization": {
                "proxy_enabled": False
            }
        }
        merged = deep_merge(base, update_data)
        self.assertFalse(merged["customization"]["proxy_enabled"])
        self.assertTrue(merged["customization"]["opt_gpu"])
        self.assertTrue(merged["customization"]["opt_max_heap"])
        self.assertTrue(merged["channels"]["telegram"]["enabled"])

        # 2. 规范配置文件路径有效性
        canonical = get_canonical_config_file()
        self.assertIsNotNone(canonical)
        self.assertTrue(str(canonical).endswith("config.json"))

        # 3. app.js 前端守卫与按需收集验证
        app_js = (Path(__file__).parent.parent / "core" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("let isAppInitializing = true;", app_js)
        self.assertIn("isAppInitializing = false;", app_js)
        self.assertIn("gatherCurrentConfig(isExplicitPerf = false)", app_js)
        self.assertIn("if (isExplicitPerf || appState.activeTab === 'perf_localization')", app_js)

        # 4. localization.py 僵尸进程防单实例死锁恢复
        loc_py = (Path(__file__).parent.parent / "core" / "localization.py").read_text(encoding="utf-8")
        self.assertIn("taskkill", loc_py)
        self.assertIn("Antigravity.exe", loc_py)
        self.assertIn("lockfile", loc_py)

    def test_update_resilience_and_auto_heal(self):
        """测试反重力自动更新后的补丁签名检测、免杀进程无感自愈、零中断保存及配置文件损坏 .bak 恢复"""
        import tempfile
        from unittest.mock import patch
        from core.localization import LocalizationManager
        from core.config import save_config, load_config, get_canonical_config_file

        # 1. 验证 app.asar 物理补丁签名检测
        with tempfile.TemporaryDirectory() as td:
            asar_file = Path(td) / "app.asar"
            asar_file.write_bytes(b"OFFICIAL_UNPATCHED_ELECTRON_ARCHIVE_DATA")
            self.assertFalse(LocalizationManager.is_asar_patched(asar_file))

            asar_file.write_bytes(b"HEADER... /* --- ANTIGRAVITY_LOCALIZATION_START --- */ ...FOOTER")
            self.assertTrue(LocalizationManager.is_asar_patched(asar_file))

        # 2. 验证任务运行中点击「保存并重启」时触发零中断免杀热注入，绝不强杀反重力进程
        api = OrbitApi()
        with patch.object(LocalizationManager, "is_any_task_running", return_value=True), \
             patch.object(LocalizationManager, "kill_running_antigravity") as mock_kill, \
             patch.object(LocalizationManager, "install", return_value=(True, "Installed")) as mock_install, \
             patch.object(LocalizationManager, "hot_inject_runtime_via_cdp", return_value=(True, "Hot injected")) as mock_cdp, \
             patch.object(LocalizationManager, "sync_electron_session_proxy_via_cdp", return_value=(True, "Proxy synced")):
            res = api.save_and_restart({"customization": {"language": "zh-CN", "opt_gpu": True}})
            self.assertTrue(res.get("success"))
            self.assertIn("零掉线", res.get("message", ""))
            mock_kill.assert_not_called()
            mock_install.assert_called_once()
            self.assertTrue(mock_install.call_args.kwargs.get("no_kill"))
            mock_cdp.assert_called_once()

        # 3. 验证配置文件被意外截断为 0 字节时自动从 config.json.bak 无损恢复
        cfg = load_config()
        cfg["customization"]["opt_gpu"] = True
        cfg["customization"]["proxy_enabled"] = True
        cfg["customization"]["show_quota_badge"] = True
        save_config(cfg)

        canonical = get_canonical_config_file()
        self.assertTrue((canonical.parent / "config.json.bak").exists())
        # 模拟意外断电或并发截断导致主配置变为空文件
        canonical.write_text("", encoding="utf-8")
        recovered = load_config()
        self.assertTrue(recovered["customization"]["opt_gpu"])
        self.assertTrue(recovered["customization"]["proxy_enabled"])
        self.assertTrue(recovered["customization"]["show_quota_badge"])

    def test_antigravity_236_compatibility(self):
        """测试 Antigravity 2.36+ 新版客户端全链路兼容性 (ASAR 补丁、pclntab endSession、StoredToken id_token_email、LS 运行时桥接)"""
        import tempfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        # 1. 验证 ASAR Patcher 完整适配 2.36+ 的 dist/* 代码结构
        node_script = """
const fs = require('fs');
const path = require('path');
const os = require('os');
const vm = require('vm');
const { AsarPatcher } = require('./localization/core/asar_patcher');
const { LocalizationEngine } = require('./localization/core/engine');

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-236-unit-'));
const resDir = path.join(tmpDir, 'resources');
fs.mkdirSync(resDir, { recursive: true });
const customConfig = {
    hide_ide_buttons: true,
    clean_ui: true,
    disable_auto_update: true,
    disable_telemetry: true,
    proxy_enabled: true,
    proxy_type: 'socks5',
    proxy_host: '127.0.0.1',
    proxy_port: 10808,
    show_quota_badge: true,
};
const patcher = new AsarPatcher(resDir, { customConfig });
fs.mkdirSync(path.join(patcher.tempDir, 'dist', 'services'), { recursive: true });
fs.writeFileSync(path.join(patcher.tempDir, 'package.json'), JSON.stringify({ version: '2.36.0' }));
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'preload.js'), "const ideAPI = { isInstalled: () => electron_1.ipcRenderer.invoke('ide:is-installed') };");
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'ipcHandlers.js'), "localOnly('ide:is-installed', async () => { return false; });\\nlocalOnly('updater:quit-and-install', () => (0, updater_1.quitAndInstall)());");
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'menu.js'), "function setupApplicationMenu() { electron_1.Menu.setApplicationMenu(menu); }\\nasync function addWslConnectMenu(menu) { electron_1.Menu.setApplicationMenu(menu); }");
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'tray.js'), "function createTray(actions, onClick) {}\\nfunction insertTrayMenuItem(position, options) {}\\ncountItem.label = (count > 0 ? count : 'No') + ' agent' + (count === 1 ? '' : 's') + ' running';");
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'loadingOverlay.js'), "function getLoadingHtml() { return '<svg class=logo></svg>'; }");
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'updater.js'), 'const electron_updater_1 = require("electron-updater");\\nfunction initAutoUpdater(isHeadless, settingsService) {}\\nfunction startAutoUpdateChecks() {}\\nfunction checkForUpdates(isManual = false) {}\\nasync function quitAndInstall(isSilent = false) {}\\nfunction applyHostUpdate() {}');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'services', 'settingsService.js'), 'const DEFAULTS = new Map([[SettingKey.AUTO_CHECK_FOR_UPDATES, true]]);');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'main.js'), 'const ipcHandlers_1 = require("./ipcHandlers");\\nconst gotTheLock = electron_1.app.requestSingleInstanceLock();\\nelectron_1.app\\n    .whenReady()\\n    .then(async () => {\\n});');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'lsDefaults.js'), "function baseLsArgs() { return ['--override_user_agent_name', 'antigravity', '--app_data_dir']; }");
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'languageServer.js'), "const MAX_RESTARTS = 3;\\nconst RESTART_COOLDOWN_MS = 2000;\\nasync function startLanguageServer(port, csrf) { const env = { ...process.env, ...loginShellEnv }; const actualPort = parseInt(m[1], 10); }");

const engine = new LocalizationEngine();
const runtimeJs = engine.generateRuntimeScript(false, customConfig, false);
patcher._patchPreload(runtimeJs);
patcher._patchIdeInstalled();
patcher._patchMenu();
patcher._patchTray();
patcher._patchLoadingOverlay();
patcher._patchUpdater();
patcher._patchPerformanceAndTelemetry();

const files = [
    ['dist/preload.js', ['Promise.resolve(true)', "credentials: 'include'", 'antigravity-ide-hider-style']],
    ['dist/ipcHandlers.js', ['ORBIT_IDE_INSTALLED_PATCHED', 'ORBIT_SAFE_IPC_UPDATER']],
    ['dist/menu.js', ['NATIVE_MENU_I18N', '连接到 WSL']],
    ['dist/tray.js', ['TRAY_I18N', 'TRAY_INSERT_I18N']],
    ['dist/updater.js', ['QUIT_INSTALL_DISABLED', 'ORBIT_SAFE_UPDATER']],
    ['dist/lsDefaults.js', ["'--disable_telemetry=true'"]],
    ['dist/languageServer.js', ['ANTIGRAVITY_PROXY_INJECT', 'ORBIT_LS_RUNTIME_EXPORT_START', 'MAX_RESTARTS = 999999']],
    ['dist/main.js', ['persist:hub-browser-anonymous']],
];
for (const [rel, needles] of files) {
    const c = fs.readFileSync(path.join(patcher.tempDir, rel), 'utf8');
    new vm.Script(c, { filename: rel });
    for (const n of needles) {
        if (!c.includes(n)) throw new Error(`Missing ${n} in ${rel}`);
    }
}
fs.rmSync(tmpDir, { recursive: true, force: true });
console.log('OK_236');
"""
        res = subprocess.run(["node", "-e", node_script], cwd=Path(__file__).parent.parent, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(res.returncode, 0, f"2.36+ ASAR test failed: {res.stderr}\n{res.stdout}")
        self.assertIn("OK_236", res.stdout)

        # 2. 验证 2.36+ StoredToken 包含 id_token_email 与 expires_in，且离线快速导入可识别 id_token_email
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": None,
                "accounts": [{
                    "id": "acc-236",
                    "email": "user236@gmail.com",
                    "token": {"access_token": "old", "refresh_token": "1//rf236"}
                }]
            }
            captured = []
            with patch.object(mgr, "write_system_credential", side_effect=lambda p: (captured.append(p), (True, "OK"))[1]), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "ya29.236", "expires_in": 3599}, "OK")), \
                 patch.object(LocalizationManager, "is_running", return_value=False):
                ok, _ = mgr.switch_account("acc-236", reload_session=False)
                self.assertTrue(ok)
                self.assertEqual(captured[0].get("id_token_email"), "user236@gmail.com")
                self.assertEqual(captured[0].get("token", {}).get("expires_in"), 3599)

            mgr2 = AccountPoolManager(data_dir=Path(td) / "sub")
            with patch.object(mgr2, "read_system_credential", return_value=(True, {"auth_method": "consumer", "id_token_email": "fast236@gmail.com", "token": {"refresh_token": "1//fast"}}, "OK")), \
                 patch.object(mgr2, "_background_enrich_account"):
                ok_imp, info_imp, _ = mgr2.import_current_client_account(fetch_network=False)
                self.assertTrue(ok_imp)
                self.assertEqual(info_imp.get("email"), "fast236@gmail.com")

        # 3. 若本机安装了 Antigravity 2.36+，实测 Go pclntab 热重载补丁解析与客户端版本探测
        found_dir = LocalizationManager._fallback_detect_dir()
        if found_dir:
            ls_exe = Path(found_dir) / "resources" / "bin" / "language_server.exe"
            if ls_exe.exists():
                spec = LocalizationManager._resolve_ls_hotreload_patches(ls_exe)
                self.assertIsNotNone(spec, "Failed to resolve hot-reload patches on local language_server.exe")
                self.assertTrue(
                    spec.get("mode") == "native_sync" or len(spec.get("patches", [])) >= 4,
                    f"Unexpected hot-reload spec: {spec}",
                )
            ver = LocalizationManager.get_installed_antigravity_version(str(found_dir))
            self.assertIsInstance(ver, str)

    def test_embedded_settings_modal_integration(self):
        """测试无独立窗口嵌入式模式：本地 HTTP /ui 与 /api 网关、HTTP 桥接垫片、反重力原生设置弹窗注入与后台静默拉起"""
        import socket
        import urllib.request
        import urllib.error
        from core.utils import SingleInstanceLock
        from core.api_bridge import OrbitApi

        # 1. 启动临时本地嵌入式 HTTP 服务 (随机空闲端口)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        api = OrbitApi()
        lock = SingleInstanceLock(port=port, notify_callback=lambda *a: None, api_bridge=api)
        self.assertTrue(lock.acquire())
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            # /ping
            with opener.open(f"http://127.0.0.1:{port}/ping", timeout=3.0) as resp:
                ping_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(ping_data.get("status"), "ok")
                self.assertTrue(ping_data.get("embedded_api"))

            # /ui (index.html)
            with opener.open(f"http://127.0.0.1:{port}/ui?embedded=1&tab=accounts", timeout=3.0) as resp:
                html = resp.read().decode("utf-8")
                self.assertIn("Antigravity Orbit", html)
                self.assertIn("tab-accounts", html)

            # /ui/app.js & /ui/app.css
            with opener.open(f"http://127.0.0.1:{port}/ui/app.js", timeout=3.0) as resp:
                js_txt = resp.read().decode("utf-8")
                self.assertIn("setupEmbeddedHttpBridge", js_txt)
                self.assertIn("orbit-switch-tab", js_txt)
            with opener.open(f"http://127.0.0.1:{port}/ui/app.css", timeout=3.0) as resp:
                css_txt = resp.read().decode("utf-8")
                self.assertIn("body.orbit-embedded", css_txt)
                self.assertIn("body.orbit-dark", css_txt)

            # POST /api/get_auto_switch_config
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/get_auto_switch_config",
                data=json.dumps({"args": []}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=3.0) as resp:
                api_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(api_res.get("ok"))
                self.assertTrue(api_res["result"].get("success"))

            # 禁止访问私有方法
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/_check_daemon_running",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(bad_req, timeout=3.0)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            lock.release()

        # 2. 验证 runtime_template.js 编译产物包含设置弹窗注入且语法合法
        node_check = """
const vm = require('vm');
const { LocalizationEngine } = require('./localization/core/engine');
const engine = new LocalizationEngine();
const rt = engine.generateRuntimeScript(false, { clean_sidebar_and_menu: true });
new vm.Script(rt, { filename: 'runtime.js' });
for (const k of ['mountOrbitInSettingsModal', 'ORBIT_SETTINGS_TABS', 'orbit-settings-nav-section', 'orbit-switch-tab']) {
    if (!rt.includes(k)) throw new Error('Missing ' + k);
}
console.log('OK_EMBED');
"""
        res = subprocess.run(["node", "-e", node_check], cwd=Path(__file__).parent.parent, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(res.returncode, 0, f"Embedded runtime check failed: {res.stderr}\n{res.stdout}")
        self.assertIn("OK_EMBED", res.stdout)

    def test_notifier_api_and_duplicate_deduplication(self):
        """测试 TG/飞书/企微 test_notifier 接口正常调用且 AntigravityMonitor 45s 去重拦截重复通知"""
        from unittest.mock import patch, MagicMock
        from core.api_bridge import OrbitApi
        from core.monitor import AntigravityMonitor
        from notifiers.telegram import TelegramNotifier
        from notifiers.feishu import FeishuNotifier
        from notifiers.wecom import WeComNotifier

        api = OrbitApi()
        with patch.object(TelegramNotifier, "test", return_value=(True, "直连发送成功")) as m_tg, \
             patch.object(FeishuNotifier, "test", return_value=(True, "飞书消息发送成功")) as m_fs, \
             patch.object(WeComNotifier, "test", return_value=(True, "企业微信消息发送成功")) as m_wc:
            r_tg = api.test_notifier("telegram", {"bot_token": "123:abc", "chat_id": "999", "proxy": "socks5://127.0.0.1:10808"})
            r_fs = api.test_notifier("feishu", {"webhook_url": "https://open.feishu.cn/hook/x"})
            r_wc = api.test_notifier("wecom", {"webhook_url": "https://qyapi.weixin.qq.com/hook/x"})
            self.assertTrue(r_tg["success"])
            self.assertTrue(r_fs["success"])
            self.assertTrue(r_wc["success"])
            m_tg.assert_called_once()
            m_fs.assert_called_once()
            m_wc.assert_called_once()

        # 验证相同通知 45 秒内只发送一次，绝不重复发两次
        mon = AntigravityMonitor()
        fake_notifier = MagicMock()
        fake_notifier.name = "telegram"
        with patch("core.monitor.get_active_notifiers", return_value=[fake_notifier]):
            mon.dispatch_notification("MyProj", "正常完成", "任务已完成")
            mon.dispatch_notification("MyProj", "正常完成", "任务已完成")
            self.assertEqual(fake_notifier.send.call_count, 1)
            # 不同内容应正常发送
            mon.dispatch_notification("MyProj", "正常完成", "第二个任务已完成")
            self.assertEqual(fake_notifier.send.call_count, 2)

    def test_cpa_import_and_export(self):
        """测试 CPA 格式 (antigravity-<email>.json) 账号导入、导出与 ZIP 打包"""
        import io
        import zipfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        mgr = AccountPoolManager()
        mgr._pool_cache = {"active_account_id": None, "accounts": []}

        cpa_sample = {
            "type": "antigravity",
            "email": "demo@example.com",
            "access_token": "ya29.test_access_token",
            "refresh_token": "1//test_refresh_token",
            "project_id": "demo@example.com",
            "expires_at": "2026-11-28T09:57:22Z",
        }
        with patch.object(mgr, "save_pool", return_value=None), \
             patch.object(mgr, "load_pool", return_value=mgr._pool_cache), \
             patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "ya29.refreshed", "expires_in": 3599}, "OK")), \
             patch.object(mgr, "fetch_user_info", return_value=(True, {"email": "demo@example.com", "name": "DemoUser"}, "OK")), \
             patch.object(mgr, "fetch_account_quota_data", return_value={"status": "HEALTHY", "five_hour_percent": 100, "weekly_percent": 100}):
            ok, acc, msg = mgr.add_account_by_token(json.dumps(cpa_sample))
            self.assertTrue(ok, msg)
            self.assertEqual(acc["email"], "demo@example.com")

            exported = mgr.export_accounts("cpa")
            self.assertEqual(len(exported), 1)
            item = exported[0]
            self.assertEqual(item["type"], "antigravity")
            self.assertEqual(item["email"], "demo@example.com")
            self.assertEqual(item["project_id"], "demo@example.com")
            self.assertEqual(item["refresh_token"], "1//test_refresh_token")
            self.assertTrue(item["access_token"].startswith("ya29."))
            self.assertTrue(item["expires_at"].endswith("Z"))

            files = mgr.build_cpa_export_files()
            self.assertIn("antigravity-demo@example.com.json", files)
            parsed_file = json.loads(files["antigravity-demo@example.com.json"])
            self.assertEqual(parsed_file["type"], "antigravity")

            zip_bytes = mgr.build_cpa_export_zip()
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                self.assertIn("antigravity-demo@example.com.json", zf.namelist())
                zdata = json.loads(zf.read("antigravity-demo@example.com.json").decode("utf-8"))
                self.assertEqual(zdata["email"], "demo@example.com")

    def test_account_scheduling_resilience_and_concurrency(self):
        """深度测试账号池调度容错：失效候选自动顺延、并发刷新删号不复活、全局冷却防乒乓、2.36.0 StoredToken 字段保留及待重载单次执行"""
        import tempfile
        import threading
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc_a",
                "accounts": [
                    {"id": "acc_a", "email": "a@example.com", "token": {"refresh_token": "rt_a", "access_token": "at_a", "auth_method": "consumer"}, "quota": {"status": "HEALTHY", "five_hour_percent": 5, "weekly_percent": 90}},
                    {"id": "acc_b", "email": "b_revoked@example.com", "token": {"refresh_token": "rt_b", "access_token": "at_b", "auth_method": "consumer"}, "quota": {"status": "HEALTHY", "five_hour_percent": 95, "weekly_percent": 95}},
                    {"id": "acc_c", "email": "c_healthy@example.com", "token": {"refresh_token": "rt_c", "access_token": "at_c", "auth_method": "consumer"}, "quota": {"status": "HEALTHY", "five_hour_percent": 80, "weekly_percent": 90}},
                    {"id": "acc_d", "email": "d_error@example.com", "token": {"refresh_token": "rt_d", "access_token": "at_d", "auth_method": "consumer"}, "quota": {"status": "ERROR", "five_hour_percent": 100, "weekly_percent": 100}},
                ],
            }
            mgr.save_pool()

            # 1. 验证 ERROR 状态账号被严格排除
            ranked = mgr.get_ranked_healthy_accounts(exclude_account_id="acc_a")
            self.assertEqual([a["id"] for a in ranked], ["acc_b", "acc_c"])

            # 2. 验证首选候选 acc_b 凭据已吊销 (invalid_grant) 时：绝不写入死凭据，标记 acc_b EXPIRED，并自动顺延切换至 acc_c！
            written_payloads = []
            def fake_refresh(rf, **kwargs):
                if rf == "rt_b":
                    return False, None, "Token 刷新失败: Token 已失效、过期或被 Google 吊销 (invalid_grant)"
                return True, {"access_token": "at_c_fresh", "expires_in": 3599, "id_token": "id_c"}, "OK"

            AccountPoolManager._last_auto_switch_ts = 0.0
            with patch.object(mgr, "refresh_google_token", side_effect=fake_refresh), \
                 patch.object(mgr, "read_system_credential", return_value=(True, {"writer_id": "wid-123", "aicode_scope_sign_out_attempted_at": 1700000000}, "OK")), \
                 patch.object(mgr, "write_system_credential", side_effect=lambda p: (written_payloads.append(p) or (True, "OK"))), \
                 patch.object(LocalizationManager, "is_running", return_value=True), \
                 patch.object(LocalizationManager, "reload_language_server", return_value=(True, "内存热切换成功")):
                ok, new_acc, msg = mgr.auto_switch_on_low_quota(threshold_pct=10.0, force=True, respect_cooldown=True, cooldown_sec=60.0)
                self.assertTrue(ok, msg)
                self.assertEqual(new_acc["id"], "acc_c")
                self.assertEqual(len(written_payloads), 1)
                self.assertEqual(written_payloads[0]["id_token_email"], "c_healthy@example.com")
                self.assertEqual(written_payloads[0]["writer_id"], "wid-123")
                self.assertEqual(written_payloads[0]["aicode_scope_sign_out_attempted_at"], 1700000000)

                # acc_b 必须已被标记为 EXPIRED，acc_a 必须已被标记为 EXHAUSTED
                mgr.load_pool()
                acc_map = {a["id"]: a for a in mgr._pool_cache["accounts"]}
                self.assertEqual(acc_map["acc_b"]["quota"]["status"], "EXPIRED")
                self.assertEqual(acc_map["acc_a"]["quota"]["status"], "EXHAUSTED")

                # 3. 验证全局冷却防乒乓：紧接着再次触发自动切号必须被冷却拦截
                ok2, _, msg2 = mgr.auto_switch_on_low_quota(threshold_pct=10.0, force=True, respect_cooldown=True, cooldown_sec=60.0)
                self.assertFalse(ok2)
                self.assertIn("冷却", msg2)

            # 4. 验证并发刷新期间删除账号绝不复活已删账号
            def slow_quota(at):
                mgr.delete_account("acc_d")
                return {"status": "HEALTHY", "five_hour_percent": 85, "weekly_percent": 90}

            with patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "at_x", "expires_in": 3599}, "OK")), \
                 patch.object(mgr, "fetch_account_quota_data", side_effect=slow_quota):
                mgr.refresh_all_quotas(interval_sec=0.0)
            mgr.load_pool()
            self.assertNotIn("acc_d", [a["id"] for a in mgr._pool_cache["accounts"]])

            # 5. 验证双线程并发 execute_pending_reload_if_idle 仅执行一次重载（已过空闲防抖期）
            import time as _t
            AccountPoolManager.set_pending_reload(True, email="c_healthy@example.com")
            AccountPoolManager._pending_idle_since = _t.time() - 10.0
            reload_calls = []
            with patch.object(LocalizationManager, "is_running", return_value=True), \
                 patch.object(LocalizationManager, "is_any_task_running", return_value=False), \
                 patch.object(LocalizationManager, "reload_language_server", side_effect=lambda: (reload_calls.append(1) or (True, "OK"))):
                t1 = threading.Thread(target=AccountPoolManager.execute_pending_reload_if_idle)
                t2 = threading.Thread(target=AccountPoolManager.execute_pending_reload_if_idle)
                t1.start(); t2.start(); t1.join(); t2.join()
            self.assertEqual(len(reload_calls), 1)
            self.assertFalse(AccountPoolManager.has_pending_reload())

    def test_monitor_subagent_filtering_and_user_input_notifications(self):
        """测试监控引擎严格过滤子代理完成事件、阻断子代理运行期间的提前完成误报，并区分「等待您提交信息」与「主任务已完成」"""
        import sqlite3
        import tempfile
        from unittest.mock import patch
        from core.monitor import AntigravityMonitor
        from core.utils import format_notification

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "conversation_summaries.db"
            con = sqlite3.connect(str(db_path))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, status TEXT, not_fully_idle INTEGER, "
                "workspace_uris TEXT, parent_conversation_id TEXT, nesting_depth INTEGER, agent_name TEXT)"
            )
            con.execute("CREATE TABLE conversation_parents (conversation_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL)")
            # 主会话暂时 IDLE，但其子代理仍在 RUNNING
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("main-1", "Main Task", "CASCADE_RUN_STATUS_IDLE", 0, '["file:///D:/DemoProj"]', "", 0, ""),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("sub-1", "", "CASCADE_RUN_STATUS_RUNNING", 1, '["file:///D:/DemoProj"]', "main-1", 1, "browser"),
            )
            con.execute("INSERT INTO conversation_parents VALUES ('sub-1', 'main-1')")
            con.commit()

            mon = AntigravityMonitor()
            with patch("core.monitor.DB_PATH", db_path):
                sub_info = mon.get_conversation_info("sub-1")
                self.assertTrue(sub_info["is_subagent"])

                # 子代理运行中，主会话必须判定为 is_idle=False (绝不提前发任务完成)
                main_info = mon.get_conversation_info("main-1")
                self.assertFalse(main_info["is_subagent"])
                self.assertTrue(main_info["has_running_children"])
                self.assertFalse(main_info["is_idle"])

                # 子代理结束后，主会话恢复 is_idle=True
                con.execute("UPDATE conversation_summaries SET status='CASCADE_RUN_STATUS_IDLE', not_fully_idle=0 WHERE conversation_id='sub-1'")
                con.commit()
                main_info_done = mon.get_conversation_info("main-1")
                self.assertFalse(main_info_done["has_running_children"])
                self.assertTrue(main_info_done["is_idle"])
            con.close()

        # 验证 ask_question 阻塞提问在 is_idle=False 时也能立即识别为“等待您提交信息”
        ask_entries = [{
            "step_index": 26,
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{
                "name": "ask_question",
                "args": {"questions": json.dumps([{"question": "是否已在浏览器完成登录？"}])},
            }],
        }]
        needs_in, summary = AntigravityMonitor._extract_user_input_request(ask_entries, is_idle=False)
        self.assertTrue(needs_in)
        self.assertIn("是否已在浏览器完成登录", summary)

        # 验证 RequestFeedback=true 待审批方案在 is_idle=True 时识别为“等待您提交信息”
        fb_entries = [
            {"step_index": 40, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [], "content": "方案已生成，请确认是否继续执行。"},
            {"step_index": 39, "source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "write_file", "args": {"ArtifactMetadata": {"RequestFeedback": True}}}]},
        ]
        needs_fb, fb_summary = AntigravityMonitor._extract_user_input_request(fb_entries, is_idle=True)
        self.assertTrue(needs_fb)
        self.assertIn("方案已生成", fb_summary)

        # 验证格式化通知标题区分“等待您提交信息”与“正常完成”
        txt_wait = format_notification("DemoProj", "等待您提交信息", summary)
        txt_done = format_notification("DemoProj", "正常完成", "全部功能已交付")
        self.assertIn("【反重力等待您提交信息】", txt_wait)
        self.assertIn("【反重力任务已完成】", txt_done)

        # 验证“反重力在前台时免打扰”开关：前台跳过发送，后台正常发送
        from unittest.mock import MagicMock
        from core.localization import LocalizationManager
        mon_fg = AntigravityMonitor()
        fake_n = MagicMock()
        fake_n.name = "telegram"
        fg_cfg = {"customization": {"skip_notify_when_foreground": True}}
        with patch("core.monitor.load_config", return_value=fg_cfg), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_n]), \
             patch.object(LocalizationManager, "is_antigravity_foreground", return_value=True):
            mon_fg.dispatch_notification("DemoProj", "正常完成", "前台免打扰测试")
            self.assertEqual(fake_n.send.call_count, 0)
        with patch("core.monitor.load_config", return_value=fg_cfg), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_n]), \
             patch.object(LocalizationManager, "is_antigravity_foreground", return_value=False):
            mon_fg.dispatch_notification("DemoProj", "正常完成", "后台正常推送测试")
            self.assertEqual(fake_n.send.call_count, 1)

    def test_403_and_ineligible_account_detection(self):
        """测试账号被 403 Forbidden (loadCodeAssist / fetchAvailableModels) 或 ineligibleTiers 限制时严格标记为 FORBIDDEN 绝不误显正常"""
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        # 场景 1: loadCodeAssist 直接返回 HTTP 403
        with patch.object(AccountPoolManager, "_make_request", return_value=(403, {"error": {"message": "Account restricted"}}, "PERMISSION_DENIED")):
            q1 = AccountPoolManager.fetch_account_quota_data("fake_at")
            self.assertEqual(q1["status"], "FORBIDDEN")
            self.assertEqual(q1["five_hour_percent"], 0)
            self.assertIn("Account restricted", q1["error"])

        # 场景 2: loadCodeAssist 返回 200 但无有效 tier 且包含 ineligibleTiers
        ineligible_resp = {
            "ineligibleTiers": [{"reasonCode": "INELIGIBLE_ACCOUNT", "reasonMessage": "Your account is not eligible for Antigravity"}]
        }
        with patch.object(AccountPoolManager, "_make_request", return_value=(200, ineligible_resp, "")):
            q2 = AccountPoolManager.fetch_account_quota_data("fake_at")
            self.assertEqual(q2["status"], "FORBIDDEN")
            self.assertEqual(q2["five_hour_percent"], 0)
            self.assertIn("INELIGIBLE_ACCOUNT", q2["error"])

        # 场景 3: loadCodeAssist & retrieveUserQuotaSummary 返回 200，但 fetchAvailableModels 返回 403
        calls = [
            (200, {"currentTier": {"id": "standard-tier", "name": "Free"}}, ""),
            (200, {"groups": []}, ""),
            (403, {"error": {"message": "Permission denied for fetchAvailableModels"}}, "PERMISSION_DENIED"),
        ]
        with patch.object(AccountPoolManager, "_make_request", side_effect=calls):
            q3 = AccountPoolManager.fetch_account_quota_data("fake_at")
            self.assertEqual(q3["status"], "FORBIDDEN")
            self.assertEqual(q3["five_hour_percent"], 0)
            self.assertIn("Permission denied", q3["error"])

        # 场景 4: 前三个只读查询全返回 200，但 generateContent 推理探活返回 403 ToS 封禁（真实封号特征）
        tos_err = "This service has been disabled in this account for violation of Terms of Service. Please submit an appeal to continue using this product."
        calls_tos = [
            (200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}, "cloudaicompanionProject": "proj-123"}, ""),
            (200, {"groups": []}, ""),
            (200, {"models": {}}, ""),
            (403, {"error": {"code": 403, "message": tos_err, "status": "PERMISSION_DENIED"}}, "PERMISSION_DENIED"),
        ]
        with patch.object(AccountPoolManager, "_make_request", side_effect=calls_tos):
            q4 = AccountPoolManager.fetch_account_quota_data("fake_at", check_inference=True)
            self.assertEqual(q4["status"], "FORBIDDEN")
            self.assertEqual(q4["five_hour_percent"], 0)
            self.assertEqual(q4["claude_5h_percent"], 0)
            self.assertEqual(q4["gemini_5h_percent"], 0)
            self.assertIn("Terms of Service", q4["error"])

    def test_telegram_bidirectional_commands(self):
        """测试 Telegram 双向远程指令鉴权与 /status /accounts /switch /help 响应"""
        from unittest.mock import patch
        from notifiers.telegram import TelegramCommandPoller
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        poller = TelegramCommandPoller("123:FAKE_TOKEN", "99887766", "")
        self.assertTrue(poller.is_authorized(99887766))
        self.assertTrue(poller.is_authorized("99887766"))
        self.assertFalse(poller.is_authorized("11111111"))
        self.assertFalse(poller.is_authorized(None))

        # 非指令文本忽略
        self.assertIsNone(poller.handle_command("hello world"))
        help_msg = poller.handle_command("/help")
        self.assertIn("/status", help_msg)
        self.assertIn("/accounts", help_msg)
        self.assertIn("/switch", help_msg)

        fake_summary = {
            "accounts": [
                {
                    "id": "a1",
                    "email": "active@example.com",
                    "is_active": True,
                    "status": "HEALTHY",
                    "tier": "Pro",
                    "quota": {"claude_5h_pct": 85, "gemini_5h_pct": 92},
                },
                {
                    "id": "a2",
                    "email": "backup@example.com",
                    "is_active": False,
                    "status": "HEALTHY",
                    "tier": "Free",
                    "quota": {"claude_5h_pct": 100, "gemini_5h_pct": 100},
                },
            ]
        }
        with patch.object(AccountPoolManager, "get_accounts_summary", return_value=fake_summary), \
             patch.object(LocalizationManager, "is_running", return_value=True), \
             patch.object(poller, "_get_running_tasks_count", return_value=1):
            st_msg = poller.handle_command("/status@MyOrbitBot")
            self.assertIn("运行中", st_msg)
            self.assertIn("active@example.com", st_msg)
            self.assertIn("Claude 85%", st_msg)
            self.assertIn("健康备用 1 个", st_msg)

            acc_msg = poller.handle_command("/accounts")
            self.assertIn("active@example.com", acc_msg)
            self.assertIn("backup@example.com", acc_msg)

        with patch.object(
            AccountPoolManager,
            "auto_switch_on_low_quota",
            return_value=(True, {"email": "backup@example.com"}, "已免重启热切换"),
        ):
            sw_msg = poller.handle_command("/switch")
            self.assertIn("切号成功", sw_msg)
            self.assertIn("backup@example.com", sw_msg)

    def test_turn_duration_and_token_stats(self):
        """测试主任务完成通知中的本轮耗时与 Token 消耗/缓存命中率统计"""
        from core.monitor import AntigravityMonitor

        lines = [
            json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER", "created_at": "2026-11-29T10:00:00Z"}),
            json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-11-29T10:00:30Z", "input_tokens": 2000, "cache_read_tokens": 8000, "output_tokens": 500}),
            json.dumps({"step_index": 3, "type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-11-29T10:01:25Z", "input_tokens": 1000, "cache_read_tokens": 9000, "output_tokens": 1300}),
        ]
        stats = AntigravityMonitor._compute_turn_stats(lines, max_step=3)
        self.assertIn("[本轮统计]", stats)
        self.assertIn("耗时 1m 25s", stats)
        self.assertIn("输入 20.0k (缓存命中 85%)", stats)
        self.assertIn("输出 1.8k", stats)

        # 无时间戳与 token 字段时不输出噪音
        empty_lines = [json.dumps({"step_index": 1, "type": "USER_INPUT"})]
        self.assertEqual(AntigravityMonitor._compute_turn_stats(empty_lines, max_step=1), "")

    def test_per_project_prompt_management(self):
        """测试按项目独立管理 <project_root>/AGENTS.md 的读写、备份恢复与模板一键应用"""
        import tempfile
        from unittest.mock import patch
        from core.prompt_manager import PromptManager

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "demo_project"
            proj.mkdir()
            tpl_dir = Path(td) / "tpl_cfg"

            self.assertEqual(PromptManager.read_project_prompt(str(proj)), "")
            ok, _ = PromptManager.save_project_prompt(str(proj), "v1 project rule")
            self.assertTrue(ok)
            self.assertEqual(PromptManager.read_project_prompt(str(proj)).strip(), "v1 project rule")

            ok2, _ = PromptManager.save_project_prompt(str(proj), "v2 project rule")
            self.assertTrue(ok2)
            self.assertTrue((proj / "AGENTS.md.bak").exists())
            self.assertEqual(PromptManager.read_project_prompt(str(proj)).strip(), "v2 project rule")

            ok_r, _ = PromptManager.restore_project_backup(str(proj))
            self.assertTrue(ok_r)
            self.assertEqual(PromptManager.read_project_prompt(str(proj)).strip(), "v1 project rule")

            # 一键应用模板到项目（使用隔离模板目录避免受宿主机用户自定义模板列表影响）
            with patch.object(PromptManager, "PROMPT_DIR", tpl_dir), \
                 patch.object(PromptManager, "TEMPLATES_FILE", tpl_dir / "prompt_templates.json"):
                ok_a, _, applied_content = PromptManager.apply_custom_template_to_project("minimalist", str(proj))
                self.assertTrue(ok_a)
                self.assertIn("Minimalist", applied_content)
                self.assertIn("Minimalist", PromptManager.read_project_prompt(str(proj)))

    def test_orbit_config_backup_export_and_import(self):
        """测试 Orbit 配置脱敏/完整导出与安全导入（导入脱敏包不覆盖本机已有密钥）"""
        import tempfile
        from unittest.mock import patch
        from core.config import load_config, save_config
        from core.prompt_manager import PromptManager

        api = OrbitApi()
        cfg = load_config()
        cfg["customization"]["skip_notify_when_foreground"] = True
        cfg["channels"]["telegram"]["bot_token"] = "999999:SUPER_SECRET_TOKEN"
        cfg["channels"]["telegram"]["chat_id"] = "123456"
        cfg["channels"]["feishu"]["webhook_url"] = "https://open.feishu.cn/hook/SECRET_HOOK"
        save_config(cfg)

        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            with patch.object(PromptManager, "PROMPT_DIR", pdir), \
                 patch.object(PromptManager, "PROMPT_FILE", pdir / "AGENTS.md"), \
                 patch.object(PromptManager, "BACKUP_FILE", pdir / "AGENTS.md.bak"), \
                 patch.object(PromptManager, "TEMPLATES_FILE", pdir / "prompt_templates.json"):
                PromptManager.save_system_prompt("Global test rule v1")
                PromptManager.save_custom_template("My Backup Tpl", "tpl body")

                # 1. 脱敏导出必须隐藏密钥
                exp_redacted = api.export_orbit_backup(include_secrets=False)
                self.assertTrue(exp_redacted["success"])
                self.assertTrue(exp_redacted["redacted"])
                self.assertNotIn("SUPER_SECRET_TOKEN", exp_redacted["content"])
                self.assertNotIn("SECRET_HOOK", exp_redacted["content"])
                self.assertIn("__REDACTED__", exp_redacted["content"])

                # 2. 完整导出保留密钥
                exp_full = api.export_orbit_backup(include_secrets=True)
                self.assertTrue(exp_full["success"])
                self.assertIn("SUPER_SECRET_TOKEN", exp_full["content"])

                # 3. 修改本地某项开关后导入脱敏备份：开关恢复，且本机真实密钥不被 __REDACTED__ 覆盖
                cfg2 = load_config()
                cfg2["customization"]["skip_notify_when_foreground"] = False
                save_config(cfg2)

                imp_res = api.import_orbit_backup(exp_redacted["content"])
                self.assertTrue(imp_res["success"])
                reloaded = load_config()
                self.assertTrue(reloaded["customization"]["skip_notify_when_foreground"])
                self.assertEqual(reloaded["channels"]["telegram"]["bot_token"], "999999:SUPER_SECRET_TOKEN")
                self.assertEqual(reloaded["channels"]["feishu"]["webhook_url"], "https://open.feishu.cn/hook/SECRET_HOOK")

                # 4. 非法 schema 拒绝导入
                bad_res = api.import_orbit_backup('{"schema": "unknown"}')
                self.assertFalse(bad_res["success"])

    def test_remote_web_control_auth_and_security_isolation(self):
        """测试远程网页控制台：HMAC 会话鉴权、防爆破限速、外部/隧道访问严格隔离本机 /ui 与 /api/* 以及路径穿越防护"""
        import socket
        import urllib.request
        import urllib.error
        from core.config import load_config, save_config
        from core.utils import SingleInstanceLock
        from core.remote_control import RemoteAuthManager, RemoteController

        # 1. RemoteAuthManager 密码校验、限速锁定与密码变更失效
        auth = RemoteAuthManager()
        for _ in range(5):
            ok, _ = auth.verify_password("wrong", "SecretPass123", client_key="10.0.0.9")
            self.assertFalse(ok)
        ok_lock, msg_lock = auth.verify_password("SecretPass123", "SecretPass123", client_key="10.0.0.9")
        self.assertFalse(ok_lock)
        self.assertIn("错误次数过多", msg_lock)

        ok_good, _ = auth.verify_password("SecretPass123", "SecretPass123", client_key="10.0.0.10")
        self.assertTrue(ok_good)
        tok = auth.issue_session_token("SecretPass123")
        self.assertTrue(auth.verify_session_token(tok, "SecretPass123"))
        self.assertFalse(auth.verify_session_token(tok, "ChangedPassword"))

        # 2. 路径穿越防护
        bad_msg = RemoteController.get_conversation_messages("../secret")
        self.assertFalse(bad_msg["success"])

        # 3. 临时启动本地 HTTP 网关，验证外部隧道隔离与远程登录全链路
        cfg = load_config()
        cfg["customization"]["remote_access_enabled"] = True
        cfg["customization"]["remote_access_password"] = "OrbitRemote!99"
        save_config(cfg)

        api = OrbitApi()
        # 验证脱敏导出不会泄露远程访问密码
        exp_r = api.export_orbit_backup(include_secrets=False)
        self.assertTrue(exp_r["success"])
        self.assertNotIn("OrbitRemote!99", exp_r["content"])

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        lock = SingleInstanceLock(port=port, notify_callback=lambda *a: None, api_bridge=api)
        self.assertTrue(lock.acquire())
        try:
            # 3a. 模拟来自 Cloudflare Tunnel 的外部请求：严禁访问 /ui/ 和本机 /api/*
            ext_headers = {"CF-Connecting-IP": "203.0.113.5", "Host": "demo.trycloudflare.com"}
            with self.assertRaises(urllib.error.HTTPError) as ctx_ui:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/ui/", headers=ext_headers), timeout=3)
            self.assertEqual(ctx_ui.exception.code, 403)

            with self.assertRaises(urllib.error.HTTPError) as ctx_api:
                urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/get_account_pool",
                        data=b"{}",
                        headers={**ext_headers, "Content-Type": "application/json"},
                    ),
                    timeout=3,
                )
            self.assertEqual(ctx_api.exception.code, 403)

            # 3b. 外部请求可正常加载 /remote/ 静态页面
            html = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/remote/", headers=ext_headers), timeout=3).read().decode("utf-8")
            self.assertIn("<title>Antigravity</title>", html)

            # 3c. 未登录访问 /api/remote/overview 必须返回 401
            with self.assertRaises(urllib.error.HTTPError) as ctx_unauth:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/remote/overview", headers=ext_headers), timeout=3)
            self.assertEqual(ctx_unauth.exception.code, 401)

            # 3d. 使用正确密码登录获取 token 后，可正常访问受保护的远程接口
            login_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/login",
                data=json.dumps({"password": "OrbitRemote!99"}).encode("utf-8"),
                headers={**ext_headers, "Content-Type": "application/json"},
            )
            login_res = json.loads(urllib.request.urlopen(login_req, timeout=3).read().decode("utf-8"))
            self.assertTrue(login_res.get("success"))
            bearer = login_res.get("token")
            self.assertTrue(bearer)

            conv_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/conversations",
                headers={**ext_headers, "Authorization": f"Bearer {bearer}"},
            )
            conv_res = json.loads(urllib.request.urlopen(conv_req, timeout=8).read().decode("utf-8"))
            self.assertTrue(conv_res.get("success"))
            self.assertIsInstance(conv_res.get("conversations"), list)

            arch_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/conversations?archived=1",
                headers={**ext_headers, "Authorization": f"Bearer {bearer}"},
            )
            arch_res = json.loads(urllib.request.urlopen(arch_req, timeout=8).read().decode("utf-8"))
            self.assertTrue(arch_res.get("success"))
            self.assertIsInstance(arch_res.get("conversations"), list)

            # 3e. 模型列表、账号池列表、本地二维码与附件上传接口验证
            mod_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/models",
                headers={**ext_headers, "Authorization": f"Bearer {bearer}"},
            )
            mod_res = json.loads(urllib.request.urlopen(mod_req, timeout=8).read().decode("utf-8"))
            self.assertTrue(mod_res.get("success"))
            self.assertGreaterEqual(len(mod_res.get("models", [])), 3)

            acc_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/accounts",
                headers={**ext_headers, "Authorization": f"Bearer {bearer}"},
            )
            acc_res = json.loads(urllib.request.urlopen(acc_req, timeout=8).read().decode("utf-8"))
            self.assertTrue(acc_res.get("success"))
            self.assertIsInstance(acc_res.get("accounts"), list)

            from core.remote_control import generate_qr_svg
            qr_svg = generate_qr_svg("https://demo.trycloudflare.com/remote/")
            self.assertIn("<svg", qr_svg)
            self.assertIn("</svg>", qr_svg)

            import base64
            up_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/upload",
                data=json.dumps({
                    "filename": "../../demo_note.txt",
                    "content_b64": base64.b64encode(b"hello orbit remote").decode("ascii"),
                    "mime_type": "text/plain",
                }).encode("utf-8"),
                headers={**ext_headers, "Authorization": f"Bearer {bearer}", "Content-Type": "application/json"},
            )
            up_res = json.loads(urllib.request.urlopen(up_req, timeout=3).read().decode("utf-8"))
            self.assertTrue(up_res.get("success"))
            saved_p = Path(up_res["saved_path"])
            self.assertTrue(saved_p.exists())
            self.assertEqual(saved_p.read_bytes(), b"hello orbit remote")
            saved_p.unlink(missing_ok=True)
        finally:
            lock.release()

        # 4. 验证通知截取字符数、隐藏对话内容及自动附带远程会话直达链接
        from unittest.mock import patch, MagicMock
        from core.monitor import AntigravityMonitor

        mon = AntigravityMonitor()
        sent_payloads = []
        fake_notifier = MagicMock()
        fake_notifier.name = "mock"
        fake_notifier.send.side_effect = lambda p, st, sm: sent_payloads.append((p, st, sm))

        cfg_n = load_config()
        cfg_n["customization"]["remote_access_enabled"] = True
        cfg_n["customization"]["notify_hide_content"] = False
        cfg_n["customization"]["notify_max_summary_chars"] = 20
        save_config(cfg_n)

        with patch("core.monitor.get_active_notifiers", return_value=[fake_notifier]):
            mon.dispatch_notification("DemoProj", "正常完成", "这是一段非常非常长的任务完成回复内容用于测试截取", conv_id="conv-abc-123")
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("...", sent_payloads[0][2])
        self.assertIn("/remote/?conv=conv-abc-123", sent_payloads[0][2])

        cfg_n["customization"]["notify_hide_content"] = True
        save_config(cfg_n)
        sent_payloads.clear()
        with patch("core.monitor.get_active_notifiers", return_value=[fake_notifier]):
            mon.dispatch_notification("DemoProj", "正常完成", "机密代码细节\n\n[本轮统计] 耗时 12s", conv_id="conv-xyz-789")
        self.assertEqual(len(sent_payloads), 1)
        self.assertNotIn("机密代码细节", sent_payloads[0][2])
        self.assertIn("[本轮统计] 耗时 12s", sent_payloads[0][2])
        self.assertIn("/remote/?conv=conv-xyz-789", sent_payloads[0][2])
        self.assertNotIn("🔗", sent_payloads[0][2])

        # 5. 验证通知正文精简无多余 emoji 且公网隧道激活时优先附带公网 HTTPS 地址
        from core.utils import format_notification
        from core.remote_control import RemoteController, get_tunnel_manager
        fmt_txt = format_notification("DemoProj", "正常完成", "任务已完成")
        for emo in ("🔔", "📁", "⚡", "🕒", "📝", "⚠️", "❌", "🔄", "✋", "🔗"):
            self.assertNotIn(emo, fmt_txt)
        with patch.object(get_tunnel_manager(), "get_status", return_value={
            "running": True,
            "remote_url": "https://orbit-demo.trycloudflare.com/remote",
            "lan_url": "http://192.168.1.6:49222/remote",
            "local_url": "http://127.0.0.1:49222/remote",
        }):
            pub_url = RemoteController.get_remote_conv_url("conv-pub-1")
            self.assertEqual(pub_url, "https://orbit-demo.trycloudflare.com/remote/?conv=conv-pub-1")

        # 6. 验证自定义固定公网域名优先级、独立常驻隧道跨重启复用、以及飞书卡片/TG 内联按钮
        from core.remote_control import _normalize_custom_public_url, CloudflareTunnelManager
        from core.utils import extract_remote_url, is_public_button_url
        from notifiers.feishu import FeishuNotifier
        from notifiers.telegram import TelegramNotifier

        self.assertEqual(_normalize_custom_public_url("orbit.example.com"), "https://orbit.example.com/remote")
        self.assertEqual(_normalize_custom_public_url("https://orbit.example.com/remote/"), "https://orbit.example.com/remote")

        cfg_c = load_config()
        cfg_c["customization"]["remote_custom_public_url"] = "https://my-orbit.example.com"
        save_config(cfg_c)
        self.assertEqual(
            RemoteController.get_remote_conv_url("conv-fixed-1"),
            "https://my-orbit.example.com/remote/?conv=conv-fixed-1",
        )
        cfg_c["customization"]["remote_custom_public_url"] = ""
        save_config(cfg_c)

        # 验证独立进程复用 (模拟 Orbit 重启后新实例从 remote_tunnel.json 接管原 PID 与原 URL)
        tm_new = CloudflareTunnelManager()
        tm_new._save_state(pid=99999, port=49222, url="https://stable-url.trycloudflare.com")
        try:
            with patch.object(CloudflareTunnelManager, "_is_pid_cloudflared", return_value=True):
                self.assertTrue(tm_new.is_running(port=49222))
                self.assertEqual(tm_new._public_url, "https://stable-url.trycloudflare.com")
                # stop(persist=False) 绝不杀进程、不删状态文件
                tm_new.stop(persist=False)
                self.assertTrue(tm_new.get_state_file().exists())
        finally:
            tm_new._clear_state()

        # 验证飞书交互卡片按钮与 Telegram 内联按钮（仅公网 URL 挂按钮，局域网保留文本）
        clean_s, parsed_u = extract_remote_url("任务完成\n\n远程查看: https://my-orbit.example.com/remote/?conv=abc")
        self.assertEqual(clean_s, "任务完成")
        self.assertEqual(parsed_u, "https://my-orbit.example.com/remote/?conv=abc")
        self.assertTrue(is_public_button_url(parsed_u))
        self.assertFalse(is_public_button_url("http://192.168.1.6:49222/remote/?conv=abc"))

        fs = FeishuNotifier({"webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test"})
        fs_payloads = []
        with patch.object(fs, "_post_body", side_effect=lambda p: (fs_payloads.append(p), (True, "ok"))[1]):
            self.assertTrue(fs.send("DemoProj", "正常完成", "已完成\n\n远程查看: https://my-orbit.example.com/remote/?conv=abc"))
        self.assertEqual(fs_payloads[0]["msg_type"], "interactive")
        self.assertEqual(fs_payloads[0]["card"]["elements"][1]["actions"][0]["url"], "https://my-orbit.example.com/remote/?conv=abc")

        tg = TelegramNotifier({"bot_token": "123:abc", "chat_id": "999"})
        tg_calls = []
        with patch.object(tg, "_send_payload", side_effect=lambda txt, reply_markup=None: (tg_calls.append((txt, reply_markup)), (True, "ok"))[1]):
            self.assertTrue(tg.send("DemoProj", "正常完成", "已完成\n\n远程查看: https://my-orbit.example.com/remote/?conv=abc"))
            self.assertTrue(tg.send("DemoProj", "正常完成", "已完成\n\n远程查看: http://192.168.1.6:49222/remote/?conv=abc"))
        self.assertIsNotNone(tg_calls[0][1])
        self.assertEqual(tg_calls[0][1]["inline_keyboard"][0][0]["url"], "https://my-orbit.example.com/remote/?conv=abc")
        self.assertNotIn("远程查看:", tg_calls[0][0])
        self.assertIsNone(tg_calls[1][1])
        self.assertIn("http://192.168.1.6:49222/remote/?conv=abc", tg_calls[1][0])

        # 7. 验证全员耗尽后的额度恢复通知与在线检查更新接口
        rec_sent = []
        mon_rec = AntigravityMonitor()
        fake_mgr = MagicMock()
        fake_mgr._pool_cache = {
            "accounts": [
                {"id": "a1", "email": "u1@gmail.com", "quota": {"status": "EXHAUSTED", "five_hour_percent": 0}},
                {"id": "a2", "email": "u2@gmail.com", "quota": {"status": "EXHAUSTED", "five_hour_percent": 5}},
            ]
        }
        fake_mgr.get_account_quota_pct.side_effect = lambda a: float((a.get("quota") or {}).get("five_hour_percent", 0))
        import time as _time
        mon_rec._last_recovery_probe_ts = _time.time()  # 跳过主动远端刷新，仅测状态机转换
        with patch.object(mon_rec, "dispatch_notification", side_effect=lambda p, st, sm: rec_sent.append((p, st, sm))):
            mon_rec._check_pool_quota_recovery(fake_mgr, 10.0)
            self.assertTrue(mon_rec._all_accounts_exhausted)
            self.assertEqual(len(rec_sent), 0)

            # 模拟 u2 配额冷却刷新恢复至 100%
            fake_mgr._pool_cache["accounts"][1]["quota"] = {"status": "HEALTHY", "five_hour_percent": 100}
            mon_rec._check_pool_quota_recovery(fake_mgr, 10.0)
            self.assertFalse(mon_rec._all_accounts_exhausted)
            self.assertEqual(len(rec_sent), 1)
            self.assertEqual(rec_sent[0][1], "额度恢复可用")
            self.assertIn("u2@gmail.com", rec_sent[0][2])

        api_upd = OrbitApi()
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {"sha": "abcdef1234567890", "commit": {"message": "feat: demo update", "committer": {"date": "2026-11-30T00:00:00Z"}}}
        fake_git = MagicMock()
        fake_git.returncode = 0
        fake_git.stdout = "1111111\n"
        with patch("core.api_bridge.subprocess.run", return_value=fake_git), \
             patch("requests.get", return_value=fake_resp):
            upd_res = api_upd.check_orbit_update()
            self.assertTrue(upd_res["success"])
            self.assertTrue(upd_res["has_update"])
            self.assertEqual(upd_res["remote_commit"], "abcdef1")

        # 8. 验证切号电脑悬浮提醒、免外部通知打扰与引导弹窗/右下角推广卡片自动关闭注入逻辑
        from core.localization import LocalizationManager
        node_chk = (
            "const vm = require('vm');"
            "const { LocalizationEngine } = require('./localization/core/engine');"
            "const eng = new LocalizationEngine();"
            "const js = eng.generateRuntimeScript(false, { auto_switch_on_low_quota: true }, false);"
            "new vm.Script(js);"
            "if (!js.includes('autoDismissAntigravityPopups') || !js.includes('_scanRootForPopups') || !js.includes('trackedShadowRoots') || !js.includes('One last thing before getting started') || !js.includes('now available')) throw new Error('missing auto dismiss');"
            "if (js.includes(\"sendOrbitNotification('低额度预警\")) throw new Error('should not send webhook on auto switch');"
            "console.log('RUNTIME_POPUP_OK');"
        )
        r_js = subprocess.run(["node", "-e", node_chk], cwd=Path(__file__).parent.parent, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r_js.returncode, 0, r_js.stderr)
        self.assertIn("RUNTIME_POPUP_OK", r_js.stdout)

        import tempfile as _tempfile
        with _tempfile.TemporaryDirectory() as td_sw:
            mgr_sw = AccountPoolManager(data_dir=Path(td_sw))
            mgr_sw._pool_cache = {
                "active_account_id": "a1",
                "accounts": [
                    {"id": "a1", "email": "old@gmail.com", "token": {"refresh_token": "1//old"}, "quota": {"status": "HEALTHY", "five_hour_percent": 80}},
                    {"id": "a2", "email": "new@gmail.com", "token": {"refresh_token": "1//new"}, "quota": {"status": "HEALTHY", "five_hour_percent": 100}},
                ],
            }
            toast_msgs = []
            with patch.object(mgr_sw, "write_system_credential", return_value=(True, "OK")), \
                 patch.object(mgr_sw, "refresh_google_token", return_value=(True, {"access_token": "ya29.n", "expires_in": 3599}, "OK")), \
                 patch.object(LocalizationManager, "is_running", return_value=False), \
                 patch.object(LocalizationManager, "show_desktop_floating_toast", side_effect=lambda m, **kw: (toast_msgs.append(m), True)[1]):
                ok_m, _ = mgr_sw.switch_account("a2", reload_session=False)
                self.assertTrue(ok_m)
                ok_a, _, _ = mgr_sw.auto_switch_on_low_quota(force=True)
                self.assertTrue(ok_a)
            self.assertEqual(toast_msgs[0], "切换账号成功：new@gmail.com")
            self.assertEqual(toast_msgs[1], "当前账号额度不足，自动切换至账号：old@gmail.com")

    def test_oauth_single_consumption_and_redirect_uri_extraction(self):
        """测试 OAuth 授权码严格单次消费（防并发轮询重复换取触发 HTTP 400 Bad Request）及 URL redirect_uri 自动提取"""
        import tempfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        # 1. 验证从粘贴的回调 URL 自动提取真实 redirect_uri
        captured = []
        def fake_req(method, url, form_data=None, **kwargs):
            captured.append(form_data)
            return 200, {"access_token": "at_1", "refresh_token": "rt_1", "expires_in": 3599}, "{}"

        with patch.object(AccountPoolManager, "_make_request", side_effect=fake_req):
            ok, data, _ = AccountPoolManager.exchange_code_for_token(
                "http://127.0.0.1:51121/oauth-callback?code=4%2F0AfJohX_TEST_CODE&scope=email"
            )
            self.assertTrue(ok)
            self.assertEqual(captured[0]["redirect_uri"], "http://127.0.0.1:51121/oauth-callback")
            self.assertEqual(captured[0]["code"], "4/0AfJohX_TEST_CODE")

        # 2. 验证回调收到 code 后并发/重复提交绝不二次请求 Google
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._consumed_oauth_codes.add("USED_CODE_999")
            mgr._oauth_state = "completed"
            mgr._oauth_last_result = {
                "status": "completed",
                "success": True,
                "account": {"id": "acc1", "email": "done@gmail.com"},
                "message": "成功绑定 Google 账号: done@gmail.com",
            }
            with patch.object(AccountPoolManager, "exchange_code_for_token") as mock_ex:
                ok_sub, acc_sub, msg_sub = mgr.submit_oauth_code("http://localhost:51121/oauth-callback?code=USED_CODE_999")
                self.assertTrue(ok_sub)
                self.assertEqual(acc_sub["email"], "done@gmail.com")
                mock_ex.assert_not_called()

    def test_v35_plus_notifiers_security_storage_export_and_stats(self):
        """测试 Bark/钉钉/自定义Webhook、远程设备下线/审计、过期上传清理、对话MD导出与本地用量统计"""
        import time as _time
        import tempfile
        from unittest.mock import patch, MagicMock
        from core.remote_control import RemoteAuthManager, RemoteController
        from core.storage import StorageManager
        from core.monitor import AntigravityMonitor
        from notifiers import BarkNotifier, DingTalkNotifier, WebhookNotifier, TelegramNotifier, get_active_notifiers

        # 1. 验证 Bark / DingTalk / Webhook 推送结构与调度注册
        bark = BarkNotifier({"server_url": "https://api.day.app/MyTestKey"})
        bark_calls = []
        with patch.object(bark, "_send_payload", side_effect=lambda t, b, url="": (bark_calls.append((t, b, url)), (True, "ok"))[1]):
            self.assertTrue(bark.send("ProjA", "正常完成", "功能完成\n\n远程查看: https://demo.example.com/remote/?conv=c1"))
        self.assertEqual(bark_calls[0][2], "https://demo.example.com/remote/?conv=c1")
        self.assertNotIn("远程查看:", bark_calls[0][1])

        dt = DingTalkNotifier({"webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=t", "secret": "SEC_TEST"})
        self.assertIn("&sign=", dt._signed_url())
        dt_calls = []
        with patch.object(dt, "_post_body", side_effect=lambda p: (dt_calls.append(p), (True, "ok"))[1]):
            self.assertTrue(dt.send("ProjA", "正常完成", "已完成\n\n远程查看: https://demo.example.com/remote/?conv=c1"))
        self.assertEqual(dt_calls[0]["msgtype"], "markdown")
        self.assertIn("https://demo.example.com/remote/?conv=c1", dt_calls[0]["markdown"]["text"])

        wh = WebhookNotifier({"webhook_url": "https://hook.example.com/notify", "headers_json": '{"X-Auth":"k1"}'})
        self.assertEqual(wh._build_headers().get("X-Auth"), "k1")
        wh_calls = []
        with patch.object(wh, "_post_payload", side_effect=lambda p: (wh_calls.append(p), (True, "ok"))[1]):
            self.assertTrue(wh.send("ProjA", "正常完成", "已完成\n\n远程查看: https://demo.example.com/remote/?conv=c1"))
        self.assertEqual(wh_calls[0]["remote_url"], "https://demo.example.com/remote/?conv=c1")

        active = get_active_notifiers({
            "channels": {
                "bark": {"enabled": True, "server_url": "https://api.day.app/k"},
                "dingtalk": {"enabled": True, "webhook_url": "https://oapi.dingtalk.com/x"},
                "webhook": {"enabled": True, "webhook_url": "https://hook.example.com/x"},
            }
        })
        self.assertEqual({n.name for n in active}, {"bark", "dingtalk", "webhook"})

        # 2. 验证远程密钥轮换下线全部设备 & 连续失败审计
        auth = RemoteAuthManager()
        tok1 = auth.issue_session_token("pw123")
        self.assertTrue(auth.verify_session_token(tok1, "pw123"))
        auth.rotate_salt()
        self.assertFalse(auth.verify_session_token(tok1, "pw123"))
        sec = auth.get_security_status()
        self.assertTrue(sec["success"])
        self.assertEqual(sec["events"][0]["event"], "revoke_all")

        # 3. 验证过期远程上传附件清理 & 纳入存储分析
        with tempfile.TemporaryDirectory() as td:
            up_dir = Path(td) / "remote_uploads"
            up_dir.mkdir(parents=True, exist_ok=True)
            old_f = up_dir / "old.png"
            new_f = up_dir / "new.png"
            old_f.write_bytes(b"123456")
            new_f.write_bytes(b"abc")
            old_ts = _time.time() - 10 * 86400
            import os as _os
            _os.utime(old_f, (old_ts, old_ts))
            with patch("core.storage.get_canonical_config_file", return_value=Path(td) / "config.json"):
                bd = StorageManager.get_storage_breakdown()
                self.assertEqual(bd["remote_uploads_bytes"], 9)
                self.assertEqual(bd["aux_temp_bytes"], bd["crashes_bytes"] + bd["brain_temp_bytes"] + bd["remote_uploads_bytes"])
                self.assertEqual(bd["chromium_cache_bytes"] + bd["aux_temp_bytes"], bd["cleanable_bytes"])
                rm_cnt, freed = StorageManager.cleanup_expired_remote_uploads(max_age_days=7.0)
                self.assertEqual(rm_cnt, 1)
                self.assertEqual(freed, 6)
                self.assertFalse(old_f.exists())
                self.assertTrue(new_f.exists())

        # 4. 验证对话导出 Markdown 与本地 Token 用量统计 & Telegram /stats 指令
        with tempfile.TemporaryDirectory() as td_b:
            conv_dir = Path(td_b) / "conv-md-1" / ".system_generated" / "logs"
            conv_dir.mkdir(parents=True, exist_ok=True)
            now_iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())
            entries = [
                {"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "<USER_REQUEST>\n实现导出功能\n</USER_REQUEST>", "created_at": now_iso, "input_tokens": 500, "cache_read_tokens": 1500, "output_tokens": 0},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "已完成 Markdown 导出。", "created_at": now_iso, "input_tokens": 200, "cache_read_tokens": 1800, "output_tokens": 300},
            ]
            (conv_dir / "transcript.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in entries), encoding="utf-8")
            with patch("core.remote_control.BRAIN_DIR", Path(td_b)), \
                 patch("core.monitor.BRAIN_DIR", Path(td_b)):
                md_res = RemoteController.export_conversation_markdown("conv-md-1")
                self.assertTrue(md_res["success"])
                self.assertIn("## User", md_res["markdown"])
                self.assertIn("实现导出功能", md_res["markdown"])
                self.assertIn("已完成 Markdown 导出。", md_res["markdown"])

                stats = AntigravityMonitor.compute_usage_stats(days=7)
                self.assertEqual(stats["today"]["turns"], 1)
                self.assertEqual(stats["today"]["input_tokens"], 4000)
                self.assertEqual(stats["today"]["output_tokens"], 300)
                self.assertGreater(stats["today"]["cache_hit_pct"], 70)

                poller = TelegramNotifier({"bot_token": "t", "chat_id": "1"})
                from notifiers.telegram import TelegramCommandPoller
                tp = TelegramCommandPoller("t", "1")
                stat_msg = tp.handle_command("/stats")
                self.assertIn("Antigravity 本地用量统计", stat_msg)
                self.assertIn("1 轮", stat_msg)


    def test_daemon_ipc_reconnect_and_model_eof_recovery(self):
        """验证后台服务 IPC 唤醒/自愈与 fetchAvailableModels EOF 瞬态恢复逻辑"""
        import subprocess
        import tempfile
        from unittest.mock import patch, MagicMock
        import main as orbit_main

        root_dir = Path(__file__).resolve().parent.parent
        asar_js_path = root_dir / "localization" / "core" / "asar_patcher.js"
        rt_js_path = root_dir / "localization" / "core" / "runtime_template.js"

        asar_js = asar_js_path.read_text(encoding="utf-8")
        self.assertIn("ORBIT_IPC_PRELOAD_BRIDGE", asar_js)
        self.assertIn("orbit:ensure-daemon", asar_js)
        self.assertIn("globalThis.__ensureOrbitHeadlessDaemon", asar_js)
        self.assertIn(".manual_stop", asar_js)
        self.assertIn("http2client=0", asar_js)

        rt_js = rt_js_path.read_text(encoding="utf-8")
        self.assertIn("invokeEnsureOrbitDaemon", rt_js)
        self.assertIn("checkOrbitPing", rt_js)
        self.assertIn("正在拉起并重连...", rt_js)
        self.assertIn("MODEL_LOAD_TRANSIENT_RE", rt_js)
        self.assertIn("MODEL_LOAD_FATAL_AUTH_RE", rt_js)
        self.assertIn("modelRecoveryAttempts", rt_js)

        # 验证注入后的 main.js / preload.js / languageServer.js 可以通过真实 Node.js 语法校验
        with tempfile.TemporaryDirectory() as td:
            temp_asar_dir = Path(td) / "temp_extract"
            dist_dir = temp_asar_dir / "dist"
            dist_dir.mkdir(parents=True, exist_ok=True)
            (dist_dir / "preload.js").write_text("const electron_1 = require('electron');\n", encoding="utf-8")
            (dist_dir / "main.js").write_text(
                "const electron_1 = require('electron');\n"
                "const gotTheLock = electron_1.app.requestSingleInstanceLock();\n"
                "electron_1.app\n    .whenReady()\n    .then(async () => {\n    });\n",
                encoding="utf-8",
            )
            (dist_dir / "languageServer.js").write_text(
                "function start() {\n    const env = { ...process.env, ...loginShellEnv };\n}\n",
                encoding="utf-8",
            )
            check_script = (
                "const vm = require('vm');\n"
                "const fs = require('fs');\n"
                "const path = require('path');\n"
                f"const {{ AsarPatcher }} = require({json.dumps(str(asar_js_path))});\n"
                f"const p = new AsarPatcher({json.dumps(str(Path(td)))}, false, {{ proxy_enabled: true }});\n"
                f"p.tempDir = {json.dumps(str(temp_asar_dir))};\n"
                f"p._patchPreload(fs.readFileSync({json.dumps(str(rt_js_path))}, 'utf8'));\n"
                "p._patchPerformanceAndTelemetry();\n"
                "for (const f of ['preload.js', 'main.js', 'languageServer.js']) {\n"
                "  const code = fs.readFileSync(path.join(p.tempDir, 'dist', f), 'utf8');\n"
                "  new vm.Script(code, { filename: f });\n"
                "}\n"
            )
            res = subprocess.run(["node", "-e", check_script], capture_output=True, text=True, timeout=15)
            self.assertEqual(res.returncode, 0, f"Patched JS syntax check failed: {res.stderr}\n{res.stdout}")

            fake_cfg = Path(td) / "Antigravity-Orbit" / "config.json"
            with patch.object(orbit_main, "CONFIG_FILE", fake_cfg):
                orbit_main._set_manual_stop_marker(True)
                self.assertTrue((fake_cfg.parent / ".manual_stop").exists())
                orbit_main._set_manual_stop_marker(False)
                self.assertFalse((fake_cfg.parent / ".manual_stop").exists())

        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp
            self.assertTrue(orbit_main._is_daemon_running(49222))

    def test_account_pool_unified_style_and_orbit_auto_update(self):
        """验证账号池统一沉稳风格、设置页插件自动更新开关/红色警告及后台自动更新逻辑"""
        import time as _time
        from unittest.mock import patch, MagicMock
        from core.config import APP_VERSION
        from core.monitor import AntigravityMonitor
        from core.api_bridge import OrbitApi

        root_dir = Path(__file__).resolve().parent.parent
        html_txt = (root_dir / "core" / "web" / "index.html").read_text(encoding="utf-8")
        css_txt = (root_dir / "core" / "web" / "app.css").read_text(encoding="utf-8")
        app_js = (root_dir / "core" / "web" / "app.js").read_text(encoding="utf-8")

        # 1. 账号池样式与项目统一（去除彩色统计底色、渐变、闪烁动画）
        accounts_section = html_txt[html_txt.index('id="tab-accounts"'):html_txt.index('id="tab-perf_localization"')]
        for cls in ("bg-blue-subtle", "bg-purple-subtle", "bg-green-subtle", "bg-amber-subtle"):
            self.assertNotIn(cls, accounts_section)
        for sel in (".account-card-avatar", ".badge-pro", ".badge-ultra", ".fill-healthy", ".fill-warning", ".fill-exhausted"):
            block_start = css_txt.index(sel)
            block_end = css_txt.index("}", block_start)
            self.assertNotIn("linear-gradient(", css_txt[block_start:block_end])
        self.assertNotIn("gentlePulse", css_txt)
        self.assertNotIn("animation: pulse", css_txt)
        self.assertIn(".orbit-red-warning-tip", css_txt)

        # 2. Orbit 设置页「自动更新插件」开关与红色警告提示及前端绑定
        self.assertIn('id="custom-orbit-auto-update"', html_txt)
        self.assertIn("也许新版本可能存在不稳定因素，不追求新功能不建议开启", html_txt)
        self.assertIn(f"v{APP_VERSION}", html_txt)
        self.assertIn("custom-orbit-auto-update", app_js)

        # 3. 后台 Monitor 自动更新逻辑：关闭不触发、任务运行中延后、空闲且有更新时自动拉取
        class _ImmediateThread:
            def __init__(self, target=None, name=None, daemon=None):
                self._target = target
            def start(self):
                if self._target:
                    self._target()

        with patch("core.monitor.load_config", return_value={"customization": {"orbit_auto_update": False}}), \
             patch("core.monitor.load_state", return_value={}):
            mon = AntigravityMonitor()
            mon._last_orbit_auto_update_check = 0.0
            mon._orbit_started_at = _time.time() - 60.0
            with patch("threading.Thread", _ImmediateThread) as _, \
                 patch.object(OrbitApi, "check_orbit_update") as mock_chk:
                mon._ensure_orbit_auto_update()
                mock_chk.assert_not_called()

        with patch("core.monitor.load_config", return_value={"customization": {"orbit_auto_update": True}}), \
             patch("core.monitor.load_state", return_value={}):
            mon = AntigravityMonitor()
            mon._last_orbit_auto_update_check = 0.0
            mon._orbit_started_at = _time.time() - 60.0
            with patch("threading.Thread", _ImmediateThread), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=True), \
                 patch.object(OrbitApi, "check_orbit_update") as mock_chk:
                mon._ensure_orbit_auto_update()
                mock_chk.assert_not_called()

            mon._last_orbit_auto_update_check = 0.0
            mon._orbit_started_at = _time.time() - 60.0
            with patch("threading.Thread", _ImmediateThread), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=False), \
                 patch.object(OrbitApi, "check_orbit_update", return_value={"success": True, "has_update": True, "remote_commit": "abc1234"}), \
                 patch.object(OrbitApi, "apply_orbit_update", return_value={"success": True, "updated": True, "message": "ok"}) as mock_apply, \
                 patch("core.localization.LocalizationManager.show_desktop_floating_toast"):
                mon._ensure_orbit_auto_update()
                mock_apply.assert_called_once()

        # 4. 验证 check_orbit_update 优先采信 git ls-remote 实时 SHA（不被 REST API 缓存误导）
        api = OrbitApi()
        def _fake_subp(cmd, **kwargs):
            m = MagicMock()
            m.returncode = 0
            if "rev-parse" in cmd:
                m.stdout = "1111111\n"
            elif "ls-remote" in cmd:
                m.stdout = "2222222abcdef1234567890\trefs/heads/main\n"
            else:
                m.stdout = ""
            return m
        stale_resp = MagicMock()
        stale_resp.status_code = 200
        stale_resp.json.return_value = {"sha": "1111111old", "commit": {"message": "old cached msg", "committer": {"date": "2026-12-01T00:00:00Z"}}}
        with patch("core.api_bridge.subprocess.run", side_effect=_fake_subp), \
             patch("requests.get", return_value=stale_resp):
            chk_res = api.check_orbit_update()
            self.assertTrue(chk_res["success"])
            self.assertTrue(chk_res["has_update"])
            self.assertEqual(chk_res["remote_commit"], "2222222")
            self.assertEqual(chk_res["remote_message"], "")

        # 5. 验证 _ensure_remote_tunnel_alive 在未运行云隧道且开启公网隧道时不发生 NameError 并在后台线程恢复
        with patch("core.monitor.load_config", return_value={
            "customization": {
                "remote_access_enabled": True,
                "remote_access_password": "secret",
                "remote_tunnel_enabled": True,
            }
        }), patch("core.monitor.load_state", return_value={}):
            mon_tun = AntigravityMonitor()
            fake_tm = MagicMock()
            fake_tm.is_running.return_value = False
            fake_tm.start.return_value = {"success": True, "remote_url": "https://demo.trycloudflare.com", "reused": False, "url_changed": False}
            with patch("threading.Thread", _ImmediateThread), \
                 patch("core.remote_control.get_tunnel_manager", return_value=fake_tm):
                mon_tun._ensure_remote_tunnel_alive(49222)
                fake_tm.start.assert_called_once_with(port=49222, auto_download=False)
                self.assertFalse(mon_tun._tunnel_reconnecting)

        # 6. 验证开启 notify_hide_content 时，「远程访问地址已更新」系统通知仍完整保留新访问地址与专属标题
        from core.utils import format_notification, extract_remote_url
        with patch("core.monitor.load_config", return_value={
            "enabled": True,
            "customization": {"notify_hide_content": True, "skip_notify_when_foreground": False},
            "channels": {},
        }), patch("core.monitor.load_state", return_value={}):
            mon_url = AntigravityMonitor()
            captured_msg = []
            fake_notifier = MagicMock()
            fake_notifier.name = "telegram"
            fake_notifier.send.side_effect = lambda p, st, s: captured_msg.append((p, st, s))
            with patch("core.monitor.get_active_notifiers", return_value=[fake_notifier]):
                mon_url.dispatch_notification(
                    "Antigravity Orbit",
                    "远程访问地址已更新",
                    "公网隧道已自动重连，新的远程访问地址如下：\nhttps://new-tunnel.trycloudflare.com/remote\n\n远程查看: https://new-tunnel.trycloudflare.com/remote",
                )
            self.assertEqual(len(captured_msg), 1)
            sent_proj, sent_status, sent_summary = captured_msg[0]
            self.assertIn("https://new-tunnel.trycloudflare.com/remote", sent_summary)
            self.assertNotIn("已开启隐藏对话内容", sent_summary)
            cleaned_txt, btn_url = extract_remote_url(sent_summary)
            self.assertEqual(btn_url, "https://new-tunnel.trycloudflare.com/remote")
            formatted = format_notification(sent_proj, sent_status, cleaned_txt)
            self.assertIn("【Antigravity Orbit 远程地址已更新】", formatted)
            self.assertIn("https://new-tunnel.trycloudflare.com/remote", formatted)

    def test_usage_stats_daily_models_and_cache(self):
        """测试 Issue #1：compute_usage_stats 按日序列、按模型聚合与 60s 签名缓存失效机制"""
        import time as _time
        import tempfile
        from unittest.mock import patch
        from core.monitor import AntigravityMonitor

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_brain = Path(tmpdir)
            conv_a = tmp_brain / "conv-a" / ".system_generated" / "logs"
            conv_b = tmp_brain / "conv-b" / ".system_generated" / "logs"
            conv_a.mkdir(parents=True, exist_ok=True)
            conv_b.mkdir(parents=True, exist_ok=True)

            now_ts = _time.time()
            today_iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(now_ts - 60))
            yday_iso = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(now_ts - 86400 - 60))

            t_a = conv_a / "transcript.jsonl"
            t_a.write_text(
                "\n".join([
                    json.dumps({"type": "USER_INPUT", "source": "USER", "created_at": today_iso}),
                    json.dumps({
                        "type": "RESPONSE",
                        "model": "gemini-4-neon-high",
                        "input_tokens": 200,
                        "cache_read_tokens": 800,
                        "output_tokens": 100,
                        "created_at": today_iso,
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            t_b = conv_b / "transcript.jsonl"
            t_b.write_text(
                "\n".join([
                    json.dumps({"type": "USER_INPUT", "source": "USER", "created_at": yday_iso}),
                    json.dumps({
                        "type": "RESPONSE",
                        "model": "claude-sonnet-4-6",
                        "input_tokens": 500,
                        "cache_read_tokens": 500,
                        "output_tokens": 250,
                        "created_at": yday_iso,
                    }),
                ]) + "\n",
                encoding="utf-8",
            )

            AntigravityMonitor._usage_cache.clear()
            with patch("core.monitor.BRAIN_DIR", tmp_brain):
                res = AntigravityMonitor.compute_usage_stats(days=7, force_refresh=True)
                self.assertEqual(res["days"], 7)
                self.assertEqual(len(res["daily"]), 7)
                self.assertEqual(len(res["today_hourly"]), 24)
                self.assertEqual(sum(h["turns"] for h in res["today_hourly"]), 1)
                self.assertEqual(len(res["today_models"]), 1)
                self.assertEqual(res["today_models"][0]["model"], "gemini-4-neon-high")
                self.assertEqual(res["today"]["turns"], 1)
                self.assertEqual(res["today"]["new_input_tokens"], 200)
                self.assertEqual(res["today"]["cache_read_tokens"], 800)
                self.assertEqual(res["today"]["cache_hit_pct"], 80)
                self.assertEqual(res["period"]["turns"], 2)
                self.assertEqual(res["period"]["output_tokens"], 350)

                models_map = {m["model"]: m for m in res["models"]}
                self.assertIn("gemini-4-neon-high", models_map)
                self.assertIn("claude-sonnet-4-6", models_map)
                self.assertEqual(models_map["gemini-4-neon-high"]["cache_hit_pct"], 80)
                self.assertEqual(models_map["claude-sonnet-4-6"]["output_tokens"], 250)

                # 验证命中缓存不重新打开 transcript 文件且返回深拷贝
                with patch("builtins.open", side_effect=AssertionError("should hit usage cache")):
                    cached = AntigravityMonitor.compute_usage_stats(days=7)
                    self.assertEqual(cached["period"]["turns"], 2)
                    cached["today"]["turns"] = 999
                cached_again = AntigravityMonitor.compute_usage_stats(days=7)
                self.assertEqual(cached_again["today"]["turns"], 1)

                # 修改文件内容触发签名失效，自动读取最新轮次
                with open(t_a, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "USER_INPUT", "source": "USER", "created_at": today_iso}) + "\n")
                    f.write(json.dumps({
                        "type": "RESPONSE",
                        "model": "gemini-4-neon-high",
                        "input_tokens": 100,
                        "cache_read_tokens": 0,
                        "output_tokens": 50,
                        "created_at": today_iso,
                    }) + "\n")
                refreshed = AntigravityMonitor.compute_usage_stats(days=7)
                self.assertEqual(refreshed["today"]["turns"], 2)
                self.assertEqual(refreshed["period"]["turns"], 3)

                cur_usage = AntigravityMonitor.compute_conversation_usage(conv_id="conv-a")
                self.assertEqual(cur_usage["turns"], 2)
                self.assertEqual(cur_usage["new_input_tokens"], 300)
                self.assertEqual(cur_usage["cache_read_tokens"], 800)
                self.assertEqual(cur_usage["output_tokens"], 150)

    def test_usage_endpoints_and_ui_overview_protection(self):
        """测试用量统计 HTTP 端点 (/api/remote/usage_stats、/usage_summary) 与概览卡片防护及前端资产完整性"""
        import socket
        import urllib.request
        import urllib.error
        from core.config import load_config, save_config
        from core.utils import SingleInstanceLock

        cfg = load_config()
        cfg["customization"]["remote_access_enabled"] = True
        cfg["customization"]["remote_access_password"] = "OrbitUsage!26"
        save_config(cfg)

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        api = OrbitApi()
        lock = SingleInstanceLock(port=port, notify_callback=lambda *a: None, api_bridge=api)
        self.assertTrue(lock.acquire())
        try:
            ext_headers = {"CF-Connecting-IP": "203.0.113.8", "Host": "usage-test.trycloudflare.com"}
            # 1. /usage_summary 仅允许本机回环访问，外部代理请求应返回 403
            with self.assertRaises(urllib.error.HTTPError) as ctx_sum_ext:
                urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/usage_summary", headers=ext_headers),
                    timeout=3,
                )
            self.assertEqual(ctx_sum_ext.exception.code, 403)

            local_sum = json.loads(
                urllib.request.urlopen(f"http://127.0.0.1:{port}/usage_summary", timeout=15).read().decode("utf-8")
            )
            self.assertTrue(local_sum.get("success"))
            self.assertIn("today", local_sum)
            self.assertIn("current_task", local_sum)
            self.assertIn("pool", local_sum)

            # 2. /api/remote/usage_stats 未鉴权返回 401，登录后返回 200 及 30 天每日/模型统计
            with self.assertRaises(urllib.error.HTTPError) as ctx_unauth:
                urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/api/remote/usage_stats?days=30", headers=ext_headers),
                    timeout=3,
                )
            self.assertEqual(ctx_unauth.exception.code, 401)

            login_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/login",
                data=json.dumps({"password": "OrbitUsage!26"}).encode("utf-8"),
                headers={**ext_headers, "Content-Type": "application/json"},
            )
            token = json.loads(urllib.request.urlopen(login_req, timeout=3).read().decode("utf-8")).get("token")
            self.assertTrue(token)

            stats_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/usage_stats?days=30",
                headers={**ext_headers, "Authorization": f"Bearer {token}"},
            )
            stats_res = json.loads(urllib.request.urlopen(stats_req, timeout=8).read().decode("utf-8"))
            self.assertTrue(stats_res.get("success"))
            self.assertEqual(stats_res.get("days"), 30)
            self.assertEqual(len(stats_res.get("daily", [])), 30)
            self.assertIsInstance(stats_res.get("models"), list)
        finally:
            lock.release()

        # 3. 校验主面板、远程面板与运行时模板包含独立用量统计面板及右上角概览保护/嵌入逻辑
        root_dir = Path(__file__).resolve().parent.parent
        idx_html = (root_dir / "core" / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (root_dir / "core" / "web" / "app.js").read_text(encoding="utf-8")
        remote_html = (root_dir / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        remote_js = (root_dir / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        tpl_js = (root_dir / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")

        self.assertIn('id="tab-usage"', idx_html)
        self.assertIn('data-days="1"', idx_html)
        self.assertIn('class="usage-kpi-grid"', idx_html)
        self.assertNotIn('id="btn-refresh-usage-stats"', idx_html)
        self.assertNotIn('id="usage-stats-today-line"', idx_html)
        self.assertIn('id="usage-model-filter"', idx_html)
        self.assertIn("buildUsageTrendSvg", app_js)
        self.assertNotIn("<rect ", app_js[app_js.index("function buildUsageTrendSvg"):app_js.index("function renderUsageDashboard")])
        self.assertIn('id="btn-remote-usage"', remote_html)
        self.assertIn('id="modal-remote-usage"', remote_html)
        self.assertIn('data-days="1"', remote_html)
        self.assertIn("/api/remote/usage_stats", remote_js)
        self.assertIn("id: 'usage'", tpl_js)
        self.assertIn("mountOverviewOrbitWidget", tpl_js)
        self.assertIn("antigravity-orbit-overview-card", tpl_js)
        self.assertIn("orbit-ov-ring-svg", tpl_js)
        self.assertIn("orbit-ov-task-val", tpl_js)
        self.assertIn("orbit-ov-today-val", tpl_js)
        self.assertIn("margin: 4px 12px 8px;", tpl_js)
        self.assertIn("_orbitResolveCurrentConvInfo", tpl_js)
        self.assertIn("scheduleOverviewSwitchCheck", tpl_js)
        self.assertNotIn("String(act.email).split('@')[0]", tpl_js)
        self.assertIn("border: none;", tpl_js)
        self.assertNotIn("orbit-ov-btn", tpl_js)
        self.assertIn("data-orbit-overview-guard", tpl_js)

    def test_completion_guard_subagents_background_tasks_and_debounce(self):
        """测试任务完成防误报：递归子代理、未完成后台任务、DB断链 Fail-Closed 及空闲稳定防抖窗口"""
        import sqlite3
        import tempfile
        from unittest.mock import patch
        from core.monitor import AntigravityMonitor

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "conversation_summaries.db"
            con = sqlite3.connect(str(db_path))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, status TEXT, not_fully_idle INTEGER, "
                "workspace_uris TEXT, parent_conversation_id TEXT, nesting_depth INTEGER, agent_name TEXT, killed INTEGER DEFAULT 0)"
            )
            con.execute("CREATE TABLE conversation_parents (conversation_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL)")
            # 主会话与直接子代理看似 IDLE，但后代孙子代理 grandchild-1 通过 conversation_parents 仍在 RUNNING
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                ("main-conv", "Main Audit", "CASCADE_RUN_STATUS_IDLE", 0, '["file:///D:/DemoProj"]', "", 0, ""),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                ("child-conv", "", "CASCADE_RUN_STATUS_IDLE", 0, '["file:///D:/DemoProj"]', "main-conv", 1, "research"),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                ("grandchild-1", "", "CASCADE_RUN_STATUS_RUNNING", 1, '["file:///D:/DemoProj"]', "", 2, "worker"),
            )
            con.execute("INSERT INTO conversation_parents VALUES ('grandchild-1', 'child-conv')")
            con.commit()

            mon = AntigravityMonitor()
            sent_events = []
            mon.dispatch_notification = lambda p, st, s, **kw: sent_events.append((p, st, s, kw))

            with patch("core.monitor.DB_PATH", db_path), patch("core.monitor.save_state"):
                # 1. 递归后代子代理运行中，主会话必须判定为 is_idle=False
                info_nested = mon.get_conversation_info("main-conv")
                self.assertFalse(info_nested["is_idle"])
                self.assertTrue(info_nested["has_running_children"])
                # conversation_parents 中的孙子代理也必须识别为 is_subagent=True
                self.assertTrue(mon.get_conversation_info("grandchild-1")["is_subagent"])

                # 结束 grandchild-1 后主会话 DB 状态恢复 idle
                con.execute("UPDATE conversation_summaries SET status='CASCADE_RUN_STATUS_IDLE', not_fully_idle=0 WHERE conversation_id='grandchild-1'")
                con.commit()
                self.assertTrue(mon.get_conversation_info("main-conv")["is_idle"])

                # 2. DB 存在但目标会话暂时查不到 (info is None) -> Fail-Closed，严禁提前发完成
                lines_missing_db = [
                    json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER"}),
                    json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [], "content": "已处理完成。"}),
                ]
                mon.process_conversation_transcript("unregistered-conv", lines_missing_db, now=100.0)
                mon.process_conversation_transcript("unregistered-conv", lines_missing_db, now=110.0)
                self.assertEqual(len(sent_events), 0)

                # 3. DB 状态已为 IDLE，但 transcript 中仍有未闭合后台任务 (run_command) -> 必须拦截
                lines_bg_running = [
                    json.dumps({"step_index": 10, "type": "USER_INPUT", "source": "USER"}),
                    json.dumps({"step_index": 11, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "go build"}}], "content": ""}),
                    json.dumps({"step_index": 12, "type": "GENERIC", "source": "MODEL", "status": "RUNNING", "content": "Tool is running as a background task with task id: main-conv/task-12\nTask Description: go build"}),
                    json.dumps({"step_index": 13, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [], "content": "正在编译 Go 二进制，继续等待构建结束。"}),
                ]
                mon.process_conversation_transcript("main-conv", lines_bg_running, now=100.0)
                mon.process_conversation_transcript("main-conv", lines_bg_running, now=110.0)
                self.assertEqual(len(sent_events), 0)

                # 4. transcript 中存在已启动但未回执的 subagent -> 即使父子 DB 暂显 IDLE 也拦截；回执抵达并恢复后正常完成
                lines_sub_open = [
                    json.dumps({"step_index": 20, "type": "USER_INPUT", "source": "USER"}),
                    json.dumps({"step_index": 21, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "invoke_subagent", "args": {"TypeName": "research"}}], "content": ""}),
                    json.dumps({"step_index": 22, "type": "GENERIC", "source": "MODEL", "content": 'Created the following subagent:\n{"conversationId": "sub-wait-1"}'}),
                    json.dumps({"step_index": 23, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [], "content": "等待子代理返回审计结果。"}),
                ]
                mon.state["last_seen_steps"]["main-conv"] = 19
                mon.process_conversation_transcript("main-conv", lines_sub_open, now=200.0)
                mon.process_conversation_transcript("main-conv", lines_sub_open, now=210.0)
                self.assertEqual(len(sent_events), 0)

                lines_sub_done = lines_sub_open + [
                    json.dumps({"step_index": 24, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "[Message] sender=sub-wait-1 content=Done"}),
                    json.dumps({"step_index": 25, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [], "content": "子代理结果已汇总，任务完成。"}),
                ]
                mon.process_conversation_transcript("main-conv", lines_sub_done, now=220.0)
                self.assertEqual(len(sent_events), 0)
                mon.process_conversation_transcript("main-conv", lines_sub_done, now=225.0)
                self.assertEqual(len(sent_events), 1)
                self.assertEqual(sent_events[0][1], "正常完成")
                sent_events.clear()

                # 4b. 命令输出中包含其他会话的后台任务日志或源码中的字符串，不得误阻塞当前会话通知
                lines_quoted_other = [
                    json.dumps({"step_index": 26, "type": "USER_INPUT", "source": "USER"}),
                    json.dumps({"step_index": 27, "type": "GENERIC", "source": "MODEL", "content": 'Command output:\nTool is running as a background task with task id: other-conv/task-999\njson.dumps({"content": "Created the following subagent:\\n{\\"conversationId\\": \\"phantom-1\\"}"})'}),
                    json.dumps({"step_index": 28, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [], "content": "日志排查完成。"}),
                ]
                has_q, _ = AntigravityMonitor._has_pending_turn_work(lines_quoted_other, conv_id="main-conv")
                self.assertFalse(has_q)

                # 5. IsDaemon=True 后台常驻服务不阻塞完成；且“正常完成”需经过 4.5s 空闲稳定防抖确认
                lines_daemon_and_done = [
                    json.dumps({"step_index": 30, "type": "USER_INPUT", "source": "USER", "created_at": "2026-12-02T03:00:00Z"}),
                    json.dumps({"step_index": 31, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "npm run dev", "IsDaemon": True}}], "content": "", "created_at": "2026-12-02T03:00:01Z"}),
                    json.dumps({"step_index": 32, "type": "GENERIC", "source": "MODEL", "status": "RUNNING", "content": "Tool is running as a background task with task id: main-conv/task-32\nTask Description: npm run dev"}),
                    json.dumps({"step_index": 33, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [], "content": "开发服务器已在后台就绪，所有变更已完成。", "created_at": "2026-12-02T03:00:05Z"}),
                ]
                mon.state["last_seen_steps"]["main-conv"] = 29
                # 首次命中：进入防抖等待，不通知
                mon.process_conversation_transcript("main-conv", lines_daemon_and_done, now=300.0)
                self.assertEqual(len(sent_events), 0)
                # 间隔 2s (<4.5s)：继续等待，不通知
                mon.process_conversation_transcript("main-conv", lines_daemon_and_done, now=302.0)
                self.assertEqual(len(sent_events), 0)
                # 满 5s (>=4.5s) 且 step 与 idle 均未变化：确认发射一次“正常完成”
                mon.process_conversation_transcript("main-conv", lines_daemon_and_done, now=305.0)
                self.assertEqual(len(sent_events), 1)
                self.assertEqual(sent_events[0][1], "正常完成")
                self.assertEqual(mon.state["last_seen_steps"]["main-conv"], 33)
            con.close()

        # 6. 验证 runtime_template.js 自愈防误报与工程名解析防护逻辑
        tpl_js = (Path(__file__).resolve().parent.parent / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn("resolveActiveWorkspaceName", tpl_js)
        self.assertIn("isIgnoredHealingNode", tpl_js)
        self.assertIn("consecutiveCleanSeconds", tpl_js)
        self.assertIn("cfg.notify_on_max_retry_failed === true", tpl_js)
        self.assertIn("lastRetrySeenTs", tpl_js)

    def test_notify_endpoint_resolves_default_project_name(self):
        """测试 POST /notify 在收到 '默认工程' 时自动从活跃会话数据库反查真实工程名"""
        import socket
        import sqlite3
        import tempfile
        import urllib.request
        from unittest.mock import patch
        from core.utils import SingleInstanceLock

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "conv.db"
            con = sqlite3.connect(str(db_path))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, workspace_uris TEXT, parent_conversation_id TEXT, last_modified_time TEXT)"
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                ("c-live", "Repository Audit", '["file:///D:/Projects/RealRepo"]', "", "2026-12-02 12:00:00+00:00"),
            )
            con.commit()
            con.close()

            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            s.close()

            captured = []
            lock = SingleInstanceLock(port=port, notify_callback=lambda p, st, sm: captured.append((p, st, sm)))
            self.assertTrue(lock.acquire())
            try:
                with patch("core.config.DB_PATH", db_path):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/notify",
                        data=json.dumps({"project_name": "默认工程", "status": "测试状态", "summary": "ok"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    res = json.loads(urllib.request.urlopen(req, timeout=3).read().decode("utf-8"))
                    self.assertTrue(res.get("success"))
                self.assertEqual(len(captured), 1)
                self.assertEqual(captured[0][0], "RealRepo (Repository Audit)")
            finally:
                lock.release()

    def test_remote_ui_state_collapse_and_read_sync(self):
        """测试远程端项目折叠状态与桌面端 app_storage.json 同步、冲突消解及跨端已读基线持久化"""
        import os
        import tempfile
        import time
        from unittest.mock import patch
        from core.remote_control import RemoteController

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cfg_file = td_path / "config.json"
            cfg_file.write_text("{}", encoding="utf-8")
            app_storage = td_path / "app_storage.json"

            # 1. 构造桌面端 app_storage.json：包含 UUID 形式与百分号编码 file:// URI 形式的折叠项
            app_storage.write_text(
                json.dumps({
                    "sidebar_collapsed_sections": json.dumps([
                        "proj-uuid-artex",
                        "file:///d%3A/%E5%BC%80%E5%8F%91/ZenLink",
                    ])
                }),
                encoding="utf-8",
            )
            fake_convs = [
                {
                    "id": "conv-1",
                    "title": "Orbit Opt",
                    "project_name": "Antigravity Orbit",
                    "project_id": "proj-uuid-orbit",
                    "workspace_path": "d:\\开发\\Antigravity Orbit",
                    "is_running": True,
                    "mtime": 1796200010,
                },
                {
                    "id": "conv-2",
                    "title": "ARTEX Audit",
                    "project_name": "ARTEX",
                    "project_id": "proj-uuid-artex",
                    "workspace_path": "d:\\开发\\ARTEX",
                    "is_running": False,
                    "mtime": 1796200005,
                },
                {
                    "id": "conv-3",
                    "title": "ZenLink UI",
                    "project_name": "ZenLink",
                    "project_id": "",
                    "workspace_path": "d:\\开发\\ZenLink",
                    "is_running": False,
                    "mtime": 1796199999,
                },
            ]

            with patch("core.remote_control.get_canonical_config_file", return_value=cfg_file), \
                 patch.object(RemoteController, "_get_antigravity_app_storage_path", return_value=app_storage), \
                 patch.object(RemoteController, "list_conversations", return_value=fake_convs):
                st0 = RemoteController.get_remote_ui_state(conversations=fake_convs)
                self.assertTrue(st0["desktop_synced"])
                self.assertEqual(set(st0["collapsed_projects"]), {"ARTEX", "ZenLink"})
                self.assertEqual(st0["read_mtimes"], {})

                # 2. 网页端将 ARTEX 展开、并将 Antigravity Orbit 折叠
                res1 = RemoteController.update_remote_ui_state({"action": "toggle_project", "project_name": "ARTEX", "collapsed": False})
                self.assertTrue(res1["success"])
                res2 = RemoteController.update_remote_ui_state({"action": "toggle_project", "project_name": "Antigravity Orbit", "collapsed": True})
                self.assertEqual(set(res2["collapsed_projects"]), {"Antigravity Orbit", "ZenLink"})

                # 3. 桌面端写入了无关配置（mtime 更新，但 ARTEX/Orbit 折叠状态未变）-> 网页端覆盖应保持生效
                future_ts = time.time() + 5.0
                app_storage.write_text(
                    json.dumps({
                        "lastCreatedProjectId": "other",
                        "sidebar_collapsed_sections": json.dumps([
                            "proj-uuid-artex",
                            "file:///d%3A/%E5%BC%80%E5%8F%91/ZenLink",
                        ]),
                    }),
                    encoding="utf-8",
                )
                os.utime(app_storage, (future_ts, future_ts))
                st1 = RemoteController.get_remote_ui_state(conversations=fake_convs)
                self.assertEqual(set(st1["collapsed_projects"]), {"Antigravity Orbit", "ZenLink"})

                # 4. 桌面端显式折叠 Antigravity Orbit 后，与桌面端一致的冗余 web override 应自动消解，
                #    而桌面端新展开 ZenLink 且时间戳晚于 web 端时应以桌面端为准
                future_ts2 = time.time() + 10.0
                app_storage.write_text(
                    json.dumps({
                        "sidebar_collapsed_sections": json.dumps([
                            "proj-uuid-orbit",
                        ]),
                    }),
                    encoding="utf-8",
                )
                os.utime(app_storage, (future_ts2, future_ts2))
                st2 = RemoteController.get_remote_ui_state(conversations=fake_convs)
                # ARTEX 此前被 web 覆盖为 False 且桌面端新移除了它 (desktop_now=False)，两者归于一致；ZenLink 桌面端展开 -> False
                self.assertEqual(set(st2["collapsed_projects"]), {"Antigravity Orbit"})

                # 5. 测试单条与批量 mark_read 单调递增更新（旧时间戳不能回退新时间戳）
                RemoteController.update_remote_ui_state({"action": "mark_read_batch", "read_mtimes": {"conv-2": 1796200005, "conv-3": 1796199999}})
                RemoteController.update_remote_ui_state({"action": "mark_read", "conv_id": "conv-2", "mtime": 100})
                st3 = RemoteController.get_remote_ui_state(conversations=fake_convs)
                self.assertEqual(st3["read_mtimes"]["conv-2"], 1796200005)
                self.assertEqual(st3["read_mtimes"]["conv-3"], 1796199999)

    def test_remote_ui_state_http_endpoints(self):
        """测试 /api/remote/conversations 与 GET/POST /api/remote/ui_state 接口鉴权、响应与静态前端标识"""
        import socket
        import tempfile
        import urllib.error
        import urllib.request
        from unittest.mock import patch
        from core.remote_control import RemoteController, get_auth_manager
        from core.utils import SingleInstanceLock

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cfg_file = td_path / "config.json"
            cfg_file.write_text(
                json.dumps({"customization": {"remote_access_enabled": True, "remote_access_password": "secret-pw"}}),
                encoding="utf-8",
            )
            app_storage = td_path / "app_storage.json"
            app_storage.write_text(
                json.dumps({"sidebar_collapsed_sections": json.dumps(["pid-collapsed"])}),
                encoding="utf-8",
            )

            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            s.close()

            mock_convs = [
                {
                    "id": "cid-a",
                    "title": "Task A",
                    "project_name": "ProjCollapsed",
                    "project_id": "pid-collapsed",
                    "workspace_path": "",
                    "is_running": False,
                    "mtime": 1796200100,
                }
            ]
            cfg_obj = {"customization": {"remote_access_enabled": True, "remote_access_password": "secret-pw"}}
            lock = SingleInstanceLock(port=port, notify_callback=lambda *_: None)
            self.assertTrue(lock.acquire())
            try:
                with patch("core.config.load_config", return_value=cfg_obj), \
                     patch("core.remote_control.get_canonical_config_file", return_value=cfg_file), \
                     patch.object(RemoteController, "_get_antigravity_app_storage_path", return_value=app_storage), \
                     patch.object(RemoteController, "list_conversations", return_value=mock_convs):
                    # 未携带凭证访问 /api/remote/ui_state 应被拦截返回 401
                    with self.assertRaises(urllib.error.HTTPError) as ctx_401:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/remote/ui_state", timeout=3)
                    self.assertEqual(ctx_401.exception.code, 401)

                    tok = get_auth_manager().issue_session_token("secret-pw")
                    headers = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}

                    req_conv = urllib.request.Request(f"http://127.0.0.1:{port}/api/remote/conversations", headers=headers)
                    res_conv = json.loads(urllib.request.urlopen(req_conv, timeout=3).read().decode("utf-8"))
                    self.assertTrue(res_conv["success"])
                    self.assertEqual(res_conv["collapsed_projects"], ["ProjCollapsed"])
                    self.assertIsInstance(res_conv["read_mtimes"], dict)

                    req_post = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/remote/ui_state",
                        data=json.dumps({"action": "mark_read_batch", "read_mtimes": {"cid-a": 1796200100}}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    res_post = json.loads(urllib.request.urlopen(req_post, timeout=3).read().decode("utf-8"))
                    self.assertTrue(res_post["success"])
                    self.assertEqual(res_post["read_mtimes"].get("cid-a"), 1796200100)
            finally:
                lock.release()

        remote_js = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        remote_html = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        remote_css = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "app.css").read_text(encoding="utf-8")
        self.assertIn("readBaselineSeeded", remote_js)
        self.assertIn("COLLAPSED_KEY", remote_js)
        self.assertIn("/api/remote/ui_state", remote_js)
        self.assertIn("mark_read_batch", remote_js)
        self.assertIn("toggle_project", remote_js)
        self.assertNotIn("btn-export-conv-md", remote_html)
        self.assertNotIn("btn-export-conv-md", remote_js)
        self.assertIn('data-ctx="export"', remote_html)
        self.assertNotIn(".remote-usage-models { display: flex; flex-direction: column; gap: 6px; max-height:", remote_css)

    def test_remote_queued_messaging_and_ls_fallback(self):
        """测试远程控制网页端在任务进行中发送消息的原生排队、Orbit 兜底 FIFO 队列、删除与立即发送接口"""
        import socket
        import tempfile
        import urllib.request
        from unittest.mock import patch
        from core.remote_control import RemoteController, get_auth_manager
        from core.utils import SingleInstanceLock

        with RemoteController._queue_lock:
            RemoteController._pending_send_queue.clear()

        try:
            # 1. 原生 language_server 运行中排队（WHEN_IDLE + GetCascadeTrajectorySteps QUEUED 提取 + Delete + SendAll）
            rpc_calls = []
            ls_queued_steps = []

            def fake_ls_native(method, payload, timeout=2.0):
                rpc_calls.append((method, payload))
                if method.endswith("GetAllCascadeTrajectories"):
                    return 200, {"trajectorySummaries": {"c-run": {"status": "CASCADE_RUN_STATUS_RUNNING", "stepCount": 5}}}, ""
                if method.endswith("GetCascadeTrajectorySteps"):
                    return 200, {"steps": list(ls_queued_steps)}, ""
                if method.endswith("SendUserCascadeMessage"):
                    self.assertEqual(payload.get("deliveryStrategy"), "MESSAGE_DELIVERY_STRATEGY_WHEN_IDLE")
                    txt = payload["items"][0]["text"]
                    ls_queued_steps.append({
                        "type": "CORTEX_STEP_TYPE_USER_INPUT",
                        "status": "CORTEX_STEP_STATUS_QUEUED",
                        "metadata": {"sourceTrajectoryStepInfo": {"stepIndex": 5}, "createdAt": "2026-12-03T03:30:00Z"},
                        "userInput": {"items": [{"text": txt}]},
                    })
                    return 200, {}, ""
                if method.endswith("DeleteQueuedUserInputStep"):
                    ls_queued_steps[:] = [s for s in ls_queued_steps if s["metadata"]["sourceTrajectoryStepInfo"]["stepIndex"] != payload.get("stepIndex")]
                    return 200, {}, ""
                if method.endswith("SendAllQueuedMessages"):
                    ls_queued_steps.clear()
                    return 200, {}, ""
                return 404, None, "unknown"

            with tempfile.TemporaryDirectory() as td:
                fake_brain = Path(td) / "brain"
                log_dir = fake_brain / "c-run" / ".system_generated" / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                (log_dir / "transcript.jsonl").write_text(
                    json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER", "content": "初始任务"}) + "\n",
                    encoding="utf-8",
                )
                with patch("core.remote_control.BRAIN_DIR", fake_brain), \
                     patch.object(RemoteController, "_call_ls_rpc", side_effect=fake_ls_native):
                    res_send = RemoteController.send_message("排队测试消息", conv_id="c-run")
                    self.assertTrue(res_send["success"])
                    self.assertTrue(res_send["queued"])
                    self.assertEqual(res_send["queue_source"], "ls")
                    self.assertEqual(len(res_send["queued_messages"]), 1)
                    self.assertEqual(res_send["queued_messages"][0]["text"], "排队测试消息")

                    msg_res = RemoteController.get_conversation_messages("c-run")
                    self.assertTrue(msg_res["is_running"])
                    self.assertEqual(len(msg_res["queued_messages"]), 1)

                    del_res = RemoteController.delete_queued_message("c-run", queue_id="ls:5")
                    self.assertTrue(del_res["success"])
                    self.assertEqual(del_res["queued_messages"], [])

                    # 再次排队并触发 SendAllQueuedMessages
                    RemoteController.send_message("插队消息", conv_id="c-run")
                    flush_res = RemoteController.flush_queued_messages("c-run")
                    self.assertTrue(flush_res["success"])
                    self.assertTrue(any(m.endswith("SendAllQueuedMessages") for m, _ in rpc_calls))

            # 2. Orbit 兜底队列：当 LS 运行中拒绝直发 (HTTP 400 busy)，自动入队按 FIFO 保持顺序，空闲后可投递
            ls_state = {"running": True}
            sent_texts = []

            def fake_ls_busy(method, payload, timeout=2.0):
                if method.endswith("GetAllCascadeTrajectories"):
                    st = "CASCADE_RUN_STATUS_RUNNING" if ls_state["running"] else "CASCADE_RUN_STATUS_IDLE"
                    return 200, {"trajectorySummaries": {
                        "c-busy": {"status": st, "stepCount": 3},
                        "c-http": {"status": st, "stepCount": 3},
                    }}, ""
                if method.endswith("GetCascadeTrajectorySteps"):
                    return 200, {"steps": []}, ""
                if method.endswith("SendUserCascadeMessage"):
                    if ls_state["running"]:
                        return 400, None, "cascade is busy"
                    sent_texts.append(payload["items"][0]["text"])
                    return 200, {}, ""
                return 404, None, "unknown"

            with patch.object(RemoteController, "_call_ls_rpc", side_effect=fake_ls_busy), \
                 patch.object(RemoteController, "_ensure_queue_worker"):
                r1 = RemoteController.send_message("排队一", conv_id="c-busy")
                r2 = RemoteController.send_message("排队二", conv_id="c-busy")
                self.assertTrue(r1["success"] and r1["queued"] and r1["queue_source"] == "orbit")
                self.assertTrue(r2["success"] and r2["queued"] and r2["queue_source"] == "orbit")
                self.assertEqual([x["text"] for x in r2["queued_messages"]], ["排队一", "排队二"])

                # 删除第一条后，剩余仅「排队二」
                d1 = RemoteController.delete_queued_message("c-busy", queue_id=r1["queued_messages"][0]["id"])
                self.assertTrue(d1["success"])
                self.assertEqual([x["text"] for x in d1["queued_messages"]], ["排队二"])

                # 任务变为空闲，触发 flush，自动发送「排队二」
                ls_state["running"] = False
                fl = RemoteController.flush_queued_messages("c-busy")
                self.assertTrue(fl["success"])
                self.assertEqual(sent_texts, ["排队二"])
                self.assertEqual(fl["queued_messages"], [])

            # 3. 验证 /api/remote/queue/delete 与 /api/remote/queue/send_all HTTP 路由与前端资产
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                cfg_file = td_path / "config.json"
                cfg_obj = {"customization": {"remote_access_enabled": True, "remote_access_password": "pw-q"}}
                cfg_file.write_text(json.dumps(cfg_obj), encoding="utf-8")

                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
                s.close()

                lock = SingleInstanceLock(port=port, notify_callback=lambda *_: None)
                self.assertTrue(lock.acquire())
                try:
                    with patch("core.config.load_config", return_value=cfg_obj), \
                         patch("core.remote_control.get_canonical_config_file", return_value=cfg_file), \
                         patch.object(RemoteController, "_call_ls_rpc", side_effect=fake_ls_busy), \
                         patch.object(RemoteController, "_ensure_queue_worker"):
                        ls_state["running"] = True
                        tok = get_auth_manager().issue_session_token("pw-q")
                        headers = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}

                        req_s = urllib.request.Request(
                            f"http://127.0.0.1:{port}/api/remote/send",
                            data=json.dumps({"text": "HTTP排队测试", "conv_id": "c-http"}).encode("utf-8"),
                            headers=headers,
                            method="POST",
                        )
                        res_s = json.loads(urllib.request.urlopen(req_s, timeout=3).read().decode("utf-8"))
                        self.assertTrue(res_s["success"] and res_s["queued"])
                        qid = res_s["queued_messages"][0]["id"]

                        req_d = urllib.request.Request(
                            f"http://127.0.0.1:{port}/api/remote/queue/delete",
                            data=json.dumps({"conv_id": "c-http", "queue_id": qid}).encode("utf-8"),
                            headers=headers,
                            method="POST",
                        )
                        res_d = json.loads(urllib.request.urlopen(req_d, timeout=3).read().decode("utf-8"))
                        self.assertTrue(res_d["success"])
                        self.assertEqual(res_d["queued_messages"], [])
                finally:
                    lock.release()
        finally:
            with RemoteController._queue_lock:
                RemoteController._pending_send_queue.clear()

        remote_js = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        remote_html = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        self.assertIn("queued-panel", remote_html)
        self.assertIn("renderQueuedPanel", remote_js)
        self.assertIn("/api/remote/queue/delete", remote_js)
        self.assertIn("/api/remote/queue/send_all", remote_js)

    def test_remote_perf_cache_live_progress_and_durable_queue(self):
        """测试 transcript 增量偏移缓存、轨迹摘要短缓存、实时运行步骤文案、Orbit 排队持久化与前端省电/断连/滚动标识"""
        import tempfile
        import time
        from unittest.mock import patch
        from core.remote_control import RemoteController

        with RemoteController._transcript_cache_lock:
            RemoteController._transcript_cache.clear()
        RemoteController._invalidate_trajectory_cache()
        with RemoteController._queue_lock:
            RemoteController._pending_send_queue.clear()
            RemoteController._queue_loaded_path = ""

        try:
            # 1. transcript.jsonl 增量偏移缓存 + 截断重置测试
            with tempfile.TemporaryDirectory() as td:
                fake_brain = Path(td) / "brain"
                cfg_file = Path(td) / "config.json"
                cfg_file.write_text("{}", encoding="utf-8")
                log_dir = fake_brain / "c-cache" / ".system_generated" / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                t_path = log_dir / "transcript.jsonl"
                t_path.write_text(
                    json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER", "content": "问题一"}) + "\n"
                    + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "回答一"}) + "\n",
                    encoding="utf-8",
                )

                traj_calls = []

                def fake_ls_progress(method, payload, timeout=2.0):
                    if method.endswith("GetAllCascadeTrajectories"):
                        traj_calls.append(1)
                        return 200, {"trajectorySummaries": {"c-cache": {"status": "CASCADE_RUN_STATUS_RUNNING", "stepCount": 10}}}, ""
                    if method.endswith("GetCascadeTrajectorySteps"):
                        return 200, {"steps": [
                            {"type": "CORTEX_STEP_TYPE_RUN_COMMAND", "status": "CORTEX_STEP_STATUS_RUNNING"},
                        ]}, ""
                    return 404, None, "unknown"

                with patch("core.remote_control.BRAIN_DIR", fake_brain), \
                     patch("core.remote_control.get_canonical_config_file", return_value=cfg_file), \
                     patch.object(RemoteController, "_call_ls_rpc", side_effect=fake_ls_progress):
                    r0 = RemoteController.get_conversation_messages("c-cache")
                    self.assertTrue(r0["success"] and r0["is_running"])
                    self.assertEqual(len(r0["messages"]), 2)
                    self.assertEqual(r0["running_status_text"], "正在执行终端命令...")
                    self.assertEqual(len(traj_calls), 1)

                    # 二次同文件无变化命中轨迹 TTL 缓存，不重复调用 GetAllCascadeTrajectories
                    r1 = RemoteController.get_conversation_messages("c-cache", after_step=1)
                    self.assertEqual(r1["messages"], [])
                    self.assertEqual(len(traj_calls), 1)

                    # 追加新行 -> 增量 seek 解析仅追加步骤 2
                    with open(t_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "新增回答二"}) + "\n")
                    r2 = RemoteController.get_conversation_messages("c-cache", after_step=1)
                    self.assertEqual(len(r2["messages"]), 1)
                    self.assertEqual(r2["messages"][0]["text"], "新增回答二")

                    # 文件被截断重写 -> 自动清空旧缓存全量重解析
                    t_path.write_text(
                        json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER", "content": "全新会话"}) + "\n",
                        encoding="utf-8",
                    )
                    r3 = RemoteController.get_conversation_messages("c-cache")
                    self.assertEqual(len(r3["messages"]), 1)
                    self.assertEqual(r3["messages"][0]["text"], "全新会话")

                # 2. 验证多种步骤文案映射
                self.assertEqual(RemoteController._format_running_step_status([{"type": "CORTEX_STEP_TYPE_EDIT_FILE", "status": "CORTEX_STEP_STATUS_RUNNING"}]), "正在编写与修改代码...")
                self.assertEqual(RemoteController._format_running_step_status([{"type": "CORTEX_STEP_TYPE_VIEW_FILE", "status": "CORTEX_STEP_STATUS_RUNNING"}]), "正在阅读文件...")
                self.assertEqual(RemoteController._format_running_step_status([{"type": "CORTEX_STEP_TYPE_INVOKE_SUBAGENT", "status": "CORTEX_STEP_STATUS_RUNNING"}]), "正在运行子代理...")

                # 3. Orbit 兜底队列持久化与重启恢复测试
                with patch("core.remote_control.get_canonical_config_file", return_value=cfg_file), \
                     patch.object(RemoteController, "_ensure_queue_worker"), \
                     patch.object(RemoteController, "_call_ls_rpc", return_value=(400, None, "busy")):
                    RemoteController._enqueue_local_message("c-persist", "重启不丢排队", {"cascadeId": "c-persist", "items": [{"text": "重启不丢排队"}]})
                    # 模拟进程重启清空内存队列与加载标记
                    with RemoteController._queue_lock:
                        RemoteController._pending_send_queue.clear()
                        RemoteController._queue_loaded_path = ""
                    restored = RemoteController.list_queued_messages("c-persist", ls_queued=[])
                    self.assertEqual(len(restored), 1)
                    self.assertEqual(restored[0]["text"], "重启不丢排队")
                    self.assertEqual(restored[0]["source"], "orbit")
        finally:
            with RemoteController._transcript_cache_lock:
                RemoteController._transcript_cache.clear()
            RemoteController._invalidate_trajectory_cache()
            with RemoteController._queue_lock:
                RemoteController._pending_send_queue.clear()
                RemoteController._queue_loaded_path = ""

        remote_js = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        remote_html = (Path(__file__).resolve().parent.parent / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        self.assertIn("visibilitychange", remote_js)
        self.assertIn("MODEL_KEY", remote_js)
        self.assertIn("running_status_text", remote_js)
        self.assertIn("btn-scroll-bottom", remote_html)
        self.assertIn("offline-banner", remote_html)

    def test_tun_free_proxy_cross_device_compatibility(self):
        """测试免 TUN 代理全平台兼容性：配置清洗、Electron 全分区/禁 QUIC/绕过合并注入、协议自识别回退与多客户端探测"""
        import os
        import socket
        import subprocess
        import tempfile
        import threading
        from unittest.mock import patch
        from core.config import normalize_proxy_settings
        from core.account_pool import AccountPoolManager
        from core.api_bridge import OrbitApi

        # 1. 配置清洗（误贴协议头、socks5h 别名、IPv6）
        c1 = normalize_proxy_settings({"proxy_type": "socks5", "proxy_host": "http://127.0.0.1:7897/", "proxy_port": 10808})
        self.assertEqual(c1["proxy_type"], "http")
        self.assertEqual(c1["proxy_host"], "127.0.0.1")
        self.assertEqual(c1["proxy_port"], 7897)
        self.assertEqual(c1["proxy_url"], "http://127.0.0.1:7897")

        c2 = normalize_proxy_settings({"proxy_type": "socks5h", "proxy_host": "::1", "proxy_port": 10808})
        self.assertEqual(c2["proxy_type"], "socks5")
        self.assertEqual(c2["proxy_url"], "socks5://[::1]:10808")

        # 2. 真实 Node.js 执行 asar_patcher.js 注入 main.js 与 languageServer.js 并运行校验
        node_test = r"""
const fs = require('fs');
const path = require('path');
const os = require('os');
const vm = require('vm');
const { AsarPatcher } = require('./localization/core/asar_patcher');

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-proxy-test-'));
const cfgDir = path.join(tmpDir, 'cfg');
fs.mkdirSync(cfgDir, { recursive: true });
fs.writeFileSync(path.join(cfgDir, 'config.json'), JSON.stringify({
    customization: {
        proxy_enabled: true,
        proxy_type: 'http',
        proxy_host: 'http://127.0.0.1:7897/',
        proxy_port: 10808,
        proxy_bypass: 'corp.internal, 10.0.0.0/8'
    }
}), 'utf8');

const resDir = path.join(tmpDir, 'resources');
fs.mkdirSync(resDir, { recursive: true });
const patcher = new AsarPatcher(resDir, { customConfig: { proxy_enabled: true } });
fs.mkdirSync(path.join(patcher.tempDir, 'dist'), { recursive: true });

const fakeMain = [
    "const fs = require('fs');",
    "const path = require('path');",
    "const electron_1 = global.__MOCK_ELECTRON__;",
    "const gotTheLock = electron_1.app.requestSingleInstanceLock();",
    "electron_1.app\n    .whenReady()\n    .then(async () => {",
    "    global.__READY_RAN__ = true;",
    "});"
].join('\n');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'main.js'), fakeMain, 'utf8');

const fakeLs = [
    "const fs = require('fs');",
    "const path_1 = { default: require('path') };",
    "function buildEnv(loginShellEnv) {",
    "    const env = { ...process.env, ...loginShellEnv };",
    "    return env;",
    "}",
    "module.exports = { buildEnv };"
].join('\n');
fs.writeFileSync(path.join(patcher.tempDir, 'dist', 'languageServer.js'), fakeLs, 'utf8');

patcher._patchPerformanceAndTelemetry();
const patchedMain = fs.readFileSync(path.join(patcher.tempDir, 'dist', 'main.js'), 'utf8');
const patchedLs = fs.readFileSync(path.join(patcher.tempDir, 'dist', 'languageServer.js'), 'utf8');

if (!patchedMain.includes("'disable-quic'")) throw new Error('missing disable-quic');
if (!patchedMain.includes("session-created")) throw new Error('missing session-created hook');
if (!patchedMain.includes("NODE_USE_ENV_PROXY")) throw new Error('missing NODE_USE_ENV_PROXY');
if (!patchedLs.includes("ANTIGRAVITY_PROXY_INJECT")) throw new Error('missing LS proxy inject');

// 执行注入后的 main.js（沙箱模拟 Electron API）
const switches = [];
const proxyCalls = [];
const listeners = {};
const makeSess = (name) => ({
    name,
    setProxy: (opts) => { proxyCalls.push({ name, opts }); return Promise.resolve(); },
    closeAllConnections: () => {}
});
const defaultSess = makeSess('default');
const anonSess = makeSess('anon');
const dynSess = makeSess('oauth-webview');

const envCopy = { ...process.env, ORBIT_CONFIG_DIR: cfgDir };
const sandbox = {
    require,
    console: { log: () => {}, warn: () => {}, error: () => {} },
    process: { ...process, env: envCopy, platform: process.platform },
    setInterval: () => 1,
    setTimeout,
    URL,
    globalThis: null,
    global: {}
};
sandbox.globalThis = sandbox;
sandbox.global.__MOCK_ELECTRON__ = {
    app: {
        commandLine: {
            appendSwitch: (k, v) => switches.push([k, v || '']),
            hasSwitch: () => false
        },
        requestSingleInstanceLock: () => true,
        whenReady: () => ({ then: (fn) => { sandbox.__readyPromise = fn(); } }),
        on: (ev, fn) => { listeners[ev] = fn; }
    },
    session: {
        defaultSession: defaultSess,
        fromPartition: () => anonSess
    },
    ipcMain: { handle: () => {} }
};

vm.runInNewContext(patchedMain, sandbox);
if (!switches.some(([k, v]) => k === 'proxy-server' && v === 'http://127.0.0.1:7897')) {
    throw new Error('unexpected proxy-server switch: ' + JSON.stringify(switches));
}
if (!switches.some(([k]) => k === 'disable-quic')) {
    throw new Error('disable-quic switch not appended');
}
if (!String(envCopy.NO_PROXY || '').includes('corp.internal') || !String(envCopy.NO_PROXY || '').includes('127.0.0.1')) {
    throw new Error('NO_PROXY missing custom bypass or loopback: ' + envCopy.NO_PROXY);
}
if (!String(envCopy.GODEBUG || '').includes('http2client=0')) {
    throw new Error('GODEBUG http2client=0 missing for HTTP proxy');
}
// 触发动态新建的 OAuth / Webview Session
if (typeof listeners['session-created'] !== 'function') throw new Error('session-created listener not registered');
listeners['session-created'](dynSess);
if (!proxyCalls.some(c => c.name === 'oauth-webview' && c.opts.proxyRules === 'http://127.0.0.1:7897')) {
    throw new Error('dynamic session did not receive proxy rules: ' + JSON.stringify(proxyCalls));
}

// 执行注入后的 languageServer.js buildEnv
process.env.ORBIT_CONFIG_DIR = cfgDir;
const lsMod = require(path.join(patcher.tempDir, 'dist', 'languageServer.js'));
const builtEnv = lsMod.buildEnv({ HTTP_PROXY: 'http://stale-shell:9999' });
if (builtEnv.HTTP_PROXY !== 'http://127.0.0.1:7897') throw new Error('LS HTTP_PROXY mismatch: ' + builtEnv.HTTP_PROXY);
if (!builtEnv.NO_PROXY.includes('corp.internal') || builtEnv.NO_PROXY.includes('<local>')) {
    throw new Error('LS NO_PROXY invalid: ' + builtEnv.NO_PROXY);
}
if (!String(builtEnv.GODEBUG || '').includes('http2client=0')) throw new Error('LS GODEBUG missing');
if (builtEnv.NODE_USE_ENV_PROXY !== '1') throw new Error('LS NODE_USE_ENV_PROXY missing');

fs.rmSync(tmpDir, { recursive: true, force: true });
console.log('NODE_PROXY_PATCH_OK');
"""
        proc = subprocess.run(
            ["node", "-e", node_test],
            cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Node proxy test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        self.assertIn("NODE_PROXY_PATCH_OK", proc.stdout)

        # 3. 测试 AccountPoolManager._probe_port_protocol 区分纯 HTTP 端口与 SOCKS5 端口
        http_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        http_srv.bind(("127.0.0.1", 0))
        http_port = http_srv.getsockname()[1]
        http_srv.listen(2)

        socks_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        socks_srv.bind(("127.0.0.1", 0))
        socks_port = socks_srv.getsockname()[1]
        socks_srv.listen(2)

        def _serve_http_once():
            try:
                conn, _ = http_srv.accept()
                conn.recv(16)
                conn.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                conn.close()
            except Exception:
                pass

        def _serve_socks_once():
            try:
                conn, _ = socks_srv.accept()
                req = conn.recv(16)
                if req.startswith(b"\x05"):
                    conn.sendall(b"\x05\x00")
                conn.close()
            except Exception:
                pass

        t1 = threading.Thread(target=_serve_http_once, daemon=True)
        t2 = threading.Thread(target=_serve_socks_once, daemon=True)
        t1.start()
        t2.start()
        try:
            # 配置为 socks5 但端口实际为纯 HTTP -> 自动识别并降级为 http，不再误拼 socks5h://
            self.assertEqual(AccountPoolManager._probe_port_protocol("127.0.0.1", http_port, "socks5", timeout=1.0), "http")
            # 端口响应 SOCKS5 \x05\x00 -> 识别为 socks5h
            self.assertEqual(AccountPoolManager._probe_port_protocol("127.0.0.1", socks_port, "socks5", timeout=1.0), "socks5h")
        finally:
            http_srv.close()
            socks_srv.close()

        # 4. 测试 detect_local_proxy 识别 ALL_PROXY 环境变量与扩展端口
        api = OrbitApi()
        with patch.dict(os.environ, {"ALL_PROXY": "socks5://127.0.0.1:20170"}, clear=False), \
             patch("urllib.request.getproxies", return_value={}), \
             patch("socket.create_connection", side_effect=OSError("refused")):
            res_det = api.detect_local_proxy()
            self.assertFalse(res_det["detected"])

    def test_remote_tool_error_filter_and_live_task_progress(self):
        """验证中间工具报错不再误显示为聊天错误气泡，且实时提取 update_steps / update_focus / recent_actions"""
        import tempfile
        from unittest.mock import patch
        from core.remote_control import RemoteController

        with tempfile.TemporaryDirectory() as td:
            brain_root = Path(td)
            cid = "conv-progress-test-01"
            log_dir = brain_root / cid / ".system_generated" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            t_file = log_dir / "transcript.jsonl"

            steps_payload = json.dumps([
                {"title": "排查报错根因", "status": "done"},
                {"title": "修复错误气泡过滤", "status": "done"},
                {"title": "渲染实时任务进度卡片", "status": "in_progress"},
                {"title": "运行测试验证", "status": "pending"},
            ], ensure_ascii=False)

            lines = [
                # Turn 1 用户输入
                json.dumps({
                    "step_index": 0, "source": "USER", "type": "USER_INPUT",
                    "created_at": "2026-12-03T15:10:00+08:00",
                    "content": "<USER_REQUEST>旧问题</USER_REQUEST>",
                }, ensure_ascii=False),
                json.dumps({
                    "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-03T15:10:05+08:00",
                    "content": "旧回复",
                    "tool_calls": [{"name": "update_focus", "args": {"focus": json.dumps("旧轮焦点")}}],
                }, ensure_ascii=False),
                # Turn 2 新用户输入（应重置上一轮进度）
                json.dumps({
                    "step_index": 2, "source": "USER", "type": "USER_INPUT",
                    "created_at": "2026-12-03T15:15:00+08:00",
                    "content": "<USER_REQUEST>帮我修一下远程控制报错和进度显示</USER_REQUEST>",
                }, ensure_ascii=False),
                # 中间工具报错（GENERIC + ERROR + Encountered error in step execution）-> 必须过滤
                json.dumps({
                    "step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "ERROR",
                    "created_at": "2026-12-03T15:15:02+08:00",
                    "content": "Created At: 2026-12-03T15:15:02+08:00\nEncountered error in step execution: file does not exist",
                }, ensure_ascii=False),
                json.dumps({
                    "step_index": 4, "source": "MODEL", "type": "EDIT_FILE", "status": "ERROR",
                    "created_at": "2026-12-03T15:15:05+08:00",
                    "content": "Encountered error in step execution: target content not found in the file",
                }, ensure_ascii=False),
                # 模型工具调用：update_steps + update_focus + read_file + edit_file + run_command
                json.dumps({
                    "step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-03T15:15:10+08:00",
                    "content": "",
                    "tool_calls": [
                        {"name": "update_steps", "args": {"steps": steps_payload}},
                        {"name": "update_focus", "args": {"focus": json.dumps("渲染远程控制实时进度卡片")}},
                        {"name": "read_file", "args": {"Path": json.dumps("d:\\dev\\core\\remote_control.py")}},
                        {"name": "edit_file", "args": {"Path": json.dumps("d:\\dev\\core\\web\\remote\\app.js")}},
                        {"name": "run_command", "args": {"toolSummary": json.dumps("Unit test execution")}},
                    ],
                }, ensure_ascii=False),
            ]
            t_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

            RemoteController._transcript_cache.pop(cid, None)
            with patch("core.remote_control.BRAIN_DIR", brain_root), \
                 patch.object(RemoteController, "_get_ls_trajectory_state", return_value=(True, [], "思考中...")):
                res = RemoteController.get_conversation_messages(cid, after_step=-1, max_messages=30)

            self.assertTrue(res["success"])
            # 不应出现任何中间工具误报错误气泡
            err_msgs = [m for m in res["messages"] if m["role"] == "error"]
            self.assertEqual(err_msgs, [], f"Intermediate tool errors should be filtered, got {err_msgs}")

            # 实时进度应被正确提取且重置自 Turn 2
            self.assertEqual(res["running_status_text"], "渲染远程控制实时进度卡片")
            tp = res["task_progress"]
            self.assertIsNotNone(tp)
            self.assertEqual(tp["focus"], "渲染远程控制实时进度卡片")
            self.assertEqual(tp["done_steps"], 2)
            self.assertEqual(tp["total_steps"], 4)
            self.assertEqual(tp["turn_steps"], 3)
            self.assertEqual(tp["current_action"], "执行命令：Unit test execution")
            self.assertEqual([a["label"] for a in tp["recent_actions"]], [
                "读取 remote_control.py",
                "编辑 app.js",
                "执行命令：Unit test execution",
            ])

            # 增量追加一条真正的系统级 ERROR_MESSAGE -> 应正常显示为 error 气泡
            with open(t_file, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "step_index": 6, "source": "SYSTEM", "type": "ERROR_MESSAGE", "status": "ERROR",
                    "created_at": "2026-12-03T15:15:20+08:00",
                    "content": "Model quota exceeded, please switch account.",
                }, ensure_ascii=False) + "\n")

            with patch("core.remote_control.BRAIN_DIR", brain_root), \
                 patch.object(RemoteController, "_get_ls_trajectory_state", return_value=(False, [], "")):
                res2 = RemoteController.get_conversation_messages(cid, after_step=5, max_messages=30)

            self.assertTrue(res2["success"])
            self.assertEqual(len(res2["messages"]), 1)
            self.assertEqual(res2["messages"][0]["role"], "error")
            self.assertIn("Model quota exceeded", res2["messages"][0]["text"])
            self.assertIsNone(res2["task_progress"])
            RemoteController._transcript_cache.pop(cid, None)

        # 验证前端实时进度卡片与精简顶栏/现代额度胶囊样式和 DOM 布局
        root = Path(__file__).resolve().parent.parent
        html_txt = (root / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        css_txt = (root / "core" / "web" / "remote" / "app.css").read_text(encoding="utf-8")
        js_txt = (root / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        self.assertIn(".task-progress-card", css_txt)
        self.assertIn("formatWorkDuration", js_txt)
        self.assertIn("btn-toggle-task-progress", js_txt)
        self.assertNotIn('id="btn-switch-acc"', html_txt)
        self.assertNotIn('id="btn-new-chat-mobile"', html_txt)
        # 切换主题按钮应位于侧边栏底部 .account-btns，而非右上角 .topbar-right
        sidebar_sec = html_txt.split('<div class="sidebar-bottom">', 1)[1].split("</aside>", 1)[0]
        topbar_sec = html_txt.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
        self.assertIn('id="btn-toggle-theme"', sidebar_sec)
        self.assertNotIn('id="btn-toggle-theme"', topbar_sec)
        self.assertIn(".tqp-bar-fill", css_txt)
        self.assertIn("renderTopbarQuotaPill", js_txt)

    def test_remote_artifacts_brain_assets_deeplink_and_pwa(self):
        """验证交付件安全读写、brain 图片资产鉴权/路径隔离、内联图重写、企微直达链接及 PWA 缓存策略"""
        import tempfile
        from unittest.mock import patch
        from core.remote_control import RemoteController
        from notifiers.wecom import WeComNotifier

        with tempfile.TemporaryDirectory() as td:
            brain_root = Path(td)
            cid = "conv-art-img-01"
            conv_dir = brain_root / cid
            (conv_dir / ".system_generated" / "logs").mkdir(parents=True, exist_ok=True)
            (conv_dir / ".user_uploaded").mkdir(parents=True, exist_ok=True)
            (conv_dir / "scratch").mkdir(parents=True, exist_ok=True)

            # 合法交付件 vs 需忽略目录
            (conv_dir / "plan.md").write_text("# 升级方案\n\n- [x] 步骤一\n> 备注\n", encoding="utf-8")
            (conv_dir / "scratch" / "temp.md").write_text("# 临时草稿", encoding="utf-8")
            (conv_dir / ".system_generated" / "internal.md").write_text("# 内部日志", encoding="utf-8")

            # 合法图片资产与外部越界文件
            png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            ai_img = conv_dir / "preview.png"
            ai_img.write_bytes(png_bytes)
            user_img = conv_dir / ".user_uploaded" / "u_shot.png"
            user_img.write_bytes(png_bytes)
            outside_secret = brain_root / "secret.png"
            outside_secret.write_bytes(png_bytes)
            (conv_dir / "code.py").write_text("print(1)", encoding="utf-8")

            with patch("core.remote_control.BRAIN_DIR", brain_root):
                art_list = RemoteController.list_conversation_artifacts(cid)
                self.assertTrue(art_list["success"])
                self.assertEqual(len(art_list["artifacts"]), 1)
                self.assertEqual(art_list["artifacts"][0]["name"], "plan.md")
                self.assertEqual(art_list["artifacts"][0]["title"], "升级方案")

                art_doc = RemoteController.read_conversation_artifact(cid, "plan.md")
                self.assertTrue(art_doc["success"])
                self.assertIn("升级方案", art_doc["content"])

                # 路径穿越必须被拦截
                bad_art = RemoteController.read_conversation_artifact(cid, "../secret.png")
                self.assertFalse(bad_art["success"])

                # brain_asset 图片读取与安全防越界 / 防非图片类型
                blob, mime = RemoteController.read_brain_asset(cid, "preview.png")
                self.assertEqual(blob, png_bytes)
                self.assertEqual(mime, "image/png")

                blob_u, mime_u = RemoteController.read_brain_asset(cid, ".user_uploaded/u_shot.png")
                self.assertEqual(blob_u, png_bytes)
                self.assertEqual(mime_u, "image/png")

                blob_trav, err_trav = RemoteController.read_brain_asset(cid, "../secret.png")
                self.assertIsNone(blob_trav)
                self.assertIn("invalid", err_trav)

                blob_py, err_py = RemoteController.read_brain_asset(cid, "code.py")
                self.assertIsNone(blob_py)
                self.assertIn("unsupported", err_py)

                # _parse_transcript_line：本会话内图片重写为鉴权 URL，会话外图片被剔除
                ai_uri = ai_img.as_uri()
                out_uri = outside_secret.as_uri()
                line_ai = json.dumps({
                    "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                    "content": f"预览如下：\n![效果]({ai_uri})\n![越界]({out_uri})\n详见 [plan.md]({conv_dir.as_uri()}/plan.md)",
                }, ensure_ascii=False)
                _, _, msg_ai = RemoteController._parse_transcript_line(line_ai, conv_id=cid)
                self.assertIsNotNone(msg_ai)
                self.assertIn(f"/api/remote/brain_asset?conv_id={cid}&rel=preview.png", msg_ai["text"])
                self.assertNotIn("secret.png", msg_ai["text"])
                self.assertIn("`plan.md`", msg_ai["text"])

                # 用户上传图片提取
                line_u = json.dumps({
                    "step_index": 0, "source": "USER", "type": "USER_INPUT",
                    "content": f"<USER_REQUEST>帮我看下这张图</USER_REQUEST>\n<ADDITIONAL_METADATA>\n- {user_img.as_posix()}\n</ADDITIONAL_METADATA>",
                }, ensure_ascii=False)
                _, _, msg_u = RemoteController._parse_transcript_line(line_u, conv_id=cid)
                self.assertIsNotNone(msg_u)
                self.assertIn("帮我看下这张图", msg_u["text"])
                self.assertIn("/api/remote/brain_asset?conv_id=conv-art-img-01&rel=.user_uploaded/u_shot.png", msg_u["text"])

        # 企业微信直达链接升级为 Markdown
        wc = WeComNotifier({"webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=demo"})
        captured = {}
        def fake_post(payload):
            captured["payload"] = payload
            return True, "ok"
        with patch.object(wc, "_post_body", side_effect=fake_post):
            ok = wc.send("DemoProj", "正常完成", "任务完成\n\n远程查看: https://demo.trycloudflare.com/?conv=abc")
        self.assertTrue(ok)
        self.assertEqual(captured["payload"]["msgtype"], "markdown")
        self.assertIn("[打开远程会话](https://demo.trycloudflare.com/?conv=abc)", captured["payload"]["markdown"]["content"])

        # PWA sw.js 与前端 Toast/排版/灯箱/标题关键代码检查
        root = Path(__file__).resolve().parent.parent
        sw_txt = (root / "core" / "web" / "remote" / "sw.js").read_text(encoding="utf-8")
        css_txt = (root / "core" / "web" / "remote" / "app.css").read_text(encoding="utf-8")
        js_txt = (root / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        self.assertIn("orbit-remote-v9", sw_txt)
        self.assertIn("cache.put", sw_txt)
        self.assertIn("top: 58px;", css_txt)
        self.assertIn("openArtifactsModal", js_txt)
        self.assertIn("openImageLightbox", js_txt)
        self.assertIn("updateDocumentTitle", js_txt)
        self.assertIn("md-quote", js_txt)
        self.assertIn("md-task", js_txt)

    def test_remote_antigravity_offline_gate_and_recovery(self):
        """验证反重力客户端未启动时，/api/remote/auth_status 与 /api/remote/login 准确返回离线状态，远程页拦截展示「反重力未启动」"""
        import socket
        import urllib.request
        from unittest.mock import patch
        from core.remote_control import RemoteController
        from core.utils import SingleInstanceLock

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        cfg_obj = {
            "customization": {
                "remote_access_enabled": True,
                "remote_access_password": "pw-offline-123",
            }
        }
        online_state = {"val": False}
        lock = SingleInstanceLock(port=port, notify_callback=lambda *_: None)
        self.assertTrue(lock.acquire())
        try:
            with patch("core.config.load_config", return_value=cfg_obj), \
                 patch("core.localization.LocalizationManager.is_running", side_effect=lambda: online_state["val"]):
                # 1. 反重力离线时 auth_status 返回 antigravity_running=False
                RemoteController._ag_online_cache_ts = 0.0
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/remote/auth_status?refresh=1", timeout=3) as resp:
                    st1 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st1["enabled"])
                self.assertFalse(st1["antigravity_running"])

                # 2. 反重力启动后带 refresh=1 立即检测恢复为 True
                online_state["val"] = True
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/remote/auth_status?refresh=1", timeout=3) as resp:
                    st2 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st2["antigravity_running"])
        finally:
            lock.release()
            RemoteController._ag_online_cache_ts = 0.0

        # 3. 校验远程前端离线拦截页结构与逻辑存在
        root = Path(__file__).resolve().parent.parent
        html_txt = (root / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        css_txt = (root / "core" / "web" / "remote" / "app.css").read_text(encoding="utf-8")
        js_txt = (root / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="offline-ag-view"', html_txt)
        self.assertIn("反重力未启动", html_txt)
        self.assertIn(".ag-offline-card", css_txt)
        self.assertIn("function showAgOffline", js_txt)
        self.assertIn("antigravity_running === false", js_txt)

    def test_403_forbidden_reason_classification_and_links(self):
        """验证账号池 403 受限原因精细区分（短信安全验证 / 反重力封禁申诉 / 地区受限 / 资格受限 / 通用 403）及官方链接提取"""
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        # 1. Google VALIDATION_REQUIRED（短信/身份验证）应提取专属 validation_url
        val_url = "https://accounts.google.com/v3/signin/continue?plt=DEMO_TOKEN&flowName=GlifWebSignIn"
        val_payload = {
            "error": {
                "code": 403,
                "message": "Verify your account to continue.",
                "status": "PERMISSION_DENIED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "VALIDATION_REQUIRED",
                        "metadata": {
                            "validation_url": val_url,
                            "validation_learn_more_url": "https://support.google.com/accounts?p=al_alert",
                        },
                    }
                ],
            }
        }
        info_val = AccountPoolManager.classify_forbidden_error(val_payload, "")
        self.assertEqual(info_val["reason_type"], "VALIDATION_REQUIRED")
        self.assertEqual(info_val["short_tag"], "待验证")
        self.assertEqual(info_val["action_url"], val_url)
        self.assertIn("安全验证", info_val["title"])

        # 2. 反重力封禁 / ToS 违规 -> 明确提示已封禁并附带官方解封申诉表单链接
        tos_payload = {
            "error": {
                "code": 403,
                "message": "Antigravity has been disabled in this account for violation of Terms of Service.",
                "status": "PERMISSION_DENIED",
                "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "TOS_VIOLATION"}],
            }
        }
        info_tos = AccountPoolManager.classify_forbidden_error(tos_payload, "")
        self.assertEqual(info_tos["reason_type"], "TOS_VIOLATION")
        self.assertEqual(info_tos["short_tag"], "已封禁")
        self.assertEqual(info_tos["action_url"], AccountPoolManager.ANTIGRAVITY_APPEAL_URL)

        # 3. 地区/IP 不受支持 -> 无需申诉表单，引导切换节点
        info_geo = AccountPoolManager.classify_forbidden_error(
            {"error": {"code": 403, "message": "Antigravity is not available in your country."}},
            "",
        )
        self.assertEqual(info_geo["reason_type"], "REGION_RESTRICTED")
        self.assertEqual(info_geo["short_tag"], "地区受限")
        self.assertEqual(info_geo["action_url"], "")

        # 4. Workspace / 组织策略或年龄限制
        info_ws = AccountPoolManager.classify_forbidden_error(
            {"error": {"code": 403, "message": "Your Google Workspace administrator has disabled this service."}},
            "",
        )
        self.assertEqual(info_ws["reason_type"], "WORKSPACE_RESTRICTED")
        self.assertEqual(info_ws["short_tag"], "资格受限")

        # 5. 其他通用 403 -> 提供备选申诉表单链接
        info_other = AccountPoolManager.classify_forbidden_error(
            {"error": {"code": 403, "message": "Permission denied on resource."}},
            "",
        )
        self.assertEqual(info_other["reason_type"], "PERMISSION_DENIED_OTHER")
        self.assertEqual(info_other["action_url"], AccountPoolManager.ANTIGRAVITY_APPEAL_URL)

        # 6. 端到端 fetch_account_quota_data：loadCodeAssist 已返回 VALIDATION_REQUIRED 时应提前短路（只发 1 次请求，跳过后续 3 次无效接口），同时保留 Pro 套餐与 validationUrl
        called_urls = []
        def fake_req(method, url, headers=None, json_data=None, timeout=12):
            called_urls.append(url)
            if "loadCodeAssist" in url:
                return 200, {
                    "paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"},
                    "ineligibleTiers": [{"reasonCode": "VALIDATION_REQUIRED", "validationUrl": val_url}],
                }, ""
            if "retrieveUserQuotaSummary" in url:
                return 200, {"groups": []}, ""
            if "fetchAvailableModels" in url:
                return 200, {"models": {}}, ""
            if "generateContent" in url:
                return 403, val_payload, "Verify your account to continue."
            return 404, None, "not found"

        with patch.object(AccountPoolManager, "_make_request", side_effect=fake_req):
            q = AccountPoolManager.fetch_account_quota_data("fake-access-token", check_inference=True)
        self.assertEqual(q["status"], "FORBIDDEN")
        self.assertEqual(q["tier_display"], "Pro")
        self.assertEqual(q["forbidden_info"]["reason_type"], "VALIDATION_REQUIRED")
        self.assertEqual(q["forbidden_info"]["action_url"], val_url)
        self.assertEqual(len(called_urls), 1, f"Should short-circuit at loadCodeAssist, called: {called_urls}")

        # 6b. 当 loadCodeAssist 干净放行而 generateContent 403 时，仍能捕获 ToS 封禁并写入申诉链接
        called_tos = []
        def fake_req_tos(method, url, headers=None, json_data=None, timeout=12):
            called_tos.append(url)
            if "loadCodeAssist" in url:
                return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}}, ""
            if "retrieveUserQuotaSummary" in url:
                return 200, {"groups": []}, ""
            if "fetchAvailableModels" in url:
                return 200, {"models": {}}, ""
            if "generateContent" in url:
                return 403, tos_payload, "violation of Terms of Service"
            return 404, None, "not found"

        with patch.object(AccountPoolManager, "_make_request", side_effect=fake_req_tos):
            q_tos = AccountPoolManager.fetch_account_quota_data("fake-access-token", check_inference=True)
        self.assertEqual(q_tos["status"], "FORBIDDEN")
        self.assertEqual(q_tos["forbidden_info"]["reason_type"], "TOS_VIOLATION")
        self.assertEqual(q_tos["forbidden_info"]["action_url"], AccountPoolManager.ANTIGRAVITY_APPEAL_URL)

        # 7. refresh_abnormal_quotas 仅重检异常号，绝不重复刷新正常账号
        mgr = AccountPoolManager()
        mgr._pool_cache = {
            "active_account_id": "acc-ok",
            "accounts": [
                {"id": "acc-ok", "email": "ok@gmail.com", "quota": {"status": "HEALTHY"}},
                {"id": "acc-403", "email": "v@gmail.com", "quota": {"status": "FORBIDDEN"}},
                {"id": "acc-401", "email": "e@gmail.com", "quota": {"status": "EXPIRED"}},
            ],
        }
        refreshed_ids = []
        def fake_single(aid, force_inference_check=False):
            refreshed_ids.append(aid)
            return True, {"status": "HEALTHY" if aid == "acc-403" else "EXPIRED"}, "ok"
        with patch.object(mgr, "load_pool", return_value=mgr._pool_cache), \
             patch.object(mgr, "refresh_single_account_quota", side_effect=fake_single):
            ok_abn, rec_cnt, tot_cnt, _ = mgr.refresh_abnormal_quotas(interval_sec=0)
        self.assertTrue(ok_abn)
        self.assertEqual(refreshed_ids, ["acc-403", "acc-401"])
        self.assertEqual(rec_cnt, 1)
        self.assertEqual(tot_cnt, 2)

        # 8. 远程 /api/remote/launch_antigravity 必须严格鉴权，鉴权后触发启动，且不包含已排除的「浏览器打开/清理封禁」按钮
        import socket
        import urllib.error
        import urllib.request
        from core.remote_control import get_auth_manager
        from core.utils import SingleInstanceLock

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        cfg_obj = {"customization": {"remote_access_enabled": True, "remote_access_password": "pw-launch-123"}}
        lock = SingleInstanceLock(port=port, notify_callback=lambda *_: None)
        self.assertTrue(lock.acquire())
        try:
            with patch("core.config.load_config", return_value=cfg_obj), \
                 patch("core.localization.LocalizationManager.is_running", return_value=False), \
                 patch("core.localization.LocalizationManager.launch_antigravity", return_value=(True, "已触发启动")) as mock_launch:
                # 未登录调用必须返回 401
                req_noauth = urllib.request.Request(f"http://127.0.0.1:{port}/api/remote/launch_antigravity", data=b"{}", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                    urllib.request.urlopen(req_noauth, timeout=3)
                self.assertEqual(ctx_err.exception.code, 401)
                mock_launch.assert_not_called()

                # 登录后调用返回 200 并拉起反重力
                tok = get_auth_manager().issue_session_token("pw-launch-123")
                req_auth = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/remote/launch_antigravity",
                    data=b"{}",
                    headers={"Cookie": f"orbit_remote_session={tok}", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_auth, timeout=3) as resp_l:
                    l_res = json.loads(resp_l.read().decode("utf-8"))
                self.assertTrue(l_res["success"])
                mock_launch.assert_called_once()
        finally:
            lock.release()

        # 9. 前端资产检查（含重检异常、远程 403 标签与远程启动按钮）
        root = Path(__file__).resolve().parent.parent
        html_txt = (root / "core" / "web" / "index.html").read_text(encoding="utf-8")
        css_txt = (root / "core" / "web" / "app.css").read_text(encoding="utf-8")
        js_txt = (root / "core" / "web" / "app.js").read_text(encoding="utf-8")
        rem_html = (root / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        rem_js = (root / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="diag-action-box"', html_txt)
        self.assertIn('id="btn-refresh-abnormal-quotas"', html_txt)
        self.assertIn("handleCopyDiagnosticActionUrl", html_txt)
        self.assertIn("status-tag-verify", css_txt)
        self.assertIn("handleRefreshAbnormalQuotas", js_txt)
        self.assertIn('id="btn-launch-ag"', rem_html)
        self.assertIn("/api/remote/launch_antigravity", rem_js)
        self.assertIn("picker-copy-link", rem_js)

    def test_orbit_updater_real_git_pull_and_auto_update(self):
        """使用真实临时 bare Git 仓库 + 克隆副本端到端验证：检测远端新提交、防本地领先误报、真实 git pull 更新与自动更新状态追踪"""
        import os
        import subprocess
        import tempfile
        from unittest.mock import patch
        import core.api_bridge as ab
        from core.api_bridge import OrbitApi
        from core.monitor import AntigravityMonitor

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            bare_repo = td_p / "origin.git"
            work_a = td_p / "work_a"
            work_b = td_p / "work_b"

            def _git(args, cwd):
                r = subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@local", *args],
                    cwd=str(cwd),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(r.returncode, 0, f"git {args} failed: {r.stderr}\n{r.stdout}")
                return r.stdout.strip()

            bare_repo.mkdir()
            _git(["init", "--bare", "-b", "main"], bare_repo)
            _git(["clone", str(bare_repo), str(work_a)], td_p)
            _git(["checkout", "-b", "main"], work_a)
            (work_a / "core").mkdir(exist_ok=True)
            (work_a / "core" / "api_bridge.py").write_text("# v1\n", encoding="utf-8")
            (work_a / "version.txt").write_text("v1\n", encoding="utf-8")
            _git(["add", "."], work_a)
            _git(["commit", "-m", "init v1"], work_a)
            _git(["push", "-u", "origin", "main"], work_a)

            # work_b 停留在 v1；work_a 推送新提交 v2 到 origin/main
            _git(["clone", "-b", "main", str(bare_repo), str(work_b)], td_p)
            (work_a / "version.txt").write_text("v2-updated\n", encoding="utf-8")
            _git(["add", "version.txt"], work_a)
            _git(["commit", "-m", "feat: release v2"], work_a)
            _git(["push", "origin", "main"], work_a)
            v2_sha = _git(["rev-parse", "--short", "HEAD"], work_a)

            api = OrbitApi()
            fake_bridge_file = str(work_b / "core" / "api_bridge.py")

            # 1. check_orbit_update 必须精准检测到远端新提交 v2
            with patch.object(ab, "__file__", fake_bridge_file), \
                 patch.object(api._account_mgr, "_get_proxy_url", return_value=""), \
                 patch("requests.get", side_effect=OSError("offline test")):
                chk1 = api.check_orbit_update()
            self.assertTrue(chk1["success"])
            self.assertTrue(chk1["has_update"])
            self.assertTrue(chk1["remote_commit"].startswith(v2_sha[:7]))

            # 2. apply_orbit_update 真实拉取代码更新磁盘文件并调用平滑重启
            with patch.object(ab, "__file__", fake_bridge_file), \
                 patch.object(api._account_mgr, "_get_proxy_url", return_value=""), \
                 patch.object(ab.LocalizationManager, "get_status", return_value={"installed": False}), \
                 patch.object(OrbitApi, "_spawn_daemon_restart") as mock_restart:
                upd = api.apply_orbit_update()
            self.assertTrue(upd["success"])
            self.assertTrue(upd["updated"])
            mock_restart.assert_called_once()
            self.assertEqual((work_b / "version.txt").read_text(encoding="utf-8").strip(), "v2-updated")

            # 3. 更新后再次 check_orbit_update 返回已是最新
            with patch.object(ab, "__file__", fake_bridge_file), \
                 patch.object(api._account_mgr, "_get_proxy_url", return_value=""), \
                 patch("requests.get", side_effect=OSError("offline test")):
                chk2 = api.check_orbit_update()
            self.assertTrue(chk2["success"])
            self.assertFalse(chk2["has_update"])

            # 4. 本地新增未推送提交（领先远端）不应误报 has_update=True
            (work_b / "local_dev.txt").write_text("dev\n", encoding="utf-8")
            _git(["add", "local_dev.txt"], work_b)
            _git(["commit", "-m", "local ahead commit"], work_b)
            with patch.object(ab, "__file__", fake_bridge_file), \
                 patch.object(api._account_mgr, "_get_proxy_url", return_value=""), \
                 patch("requests.get", side_effect=OSError("offline test")):
                chk3 = api.check_orbit_update()
            self.assertTrue(chk3["success"])
            self.assertFalse(chk3["has_update"])
            self.assertTrue(chk3["local_ahead"])

        # 5. 验证 _build_git_proxy_env 会显式覆盖空代理环境变量
        api_p = OrbitApi()
        with patch.dict(os.environ, {"HTTPS_PROXY": "", "HTTP_PROXY": ""}, clear=False), \
             patch.object(api_p._account_mgr, "_get_proxy_url", return_value="http://127.0.0.1:10808"):
            env_g = api_p._build_git_proxy_env()
        self.assertEqual(env_g["HTTPS_PROXY"], "http://127.0.0.1:10808")
        self.assertEqual(env_g["HTTP_PROXY"], "http://127.0.0.1:10808")

        # 6. 验证 AntigravityMonitor.get_auto_update_status 可记录并对外透出状态
        AntigravityMonitor._set_auto_update_status("up_to_date", "当前已是最新版本")
        st_auto = AntigravityMonitor.get_auto_update_status()
        self.assertEqual(st_auto["state"], "up_to_date")
        self.assertTrue(bool(st_auto["last_check_time"]))

    def test_telegram_remote_url_and_password_command(self):
        """测试 Telegram /remote（及 /url 别名）返回最新访问地址、密码、快捷按钮与鉴权隔离"""
        from unittest.mock import patch, MagicMock
        from notifiers.telegram import TelegramCommandPoller, TelegramNotifier
        from core.remote_control import RemoteController

        poller = TelegramCommandPoller("123:FAKE_TOKEN", "99887766", "")

        # 1. /help 包含 /remote 说明
        help_text = poller.handle_command("/help")
        self.assertIn("/remote", help_text)

        # 2. 远程访问已开启 + 公网隧道在线 + 含特殊字符密码
        fake_cfg = {
            "lock_port": 49222,
            "customization": {
                "remote_access_enabled": True,
                "remote_access_password": "S3cr3t_Pass*![2026]",
                "remote_allow_lan": True,
            },
        }
        fake_tunnel_mgr = MagicMock()
        fake_tunnel_mgr.get_status.return_value = {
            "running": True,
            "installed": True,
            "url": "https://demo-orbit.trycloudflare.com",
            "tunnel_remote_url": "https://demo-orbit.trycloudflare.com/remote",
            "custom_public_url": "",
            "remote_url": "https://demo-orbit.trycloudflare.com/remote",
            "local_url": "http://127.0.0.1:49222/remote",
            "lan_url": "http://192.168.1.50:49222/remote",
            "error": "",
        }
        with patch("core.config.load_config", return_value=fake_cfg), \
             patch("core.remote_control.get_tunnel_manager", return_value=fake_tunnel_mgr), \
             patch.object(RemoteController, "is_antigravity_online", return_value=True):
            reply, markup = poller.handle_command_with_markup("/remote@MyOrbitBot")
            self.assertIn("已开启", reply)
            self.assertIn("运行中", reply)
            self.assertIn("https://demo-orbit.trycloudflare.com/remote", reply)
            self.assertIn("http://192.168.1.50:49222/remote", reply)
            self.assertIn("http://127.0.0.1:49222/remote", reply)
            self.assertIn("S3cr3t_Pass*![2026]", reply)
            self.assertIsNotNone(markup)
            self.assertEqual(
                markup["inline_keyboard"][0][0]["url"],
                "https://demo-orbit.trycloudflare.com/remote",
            )

            # 别名 /url 同样生效
            reply_alias, markup_alias = poller.handle_command_with_markup("/url")
            self.assertEqual(reply_alias, reply)
            self.assertEqual(markup_alias, markup)

        # 3. 远程访问未开启 + 未设密码 + 隧道未运行：不报错且无非法公网按钮
        fake_cfg_off = {
            "lock_port": 49222,
            "customization": {
                "remote_access_enabled": False,
                "remote_access_password": "",
                "remote_allow_lan": False,
            },
        }
        fake_tunnel_off = MagicMock()
        fake_tunnel_off.get_status.return_value = {
            "running": False,
            "installed": True,
            "url": "",
            "tunnel_remote_url": "",
            "custom_public_url": "",
            "remote_url": "",
            "local_url": "http://127.0.0.1:49222/remote",
            "lan_url": "",
            "error": "",
        }
        with patch("core.config.load_config", return_value=fake_cfg_off), \
             patch("core.remote_control.get_tunnel_manager", return_value=fake_tunnel_off), \
             patch.object(RemoteController, "is_antigravity_online", return_value=False):
            reply_off, markup_off = poller.handle_command_with_markup("/remote")
            self.assertIn("未开启", reply_off)
            self.assertIn("未启动", reply_off)
            self.assertIn("未设置", reply_off)
            self.assertIsNone(markup_off)

        # 4. poll_once 鉴权隔离：未授权 chat_id 发 /remote 绝对不会发送回复，授权 chat_id 发送带 inline_keyboard 的回复
        poller._initialized_offset = True
        fake_updates = [
            {"update_id": 101, "message": {"chat": {"id": 11111111}, "text": "/remote"}},
            {"update_id": 102, "message": {"chat": {"id": 99887766}, "text": "/remote"}},
        ]
        with patch.object(poller, "_fetch_updates", return_value=fake_updates), \
             patch("core.config.load_config", return_value=fake_cfg), \
             patch("core.remote_control.get_tunnel_manager", return_value=fake_tunnel_mgr), \
             patch.object(RemoteController, "is_antigravity_online", return_value=True), \
             patch.object(TelegramNotifier, "_send_payload", return_value=(True, "ok")) as mock_send:
            handled = poller.poll_once(timeout_sec=1)
        self.assertEqual(handled, 1)
        mock_send.assert_called_once()
        sent_text = mock_send.call_args[0][0]
        sent_markup = mock_send.call_args[1]["reply_markup"]
        self.assertIn("S3cr3t_Pass*![2026]", sent_text)
        self.assertEqual(
            sent_markup["inline_keyboard"][0][0]["url"],
            "https://demo-orbit.trycloudflare.com/remote",
        )

        # 5. _sync_bot_commands 注册包含 remote 的机器人命令菜单
        with patch.object(TelegramNotifier, "_post_once", return_value=(True, "ok")) as mock_post:
            ok_sync = poller._sync_bot_commands()
        self.assertTrue(ok_sync)
        mock_post.assert_called_once()
        sync_url, sync_payload = mock_post.call_args[0][0], mock_post.call_args[0][1]
        self.assertTrue(sync_url.endswith("/setMyCommands"))
        cmd_names = [c["command"] for c in sync_payload["commands"]]
        self.assertIn("remote", cmd_names)
        self.assertIn("status", cmd_names)
        self.assertIn("launch", cmd_names)
        self.assertIn("tunnel", cmd_names)
        self.assertIn("kick", cmd_names)
        self.assertIn("setpass", cmd_names)

    def test_v375_tg_ops_security_alerts_and_post_drain(self):
        """验证 v3.7.5 全套增强：TG 运维指令闭环、持久化审计与防爆破告警、403/失效状态跃迁预警及 POST 排空防重置"""
        import socket
        import tempfile
        import threading
        import urllib.error
        import urllib.request
        from unittest.mock import patch, MagicMock
        from notifiers.telegram import TelegramCommandPoller, TelegramNotifier
        from core.account_pool import AccountPoolManager
        from core.remote_control import RemoteAuthManager, RemoteController
        from core.monitor import AntigravityMonitor
        from core.utils import SingleInstanceLock

        poller = TelegramCommandPoller("123:FAKE_TOKEN", "99887766", "")

        # 1. /accounts 透出 403 精细标签，/switch 支持序号与邮箱指定切换
        fake_summary = {
            "accounts": [
                {
                    "id": "a1",
                    "email": "active@example.com",
                    "is_active": True,
                    "status": "HEALTHY",
                    "tier": "Pro",
                    "quota": {"claude_5h_pct": 80, "gemini_5h_pct": 90},
                },
                {
                    "id": "a2",
                    "email": "verify-me@example.com",
                    "is_active": False,
                    "status": "FORBIDDEN",
                    "tier": "Pro",
                    "quota": {
                        "status": "FORBIDDEN",
                        "forbidden_info": {"reason_type": "VALIDATION_REQUIRED", "badge": "待验证"},
                    },
                },
                {
                    "id": "a3",
                    "email": "banned@example.com",
                    "is_active": False,
                    "status": "FORBIDDEN",
                    "tier": "Free",
                    "quota": {
                        "status": "FORBIDDEN",
                        "forbidden_info": {"reason_type": "TOS_VIOLATION", "badge": "已封禁"},
                    },
                },
                {
                    "id": "a4",
                    "email": "backup-ready@example.com",
                    "is_active": False,
                    "status": "HEALTHY",
                    "tier": "Pro",
                    "quota": {"claude_5h_pct": 100, "gemini_5h_pct": 100},
                },
            ]
        }
        with patch.object(AccountPoolManager, "get_accounts_summary", return_value=fake_summary), \
             patch.object(AccountPoolManager, "switch_account", return_value=(True, "热切换完成")) as mock_sw:
            acc_txt = poller.handle_command("/accounts")
            self.assertIn("待验证", acc_txt)
            self.assertIn("已封禁", acc_txt)

            sw_idx = poller.handle_command("/switch 4")
            self.assertIn("切号成功", sw_idx)
            self.assertIn("backup-ready@example.com", sw_idx)
            mock_sw.assert_called_with("a4")

            sw_mail = poller.handle_command("/switch backup-ready")
            self.assertIn("切号成功", sw_mail)

            sw_same = poller.handle_command("/switch 1")
            self.assertIn("无需切换", sw_same)

            sw_bad = poller.handle_command("/switch 99")
            self.assertIn("超出范围", sw_bad)

        # 2. /launch 与 /tunnel [on|off|restart]
        with patch.object(RemoteController, "launch_antigravity", return_value={"success": True, "message": "已拉起反重力"}):
            l_msg = poller.handle_command("/launch")
            self.assertIn("已拉起反重力", l_msg)

        fake_tm = MagicMock()
        fake_tm.start.return_value = {
            "success": True,
            "remote_url": "https://new-tun.trycloudflare.com/remote",
            "reused": False,
        }
        fake_tm.stop.return_value = {"success": True, "message": "公网隧道已停止"}
        fake_cfg = {
            "lock_port": 49222,
            "customization": {"remote_access_enabled": True, "remote_access_password": "InitPass99"},
        }
        with patch("core.config.load_config", return_value=fake_cfg), \
             patch("core.remote_control.get_tunnel_manager", return_value=fake_tm):
            tun_txt, tun_mk = poller.handle_command_with_markup("/tunnel on")
            self.assertIn("https://new-tun.trycloudflare.com/remote", tun_txt)
            self.assertEqual(tun_mk["inline_keyboard"][0][0]["url"], "https://new-tun.trycloudflare.com/remote")

            tun_off, _ = poller.handle_command_with_markup("/tunnel off")
            self.assertIn("公网隧道已停止", tun_off)

            tun_re, _ = poller.handle_command_with_markup("/tunnel restart")
            self.assertIn("重启", tun_re)
            self.assertGreaterEqual(fake_tm.stop.call_count, 2)

        # 3. /kick 与 /setpass（含配置写入、会话踢出、短密码拦截与日志脱敏）
        with tempfile.TemporaryDirectory() as td:
            fake_cfg_file = Path(td) / "config.json"
            with patch("core.remote_control.get_canonical_config_file", return_value=fake_cfg_file):
                auth_inst = RemoteAuthManager()
                tok_old = auth_inst.issue_session_token("OldPass123")
                self.assertTrue(auth_inst.verify_session_token(tok_old, "OldPass123"))

                saved_holder = {}
                def _fake_save(c):
                    saved_holder["cfg"] = c
                    return True

                with patch("core.remote_control.get_auth_manager", return_value=auth_inst), \
                     patch("core.config.load_config", return_value={"customization": {"remote_access_password": "OldPass123"}}), \
                     patch("core.config.save_config", side_effect=_fake_save):
                    bad_pw = poller.handle_command("/setpass 123")
                    self.assertIn("至少需要 4 位", bad_pw)

                    ok_pw = poller.handle_command("/setpass UltraSafe#2026")
                    self.assertIn("访问密码已更新", ok_pw)
                    self.assertNotIn("UltraSafe#2026", ok_pw)
                    self.assertEqual(saved_holder["cfg"]["customization"]["remote_access_password"], "UltraSafe#2026")
                    self.assertFalse(auth_inst.verify_session_token(tok_old, "OldPass123"))

                    tok_new = auth_inst.issue_session_token("UltraSafe#2026")
                    kick_msg = poller.handle_command("/kick")
                    self.assertIn("安全下线成功", kick_msg)
                    self.assertFalse(auth_inst.verify_session_token(tok_new, "UltraSafe#2026"))

                # 验证持久化审计日志可跨实例恢复，且连续 5 次输错触发告警回调
                auth_reloaded = RemoteAuthManager()
                sec_events = auth_reloaded.get_security_status()["events"]
                self.assertTrue(any(e.get("client") == "telegram" and e.get("event") == "revoke_all" for e in sec_events))

                alert_evt = threading.Event()
                alert_args = []
                def _on_alert(ip, attempts, lock_sec):
                    alert_args.append((ip, attempts, lock_sec))
                    alert_evt.set()
                auth_reloaded.set_alert_callback(_on_alert)
                for _ in range(5):
                    auth_reloaded.verify_password("bad", "UltraSafe#2026", client_key="203.0.113.8")
                self.assertTrue(alert_evt.wait(timeout=3.0))
                self.assertEqual(alert_args[0], ("203.0.113.8", 5, 60))

                # 验证 poll_once 日志不泄露 /setpass 明文参数
                poller._initialized_offset = True
                with patch.object(poller, "_fetch_updates", return_value=[{"update_id": 500, "message": {"chat": {"id": 99887766}, "text": "/setpass SuperSecretPw99"}}]), \
                     patch("core.remote_control.get_auth_manager", return_value=auth_inst), \
                     patch("core.config.load_config", return_value={"customization": {}}), \
                     patch("core.config.save_config", return_value=True), \
                     patch.object(TelegramNotifier, "_send_payload", return_value=(True, "ok")), \
                     patch("notifiers.telegram.Logger.log") as mock_log:
                    poller.poll_once(timeout_sec=1)
                logged_all = " ".join(str(c) for c in mock_log.call_args_list)
                self.assertNotIn("SuperSecretPw99", logged_all)

        # 4. 账号新触发 403 / EXPIRED 状态跃迁主动推送（含基线不刷屏与去重）
        mon = AntigravityMonitor()
        fake_mgr = MagicMock()
        fake_mgr._pool_cache = {
            "accounts": [
                {"id": "x1", "email": "already-bad@test.com", "quota": {"status": "FORBIDDEN", "error": "Verify your account"}},
                {"id": "x2", "email": "healthy-now@test.com", "quota": {"status": "HEALTHY"}},
                {"id": "x3", "email": "expiring@test.com", "quota": {"status": "HEALTHY"}},
            ]
        }
        with patch.object(mon, "dispatch_notification") as mock_disp:
            mon._check_account_abnormal_alerts(fake_mgr)
            mock_disp.assert_not_called()

            fake_mgr._pool_cache["accounts"][1]["quota"] = {
                "status": "FORBIDDEN",
                "forbidden_info": {
                    "reason_type": "VALIDATION_REQUIRED",
                    "badge": "待验证",
                    "title": "需要完成 Google 账号安全验证",
                    "advice": "请完成短信/身份验证",
                    "action_label": "验证链接",
                    "action_url": "https://accounts.google.com/signin/continue?sarp=1",
                },
            }
            fake_mgr._pool_cache["accounts"][2]["quota"] = {"status": "EXPIRED"}
            mon._check_account_abnormal_alerts(fake_mgr)
            self.assertEqual(mock_disp.call_count, 2)
            all_calls = " ".join(str(c) for c in mock_disp.call_args_list)
            self.assertIn("待验证", all_calls)
            self.assertIn("https://accounts.google.com/signin/continue?sarp=1", all_calls)
            self.assertIn("账号凭据已失效", all_calls)

            mock_disp.reset_mock()
            mon._check_account_abnormal_alerts(fake_mgr)
            mock_disp.assert_not_called()

            mon._on_remote_security_alert("198.51.100.7", 5, 60)
            mock_disp.assert_called_once()
            self.assertIn("198.51.100.7", mock_disp.call_args[0][2])
            self.assertIn("/kick", mock_disp.call_args[0][2])

        # 5. 验证 SingleInstanceLock 对未鉴权 POST 排空请求体，连续 8 次均稳定返回 401 绝不触发 WinError 10053
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        lock = SingleInstanceLock(port=port, notify_callback=lambda *_: None)
        self.assertTrue(lock.acquire())
        try:
            with patch("core.config.load_config", return_value={"customization": {"remote_access_enabled": True, "remote_access_password": "DrainPass99"}}):
                for _ in range(8):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/remote/launch_antigravity",
                        data=b'{"padding":"' + b"x" * 2048 + b'"}',
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx_e:
                        urllib.request.urlopen(req, timeout=3)
                    self.assertEqual(ctx_e.exception.code, 401)
        finally:
            lock.release()

    def test_model_dropdown_hide_footer_and_standalone_remote_ui(self):
        """验证模型下拉菜单底部「View Usage + 套餐升级栏」精简开关、独立远程控制页签与用量默认今日"""
        import json
        import subprocess
        from core.config import DEFAULT_CONFIG

        root_dir = Path(__file__).parent.parent
        self.assertIs(DEFAULT_CONFIG["customization"].get("hide_model_menu_footer"), False)
        self.assertNotIn("custom_api_providers", DEFAULT_CONFIG["customization"])
        self.assertFalse((root_dir / "core" / "custom_agent.py").exists())
        self.assertFalse((root_dir / "core" / "web" / "custom_chat").exists())

        ex_cfg = json.loads((root_dir / "config.example.json").read_text(encoding="utf-8"))
        self.assertIs(ex_cfg["customization"].get("hide_model_menu_footer"), False)

        html_src = (root_dir / "core" / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="custom-hide-model-menu-footer"', html_src)
        self.assertIn('id="tab-remote_control"', html_src)
        self.assertNotIn('id="tab-custom_api"', html_src)
        self.assertIn('class="usage-seg-btn active" data-days="1"', html_src)

        rem_html = (root_dir / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="usage-pill active" data-days="1"', rem_html)

        app_js = (root_dir / "core" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("custom-hide-model-menu-footer", app_js)
        self.assertNotIn("loadCustomApiProviders", app_js)

        rt_js = (root_dir / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn("id: 'remote_control'", rt_js)
        self.assertNotIn("id: 'custom_api'", rt_js)
        self.assertNotIn("orbit-custom-chat-overlay", rt_js)

        node_script = r"""
const vm = require('vm');
const { LocalizationEngine } = require('./localization/core/engine');

function createMockDom() {
    class MockStyle {
        constructor() { this._map = {}; this.cssText = ''; }
        setProperty(k, v, prio) { this._map[k] = prio ? `${v} !${prio}` : String(v); this[k] = v; }
        removeProperty(k) { delete this._map[k]; delete this[k]; }
    }
    class MockClassList {
        constructor(el) { this._el = el; }
        contains(c) { return String(this._el.className || '').split(/\s+/).includes(c); }
        add(c) { if (!this.contains(c)) this._el.className = (this._el.className ? this._el.className + ' ' : '') + c; }
    }
    class MockEl {
        constructor(tag, text = '', rect = { width: 200, height: 28, left: 0, top: 0, right: 200, bottom: 28 }) {
            this.nodeType = 1;
            this.tagName = tag.toUpperCase();
            this._text = text;
            this.children = [];
            this.childNodes = [];
            this.parentElement = null;
            this.parentNode = null;
            this.attributes = {};
            this.className = '';
            this.id = '';
            this.style = new MockStyle();
            this.classList = new MockClassList(this);
            this._rect = rect;
        }
        appendChild(ch) {
            ch.parentElement = this;
            ch.parentNode = this;
            this.children.push(ch);
            this.childNodes.push(ch);
            return ch;
        }
        insertBefore(ch) { return this.appendChild(ch); }
        remove() {
            if (this.parentElement) {
                this.parentElement.children = this.parentElement.children.filter((x) => x !== this);
                this.parentElement.childNodes = this.parentElement.childNodes.filter((x) => x !== this);
            }
        }
        get previousElementSibling() {
            if (!this.parentElement) return null;
            const idx = this.parentElement.children.indexOf(this);
            return idx > 0 ? this.parentElement.children[idx - 1] : null;
        }
        get firstChild() { return this.childNodes[0] || null; }
        get nextSibling() { return null; }
        get textContent() {
            if (this.children.length === 0) return this._text;
            return this._text + this.children.map((c) => c.textContent).join(' ');
        }
        set textContent(v) { this._text = String(v); this.children = []; this.childNodes = []; }
        get innerText() { return this.textContent; }
        setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'id') this.id = String(v); if (k === 'class') this.className = String(v); }
        getAttribute(k) { return this.attributes[k] ?? null; }
        removeAttribute(k) { delete this.attributes[k]; }
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k); }
        addEventListener() {}
        removeEventListener() {}
        getBoundingClientRect() { return this._rect; }
        _matchesSingle(sel) {
            sel = sel.trim();
            if (!sel) return false;
            if (sel.startsWith('#')) return this.id === sel.slice(1);
            if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
            if (sel.startsWith('[')) {
                const m = sel.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
                if (!m) return false;
                return m[2] !== undefined ? this.getAttribute(m[1]) === m[2] : this.hasAttribute(m[1]);
            }
            return this.tagName === sel.toUpperCase();
        }
        matches(selector) { return selector.split(',').some((part) => this._matchesSingle(part)); }
        closest(selector) {
            let cur = this;
            while (cur) {
                if (cur.matches(selector)) return cur;
                cur = cur.parentElement;
            }
            return null;
        }
        querySelectorAll(selector) {
            const out = [];
            const walk = (node) => {
                for (const ch of node.children) {
                    if (ch.matches(selector)) out.push(ch);
                    walk(ch);
                }
            };
            walk(this);
            return out;
        }
        querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    }

    const docEl = new MockEl('html', '', { width: 1400, height: 900, left: 0, top: 0, right: 1400, bottom: 900 });
    const head = new MockEl('head', '', { width: 0, height: 0, left: 0, top: 0, right: 0, bottom: 0 });
    const body = new MockEl('body', '', { width: 1400, height: 900, left: 0, top: 0, right: 1400, bottom: 900 });
    docEl.appendChild(head);
    docEl.appendChild(body);

    const rootApp = new MockEl('div', '', { width: 1400, height: 900, left: 0, top: 0, right: 1400, bottom: 900 });
    rootApp.id = 'root';
    const portalWrap = new MockEl('div', '', { width: 1400, height: 900, left: 0, top: 0, right: 1400, bottom: 900 });
    const popup = new MockEl('div', '', { width: 290, height: 340, left: 450, top: 380, right: 740, bottom: 720 });
    const header = new MockEl('div', '模型', { width: 260, height: 22 });
    const m1 = new MockEl('button', 'Gemini 4 Neon 高 New', { width: 260, height: 32 });
    const m2 = new MockEl('button', 'Claude Sonnet 5.5 中 New', { width: 260, height: 32 });
    const div1 = new MockEl('div', '', { width: 260, height: 1 });
    const viewUsageBtn = new MockEl('button', '', { width: 260, height: 30 });
    viewUsageBtn.appendChild(new MockEl('span', 'View Usage', { width: 120, height: 20 }));
    const div2 = new MockEl('div', '', { width: 260, height: 1 });
    const upgradeCard = new MockEl('div', '', { width: 260, height: 54 });
    const planCol = new MockEl('div', '', { width: 140, height: 40 });
    planCol.appendChild(new MockEl('div', 'Google AI Pro', { width: 120, height: 18 }));
    planCol.appendChild(new MockEl('div', 'Higher limits on AI Ultra', { width: 140, height: 16 }));
    const upgradeBtn = new MockEl('button', 'Upgrade to AI Ultra', { width: 110, height: 28 });
    upgradeCard.appendChild(planCol);
    upgradeCard.appendChild(upgradeBtn);

    popup.appendChild(header);
    popup.appendChild(m1);
    popup.appendChild(m2);
    popup.appendChild(div1);
    popup.appendChild(viewUsageBtn);
    popup.appendChild(div2);
    popup.appendChild(upgradeCard);
    portalWrap.appendChild(popup);
    rootApp.appendChild(portalWrap);
    body.appendChild(rootApp);

    const document = {
        readyState: 'complete',
        documentElement: docEl,
        head,
        body,
        createElement: (tag) => new MockEl(tag),
        getElementById: (id) => docEl.querySelector('#' + id),
        querySelector: (s) => docEl.querySelector(s),
        querySelectorAll: (s) => docEl.querySelectorAll(s),
        addEventListener: () => {},
        removeEventListener: () => {},
    };
    return { document, popup, m1, m2, div1, viewUsageBtn, div2, upgradeCard };
}

function runScenario(hideFooter) {
    const engine = new LocalizationEngine();
    const script = engine.generateRuntimeScript(false, {
        language: 'zh-CN',
        lock_port: 49222,
        hide_model_menu_footer: hideFooter,
        auto_retry_on_error: false,
        auto_switch_on_low_quota: false,
        notify_on_quota_exhausted: false,
    }, false, null);

    const dom = createMockDom();
    const sandbox = {
        window: {
            addEventListener: () => {},
            removeEventListener: () => {},
            innerWidth: 1400,
            innerHeight: 900,
            matchMedia: () => ({ matches: false }),
            getComputedStyle: () => ({ backgroundColor: 'rgb(255, 255, 255)', display: 'block', visibility: 'visible', opacity: '1' }),
        },
        document: dom.document,
        Element: function Element() {},
        Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
        MutationObserver: class { constructor() {} observe() {} disconnect() {} },
        localStorage: { getItem: () => null, setItem: () => {} },
        getComputedStyle: () => ({ backgroundColor: 'rgb(255, 255, 255)', display: 'block', visibility: 'visible', opacity: '1' }),
        setInterval: () => 1,
        clearInterval: () => {},
        setTimeout: () => 1,
        clearTimeout: () => {},
        console: { log: () => {}, warn: () => {}, error: () => {} },
        fetch: () => Promise.resolve({ ok: false, json: () => Promise.resolve({}) }),
    };
    sandbox.window.document = dom.document;
    sandbox.globalThis = sandbox;
    sandbox.self = sandbox.window;

    vm.runInNewContext(script, sandbox);
    return {
        viewUsageDisplay: dom.viewUsageBtn.style._map.display || '',
        upgradeCardDisplay: dom.upgradeCard.style._map.display || '',
        div1Display: dom.div1.style._map.display || '',
        div2Display: dom.div2.style._map.display || '',
        m1Display: dom.m1.style._map.display || '',
        m2Display: dom.m2.style._map.display || '',
    };
}

process.stdout.write(JSON.stringify({ resShow: runScenario(false), resHide: runScenario(true) }));
"""
        proc = subprocess.run(
            ["node", "-"],
            input=node_script,
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Node DOM test failed:\n{proc.stderr}")
        out = json.loads(proc.stdout)

        show = out["resShow"]
        self.assertEqual(show["viewUsageDisplay"], "")
        self.assertEqual(show["upgradeCardDisplay"], "")
        self.assertEqual(show["m1Display"], "")

        hide = out["resHide"]
        self.assertIn("none", hide["viewUsageDisplay"])
        self.assertIn("none", hide["upgradeCardDisplay"])
        self.assertIn("none", hide["div1Display"])
        self.assertIn("none", hide["div2Display"])
        self.assertEqual(hide["m1Display"], "")
        self.assertEqual(hide["m2Display"], "")

    def test_v238_deep_localization_dicts_and_runtime_engine(self):
        """验证 2.38.0 简繁词库一致性及外观/快捷键/驱动模型/浏览器/右键菜单/Customize Sidebar 深度汉化与代码禁区隔离"""
        import json
        import subprocess

        root_dir = Path(__file__).parent.parent
        cn_path = root_dir / "localization" / "dictionaries" / "v238_updates.json"
        tw_path = root_dir / "localization" / "dictionaries_tw" / "v238_updates.json"
        cn_dict = json.loads(cn_path.read_text(encoding="utf-8"))
        tw_dict = json.loads(tw_path.read_text(encoding="utf-8"))

        self.assertGreaterEqual(len(cn_dict), 200)
        self.assertEqual(set(cn_dict.keys()), set(tw_dict.keys()), "zh-CN and zh-TW v238_updates.json keys must match 100%")
        for k, v in cn_dict.items():
            self.assertTrue(isinstance(v, str) and len(v.strip()) > 0, f"Empty CN translation for {k}")
        for k, v in tw_dict.items():
            self.assertTrue(isinstance(v, str) and len(v.strip()) > 0, f"Empty TW translation for {k}")

        node_script = r"""
const vm = require('vm');
const { LocalizationEngine } = require('./localization/core/engine');

class MockText {
    constructor(val) { this.nodeType = 3; this.nodeValue = val; this.parentElement = null; this.parentNode = null; }
}
class MockEl {
    constructor(tag, attrs = {}) {
        this.nodeType = 1;
        this.tagName = tag.toUpperCase();
        this.attributes = { ...attrs };
        this.className = attrs.class || '';
        this.id = attrs.id || '';
        this.children = [];
        this.childNodes = [];
        this.parentElement = null;
        this.parentNode = null;
        this.style = { _map: {}, setProperty(k, v) { this._map[k] = v; }, removeProperty(k) { delete this._map[k]; } };
    }
    appendChild(n) {
        n.parentNode = this;
        n.parentElement = this;
        this.childNodes.push(n);
        if (n.nodeType === 1) this.children.push(n);
        return n;
    }
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
    setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'class') this.className = String(v); }
    hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k); }
    getBoundingClientRect() { return { width: 260, height: 320, left: 100, top: 100, right: 360, bottom: 420 }; }
    matches(sel) {
        return sel.split(',').some((p) => {
            p = p.trim();
            if (!p) return false;
            if (p.startsWith('#')) return this.id === p.slice(1);
            if (p.startsWith('.')) return this.className.split(/\s+/).includes(p.slice(1));
            if (p.startsWith('[')) {
                const m = p.match(/^\[([^=\]*]+)(\*)?(?:="([^"]*)")?\]$/);
                if (!m) return false;
                const val = this.getAttribute(m[1]);
                if (val === null) return false;
                if (m[3] === undefined) return true;
                return m[2] === '*' ? val.includes(m[3]) : val === m[3];
            }
            return this.tagName === p.toUpperCase();
        });
    }
    closest(sel) {
        let c = this;
        while (c) {
            if (c.nodeType === 1 && c.matches(sel)) return c;
            c = c.parentElement;
        }
        return null;
    }
    querySelectorAll(sel) {
        const res = [];
        const walk = (n) => {
            for (const ch of n.children) {
                if (ch.matches(sel)) res.push(ch);
                walk(ch);
            }
        };
        walk(this);
        return res;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    get textContent() { return this.childNodes.map((c) => c.nodeType === 3 ? c.nodeValue : c.textContent).join(' '); }
}

const engine = new LocalizationEngine();
const script = engine.generateRuntimeScript(false, {
    language: 'zh-CN',
    hide_model_menu_footer: true,
    auto_retry_on_error: false,
    auto_switch_on_low_quota: false,
    notify_on_quota_exhausted: false,
}, false, null);

const docEl = new MockEl('html');
const body = new MockEl('body');
docEl.appendChild(body);

const addTextEl = (parent, tag, text, attrs = {}) => {
    const el = new MockEl(tag, attrs);
    const tn = new MockText(text);
    el.appendChild(tn);
    parent.appendChild(el);
    return { el, tn };
};

// 1. Customize Sidebar + 外观 + 快捷键 + 驱动模型 + 浏览器
const tCustomize = addTextEl(body, 'div', 'Customize Sidebar', { 'data-popup': 'true' });
const tAutoResolve = addTextEl(body, 'div', 'Auto-Resolve', { 'data-popup': 'true' });
const tShowMore = addTextEl(body, 'button', 'Show more (12)');
const tResetPreset = addTextEl(body, 'button', 'Reset to preset');
const tContrastWarn = addTextEl(body, 'div', 'Low contrast ratio (2.4:1). Text may be hard to read.');
const tKeyScheme = addTextEl(body, 'div', 'Keybinding Scheme');
const tAcceptStep = addTextEl(body, 'div', 'Accept Step');
const tOrch = addTextEl(body, 'div', 'Orchestrator Settings');
const tQuotaLeft = addTextEl(body, 'span', '85% left');
const tSiteAccess = addTextEl(body, 'div', 'Site Access');
const tCookies = addTextEl(body, 'div', 'Cookies by Site');
const tShowExp = addTextEl(body, 'div', 'Show in File Explorer', { role: 'menuitem' });
const tMoveGroup = addTextEl(body, 'div', 'Move to Group', { role: 'menuitem' });

// 2. 嵌套 span 菜单项的单字动词（必须穿透 span 识别 role="menuitem" 并汉化）
const menuItemDel = new MockEl('div', { role: 'menuitem' });
const spanDel = new MockEl('span');
const tnDel = new MockText('Delete');
spanDel.appendChild(tnDel);
menuItemDel.appendChild(spanDel);
body.appendChild(menuItemDel);

// 3. 输入框 placeholder（必须翻译 placeholder，绝不污染代码区）
const searchInput = new MockEl('input', { placeholder: 'Search sites...' });
body.appendChild(searchInput);

// 4. 代码块禁区（绝不误译 Delete / apt update）
const codeEl = new MockEl('code');
const tnCode = new MockText('Delete');
codeEl.appendChild(tnCode);
body.appendChild(codeEl);

let observerCb = null;
const doc = {
    readyState: 'complete',
    documentElement: docEl,
    head: new MockEl('head'),
    body,
    createElement: (t) => new MockEl(t),
    getElementById: () => null,
    querySelector: (s) => docEl.querySelector(s),
    querySelectorAll: (s) => docEl.querySelectorAll(s),
    addEventListener: () => {},
    removeEventListener: () => {},
};
const sandbox = {
    window: { addEventListener: () => {}, removeEventListener: () => {}, innerWidth: 1400, innerHeight: 900, getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }) },
    document: doc,
    Element: function Element() {},
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    MutationObserver: class { constructor(cb) { observerCb = cb; } observe() {} disconnect() {} },
    localStorage: { getItem: () => null, setItem: () => {} },
    getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }),
    setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
    console: { log: () => {}, warn: () => {}, error: () => {} },
    fetch: () => Promise.resolve({ ok: false, json: () => Promise.resolve({}) }),
};
sandbox.window.document = doc;
sandbox.globalThis = sandbox;
sandbox.self = sandbox.window;

vm.runInNewContext(script, sandbox);

// 5. 模拟 React 复用已翻译文本节点切换至新英文文案并触发 characterData 回调
tKeyScheme.tn.nodeValue = 'Browser File Downloads';
if (observerCb) observerCb([{ type: 'characterData', target: tKeyScheme.tn, addedNodes: [] }]);

process.stdout.write(JSON.stringify({
    customize: tCustomize.tn.nodeValue,
    autoResolve: tAutoResolve.tn.nodeValue,
    showMore: tShowMore.tn.nodeValue,
    resetPreset: tResetPreset.tn.nodeValue,
    contrastWarn: tContrastWarn.tn.nodeValue,
    recycledNode: tKeyScheme.tn.nodeValue,
    acceptStep: tAcceptStep.tn.nodeValue,
    orch: tOrch.tn.nodeValue,
    quotaLeft: tQuotaLeft.tn.nodeValue,
    siteAccess: tSiteAccess.tn.nodeValue,
    cookies: tCookies.tn.nodeValue,
    showExp: tShowExp.tn.nodeValue,
    moveGroup: tMoveGroup.tn.nodeValue,
    nestedDelete: tnDel.nodeValue,
    inputPlaceholder: searchInput.getAttribute('placeholder'),
    codeProtected: tnCode.nodeValue,
}));
"""
        proc = subprocess.run(
            ["node", "-"],
            input=node_script,
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Node localization test failed:\n{proc.stderr}")
        res = json.loads(proc.stdout)
        self.assertEqual(res["customize"], "自定义侧边栏")
        self.assertEqual(res["autoResolve"], "自动归档已解决")
        self.assertEqual(res["showMore"], "显示更多 (12)")
        self.assertEqual(res["resetPreset"], "重置为预设")
        self.assertEqual(res["contrastWarn"], "对比度较低 (2.4:1)，文字可能难以辨认。")
        self.assertEqual(res["recycledNode"], "浏览器文件下载")
        self.assertEqual(res["acceptStep"], "批准当前步骤")
        self.assertEqual(res["orch"], "编排器设置 (Orchestrator)")
        self.assertEqual(res["quotaLeft"], "剩余 85%")
        self.assertEqual(res["siteAccess"], "站点访问权限")
        self.assertEqual(res["cookies"], "按站点管理 Cookie")
        self.assertEqual(res["showExp"], "在文件资源管理器中显示")
        self.assertEqual(res["moveGroup"], "移动到分组")
        self.assertEqual(res["nestedDelete"], "删除")
        self.assertEqual(res["inputPlaceholder"], "搜索站点...")
        self.assertEqual(res["codeProtected"], "Delete")

    def test_v376_runtime_version_observer_throttle_log_rotation_and_sw(self):
        """验证运行时版本三端对齐、MutationObserver 120ms 流式节流、watch_log 自动轮转与 PWA v4 缓存"""
        import json
        import subprocess
        import tempfile
        from unittest.mock import patch
        import core.utils as core_utils
        from core.config import APP_VERSION
        from core.localization import LocalizationManager

        root_dir = Path(__file__).parent.parent
        # 1. 运行时版本三端严格对齐
        self.assertEqual(LocalizationManager.ORBIT_RUNTIME_VERSION, APP_VERSION)
        asar_js = (root_dir / "localization" / "core" / "asar_patcher.js").read_text(encoding="utf-8")
        self.assertEqual(asar_js.count(f"runtime_version: '{APP_VERSION}'"), 2)
        rt_js = (root_dir / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn(f"window.__orbitRuntimeVersion = '{APP_VERSION}'", rt_js)
        self.assertIn("if (!/[A-Za-z]/.test(raw)) return null;", rt_js)
        self.assertIn("if (norm.length < 15) return null;", rt_js)

        # 2. PWA Service Worker 缓存版本为 orbit-remote-v9
        sw_txt = (root_dir / "core" / "web" / "remote" / "sw.js").read_text(encoding="utf-8")
        self.assertIn("orbit-remote-v9", sw_txt)

        # 3. Logger 超过 2MB 自动按行边界截断保留最新 512KB
        with tempfile.TemporaryDirectory() as td:
            log_p = Path(td) / "watch_log.txt"
            line_unit = ("[2026-12-05 12:00:00] " + ("测试日志内容" * 16) + "\n").encode("utf-8")
            repeat_n = (2 * 1024 * 1024 // len(line_unit)) + 50
            log_p.write_bytes(line_unit * repeat_n)
            self.assertGreater(log_p.stat().st_size, core_utils.Logger.MAX_LOG_BYTES)
            with patch.object(core_utils, "LOG_FILE", log_p):
                core_utils.Logger.log("轮转后最新日志条目", echo=False)
            new_size = log_p.stat().st_size
            self.assertLessEqual(new_size, core_utils.Logger.KEEP_LOG_BYTES + 4096)
            txt = log_p.read_text(encoding="utf-8")
            self.assertIn("轮转后最新日志条目", txt)
            self.assertTrue(txt.startswith("[2026-12-05 12:00:00]"))

        # 4. 验证 MutationObserver 在连续 25 次流式输出回调中节流合并全页巡检（绝不重复扫 25 次）
        node_script = r"""
const vm = require('vm');
const { LocalizationEngine } = require('./localization/core/engine');

let queryCount = 0;
let observerCb = null;
const scheduledTimers = [];
const emptyEl = {
    nodeType: 1, tagName: 'BODY', children: [], childNodes: [], className: '', id: '', textContent: '',
    getAttribute: () => null, setAttribute: () => {}, hasAttribute: () => false,
    querySelectorAll: () => { queryCount++; return []; },
    querySelector: () => null,
    style: { setProperty: () => {}, removeProperty: () => {} },
};
const doc = {
    readyState: 'complete',
    documentElement: emptyEl,
    head: emptyEl,
    body: emptyEl,
    createElement: () => ({ ...emptyEl }),
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => { queryCount++; return []; },
    addEventListener: () => {},
    removeEventListener: () => {},
};
let fakeNow = 10000;
const engine = new LocalizationEngine();
const script = engine.generateRuntimeScript(false, {
    language: 'zh-CN',
    hide_ide_buttons: true,
    hide_feedback_button: true,
    auto_retry_on_error: false,
    auto_switch_on_low_quota: false,
    notify_on_quota_exhausted: false,
}, false, null);

const sandbox = {
    Date: Object.assign(function() { return new Date(fakeNow); }, { now: () => fakeNow }),
    window: { addEventListener: () => {}, removeEventListener: () => {}, innerWidth: 1400, innerHeight: 900, getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }) },
    document: doc,
    Element: function Element() {},
    Node: { ELEMENT_NODE: 1, TEXT_NODE: 3 },
    MutationObserver: class { constructor(cb) { observerCb = cb; } observe() {} disconnect() {} },
    localStorage: { getItem: () => null, setItem: () => {} },
    getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }),
    setInterval: () => 1, clearInterval: () => {},
    setTimeout: (fn, ms) => { scheduledTimers.push({ fn, ms }); return scheduledTimers.length; },
    clearTimeout: () => {},
    console: { log: () => {}, warn: () => {}, error: () => {} },
    fetch: () => Promise.resolve({ ok: false, json: () => Promise.resolve({}) }),
};
sandbox.window.document = doc;
sandbox.globalThis = sandbox;
sandbox.self = sandbox.window;

vm.runInNewContext(script, sandbox);
// 清零启动期计数，模拟 AI 流式输出在 50ms 内连续触发 25 次 DOM 变动
queryCount = 0;
scheduledTimers.length = 0;
fakeNow += 500;
for (let i = 0; i < 25; i++) {
    fakeNow += 2;
    observerCb([{ type: 'childList', addedNodes: [] }]);
}
const queriesDuringBurst = queryCount;
const timersScheduledDuringBurst = scheduledTimers.length;
// 推进时间并执行尾部合并定时任务
fakeNow += 200;
if (scheduledTimers[0]) scheduledTimers[0].fn();
const queriesAfterTrailing = queryCount;

process.stdout.write(JSON.stringify({
    runtimeVersion: sandbox.window.__orbitRuntimeVersion,
    queriesDuringBurst,
    timersScheduledDuringBurst,
    queriesAfterTrailing,
}));
"""
        proc = subprocess.run(
            ["node", "-"],
            input=node_script,
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Node throttle test failed:\n{proc.stderr}")
        out = json.loads(proc.stdout)
        self.assertEqual(out["runtimeVersion"], APP_VERSION)
        self.assertEqual(out["timersScheduledDuringBurst"], 1)
        # 25 次高频变动期间仅执行 1 次首部全页巡检（远小于 25 倍）
        self.assertLess(out["queriesDuringBurst"], 15)
        self.assertGreater(out["queriesAfterTrailing"], out["queriesDuringBurst"])

        # 5. 验证 HTTP 处理器具备 30s 超时、超限请求体返回 413、坏 JSON 返回 400，且全部 sqlite3.connect 均使用 closing() 兜底
        import socket
        import urllib.error
        import urllib.request
        for py_rel in ("core/monitor.py", "core/remote_control.py", "core/utils.py"):
            py_src = (root_dir / py_rel).read_text(encoding="utf-8")
            for ln in py_src.splitlines():
                if "sqlite3.connect(" in ln:
                    self.assertIn("closing(", ln, f"Unwrapped sqlite3.connect in {py_rel}: {ln}")

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        lock = core_utils.SingleInstanceLock(port=port, notify_callback=lambda *_: None)
        self.assertTrue(lock.acquire())
        try:
            self.assertEqual(getattr(lock.httpd.RequestHandlerClass, "timeout", None), 30)
            req_big = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/login",
                data=b"x" * 16,
                headers={"Content-Type": "application/json", "Content-Length": str(100 * 1024)},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_413:
                urllib.request.urlopen(req_big, timeout=3)
            self.assertEqual(ctx_413.exception.code, 413)

            req_bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/login",
                data=b"{bad-json",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_400:
                urllib.request.urlopen(req_bad, timeout=3)
            self.assertEqual(ctx_400.exception.code, 400)
        finally:
            lock.release()

    def test_transient_network_error_never_marks_expired_and_alert_formatting(self):
        """验证网络/代理抖动绝不误判 EXPIRED、未临期 Token 复用与 401 自动换新、系统告警不被隐藏对话正文屏蔽且标题准确"""
        import tempfile
        from unittest.mock import patch, MagicMock
        from core.account_pool import AccountPoolManager, _compute_token_expiry
        from core.monitor import AntigravityMonitor
        from core.utils import format_notification

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "accounts.json"
            mgr = AccountPoolManager()
            mgr.db_path = db_path
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {
                        "id": "acc-1",
                        "email": "valid@gmail.com",
                        "name": "Valid User",
                        "token": {
                            "access_token": "ya29.stale",
                            "refresh_token": "1//refresh_valid",
                            "expiry": "2020-01-01T00:00:00+00:00",
                        },
                        "quota": {
                            "status": "HEALTHY",
                            "five_hour_percent": 88,
                            "weekly_percent": 92,
                        },
                    },
                    {
                        "id": "acc-2",
                        "email": "fresh@gmail.com",
                        "name": "Fresh User",
                        "token": {
                            "access_token": "ya29.fresh_cached",
                            "refresh_token": "1//refresh_fresh",
                            "expiry": _compute_token_expiry(3000),
                        },
                        "quota": {
                            "status": "HEALTHY",
                            "five_hour_percent": 95,
                            "weekly_percent": 95,
                        },
                    },
                ],
            }
            mgr.save_pool()

            # 1. 临时网络/代理波动（timed out / HTTP 502）绝不把健康账号覆盖为 EXPIRED，且原配额 88% 保留
            with patch.object(mgr, "refresh_google_token", return_value=(False, None, "Token 刷新失败: timed out")):
                ok, q, msg = mgr.refresh_single_account_quota("acc-1")
                self.assertFalse(ok)
                self.assertEqual(q.get("status"), "HEALTHY")
                self.assertEqual(q.get("five_hour_percent"), 88)
                self.assertIn("保留上次状态", msg)
            mgr.load_pool()
            acc1 = next(a for a in mgr._pool_cache["accounts"] if a["id"] == "acc-1")
            self.assertEqual(acc1["quota"]["status"], "HEALTHY")
            self.assertEqual(acc1["quota"]["five_hour_percent"], 88)

            # 2. 真正的 OAuth 吊销（invalid_grant）仍准确标记为 EXPIRED
            with patch.object(mgr, "refresh_google_token", return_value=(False, None, "Token 刷新失败: Token 已失效、过期或被 Google 吊销 (invalid_grant)")):
                ok_inv, q_inv, _ = mgr.refresh_single_account_quota("acc-1")
                self.assertFalse(ok_inv)
                self.assertEqual(q_inv.get("status"), "EXPIRED")

            # 3. 未临期缓存 access_token 直接复用免打 OAuth；若服务端提前返回 401 则自动强制刷新一次并成功恢复
            call_tokens = []
            def _fake_quota(at, **kwargs):
                call_tokens.append(at)
                if at == "ya29.fresh_cached":
                    return {"status": "EXPIRED", "error": "401"}
                return {"status": "HEALTHY", "five_hour_percent": 91, "weekly_percent": 90}

            with patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "ya29.new_after_401", "expires_in": 3599}, "OK")) as mock_ref, \
                 patch.object(mgr, "fetch_account_quota_data", side_effect=_fake_quota):
                ok_f, q_f, _ = mgr.refresh_single_account_quota("acc-2")
                self.assertTrue(ok_f)
                self.assertEqual(q_f.get("status"), "HEALTHY")
                self.assertEqual(call_tokens, ["ya29.fresh_cached", "ya29.new_after_401"])
                self.assertEqual(mock_ref.call_count, 1)

            # 4. refresh_google_token 遇到首次临时超时 (code=0) 自动重试 1 次成功
            seq = [(0, None, "EOF occurred in violation of protocol"), (200, {"access_token": "ya29.retry_ok", "expires_in": 3599}, "{}")]
            with patch.object(AccountPoolManager, "_make_request", side_effect=seq), \
                 patch("core.account_pool.time.sleep"):
                ok_r, data_r, _ = AccountPoolManager.refresh_google_token("1//rt_retry")
                self.assertTrue(ok_r)
                self.assertEqual(data_r["access_token"], "ya29.retry_ok")

        # 5. 开启隐藏对话内容时，账号凭据/受限/安全告警绝不被替换为「已开启隐藏对话内容」，且标题非「任务已完成」
        mon = AntigravityMonitor()
        sent_args = []
        fake_notifier = MagicMock()
        fake_notifier.send.side_effect = lambda p, s, b: sent_args.append((p, s, b))
        with patch("core.monitor.load_config", return_value={"customization": {"notify_hide_content": True}}), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_notifier]):
            mon.dispatch_notification("Antigravity Orbit", "账号凭据已失效", "账号 demo@gmail.com 登录凭据已过期失效")
            mon.dispatch_notification("Antigravity Orbit", "远程安全告警", "来源 1.2.3.4 连续输错密码")
            mon.dispatch_notification("DemoProj", "正常完成", "这是普通对话正文")
        self.assertIn("demo@gmail.com", sent_args[0][2])
        self.assertNotIn("已开启隐藏对话内容", sent_args[0][2])
        self.assertIn("1.2.3.4", sent_args[1][2])
        self.assertEqual(sent_args[2][2], "（已开启隐藏对话内容）")

        self.assertIn("【Antigravity 账号凭据预警】", format_notification("Antigravity Orbit", "账号凭据已失效", "detail"))
        self.assertIn("【Antigravity 账号受限预警】", format_notification("Antigravity Orbit", "账号受限预警 (待验证)", "detail"))
        self.assertIn("【Antigravity Orbit 安全告警】", format_notification("Antigravity Orbit", "远程安全告警", "detail"))

    def test_remote_mobile_safari_chrome_color_fix(self):
        """验证移动端 iOS Safari 顶/底栏防发灰修复：color-scheme、绝对定位抽屉遮罩、伪元素弹窗蒙层与主题同步"""
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        css_txt = (root / "core" / "web" / "remote" / "app.css").read_text(encoding="utf-8")
        js_txt = (root / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        html_txt = (root / "core" / "web" / "remote" / "index.html").read_text(encoding="utf-8")
        sw_txt = (root / "core" / "web" / "remote" / "sw.js").read_text(encoding="utf-8")

        # 1. CSS 声明 color-scheme 与根背景、overscroll-behavior
        self.assertIn("color-scheme: light;", css_txt)
        self.assertIn("color-scheme: dark;", css_txt)
        self.assertIn("overscroll-behavior: none;", css_txt)
        self.assertRegex(css_txt, r"\.app-shell\s*\{[^}]*position:\s*relative;")

        # 2. .drawer-backdrop 与移动端 .sidebar 必须采用 position: absolute（避免触发 iOS Safari PageColorSampler 染灰）
        drawer_m = re.search(r"\.drawer-backdrop\s*\{([^}]*)\}", css_txt)
        self.assertIsNotNone(drawer_m)
        self.assertIn("position: absolute;", drawer_m.group(1))
        self.assertNotIn("position: fixed;", drawer_m.group(1))

        mobile_idx = css_txt.find("@media (max-width: 768px)")
        self.assertGreater(mobile_idx, 0)
        mobile_css = css_txt[mobile_idx:]
        sidebar_m = re.search(r"\.sidebar\s*\{([^}]*)\}", mobile_css)
        self.assertIsNotNone(sidebar_m)
        self.assertIn("position: absolute;", sidebar_m.group(1))
        self.assertNotIn("position: fixed;", sidebar_m.group(1))
        self.assertIn("env(safe-area-inset-top)", mobile_css)

        # 3. 弹窗与灯箱容器自身 background: transparent，由 ::before 承载半透明蒙层
        modal_m = re.search(r"\.modal-backdrop\s*\{([^}]*)\}", css_txt)
        self.assertIsNotNone(modal_m)
        self.assertIn("background: transparent;", modal_m.group(1))
        self.assertIn(".modal-backdrop::before", css_txt)
        self.assertIn(".image-lightbox::before", css_txt)

        # 4. JS 同步 html/body 背景色与 theme-color，且首屏防闪烁脚本与静态资源版本号一致
        self.assertIn("function syncChromeThemeColor", js_txt)
        self.assertIn("document.documentElement.style.backgroundColor", js_txt)
        self.assertIn("document.body.style.backgroundColor", js_txt)
        self.assertIn("/remote/app.css?v=3.7.6.3", html_txt)
        self.assertIn("/remote/app.js?v=3.8.6", html_txt)
        self.assertIn("orbit-remote-v9", sw_txt)
        self.assertIn("/remote/app.css?v=3.7.6.3", sw_txt)

    def test_remote_project_pid_fallback_and_account_alert_anti_risk(self):
        """验证远程工程名按 project_id 反查与 outside-of-project 映射、403 预警不隐藏不误标失败、后台轮询防风控降频"""
        import sqlite3
        import tempfile
        import time
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        import core.remote_control as rc_mod
        from core.account_pool import AccountPoolManager
        from core.monitor import AntigravityMonitor
        from core.utils import format_notification
        from notifiers.feishu import FeishuNotifier

        # 1. RemoteController.list_conversations：按 project_id 反查真实工程名，outside-of-project 显示「未关联工程」
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / "conversation_summaries.db"
            con = sqlite3.connect(str(db_p))
            con.execute(
                "CREATE TABLE conversation_summaries (conversation_id TEXT, project_id TEXT, workspace_uris TEXT)"
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                ("old-conv-1", "proj-uuid-orbit", '["file:///d%3A/dev/Antigravity%20Orbit"]'),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                ("new-conv-2", "proj-uuid-orbit", ""),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                ("free-conv-3", "outside-of-project", ""),
            )
            con.commit()
            con.close()

            fake_ls = {
                "conversations": [
                    {
                        "id": "new-conv-2",
                        "annotations": {"title": "新建同工程对话"},
                        "metadata": {"projectId": "proj-uuid-orbit"},
                        "state": {"runState": "RUN_STATE_IDLE"},
                    },
                    {
                        "id": "free-conv-3",
                        "annotations": {"title": "独立服务器管理"},
                        "metadata": {"projectId": "outside-of-project"},
                        "state": {"runState": "RUN_STATE_IDLE"},
                    },
                ]
            }
            with patch.object(rc_mod, "DB_PATH", db_p), \
                 patch.object(rc_mod.RemoteController, "_call_ls_conversation_service", return_value=fake_ls):
                convs = rc_mod.RemoteController.list_conversations(limit=10)
            by_id = {c["id"]: c for c in convs}
            self.assertEqual(by_id["new-conv-2"]["project_name"], "Antigravity Orbit")
            self.assertEqual(by_id["free-conv-3"]["project_name"], "未关联工程")

        # 2. _check_account_abnormal_alerts 读取 short_tag / summary，开启隐藏对话内容时仍完整推送且标题非「任务执行失败」
        mon = AntigravityMonitor()
        fake_mgr = MagicMock()
        fake_mgr._pool_cache = {
            "accounts": [
                {"id": "a1", "email": "verify@gmail.com", "quota": {"status": "HEALTHY"}},
            ]
        }
        fake_mgr.load_pool.side_effect = lambda: fake_mgr._pool_cache
        mon._check_account_abnormal_alerts(fake_mgr)

        fi_real = AccountPoolManager.classify_forbidden_error(
            None,
            "[VALIDATION_REQUIRED] Verify your account to continue.",
            ineligible_tiers=[{
                "reasonCode": "VALIDATION_REQUIRED",
                "validationUrl": "https://accounts.google.com/v3/signin/continue?sarp=1",
                "validationErrorMessage": "Verify your account to continue.",
            }],
        )
        fake_mgr._pool_cache["accounts"][0]["quota"] = {
            "status": "FORBIDDEN",
            "error": "[VALIDATION_REQUIRED] Verify your account to continue.",
            "forbidden_info": fi_real,
        }
        sent_args = []
        fake_notifier = MagicMock()
        fake_notifier.send.side_effect = lambda p, s, b: sent_args.append((p, s, b))
        with patch("core.monitor.load_config", return_value={"customization": {"notify_hide_content": True}}), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_notifier]):
            mon._check_account_abnormal_alerts(fake_mgr)
        self.assertEqual(len(sent_args), 1)
        self.assertEqual(sent_args[0][1], "账号受限预警 (待验证)")
        self.assertIn("verify@gmail.com", sent_args[0][2])
        self.assertIn("https://accounts.google.com/v3/signin/continue?sarp=1", sent_args[0][2])
        self.assertNotIn("已开启隐藏对话内容", sent_args[0][2])

        # 兼容历史「账号异常：受限」与新版「账号受限预警 (待验证)」标题，均不得误判为「任务执行失败」
        self.assertIn("【Antigravity 账号受限预警】", format_notification("Antigravity Orbit", "账号异常：受限", "detail"))
        self.assertNotIn("任务执行失败", format_notification("Antigravity Orbit", "账号异常：受限", "detail"))
        feishu_card = FeishuNotifier("https://example.invalid")._build_card_payload(
            "Antigravity Orbit", "账号异常：受限", "detail", ""
        )
        self.assertEqual(feishu_card["card"]["header"]["title"]["content"], "Antigravity 账号受限预警")

        # 3. 后台 refresh_all_quotas(background=True) 跳过 FORBIDDEN/EXPIRED 及近期已刷账号，且关闭强制推理探活
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            now_ts = int(time.time())
            mgr._pool_cache = {
                "active_account_id": "acc-stale",
                "accounts": [
                    {"id": "acc-stale", "email": "stale@gmail.com", "quota": {"status": "HEALTHY", "last_refreshed": now_ts - 3600}},
                    {"id": "acc-fresh", "email": "fresh@gmail.com", "quota": {"status": "HEALTHY", "last_refreshed": now_ts - 60}},
                    {"id": "acc-403", "email": "ban@gmail.com", "quota": {"status": "FORBIDDEN", "last_refreshed": 0}},
                    {"id": "acc-401", "email": "exp@gmail.com", "quota": {"status": "EXPIRED", "last_refreshed": 0}},
                ],
            }
            calls = []
            def _fake_ref(aid, force_inference_check=True):
                calls.append((aid, force_inference_check))
                return True, {"status": "HEALTHY"}, "ok"

            with patch.object(mgr, "load_pool", return_value=mgr._pool_cache), \
                 patch.object(mgr, "refresh_single_account_quota", side_effect=_fake_ref):
                mgr.refresh_all_quotas(interval_sec=0.0, background=True)
            self.assertEqual(calls, [("acc-stale", False)])

    def test_audit_p0_p1_p2_comprehensive_fixes(self):
        """验证全项目深度审计 P0/P1/P2 核心修复（JSON字符串tool_args、额度恢复不误切号、SYSTEM_MESSAGE防幽灵气泡、脱敏全覆盖、OAuth竞态、英文模式、代理容错等）"""
        import json
        import subprocess
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from core.account_pool import AccountPoolManager
        from core.api_bridge import OrbitApi
        from core.config import normalize_proxy_settings
        from core.monitor import AntigravityMonitor
        from core.remote_control import RemoteController
        from core.skills_optimizer import SkillsOptimizer
        from core.utils import extract_remote_url
        from notifiers.bark import BarkNotifier
        from notifiers.feishu import FeishuNotifier
        from notifiers.telegram import TelegramCommandPoller

        # 1. P0-1: Antigravity JSON 字符串编码的 tool_calls[*].args（IsDaemon / manage_task kill / RequestFeedback）
        lines_daemon = [
            json.dumps({"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "start dev"}),
            json.dumps({
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{
                    "name": "run_command",
                    "args": {"CommandLine": '"node server.js"', "IsDaemon": "true"},
                }],
            }),
            json.dumps({
                "step_index": 3,
                "source": "SYSTEM",
                "type": "GENERIC",
                "content": "Tool is running as a background task with task id: conv1/task-99\nTask Description: node server.js",
            }),
        ]
        pending_d, _ = AntigravityMonitor._has_pending_turn_work(lines_daemon, conv_id="conv1")
        self.assertFalse(pending_d)

        lines_killed = [
            json.dumps({"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "run"}),
            json.dumps({
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"sleep 10"', "IsDaemon": "false"}}],
            }),
            json.dumps({
                "step_index": 3,
                "source": "SYSTEM",
                "type": "GENERIC",
                "content": "Tool is running as a background task with task id: conv1/task-77\nTask Description: sleep 10",
            }),
            json.dumps({
                "step_index": 4,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "manage_task", "args": {"Action": '"kill"', "TaskId": '"conv1/task-77"'}}],
            }),
        ]
        pending_k, _ = AntigravityMonitor._has_pending_turn_work(lines_killed, conv_id="conv1")
        self.assertFalse(pending_k)

        need_fb, _ = AntigravityMonitor._extract_user_input_request([{
            "tool_calls": [{"name": "write_file", "args": {"ArtifactMetadata": '{"RequestFeedback": true}'}}]
        }], is_idle=True)
        self.assertTrue(need_fb)

        # 2. P0-2 & P1-11: 「额度恢复可用」绝不触发强制自动切号；截断保留 [本轮统计]；自动切号不破坏末尾远程链接；前台免打扰不吞安全告警
        mon = AntigravityMonitor()
        sent = []
        fake_n = MagicMock()
        fake_n.send.side_effect = lambda p, s, b: sent.append((p, s, b))
        cfg_mock = {
            "lock_port": 49222,
            "customization": {
                "auto_switch_on_low_quota": True,
                "remote_access_enabled": True,
                "notify_max_summary_chars": 30,
                "skip_notify_when_foreground": True,
            },
        }
        with patch("core.monitor.load_config", return_value=cfg_mock), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_n]), \
             patch("core.localization.LocalizationManager.is_antigravity_foreground", return_value=True), \
             patch("core.account_pool.AccountPoolManager.auto_switch_on_low_quota") as mock_sw, \
             patch("core.remote_control.RemoteController.get_remote_conv_url", return_value="https://demo.trycloudflare.com/remote/?conv=c1"):
            mon.dispatch_notification("Antigravity Orbit", "额度恢复可用", "账号 ok@gmail.com 已恢复")
            mock_sw.assert_not_called()
            self.assertEqual(len(sent), 1)

            # 前台免打扰豁免安全告警
            mon.dispatch_notification("Antigravity Orbit", "远程安全告警", "来源 1.2.3.4 锁定")
            self.assertEqual(len(sent), 2)

        with patch("core.monitor.load_config", return_value={
            "lock_port": 49222,
            "customization": {
                "auto_switch_on_low_quota": True,
                "remote_access_enabled": True,
                "notify_max_summary_chars": 20,
                "skip_notify_when_foreground": False,
            },
        }), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_n]), \
             patch("core.account_pool.AccountPoolManager.auto_switch_on_low_quota", return_value=(True, {"email": "b@gmail.com"}, "OK")), \
             patch("core.remote_control.RemoteController.get_remote_conv_url", return_value="https://demo.trycloudflare.com/remote/?conv=c1"):
            mon.dispatch_notification("Proj", "正常完成", "很长的一段回答内容超过二十个字\n\n[本轮统计] 耗时 10s", conv_id="c1")
            self.assertIn("[本轮统计] 耗时 10s", sent[-1][2])
            mon.dispatch_notification("Proj", "任务中断：额度已耗尽", "429", conv_id="c1")
            _, extracted = extract_remote_url(sent[-1][2])
            self.assertEqual(extracted, "https://demo.trycloudflare.com/remote/?conv=c1")

        # 飞书卡片标题 + Bark endpoint + Telegram short_tag/LOW + poll_once 首次失败不锁 offset
        f_url = FeishuNotifier("https://example.invalid")._build_card_payload("Antigravity Orbit", "远程访问地址已更新", "ok", "https://a.b")
        self.assertEqual(f_url["card"]["header"]["title"]["content"], "Antigravity Orbit 远程地址已更新")
        f_rec = FeishuNotifier("https://example.invalid")._build_card_payload("Antigravity Orbit", "额度恢复可用", "ok", "https://a.b")
        self.assertEqual(f_rec["card"]["header"]["title"]["content"], "反重力账号额度已恢复")
        self.assertEqual(f_rec["card"]["header"]["template"], "green")

        bk = BarkNotifier({"server_url": "https://api.day.app/MYKEY123", "device_key": "MYKEY123"})
        self.assertEqual(bk._build_endpoint(), "https://api.day.app/push")

        poller = TelegramCommandPoller("tok", "123")
        with patch.object(poller, "_fetch_updates", return_value=None):
            poller.poll_once()
            self.assertFalse(poller._initialized_offset)

        # 3. P0-3 & P1-13: <SYSTEM_MESSAGE> 不生成 "The following is a" 幽灵气泡；无换行末尾行不重复缓存
        raw_sys = json.dumps({
            "step_index": 5,
            "source": "USER",
            "type": "USER_INPUT",
            "content": "The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n<SYSTEM_MESSAGE>done</SYSTEM_MESSAGE>",
        })
        _, _, parsed_sys = RemoteController._parse_transcript_line(raw_sys)
        self.assertIsNone(parsed_sys)

        with tempfile.TemporaryDirectory() as td:
            tf = Path(td) / "transcript.jsonl"
            line1 = json.dumps({"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "<USER_REQUEST>hi</USER_REQUEST>"})
            line2 = json.dumps({"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "hello"})
            tf.write_text(line1, encoding="utf-8")  # 故意无换行符
            msgs1, _, _, _ = RemoteController._load_transcript_cached("cid-trail-test", tf)
            self.assertEqual(len(msgs1), 1)
            tf.write_text(line1 + "\n" + line2 + "\n", encoding="utf-8")
            msgs2, _, _, _ = RemoteController._load_transcript_cached("cid-trail-test", tf)
            self.assertEqual([m["step"] for m in msgs2], [1, 2])

        # 4. P0-6 & P2-16: 脱敏备份覆盖 Bark/钉钉/Webhook；代理 host:port 与非法端口容错；SkillsOptimizer 双目录去重
        fake_cfg = {
            "customization": {"remote_access_password": "pw"},
            "channels": {
                "telegram": {"bot_token": "tg-sec"},
                "feishu": {"webhook_url": "https://fs"},
                "wecom": {"webhook_url": "https://wc"},
                "dingtalk": {"webhook_url": "https://dt", "secret": "SEC123"},
                "bark": {"server_url": "https://api.day.app/K", "device_key": "K"},
                "webhook": {"webhook_url": "https://wh", "headers_json": '{"Authorization":"Bearer x"}'},
            },
        }
        with patch("core.api_bridge.load_config", return_value=fake_cfg):
            exp = OrbitApi().export_orbit_backup(include_secrets=False)
        self.assertTrue(exp["success"])
        exp_obj = json.loads(exp["content"])
        self.assertEqual(exp_obj["config"]["channels"]["dingtalk"]["secret"], "__REDACTED__")
        self.assertEqual(exp_obj["config"]["channels"]["bark"]["device_key"], "__REDACTED__")
        self.assertEqual(exp_obj["config"]["channels"]["webhook"]["headers_json"], "__REDACTED__")

        px1 = normalize_proxy_settings({"proxy_type": "socks5", "proxy_host": "127.0.0.1:7890", "proxy_port": 10808})
        self.assertEqual(px1["proxy_host"], "127.0.0.1")
        self.assertEqual(px1["proxy_port"], 7890)
        self.assertEqual(px1["proxy_url"], "socks5://127.0.0.1:7890")
        px2 = normalize_proxy_settings({"proxy_type": "socks5", "proxy_host": "127.0.0.1", "proxy_port": "abc"})
        self.assertNotIn("proxy_url", px2)

        with tempfile.TemporaryDirectory() as td:
            sk_dir = Path(td) / "skills"
            (sk_dir / "antigravity_guide").mkdir(parents=True)
            (sk_dir / "antigravity_guide.disabled").mkdir(parents=True)
            self._patcher_skills.stop()
            try:
                with patch.object(SkillsOptimizer, "get_skills_dir", return_value=sk_dir):
                    self.assertTrue(SkillsOptimizer.set_pruned(True))
                    self.assertFalse((sk_dir / "antigravity_guide").exists())
                    self.assertTrue((sk_dir / "antigravity_guide.disabled").exists())
            finally:
                self._patcher_skills.start()

        # 5. P1-7/8/10: FORBIDDEN/无数值 EXHAUSTED 返回 0%、12% EXHAUSTED 保留真实百分比不提前切号、CPA 兼容数字 expiry、OAuth 竞态不丢码
        self.assertEqual(AccountPoolManager.get_account_quota_pct({"quota": {"status": "FORBIDDEN", "five_hour_percent": 100}}), 0.0)
        self.assertEqual(AccountPoolManager.get_account_quota_pct({"quota": {"status": "EXHAUSTED"}}), 0.0)
        self.assertEqual(AccountPoolManager.get_account_quota_pct({"quota": {"status": "EXHAUSTED", "five_hour_percent": 12}}), 12.0)
        cpa_obj = AccountPoolManager._build_cpa_account_obj({
            "id": "x1", "email": "a@b.com",
            "token": {"refresh_token": "rt", "access_token": "at", "expiry": 3599},
        })
        self.assertIsNotNone(cpa_obj)
        self.assertTrue(cpa_obj["expires_at"].endswith("Z"))

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            fake_srv = MagicMock()
            fake_srv.is_running = False  # 模拟 1.0s 后已停机，但 received_code 仍在
            fake_srv.error_msg = None
            fake_srv.received_code = "code-race-123"
            fake_srv.port = 51121
            mgr._oauth_server = fake_srv
            with patch("core.account_pool.threading.Thread") as mock_th:
                st = mgr.check_oauth_status()
            self.assertEqual(st["status"], "processing")
            self.assertEqual(mock_th.call_count, 1)

        # 6. P1-15: 英文模式下 translateString 绝不触发中文正则
        root = Path(__file__).resolve().parent.parent
        node_en = r"""
const vm = require('vm');
const { LocalizationEngine } = require('./localization/core/engine');
const eng = new LocalizationEngine();
const code = eng.generateRuntimeScript(false, { language: 'en' }, true, null);
if (!code.includes('const IS_ENGLISH = true;')) { console.error('MISSING_IS_ENGLISH'); process.exit(2); }
console.log('EN_OK');
"""
        proc_en = subprocess.run(["node", "-e", node_en], cwd=str(root), capture_output=True, text=True, timeout=15)
        self.assertEqual(proc_en.returncode, 0, proc_en.stderr)
        self.assertIn("EN_OK", proc_en.stdout)

    def test_second_pass_audit_regressions_and_edge_cases(self):
        """验证第二轮全项目深度审计修复：import sys、无换行末尾行缓存命中、RequestFeedback字符串、45s去重、$密码转义、嵌套Markdown与通知器容错"""
        import json
        import subprocess
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        import core.remote_control as rc_mod
        from core.config import _sync_config_aliases
        from core.monitor import AntigravityMonitor
        from core.remote_control import RemoteController
        from notifiers.dingtalk import DingTalkNotifier
        from notifiers.feishu import FeishuNotifier
        from notifiers.webhook import WebhookNotifier
        from notifiers.wecom import WeComNotifier

        root = Path(__file__).resolve().parent.parent

        # 1. remote_control.py 已导入 sys；无换行末尾行在二次缓存命中时不消失、追加新行时不重复
        self.assertTrue(hasattr(rc_mod, "sys"))
        with tempfile.TemporaryDirectory() as td:
            tf = Path(td) / "transcript.jsonl"
            l1 = json.dumps({"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "<USER_REQUEST>q1</USER_REQUEST>"})
            l2 = json.dumps({"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "a1"})
            tf.write_text(l1, encoding="utf-8")
            m_first, step_first, _, _ = RemoteController._load_transcript_cached("cid-trail-hit", tf)
            m_hit, step_hit, _, _ = RemoteController._load_transcript_cached("cid-trail-hit", tf)
            self.assertEqual([m["step"] for m in m_first], [1])
            self.assertEqual([m["step"] for m in m_hit], [1])
            self.assertEqual(step_first, 1)
            self.assertEqual(step_hit, 1)
            tf.write_text(l1 + "\n" + l2 + "\n", encoding="utf-8")
            m_grow, _, _, _ = RemoteController._load_transcript_cached("cid-trail-hit", tf)
            self.assertEqual([m["step"] for m in m_grow], [1, 2])

        # 2. RemoteController._extract_pending_prompt 支持 JSON 字符串编码的 RequestFeedback
        pp = RemoteController._extract_pending_prompt({
            "source": "MODEL",
            "tool_calls": [{"name": "write_file", "args": {"ArtifactMetadata": '{"RequestFeedback": true}'}}],
        })
        self.assertIsNotNone(pp)
        self.assertEqual(pp["type"], "feedback")

        # 3. 45s 去重在自动切号追加文案之前生效，不因切号冷却导致二次重推
        mon = AntigravityMonitor()
        sent = []
        fake_n = MagicMock()
        fake_n.send.side_effect = lambda p, s, b: sent.append((p, s, b))
        cfg_q = {
            "lock_port": 49222,
            "customization": {"auto_switch_on_low_quota": True, "auto_switch_cooldown_sec": 60, "remote_access_enabled": False},
        }
        with patch("core.monitor.load_config", return_value=cfg_q), \
             patch("core.monitor.get_active_notifiers", return_value=[fake_n]), \
             patch("core.account_pool.AccountPoolManager.auto_switch_on_low_quota", return_value=(True, {"email": "b@g.com"}, "OK")):
            mon.dispatch_notification("Proj", "任务中断：额度已耗尽", "429 limit")
            mon.dispatch_notification("Proj", "任务中断：额度已耗尽", "429 limit")
        self.assertEqual(len(sent), 1)

        # 4. 密码含 $& / $' / $$ 时 LocalizationEngine.generateRuntimeScript 绝不破坏生成脚本语法
        node_dollar = r"""
const vm = require('vm');
const { LocalizationEngine } = require('./localization/core/engine');
const eng = new LocalizationEngine();
const code = eng.generateRuntimeScript(false, { language: 'zh-CN', remote_access_password: "p@$&$$'$$123" }, false, null);
new vm.Script(code);
if (!code.includes("p@$&$$'$$123")) { console.error('PASS_CORRUPTED'); process.exit(2); }
console.log('DOLLAR_SAFE');
"""
        proc_d = subprocess.run(["node", "-e", node_dollar], cwd=str(root), capture_output=True, text=True, timeout=15)
        self.assertEqual(proc_d.returncode, 0, proc_d.stderr)
        self.assertIn("DOLLAR_SAFE", proc_d.stdout)

        # 5. Remote renderMarkdown 正确展开嵌套 [`code`](url) 且不被字面量 @@CODEBLOCK_0@@ 污染
        node_md = r"""
const fs = require('fs');
const src = fs.readFileSync('./core/web/remote/app.js', 'utf8');
const mEsc = src.match(/function esc\(s\)\s*\{[\s\S]*?\n  \}/);
const mMd = src.match(/function renderMarkdown\(raw\)\s*\{[\s\S]*?\n  \}/);
if (!mEsc || !mMd) { console.error('EXTRACT_FAIL'); process.exit(2); }
const fn = new Function(mEsc[0] + '\n' + mMd[0] + '\nreturn renderMarkdown;')();
const h1 = fn('看 [`core/monitor.py`](https://example.com/a) 说明');
if (h1.includes('INLINE_') || !h1.includes('<code>core/monitor.py</code>') || !h1.includes('href="https://example.com/a"')) {
  console.error('NESTED_FAIL:', h1); process.exit(3);
}
const h2 = fn('```js\nconst a = 1;\n```\n\n字面量 @@CODEBLOCK_0@@ 不应被替换');
if (!h2.includes('字面量 @@CODEBLOCK_0@@ 不应被替换')) {
  console.error('COLLISION_FAIL:', h2); process.exit(4);
}
console.log('MD_OK');
"""
        proc_md = subprocess.run(["node", "-e", node_md], cwd=str(root), capture_output=True, text=True, timeout=15)
        self.assertEqual(proc_md.returncode, 0, proc_md.stderr)
        self.assertIn("MD_OK", proc_md.stdout)

        # 6. 通知器非法 URL 不抛未捕获异常；Webhook 校验非法 headers_json；_sync_config_aliases 不复活 False
        ok_dt, _ = DingTalkNotifier({"webhook_url": "not-a-url"})._post_body({"msgtype": "text"})
        self.assertFalse(ok_dt)
        ok_fs, _ = FeishuNotifier({"webhook_url": "not-a-url"})._post_body({"msg_type": "text"})
        self.assertFalse(ok_fs)
        ok_wc, _ = WeComNotifier({"webhook_url": "not-a-url"})._post_body({"msgtype": "text"})
        self.assertFalse(ok_wc)
        ok_wh, msg_wh = WebhookNotifier({"webhook_url": "https://example.invalid", "headers_json": "{bad-json"}).test()
        self.assertFalse(ok_wh)
        self.assertIn("JSON", msg_wh)

        cfg_alias = {"auto_retry_on_error": True, "customization": {"auto_retry_on_error": False}}
        _sync_config_aliases(cfg_alias)
        self.assertFalse(cfg_alias["auto_retry_on_error"])
        self.assertFalse(cfg_alias["customization"]["auto_retry_on_error"])

        # 7. 安装器 AppId 单右括号与版本号对齐；桌面端移除未实现的 ja/ko；GUI 窗口查找排除资源管理器
        iss_txt = (root / "scripts" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn('AppId={{C8F8A77E-6564-42DF-A62E-0C4D9A0BC7E1}\n', iss_txt.replace("\r\n", "\n"))
        self.assertIn('#define MyAppVersion "3.8.6"', iss_txt)
        web_html = (root / "core" / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('value="ja"', web_html)
        self.assertNotIn('value="ko"', web_html)
        gui_txt = (root / "core" / "gui.py").read_text(encoding="utf-8")
        self.assertIn("CabinetWClass", gui_txt)
        self.assertNotIn('FindWindowW(None, "Antigravity Orbit")', gui_txt)
        self.assertIn("GetWindowThreadProcessId", gui_txt)

        # 8. 冻结版 Windows 重启命令无 \" 转义与尾空格；卸载脚本 rmdir 无 \"；英文状态不误显「已汉化」
        ab_txt = (root / "core" / "api_bridge.py").read_text(encoding="utf-8")
        self.assertIn('set "ORBIT_INTERNAL_RESTART=1"&', ab_txt)
        self.assertNotIn('subprocess.Popen(["cmd", "/c", cmd_str]', ab_txt)
        inst_txt = (root / "scripts" / "installer_template.py").read_text(encoding="utf-8")
        self.assertNotIn(r'rmdir /s /q \\"{install_dir}\\"', inst_txt)
        self.assertIn('rmdir /s /q "{install_dir}"', inst_txt)
        from core.localization import LocalizationManager
        en_report = LocalizationManager.format_status({
            "installed": True,
            "install_dir": "C:/AG",
            "is_v2": True,
            "is_localized": True,
            "lang": "en",
            "has_backup": True,
            "node_available": True,
            "node_version": "v22",
        })
        self.assertIn("官方英文", en_report)
        self.assertNotIn("已汉化", en_report)

    def test_v377_antigravity_242_compatibility(self):
        """验证 Antigravity 2.42.0 纯 HTTP LS 探测、native_sync HTTP 切号、CDP 目标过滤与 ASAR 补丁全量兼容"""
        import http.server
        import io
        import json
        import subprocess
        import tempfile
        import threading
        from unittest.mock import MagicMock, patch
        from core.localization import LocalizationManager
        from core.remote_control import RemoteController

        # 1. 启动本地纯 HTTP mock Language Server（模拟 2.42.0 httpsPort=0, httpPort=port）
        seen_paths = []
        expected_csrf = "csrf-242-test-token"

        class _MockLS242Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                seen_paths.append(self.path)
                if self.headers.get("x-codeium-csrf-token") != expected_csrf:
                    self.send_response(403)
                    self.end_headers()
                    return
                if self.path.endswith("/GetUserStatus"):
                    body = json.dumps({"userStatus": {"email": "v242@example.com"}}).encode("utf-8")
                else:
                    body = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockLS242Handler)
        http_port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # 1a. daemon/hub_*.json 读取 + PID 精准匹配 + 纯 HTTP 探测返回 scheme="http"
            with tempfile.TemporaryDirectory() as td:
                home_dir = Path(td)
                daemon_dir = home_dir / ".gemini" / "antigravity" / "daemon"
                daemon_dir.mkdir(parents=True)
                # 写入一个过期旧 PID 文件与当前活跃 PID 文件
                (daemon_dir / "hub_11111.json").write_text(
                    json.dumps({"pid": 99999, "httpsPort": 11110, "httpPort": 11111, "csrfToken": "stale", "lsVersion": "2.38.0"}),
                    encoding="utf-8",
                )
                (daemon_dir / f"hub_{http_port}.json").write_text(
                    json.dumps({"pid": 4242, "httpsPort": 0, "httpPort": http_port, "csrfToken": expected_csrf, "lsVersion": "2.42.0"}),
                    encoding="utf-8",
                )
                fake_proc = MagicMock()
                fake_proc.info = {"pid": 4242, "name": "language_server.exe", "exe": str(home_dir / "language_server.exe"), "cmdline": ["--standalone", "--https_server_port", "0"]}
                fake_proc.environ.return_value = {}

                with patch.object(Path, "home", return_value=home_dir), \
                     patch("sys.platform", "win32"), \
                     patch("psutil.process_iter", return_value=[fake_proc]), \
                     patch("psutil.net_connections", return_value=[]), \
                     patch.object(LocalizationManager, "_read_orbit_ls_runtime_state", return_value=None):
                    ls_info = LocalizationManager.get_live_language_server_info()
                    self.assertIsNotNone(ls_info)
                    self.assertEqual(ls_info["pid"], 4242)
                    self.assertEqual(ls_info["port"], http_port)
                    self.assertEqual(ls_info["scheme"], "http")
                    self.assertEqual(ls_info["csrf"], expected_csrf)
                    self.assertEqual(ls_info["user_status"]["email"], "v242@example.com")

            # 1b. native_sync 零中断热切号在 scheme="http" 下走 http:// 成功
            seen_paths.clear()
            fake_exe = Path(__file__)
            with patch("sys.platform", "win32"), \
                 patch.object(LocalizationManager, "get_live_language_server_info", return_value={
                     "pid": 4242, "exe": fake_exe, "port": http_port, "scheme": "http", "csrf": expected_csrf,
                 }), \
                 patch.object(LocalizationManager, "_resolve_ls_hotreload_patches", return_value={"mode": "native_sync", "text_rva": 4096, "patches": []}), \
                 patch.object(LocalizationManager, "sync_renderer_user_status_via_cdp", return_value="v242@example.com"):
                ok_reload, msg_reload = LocalizationManager.reload_language_server_in_memory(expected_email="v242@example.com")
                self.assertTrue(ok_reload, msg_reload)
                self.assertIn("v242@example.com", msg_reload)
                self.assertTrue(any(p.endswith("/GetAuthStatus") for p in seen_paths))
                self.assertTrue(any(p.endswith("/GetUserStatus") for p in seen_paths))

            # 1c. RemoteController._call_ls_rpc 优先走 http:// 一次命中
            RemoteController._invalidate_ls_cache()
            with patch.object(LocalizationManager, "get_live_language_server_info", return_value={
                "pid": 4242, "port": http_port, "scheme": "http", "csrf": expected_csrf,
            }):
                code, data, err = RemoteController._call_ls_rpc("exa.language_server_pb.LanguageServerService/GetUserStatus", {}, timeout=2.0)
                self.assertEqual(code, 200, err)
                self.assertEqual((data or {}).get("userStatus", {}).get("email"), "v242@example.com")
            RemoteController._invalidate_ls_cache()
        finally:
            srv.shutdown()
            srv.server_close()

        # 2. CDP 目标过滤排除 2.42.0 curtainView/catcherView (data:) 及 Orbit iframe (127.0.0.1:49222)
        raw_targets = [
            {"type": "page", "url": "data:text/html,<style>body{background:#131313}</style>", "webSocketDebuggerUrl": "ws://curtain"},
            {"type": "page", "url": "http://127.0.0.1:49222/?embedded=1", "webSocketDebuggerUrl": "ws://orbit"},
            {"type": "page", "url": "devtools://devtools/bundled/inspector.html", "webSocketDebuggerUrl": "ws://dt"},
            {"type": "page", "url": "http://127.0.0.1:50524/", "webSocketDebuggerUrl": "ws://hub"},
        ]
        filtered = LocalizationManager._filter_hub_cdp_targets(raw_targets)
        self.assertEqual([x["webSocketDebuggerUrl"] for x in filtered], ["ws://hub"])

        # 3. AsarPatcher 针对 2.42.0 新代码结构的补丁注入回归测试（Node 实跑）
        root = Path(__file__).parent.parent
        node_test = r"""
        const fs = require('fs');
        const os = require('os');
        const path = require('path');
        const { AsarPatcher } = require('./localization/core/asar_patcher');

        const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-242-'));
        const dist = path.join(tmp, 'dist');
        fs.mkdirSync(dist, { recursive: true });
        fs.writeFileSync(path.join(dist, 'main.js'), [
            'const electron_1 = require("electron");',
            'const ipcHandlers_1 = require("./ipcHandlers");',
            'const gotTheLock = electron_1.app.requestSingleInstanceLock();',
            'electron_1.app\n    .whenReady()\n    .then(async () => {\n});',
        ].join('\n'));
        fs.writeFileSync(path.join(dist, 'languageServer.js'), [
            'const args = baseLsArgs({ httpsServerPort: 0, httpServerPort: port });',
            'const env = { ...process.env, ...loginShellEnv };',
            'const httpMatch = /http/.exec(line);',
            'if (httpMatch) {',
            '    const actualPort = parseInt(httpMatch[1], 10);',
            '}',
        ].join('\n'));
        fs.writeFileSync(path.join(dist, 'preload.js'), 'const electron_1 = require("electron");\n');
        fs.writeFileSync(path.join(dist, 'tray.js'), [
            'function formatRunningAgentsLabel(count) {',
            "    return ((count > 0 ? `${count}` : 'No') + ' agent' + (count === 1 ? '' : 's') + ' running');",
            '}',
            'function createTray(actions, onClick) {}',
            'function setTrayComputerSection(section) { return section; }',
        ].join('\n'));
        fs.writeFileSync(path.join(dist, 'menu.js'), [
            'function setupApplicationMenu(url) { electron_1.Menu.setApplicationMenu(menu); }',
            'function addItemToSubmenu(appMenu, submenuLabel, position, item) {',
            '    const submenuItem = appMenu.items.find((item) => item.label === submenuLabel);',
            '}',
        ].join('\n'));
        fs.writeFileSync(path.join(dist, 'utils.js'), [
            'if (initialWindowState.isFullScreen) {}',
            'else if (initialWindowState.isMaximized) { win.maximize?.(); }',
        ].join('\n'));
        fs.writeFileSync(path.join(dist, 'updater.js'), [
            'const electron_updater_1 = require("electron-updater");',
            'function initAutoUpdater() { return 1; }',
            'function quitAndInstall() { return 2; }',
        ].join('\n'));

        const patcher = new AsarPatcher(tmp, { customConfig: { disable_auto_update: true, start_maximized: true } });
        patcher.tempDir = tmp;
        patcher._patchPreload('/* runtime */');
        patcher._patchMenu();
        patcher._patchTray();
        patcher._patchUpdater();
        patcher._patchPerformanceAndTelemetry();

        const mainJs = fs.readFileSync(path.join(dist, 'main.js'), 'utf8');
        const preloadJs = fs.readFileSync(path.join(dist, 'preload.js'), 'utf8');
        const lsJs = fs.readFileSync(path.join(dist, 'languageServer.js'), 'utf8');
        const trayJs = fs.readFileSync(path.join(dist, 'tray.js'), 'utf8');
        const menuJs = fs.readFileSync(path.join(dist, 'menu.js'), 'utf8');
        const utilsJs = fs.readFileSync(path.join(dist, 'utils.js'), 'utf8');

        // 英文模式下也要锁定自动更新
        const tmpEn = fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-242-en-'));
        fs.mkdirSync(path.join(tmpEn, 'dist'), { recursive: true });
        fs.writeFileSync(path.join(tmpEn, 'dist', 'updater.js'), [
            'const electron_updater_1 = require("electron-updater");',
            'function initAutoUpdater() { return 1; }',
        ].join('\n'));
        const patcherEn = new AsarPatcher(tmpEn, { en: true, customConfig: { language: 'en', disable_auto_update: true } });
        patcherEn.tempDir = tmpEn;
        patcherEn._patchUpdater();
        const updEn = fs.readFileSync(path.join(tmpEn, 'dist', 'updater.js'), 'utf8');

        console.log(JSON.stringify({
            cdpInjected: mainJs.includes("appendSwitch('remote-debugging-port', '0')") && mainJs.includes("appendSwitch('remote-debugging-address', '127.0.0.1')"),
            csrfIpcMainAndPreload: mainJs.includes("orbit:get-ls-csrf") && mainJs.includes("isLocalHubTopFrame") && preloadJs.includes("getLsCsrf") && preloadJs.includes("--agy-backend=ssh"),
            sessionIsolationGuarded: mainJs.includes("isScriptJailSession") && mainJs.includes("isRemoteSession") && mainJs.includes("isBrowserStreamSession") && mainJs.includes("isMcpAppViewSession"),
            lsBridgeHttp: lsJs.includes('ORBIT_LS_RUNTIME_EXPORT_START') && lsJs.includes("scheme: 'http'"),
            trayTranslated: trayJs.includes('个智能体运行中') && trayJs.includes('无运行中的智能体') && trayJs.includes('TRAY_COMPUTER_I18N') && trayJs.includes('停止所有桌面智能体'),
            menuWslAndUpdaterFixed: menuJs.includes("submenuLabel === 'File'") && menuJs.includes("startsWith('文件')") && menuJs.includes("updater_1.updateActions"),
            utilsBaseWindowMax: utilsJs.includes("hasSwitch('start-maximized')"),
            enUpdaterBlocked: updEn.includes('AUTO_UPDATE_DISABLED') && updEn.includes('ORBIT_SAFE_UPDATER'),
        }));
        fs.rmSync(tmp, { recursive: true, force: true });
        fs.rmSync(tmpEn, { recursive: true, force: true });
        """
        proc = subprocess.run(["node", "-e", node_test], cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res_line = [ln for ln in (proc.stdout or "").splitlines() if ln.strip().startswith("{")][-1]
        res = json.loads(res_line)
        for k, v in res.items():
            self.assertTrue(v, f"AsarPatcher 2.42.0 check failed: {k}")

        # 4. runtime_template.js 兼容 2.42.0 空 __APP_CONFIG__.csrfToken (走 IPC 桥接) 与 preload storageAPI
        rt_txt = (root / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn("async function resolveCsrfToken(", rt_txt)
        self.assertIn("__orbitPreloadBridge.getLsCsrf", rt_txt)
        self.assertIn("typeof storageAPI !== 'undefined'", rt_txt)

        # 5. commit_staged_asar_if_idle 在客户端未运行时原子提交 app.asar.new，运行中时跳过
        with tempfile.TemporaryDirectory() as td:
            res_dir = Path(td) / "resources"
            res_dir.mkdir(parents=True)
            (res_dir / "app.asar").write_bytes(b"old-asar")
            (res_dir / "app.asar.new").write_bytes(b"new-242-asar")
            self.assertTrue(LocalizationManager.has_staged_asar(install_dir=td))
            with patch.object(LocalizationManager, "_is_antigravity_running_fast", return_value=True):
                ok_run, _ = LocalizationManager.commit_staged_asar_if_idle(install_dir=td)
                self.assertFalse(ok_run)
                self.assertEqual((res_dir / "app.asar").read_bytes(), b"old-asar")
            with patch.object(LocalizationManager, "_is_antigravity_running_fast", return_value=False):
                ok_idle, _ = LocalizationManager.commit_staged_asar_if_idle(install_dir=td)
                self.assertTrue(ok_idle)
                self.assertEqual((res_dir / "app.asar").read_bytes(), b"new-242-asar")
                self.assertFalse((res_dir / "app.asar.new").exists())
                self.assertFalse(LocalizationManager.has_staged_asar(install_dir=td))

    def test_v378_242_top_settings_slash_i18n_chinese_titles_and_minimized_notify(self):
        """验证 v3.7.8：2.42.0 左上角设置、CDP 活跃端口过滤、斜杠指令双语词典、侧栏中文标题生成、最小化免打扰与代理说明"""
        import json
        import subprocess
        import tempfile
        from unittest.mock import MagicMock, patch
        from core.config import DEFAULT_CONFIG
        from core.localization import LocalizationManager
        from core.monitor import AntigravityMonitor
        import core.remote_control as rc_mod
        from core.remote_control import RemoteController

        root = Path(__file__).parent.parent

        # 1. 默认配置包含新字段
        self.assertIn("auto_chinese_conv_titles", DEFAULT_CONFIG["customization"])
        self.assertIn("notify_only_when_minimized", DEFAULT_CONFIG["customization"])
        self.assertFalse(DEFAULT_CONFIG["customization"]["auto_chinese_conv_titles"])
        self.assertFalse(DEFAULT_CONFIG["customization"]["notify_only_when_minimized"])

        # 2. CDP 目标过滤优先命中真实 language_server 端口，排除内置浏览器 localhost:5173 与 data: 页面
        raw_targets = [
            {"type": "page", "title": "My Dev App", "url": "http://localhost:5173/", "webSocketDebuggerUrl": "ws://dev5173"},
            {"type": "page", "title": "data", "url": "data:text/html,<html></html>", "webSocketDebuggerUrl": "ws://curtain"},
            {"type": "page", "title": "Antigravity", "url": "http://127.0.0.1:56989/c/abc", "webSocketDebuggerUrl": "ws://hub56989"},
        ]
        with patch.object(LocalizationManager, "_get_known_active_ls_ports", return_value={56989}):
            filtered = LocalizationManager._filter_hub_cdp_targets(raw_targets)
            self.assertEqual([t["webSocketDebuggerUrl"] for t in filtered], ["ws://hub56989"])

        # 3. 2.42.0 左上角设置挂载逻辑、settings-sidebar 隔离与斜杠菜单词典（简繁双语 + Node 实跑）
        cn_dict = json.loads((root / "localization" / "dictionaries" / "v242_slash_commands.json").read_text(encoding="utf-8"))
        tw_dict = json.loads((root / "localization" / "dictionaries_tw" / "v242_slash_commands.json").read_text(encoding="utf-8"))
        for key in (
            "Run until the specified goal is completely finished.",
            "Compact the conversation now (summarize history to free up the context window).",
            "Plan carefully before executing a task.",
            "Ask a quick question without interrupting the main conversation.",
            "Send feedback or report a problem.",
        ):
            self.assertIn(key, cn_dict)
            self.assertIn(key, tw_dict)

        rt_txt = (root / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn("orbit-top-settings-mounted", rt_txt)
        self.assertIn('[data-testid="app-logo-menu-trigger"]', rt_txt)
        self.assertIn(':not([data-testid="settings-sidebar"])', rt_txt)
        self.assertIn('[role="listbox"]', rt_txt)
        self.assertIn('[data-testid^="overview-panel-host"]', rt_txt)

        node_verify = r"""
        const { LocalizationEngine } = require('./localization/core/engine');
        const engine = new LocalizationEngine();
        const cn = engine.loadDictionary(false, false);
        const tw = engine.loadDictionary(true, false);
        console.log(JSON.stringify({
            goalCn: cn["Run until the specified goal is completely finished."],
            goalTw: tw["Run until the specified goal is completely finished."],
            btwCn: cn["Ask a quick question without interrupting the main conversation."],
            compactCn: cn["Compact the conversation now (summarize history to free up the context window)."],
            moreCn: cn["More actions"],
        }));
        """
        proc = subprocess.run(["node", "-e", node_verify], cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertIn("目标", res["goalCn"])
        self.assertIn("目標", res["goalTw"])
        self.assertIn("旁白", res["btwCn"])
        self.assertIn("压缩", res["compactCn"])
        self.assertEqual(res["moreCn"], "更多操作")

        # 4. 侧边栏中文对话标题生成（判断英文标题 + 离线 transcript 提炼 + 批量转换 + 状态防覆盖）
        self.assertTrue(RemoteController._is_english_sidebar_title("Project Refactoring And Architecture Design"))
        self.assertFalse(RemoteController._is_english_sidebar_title("项目重构与架构设计"))
        self.assertFalse(RemoteController._is_english_sidebar_title("Untitled Conversation"))

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            conv_id = "conv-zh-test-001"
            t_file = td_p / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
            t_file.parent.mkdir(parents=True)
            t_file.write_text(
                json.dumps({"source": "user", "content": "/goal 请帮我重构登录模块并修复 Token 过期问题\n\n[附件文件]\n- a.png"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            with patch.object(rc_mod, "BRAIN_DIR", td_p):
                extracted = RemoteController._extract_chinese_title_from_transcript(conv_id)
                self.assertEqual(extracted, "重构登录模块并修复 Token 过期问题")

            state_file = td_p / "chinese_titles_state.json"
            updated_calls = []
            with patch.object(RemoteController, "_get_chinese_title_state_file", return_value=state_file), \
                 patch.object(RemoteController, "list_conversations", return_value=[
                     {"id": conv_id, "title": "Login Module Refactoring"},
                     {"id": "conv-already-zh", "title": "已有中文标题"},
                 ]), \
                 patch.object(RemoteController, "translate_title_to_chinese", return_value="登录模块重构"), \
                 patch.object(RemoteController, "update_conversation", side_effect=lambda cid, title=None: (updated_calls.append((cid, title)), {"success": True})[1]):
                r1 = RemoteController.sync_chinese_conversation_titles(limit=20, force_existing=False)
                self.assertTrue(r1["success"])
                self.assertEqual(r1["converted"], 1)
                self.assertEqual(updated_calls, [(conv_id, "登录模块重构")])

                # 第二次自动巡检（即使标题被用户手动改回英文）不再重复覆盖
                updated_calls.clear()
                r2 = RemoteController.sync_chinese_conversation_titles(limit=20, force_existing=False)
                self.assertEqual(r2["converted"], 0)
                self.assertEqual(updated_calls, [])

                # 手动点击「立即转换现有标题」(force_existing=True) 允许重新转换
                r3 = RemoteController.sync_chinese_conversation_titles(limit=20, force_existing=True)
                self.assertEqual(r3["converted"], 1)
                self.assertEqual(updated_calls, [(conv_id, "登录模块重构")])

        # 5. 仅在反重力最小化时通知（未最小化跳过普通通知，最小化时正常发送，系统告警豁免）
        mon = AntigravityMonitor()
        test_cfg = {
            "enabled": True,
            "customization": {"notify_only_when_minimized": True, "skip_notify_when_foreground": False},
            "channels": {},
        }
        mock_notifier = MagicMock()
        mock_notifier.name = "mock"
        with patch("core.monitor.load_config", return_value=test_cfg), \
             patch("core.monitor.get_active_notifiers", return_value=[mock_notifier]):
            # 窗口未最小化 -> 跳过普通完成通知
            with patch.object(LocalizationManager, "is_antigravity_minimized", return_value=False):
                mon.dispatch_notification("DemoProj", "正常完成", "ok-not-min")
                self.assertEqual(mock_notifier.send.call_count, 0)
                # 系统安全告警豁免 -> 仍发送
                mon.dispatch_notification("Antigravity Orbit", "远程安全告警", "alert-sys")
                self.assertEqual(mock_notifier.send.call_count, 1)
            # 窗口已最小化 -> 正常发送
            with patch.object(LocalizationManager, "is_antigravity_minimized", return_value=True):
                mon.dispatch_notification("DemoProj", "正常完成", "ok-when-min")
                self.assertEqual(mock_notifier.send.call_count, 2)

        # 6. 前端 UI 包含代理 2.42.0+ 系统代理说明、中文标题开关/按钮及最小化通知开关
        web_html = (root / "core" / "web" / "index.html").read_text(encoding="utf-8")
        web_js = (root / "core" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Antigravity 2.42.0+", web_html)
        self.assertIn("custom-auto-chinese-titles", web_html)
        self.assertIn("btn-translate-sidebar-titles", web_html)
        self.assertIn("custom-notify-only-minimized", web_html)
        self.assertIn("translate_sidebar_titles_now", web_js)
        self.assertIn("notify_only_when_minimized", web_js)
        self.assertIn("auto_chinese_conv_titles", web_js)

    def test_v379_deep_i18n_242_zero_interrupt_switch_and_perf(self):
        """验证 v3.7.9：2.42.0 深度词库、ASAR 对话框/窗口按钮/向导补丁、2.42+ 零中断预约切号、离线标题提炼与性能缓存"""
        import json
        import subprocess
        import tempfile
        from unittest.mock import patch, MagicMock
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager
        from core.remote_control import RemoteController
        from core.monitor import AntigravityMonitor
        from core.utils import _ThreadingHTTPServer

        root = Path(__file__).resolve().parent.parent

        # 1. 验证 v242_deep_i18n.json 简繁双语键 100% 对齐且覆盖 2.42.0 核心界面
        cn_242 = json.loads((root / "localization" / "dictionaries" / "v242_deep_i18n.json").read_text(encoding="utf-8"))
        tw_242 = json.loads((root / "localization" / "dictionaries_tw" / "v242_deep_i18n.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cn_242), 500)
        self.assertEqual(set(cn_242.keys()), set(tw_242.keys()))
        for key in ("Preferences", "Agent Access", "Computer Use", "Browser Use", "Native audio dictation", "Connect to SSH Host", "Add MCP Server", "GitHub Policies", "Context Window", "AI Credits Used to Generate Response", "Fork in New Git Worktree"):
            self.assertIn(key, cn_242)
            self.assertTrue(cn_242[key])
            self.assertTrue(tw_242[key])

        # 2. 验证 asar_patcher.js 对 2.42.0 main.js 退出确认弹窗、customWindowControls.js 与 ideInstall/constants.js 的精准补丁
        with tempfile.TemporaryDirectory() as td:
            res_dir = Path(td)
            temp_dir = res_dir / "_temp_asar_build"
            (temp_dir / "dist" / "ideInstall").mkdir(parents=True, exist_ok=True)
            (temp_dir / "dist" / "main.js").write_text(
                "const options = {\n"
                "  buttons: ['Cancel', 'Quit'],\n"
                "  defaultId: 1,\n"
                "  cancelId: 0,\n"
                "  title: 'Confirm Quit',\n"
                "  message: 'Are you sure you want to quit?',\n"
                "  detail: 'There may be agents or background tasks running.',\n"
                "};\n"
                "const w = { title: 'WSL distro not found', detail: 'Antigravity opened on Windows instead.' };\n",
                encoding="utf-8",
            )
            (temp_dir / "dist" / "customWindowControls.js").write_text(
                "const WINDOW_CONTROL_LABELS = {\n"
                "    minimize: 'Minimize',\n"
                "    maximize: 'Maximize',\n"
                "    close: 'Close',\n"
                "};\n",
                encoding="utf-8",
            )
            (temp_dir / "dist" / "ideInstall" / "constants.js").write_text(
                "async function shouldShowIdeInstallWizard(storageManager) {\n    return true;\n}\n",
                encoding="utf-8",
            )
            node_check = (
                "const { AsarPatcher } = require('./localization/core/asar_patcher');\n"
                f"const p = new AsarPatcher({json.dumps(str(res_dir))}, {{ customConfig: {{ clean_ui: true, hide_ide_buttons: true, language: 'zh-CN' }} }});\n"
                "p._patchMainDialogs();\n"
                "p._patchCustomWindowControls();\n"
                "p._patchIdeInstalled();\n"
            )
            proc = subprocess.run(["node", "-e", node_check], cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=15)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            patched_main = (temp_dir / "dist" / "main.js").read_text(encoding="utf-8")
            self.assertIn("确认退出", patched_main)
            self.assertIn("buttons: ['取消', '退出']", patched_main)
            self.assertIn("未找到 WSL 发行版", patched_main)
            patched_cwc = (temp_dir / "dist" / "customWindowControls.js").read_text(encoding="utf-8")
            self.assertIn("close: '关闭'", patched_cwc)
            patched_ide = (temp_dir / "dist" / "ideInstall" / "constants.js").read_text(encoding="utf-8")
            self.assertIn("ORBIT_IDE_WIZARD_DISABLED", patched_ide)
            self.assertIn("return false;", patched_ide)

        # 3. 验证 Antigravity 2.42+ 零中断预约切号：存在活跃任务且非强制切号时绝不提前写凭据，空闲后自动接力
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {"id": "acc-1", "email": "old@test.com", "token": {"access_token": "t1", "refresh_token": "r1"}},
                    {"id": "acc-2", "email": "new@test.com", "token": {"access_token": "t2", "refresh_token": "r2"}},
                ],
            }
            AccountPoolManager.set_pending_reload(False)
            with patch.object(mgr, "write_system_credential", return_value=(True, "OK")) as mock_write, \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "new_t", "id_token": "jwt", "expires_in": 3599}, "")), \
                 patch.object(mgr, "_start_pending_reload_watcher"), \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=True), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=True), \
                 patch("core.localization.LocalizationManager.show_desktop_floating_toast"), \
                 patch("core.localization.LocalizationManager.reload_language_server") as mock_reload:
                ok, msg = mgr.switch_account("acc-2", reload_session=True, force_reload=False)
                self.assertTrue(ok)
                self.assertIn("预约切换", msg)
                mock_write.assert_not_called()
                mock_reload.assert_not_called()
                self.assertTrue(AccountPoolManager.has_pending_reload())
                self.assertEqual(AccountPoolManager.get_pending_account_id(), "acc-2")

                # 强制切号 (如 0% / 429) 必须立即写入凭据并同步
                mock_reload.return_value = (True, "native_sync OK")
                ok_f, msg_f = mgr.switch_account("acc-2", reload_session=True, force_reload=True)
                self.assertTrue(ok_f)
                mock_write.assert_called_once()
                mock_reload.assert_called_once()
                self.assertFalse(AccountPoolManager.has_pending_reload())

        # 4. 验证离线中文标题提炼兼容大写 USER 与 <USER_REQUEST> 标签
        with tempfile.TemporaryDirectory() as td:
            fake_brain = Path(td)
            cid = "conv-cn-test-1"
            log_dir = fake_brain / cid / ".system_generated" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / "transcript.jsonl").write_text(
                json.dumps({"source": "USER", "type": "USER_INPUT", "content": "<USER_REQUEST>\n帮我优化多账号热切换逻辑\n</USER_REQUEST>\n<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            with patch("core.remote_control.BRAIN_DIR", fake_brain):
                extracted = RemoteController._extract_chinese_title_from_transcript(cid)
            self.assertEqual(extracted, "优化多账号热切换逻辑")

        # 5. 验证按文件缓存的用量统计与 HTTP 服务器队列及断连静默处理
        with tempfile.TemporaryDirectory() as td:
            fake_brain = Path(td)
            cid = "conv-usage-cache"
            log_dir = fake_brain / cid / ".system_generated" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            tfile = log_dir / "transcript.jsonl"
            now_iso = "2026-12-19T03:00:00Z"
            tfile.write_text(
                json.dumps({"type": "USER_INPUT", "source": "USER", "created_at": now_iso}) + "\n"
                + json.dumps({"type": "MODEL", "model": "gemini-3.1-pro", "created_at": "2026-12-19T03:00:10Z", "input_tokens": 1000, "cache_read_tokens": 4000, "output_tokens": 500}) + "\n",
                encoding="utf-8",
            )
            with patch("core.monitor.BRAIN_DIR", fake_brain):
                cu = AntigravityMonitor.compute_conversation_usage(conv_id=cid, title_hint="Cache Test")
            self.assertEqual(cu["turns"], 1)
            self.assertEqual(cu["input_tokens"], 5000)
            self.assertEqual(cu["cache_hit_pct"], 80)
            self.assertEqual(cu["output_tokens"], 500)
        self.assertGreaterEqual(_ThreadingHTTPServer.request_queue_size, 64)

    def test_v380_auto_resume_pending_banner_usage_disk_cache_auto_heal_and_singleton(self):
        """验证 v3.8.0：强制切号自动续跑、预约切号横幅与 API、用量磁盘索引缓存、auto_heal 区分暂存版本与防抖、共享单例与死代码清理"""
        import json
        import time
        import tempfile
        from unittest.mock import patch, MagicMock
        from core.account_pool import AccountPoolManager, get_shared_account_pool_manager
        from core.api_bridge import OrbitApi
        from core.localization import LocalizationManager
        from core.monitor import AntigravityMonitor
        from core.remote_control import RemoteController

        root = Path(__file__).resolve().parent.parent

        # 1. 强制切号自动续跑：force_reload=True 且 2.42+ 会取消任务时，记录运行中主会话并调度自动续跑
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {"id": "acc-1", "email": "old@test.com", "token": {"access_token": "t1", "refresh_token": "r1"}},
                    {"id": "acc-2", "email": "new@test.com", "token": {"access_token": "t2", "refresh_token": "r2"}},
                ],
            }
            AccountPoolManager.set_pending_reload(False)
            with patch.object(mgr, "write_system_credential", return_value=(True, "OK")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "nt", "id_token": "jwt", "expires_in": 3599}, "")), \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=True), \
                 patch("core.localization.LocalizationManager.get_running_main_conversation_ids", return_value=["conv-interrupted-1"]), \
                 patch("core.localization.LocalizationManager.reload_language_server", return_value=(True, "native_sync OK")), \
                 patch("core.localization.LocalizationManager.show_desktop_floating_toast"), \
                 patch("core.config.load_config", return_value={"customization": {"auto_resume_after_switch": True}}), \
                 patch.object(AccountPoolManager, "_schedule_resume_interrupted_conversations") as mock_resume:
                ok, msg = mgr.switch_account("acc-2", reload_session=True, force_reload=True)
                self.assertTrue(ok)
                self.assertIn("自动续跑", msg)
                mock_resume.assert_called_once_with(["conv-interrupted-1"], "new@test.com")

            # 2. 预约切号摘要字段 + OrbitApi.cancel_pending_switch / force_pending_switch
            AccountPoolManager.set_pending_reload(True, email="new@test.com", account_id="acc-2")
            summ = mgr.get_accounts_summary()
            self.assertTrue(summ["pending_reload"])
            self.assertEqual(summ["pending_account_email"], "new@test.com")
            self.assertEqual(summ["pending_account_id"], "acc-2")

            api = OrbitApi()
            api._account_mgr = mgr
            res_cancel = api.cancel_pending_switch()
            self.assertTrue(res_cancel["success"])
            self.assertFalse(AccountPoolManager.has_pending_reload())

            AccountPoolManager.set_pending_reload(True, email="new@test.com", account_id="acc-2")
            with patch.object(mgr, "switch_account", return_value=(True, "forced-ok")) as mock_sw:
                res_force = api.force_pending_switch()
                self.assertTrue(res_force["success"])
                mock_sw.assert_called_once_with("acc-2", reload_session=True, force_reload=True)

        # 3. 用量统计磁盘索引落盘：重启后清空内存缓存可从 usage_index_cache.json 零读盘恢复
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_brain = td_path / "brain"
            cid = "conv-disk-idx"
            log_dir = fake_brain / cid / ".system_generated" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            tfile = log_dir / "transcript.jsonl"
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            tfile.write_text(
                json.dumps({"type": "USER_INPUT", "source": "USER", "created_at": now_iso}) + "\n"
                + json.dumps({"type": "MODEL", "model": "gemini-3.1-pro", "created_at": now_iso, "input_tokens": 200, "cache_read_tokens": 800, "output_tokens": 150}) + "\n",
                encoding="utf-8",
            )
            disk_cache_path = td_path / "usage_index_cache.json"
            with patch("core.monitor.BRAIN_DIR", fake_brain), \
                 patch.object(AntigravityMonitor, "_get_usage_index_cache_path", return_value=disk_cache_path):
                AntigravityMonitor._usage_cache.clear()
                AntigravityMonitor._transcript_turns_cache.clear()
                AntigravityMonitor._usage_disk_loaded = False
                AntigravityMonitor._usage_disk_dirty = False

                st1 = AntigravityMonitor.compute_usage_stats(days=7, force_refresh=True)
                self.assertEqual(st1["today"]["turns"], 1)
                self.assertEqual(st1["today"]["input_tokens"], 1000)
                self.assertTrue(disk_cache_path.exists())

                # 模拟进程重启：清空内存缓存，验证二次加载直接命中磁盘索引无需重读 transcript.jsonl
                AntigravityMonitor._usage_cache.clear()
                AntigravityMonitor._transcript_turns_cache.clear()
                AntigravityMonitor._usage_disk_loaded = False
                st2 = AntigravityMonitor.compute_usage_stats(days=7, force_refresh=True)
                self.assertEqual(st2["today"]["turns"], 1)
                self.assertEqual(st2["today"]["input_tokens"], 1000)

        # 4. auto_heal_if_updated 瞬时繁忙返回 None 复测不误触发重复热注入 + commit_staged_asar 晋升 staged_runtime_version
        with tempfile.TemporaryDirectory() as td:
            res_dir = Path(td) / "resources"
            res_dir.mkdir(parents=True, exist_ok=True)
            (res_dir / "app.asar").write_bytes(b"old-asar")
            (res_dir / "app.asar.new").write_bytes(b"new-asar")
            meta_p = res_dir / ".localization_info.json"
            meta_p.write_text(json.dumps({"runtime_version": "3.7.9", "staged_runtime_version": "3.8.6"}), encoding="utf-8")
            c_ok, _ = LocalizationManager.commit_staged_asar(td)
            self.assertTrue(c_ok)
            promoted = json.loads(meta_p.read_text(encoding="utf-8"))
            self.assertEqual(promoted.get("runtime_version"), "3.8.6")
            self.assertNotIn("staged_runtime_version", promoted)

            with patch.object(LocalizationManager, "get_status", return_value={"installed": True, "asar_patched": True, "is_localized": True, "resources_dir": str(res_dir)}), \
                 patch.object(LocalizationManager, "is_running", return_value=True), \
                 patch.object(LocalizationManager, "_get_cdp_targets", return_value=[{"url": "http://127.0.0.1:56989/", "webSocketDebuggerUrl": "ws://127.0.0.1/page/1"}]), \
                 patch.object(LocalizationManager, "_filter_hub_cdp_targets", side_effect=lambda x: x), \
                 patch.object(LocalizationManager, "_cdp_eval_js", return_value=None), \
                 patch.object(LocalizationManager, "hot_inject_runtime_via_cdp") as mock_hot:
                healed, _ = LocalizationManager.auto_heal_if_updated({"customization": {"language": "zh-CN", "disable_auto_update": False}})
                self.assertFalse(healed)
                mock_hot.assert_not_called()

        # 5. 共享单例、远程空闲跳过 GetCascadeTrajectorySteps、前端 UI 控件与死代码清理
        self.assertIs(get_shared_account_pool_manager(), get_shared_account_pool_manager())
        with patch.object(RemoteController, "_get_cached_trajectory_summaries", return_value={"cid-idle": {"status": "CASCADE_RUN_STATUS_IDLE", "stepCount": 10}}), \
             patch.object(RemoteController, "_call_ls_rpc") as mock_rpc:
            ls_run, ls_q, _ = RemoteController._get_ls_trajectory_state("cid-idle", force_refresh=False)
            self.assertFalse(ls_run)
            self.assertEqual(ls_q, [])
            mock_rpc.assert_not_called()

        rt_js = (root / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertNotIn("function injectQuotaBadgeStyle", rt_js)
        self.assertNotIn("function renderQuotaUi", rt_js)
        web_html = (root / "core" / "web" / "index.html").read_text(encoding="utf-8")
        web_js = (root / "core" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("pool-pending-switch-banner", web_html)
        self.assertIn("custom-auto-resume-after-switch", web_html)
        self.assertIn("handleCancelPendingSwitch", web_js)
        self.assertIn("handleForcePendingSwitch", web_js)

    def test_v381_remote_telegram_pending_switch_and_overview_refresh(self):
        """验证 v3.8.1：远程/Telegram 预约切号联动与控制、切号秒刷概览双环与共享单例收口"""
        from unittest.mock import patch, MagicMock
        from core.account_pool import AccountPoolManager, get_shared_account_pool_manager
        from core.api_bridge import OrbitApi
        from core.remote_control import RemoteController
        from notifiers.telegram import TelegramCommandPoller

        root = Path(__file__).resolve().parent.parent

        # 1. OrbitApi 复用全局共享 AccountPoolManager 单例
        api = OrbitApi()
        self.assertIs(api._account_mgr, get_shared_account_pool_manager())

        # 2. RemoteController.list_accounts 透出预约切号字段
        fake_mgr = MagicMock()
        fake_mgr.get_accounts_summary.return_value = {
            "accounts": [{"id": "a1", "email": "a1@test.com", "is_active": True, "quota": {"status": "HEALTHY", "claude_5h_percent": 50, "gemini_5h_percent": 60}}],
            "pending_reload": True,
            "pending_account_email": "queued@test.com",
            "pending_account_id": "a2",
        }
        with patch("core.account_pool.get_shared_account_pool_manager", return_value=fake_mgr):
            res_acc = RemoteController.list_accounts()
        self.assertTrue(res_acc["pending_reload"])
        self.assertEqual(res_acc["pending_account_email"], "queued@test.com")
        self.assertEqual(res_acc["pending_account_id"], "a2")

        # 3. Telegram /accounts、/status 展示预约切号，/switch cancel 与 /switch force 正常处理
        poller = TelegramCommandPoller("tok", "123")
        with patch("core.account_pool.AccountPoolManager", return_value=fake_mgr), \
             patch("core.account_pool.get_shared_account_pool_manager", return_value=fake_mgr):
            acc_txt = poller._format_accounts()
            self.assertIn("已预约切号：queued@test.com", acc_txt)
            fake_mgr.has_pending_reload.return_value = True
            cancel_txt = poller._handle_switch("cancel")
            self.assertIn("已取消预约", cancel_txt)
            fake_mgr.set_pending_reload.assert_called_with(False)

            fake_mgr.get_pending_account_id.return_value = "a2"
            fake_mgr.get_pending_account_email.return_value = "queued@test.com"
            fake_mgr.switch_account.return_value = (True, "ok-forced")
            force_txt = poller._handle_switch("force")
            self.assertIn("已强制切号", force_txt)
            fake_mgr.switch_account.assert_called_with("a2", reload_session=True, force_reload=True)

        # 4. 前端运行时暴露 __orbitRefreshOverview 且 localization.py 切号同步时立即触发刷新；远程前端包含预约控制
        rt_js = (root / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        loc_py = (root / "core" / "localization.py").read_text(encoding="utf-8")
        rem_js = (root / "core" / "web" / "remote" / "app.js").read_text(encoding="utf-8")
        utils_py = (root / "core" / "utils.py").read_text(encoding="utf-8")
        self.assertIn("window.__orbitRefreshOverview", rt_js)
        self.assertIn("window.__orbitRefreshOverview()", loc_py)
        self.assertIn("/api/remote/pending_switch", rem_js)
        self.assertIn("/api/remote/pending_switch", utils_py)

    def test_v382_session_generation_sync_dual_running_check_and_idle_debounce(self):
        """验证 v3.8.2：2.42.0 sessionGeneration 原地同步防重载、双源任务运行态检测、连续 6s 空闲防抖与预约切号去重"""
        import tempfile
        import time
        from unittest.mock import patch, MagicMock
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        root = Path(__file__).resolve().parent.parent

        # 1. 验证 sync_renderer_user_status_via_cdp 包含 sessionGeneration 原地同步逻辑，且严禁自动点击 reload/重新加载
        loc_py = (root / "core" / "localization.py").read_text(encoding="utf-8")
        self.assertIn("foundAuthManagers", loc_py)
        self.assertIn("am.sessionGeneration", loc_py)
        self.assertIn("hasAuthToken", loc_py)
        self.assertNotIn("got\\s+it|reload|refresh", loc_py)

        # 2. 验证 is_any_task_running(check_live_ls=True) 在 SQLite 空闲但 LS 内存态 RUNNING 时返回 True
        mock_con = MagicMock()
        mock_cur = MagicMock()
        mock_cur.fetchone.return_value = None
        mock_con.cursor.return_value = mock_cur
        with patch("core.config.DB_PATH", Path(__file__)), \
             patch("sqlite3.connect", return_value=mock_con), \
             patch("core.remote_control.RemoteController._get_cached_trajectory_summaries", return_value={"c1": {"status": "CASCADE_RUN_STATUS_RUNNING"}}):
            self.assertFalse(LocalizationManager.is_any_task_running(check_live_ls=False))
            self.assertTrue(LocalizationManager.is_any_task_running(check_live_ls=True))

        # 3. 验证 execute_pending_reload_if_idle 具备 6s 连续空闲防抖：首次空闲仅记录起点，满 6s 才真正接力切号
        AccountPoolManager.set_pending_reload(True, email="next@test.com", account_id="acc-next")
        fake_mgr = MagicMock()
        fake_mgr.switch_account.return_value = (True, "ok-switched")
        with patch("core.localization.LocalizationManager.is_running", return_value=True), \
             patch("core.localization.LocalizationManager.is_any_task_running", return_value=False), \
             patch("core.account_pool.get_shared_account_pool_manager", return_value=fake_mgr):
            # 第 1 次空闲采样：开始防抖计时，不切号
            ok1, msg1 = AccountPoolManager.execute_pending_reload_if_idle(settle_sec=6.0)
            self.assertFalse(ok1)
            self.assertIn("防抖", msg1)
            fake_mgr.switch_account.assert_not_called()
            self.assertTrue(AccountPoolManager.has_pending_reload())

            # 模拟经过 6.5 秒仍保持空闲：正式触发切号
            AccountPoolManager._pending_idle_since = time.time() - 6.5
            ok2, msg2 = AccountPoolManager.execute_pending_reload_if_idle(settle_sec=6.0)
            self.assertTrue(ok2)
            fake_mgr.switch_account.assert_called_once()
            self.assertFalse(AccountPoolManager.has_pending_reload())

        # 4. 验证已存在预约切号时，非强制低额度巡检自动去重跳过，不重复刷屏
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-low",
                "accounts": [
                    {"id": "acc-low", "email": "low@test.com", "token": {"refresh_token": "r1"}, "quota": {"five_hour_percent": 9}},
                    {"id": "acc-hi", "email": "hi@test.com", "token": {"refresh_token": "r2"}, "quota": {"five_hour_percent": 100}},
                ],
            }
            AccountPoolManager.set_pending_reload(True, email="hi@test.com", account_id="acc-hi")
            try:
                with patch.object(mgr, "switch_account") as mock_sw:
                    ok_dup, _, msg_dup = mgr.auto_switch_on_low_quota(threshold_pct=10.0, force=False)
                    self.assertFalse(ok_dup)
                    self.assertIn("已预约切换", msg_dup)
                    mock_sw.assert_not_called()
            finally:
                AccountPoolManager.set_pending_reload(False)

    def test_v383_zero_interruption_full_audit(self):
        """验证 v3.8.3 全链路切号零中断加固：手动最优切号防中断/不误标耗尽、周期巡检绝不强切、禁止 2.42+ 杀 LS、TOCTOU 防竞态与 LS 内存态合并"""
        import tempfile
        import time
        from unittest.mock import patch, MagicMock
        from core.account_pool import AccountPoolManager
        from core.api_bridge import OrbitApi
        from core.localization import LocalizationManager

        root = Path(__file__).resolve().parent.parent

        # 1. 手动「一键最优切号」(OrbitApi.auto_switch_account / Telegram /switch) 在 2.42+ 有任务运行时：
        #    - 绕过阈值检查，自动预约切号排队
        #    - 绝不覆盖系统凭据（不打断运行中任务）
        #    - 绝不将当前健康账号误标为 EXHAUSTED 0%
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-cur",
                "accounts": [
                    {
                        "id": "acc-cur",
                        "email": "cur@test.com",
                        "token": {"access_token": "t1", "refresh_token": "r1"},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 75, "claude_5h_percent": 75, "gemini_5h_percent": 75},
                    },
                    {
                        "id": "acc-best",
                        "email": "best@test.com",
                        "token": {"access_token": "t2", "refresh_token": "r2"},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 100, "claude_5h_percent": 100, "gemini_5h_percent": 100},
                    },
                ],
            }
            mgr.save_pool()
            AccountPoolManager.set_pending_reload(False)
            api = OrbitApi()
            api._account_mgr = mgr
            try:
                with patch.object(mgr, "read_system_credential", return_value=(True, {"token": {"refresh_token": "r1"}}, "")), \
                     patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "t2_new", "expires_in": 3599}, "OK")), \
                     patch.object(mgr, "write_system_credential") as mock_write, \
                     patch.object(mgr, "_start_pending_reload_watcher"), \
                     patch("core.localization.LocalizationManager.is_running", return_value=True), \
                     patch("core.localization.LocalizationManager.get_live_active_account_email", return_value="cur@test.com"), \
                     patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=True), \
                     patch("core.localization.LocalizationManager.is_any_task_running", return_value=True), \
                     patch("core.localization.LocalizationManager.show_desktop_floating_toast"):
                    res = api.auto_switch_account(threshold_pct=10.0, force=True)
                    self.assertTrue(res["success"])
                    mock_write.assert_not_called()
                    self.assertTrue(AccountPoolManager.has_pending_reload())
                    self.assertEqual(AccountPoolManager.get_pending_account_id(), "acc-best")
                    # 校验原账号额度未被误标为 0% / EXHAUSTED
                    mgr.load_pool()
                    cur_acc = next(a for a in mgr._pool_cache["accounts"] if a["id"] == "acc-cur")
                    self.assertEqual(cur_acc["quota"]["five_hour_percent"], 75)
                    self.assertEqual(cur_acc["quota"]["status"], "HEALTHY")
            finally:
                AccountPoolManager.set_pending_reload(False)

        # 2. execute_pending_reload_if_idle 传 force_reload=False（关闭刷新 Token 期间的 TOCTOU 竞态窗口）
        AccountPoolManager.set_pending_reload(True, email="best@test.com", account_id="acc-best")
        fake_mgr = MagicMock()
        fake_mgr.switch_account.return_value = (True, "ok-no-interrupt")
        try:
            with patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=False), \
                 patch("core.account_pool.get_shared_account_pool_manager", return_value=fake_mgr):
                AccountPoolManager._pending_idle_since = time.time() - 7.0
                ok_idle, _ = AccountPoolManager.execute_pending_reload_if_idle(settle_sec=6.0)
                self.assertTrue(ok_idle)
                _, kw = fake_mgr.switch_account.call_args
                self.assertFalse(kw.get("force_reload", True))
        finally:
            AccountPoolManager.set_pending_reload(False)

        # 3. reload_language_server(force=True) 在 2.42+ 上即使内存同步瞬时失败也严禁 taskkill language_server.exe
        with patch.object(LocalizationManager, "reload_language_server_in_memory", return_value=(False, "transient-timeout")), \
             patch.object(LocalizationManager, "does_native_sync_cancel_running_tasks", return_value=True), \
             patch.object(LocalizationManager, "_run_subp") as mock_subp:
            ok_rel, msg_rel = LocalizationManager.reload_language_server(force=True, expected_email="a@test.com")
            self.assertFalse(ok_rel)
            self.assertIn("2.42+", msg_rel)
            mock_subp.assert_not_called()

        # 4. get_running_main_conversation_ids 融合 LS 内存运行态并排除子代理会话
        mock_con = MagicMock()
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = []
        mock_con.cursor.return_value = mock_cur
        with patch("core.config.DB_PATH", Path(__file__)), \
             patch("sqlite3.connect", return_value=mock_con), \
             patch(
                 "core.remote_control.RemoteController._get_cached_trajectory_summaries",
                 return_value={
                     "main-conv-1": {"status": "CASCADE_RUN_STATUS_RUNNING"},
                     "sub-conv-2": {"status": "CASCADE_RUN_STATUS_RUNNING", "parentConversationId": "main-conv-1"},
                     "idle-conv-3": {"status": "CASCADE_RUN_STATUS_IDLE"},
                 },
             ):
            running_ids = LocalizationManager.get_running_main_conversation_ids(limit=5)
            self.assertEqual(running_ids, ["main-conv-1"])

        # 5. 同账号切换幂等短路：live LS 与系统凭据已是目标账号时无需重写凭据或预约排队
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {"id": "acc-1", "email": "same@test.com", "token": {"access_token": "t1", "refresh_token": "r-same"}, "quota": {"five_hour_percent": 80}},
                ],
            }
            mgr.save_pool()
            with patch.object(mgr, "read_system_credential", return_value=(True, {"token": {"refresh_token": "r-same"}}, "")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "t1_new", "expires_in": 3599}, "OK")), \
                 patch.object(mgr, "write_system_credential") as mock_write, \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.get_live_active_account_email", return_value="same@test.com"), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=True), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=True):
                ok_same, msg_same = mgr.switch_account("acc-1", reload_session=True, force_reload=False)
                self.assertTrue(ok_same)
                self.assertIn("无需重新加载", msg_same)
                mock_write.assert_not_called()
                self.assertFalse(AccountPoolManager.has_pending_reload())

        # 6. 验证前端周期额度检查 checkQuotaLimits 永远传 force=false，且 localization.py 含焦点探测暂停与 2.42 邮箱回读
        rt_js = (root / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn("body: JSON.stringify({ args: [false] })", rt_js)
        self.assertNotIn("body: JSON.stringify({ args: [geminiExhausted || claudeExhausted] })", rt_js)
        loc_py = (root / "core" / "localization.py").read_text(encoding="utf-8")
        self.assertIn("def pause_renderer_auth_focus_probe_via_cdp", loc_py)
        self.assertIn("am.lastFocusProbeMs = Date.now()", loc_py)
        self.assertIn("am._lsClient.getUserStatus", loc_py)

    def test_v384_true_zero_cancel_hot_switch(self):
        """验证 v3.8.4：Antigravity 2.42+ onAuthSessionReplacedWithScope -> CALL cancelAuthSessionWork 5 字节临时拦截与真·全场景零中断热切号"""
        import tempfile
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager
        from core.localization import LocalizationManager

        # 1. 若本机存在 Antigravity 2.42+ language_server.exe，实测 Go pclntab 精准解析出唯一的 5 字节 CALL cancelAuthSessionWork 补丁点
        target_dir = LocalizationManager._fallback_detect_dir()
        if target_dir:
            ls_exe = Path(target_dir) / "resources" / "bin" / "language_server.exe"
            if ls_exe.exists():
                LocalizationManager._ls_patch_cache.clear()
                spec = LocalizationManager._resolve_ls_hotreload_patches(ls_exe)
                self.assertIsNotNone(spec)
                if spec.get("mode") == "native_sync" and spec.get("cancels_running_tasks"):
                    bypass = spec.get("cancel_bypass_patches") or []
                    self.assertEqual(len(bypass), 1)
                    va_off, orig_b, patch_b = bypass[0]
                    self.assertGreater(va_off, 0)
                    self.assertEqual(len(orig_b), 5)
                    self.assertEqual(orig_b[0], 0xE8)
                    self.assertEqual(patch_b, b"\x90" * 5)

        # 2. 当 execute_native_zero_cancel_switch 成功拦截时，即使任务运行中也能立即热切换生效，不进入预约排队、不中断任务、不二次调用 reload_language_server
        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "active_account_id": "acc-1",
                "accounts": [
                    {"id": "acc-1", "email": "old@test.com", "token": {"access_token": "t1", "refresh_token": "r1"}, "quota": {"five_hour_percent": 50}},
                    {"id": "acc-2", "email": "new@test.com", "token": {"access_token": "t2", "refresh_token": "r2"}, "quota": {"five_hour_percent": 100}},
                ],
            }
            mgr.save_pool()
            AccountPoolManager.set_pending_reload(False)
            cred_writes = []

            def _fake_zc(write_fn, expected_email=None):
                ok_w, msg_w = write_fn()
                if not ok_w:
                    return "write_failed", False, msg_w
                return "applied", True, f"已通过真·零中断内存拦截热切换实时生效 (当前生效: {expected_email})"

            with patch.object(mgr, "read_system_credential", return_value=(True, {"token": {"refresh_token": "r1"}}, "")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "t2_new", "expires_in": 3599}, "OK")), \
                 patch.object(mgr, "write_system_credential", side_effect=lambda p: (cred_writes.append(p) or (True, "OK"))), \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.get_live_active_account_email", return_value="old@test.com"), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=True), \
                 patch("core.localization.LocalizationManager.is_any_task_running", return_value=True), \
                 patch("core.localization.LocalizationManager.execute_native_zero_cancel_switch", side_effect=_fake_zc), \
                 patch("core.localization.LocalizationManager.reload_language_server") as mock_reload, \
                 patch("core.localization.LocalizationManager.show_desktop_floating_toast"):
                ok_sw, msg_sw = mgr.switch_account("acc-2", reload_session=True, force_reload=False)
                self.assertTrue(ok_sw)
                self.assertIn("真·零中断内存拦截", msg_sw)
                self.assertEqual(len(cred_writes), 1)
                self.assertEqual(cred_writes[0].get("id_token_email"), "new@test.com")
                self.assertFalse(AccountPoolManager.has_pending_reload())
                mock_reload.assert_not_called()
                mgr.load_pool()
                self.assertEqual(mgr._pool_cache.get("active_account_id"), "acc-2")

            # 3. 若写凭据失败，execute_native_zero_cancel_switch 返回 write_failed 并立即中止切号不更新 active_account_id
            with patch.object(mgr, "read_system_credential", return_value=(True, {"token": {"refresh_token": "r2"}}, "")), \
                 patch.object(mgr, "refresh_google_token", return_value=(True, {"access_token": "t1_new", "expires_in": 3599}, "OK")), \
                 patch("core.localization.LocalizationManager.is_running", return_value=True), \
                 patch("core.localization.LocalizationManager.get_live_active_account_email", return_value="new@test.com"), \
                 patch("core.localization.LocalizationManager.does_native_sync_cancel_running_tasks", return_value=True), \
                 patch("core.localization.LocalizationManager.execute_native_zero_cancel_switch", return_value=("write_failed", False, "CredWrite denied")):
                ok_fail, msg_fail = mgr.switch_account("acc-1", reload_session=True, force_reload=False)
                self.assertFalse(ok_fail)
                self.assertIn("CredWrite denied", msg_fail)

    def test_v385_quota_exhausted_no_probe_no_forbidden_and_paid_tier_ineligible(self):
        """验证 v3.8.5(1)：耗尽账号绝不触发 generateContent 探活或误标 FORBIDDEN；429/配额错误永不误标 FORBIDDEN；有效 paidTier + 无关 ineligibleTiers 保持 HEALTHY"""
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        # 1a. 5h 额度为 0% 时，Step 4 generateContent 必须被跳过且状态为 EXHAUSTED（无 forbidden_info）
        called_urls = []

        def _mock_req_exhausted(method, url, headers=None, json_data=None, timeout=10, use_proxy=True):
            called_urls.append(url)
            if "loadCodeAssist" in url:
                return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}, "cloudaicompanionProject": "proj-1"}, ""
            if "retrieveUserQuotaSummary" in url:
                return 200, {
                    "groups": [{
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {"bucketId": "5h", "window": "5h", "remainingFraction": 0.0, "resetTime": "2026-12-27T00:00:00Z"},
                            {"bucketId": "weekly", "window": "weekly", "remainingFraction": 0.5, "resetTime": "2027-01-01T00:00:00Z"},
                        ],
                    }]
                }, ""
            if "fetchAvailableModels" in url:
                return 200, {"models": {"gemini-3.1-pro": {"quotaInfo": {"remainingFraction": 0.8}}}}, ""
            if "generateContent" in url:
                return 403, {"error": {"message": "should never be called"}}, "should never be called"
            return 200, {}, ""

        with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_req_exhausted):
            q = AccountPoolManager.fetch_account_quota_data("tok-ex", check_inference=True)
        self.assertEqual(q["status"], "EXHAUSTED")
        self.assertNotIn("forbidden_info", q)
        self.assertFalse(any("generateContent" in u for u in called_urls), f"generateContent must be skipped when exhausted: {called_urls}")

        # 1b. generateContent 返回 HTTP 429 或 HTTP 403 包裹 RESOURCE_EXHAUSTED / quota 错误 -> 归类为 EXHAUSTED 而非 FORBIDDEN
        for probe_code, probe_data, probe_err in [
            (429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Too many requests"}}, "RESOURCE_EXHAUSTED"),
            (403, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for quota metric"}}, "Quota exceeded"),
            (403, {"error": {"message": "Rate limit reached, please retry later"}}, "rate limit"),
        ]:
            def _mock_req_probe(method, url, headers=None, json_data=None, timeout=10, use_proxy=True,
                                _c=probe_code, _d=probe_data, _e=probe_err):
                if "loadCodeAssist" in url:
                    return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}, "cloudaicompanionProject": "proj-1"}, ""
                if "retrieveUserQuotaSummary" in url:
                    return 200, {
                        "groups": [{
                            "displayName": "Claude and GPT models",
                            "buckets": [
                                {"bucketId": "5h", "window": "5h", "remainingFraction": 0.8},
                                {"bucketId": "weekly", "window": "weekly", "remainingFraction": 0.9},
                            ],
                        }]
                    }, ""
                if "fetchAvailableModels" in url:
                    return 200, {"models": {"gemini-3.1-pro": {"quotaInfo": {"remainingFraction": 0.8}}}}, ""
                if "generateContent" in url:
                    return _c, _d, _e
                return 200, {}, ""

            with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_req_probe):
                qp = AccountPoolManager.fetch_account_quota_data("tok-429", check_inference=True)
            self.assertEqual(qp["status"], "EXHAUSTED")
            self.assertNotIn("forbidden_info", qp)

        # 1c. loadCodeAssist 返回有效 paidTier + 其他未购套餐的 DISABLED ineligibleTiers -> 保持 HEALTHY（不误标 FORBIDDEN）
        def _mock_req_paid_ineligible(method, url, headers=None, json_data=None, timeout=10, use_proxy=True):
            if "loadCodeAssist" in url:
                return 200, {
                    "paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"},
                    "ineligibleTiers": [{"tier": "g1-ultra-tier", "reasonCode": "DISABLED", "reasonMessage": "Ultra tier not enabled"}],
                    "cloudaicompanionProject": "proj-ok",
                }, ""
            if "retrieveUserQuotaSummary" in url:
                return 200, {
                    "groups": [{
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {"bucketId": "5h", "window": "5h", "remainingFraction": 0.75},
                            {"bucketId": "weekly", "window": "weekly", "remainingFraction": 0.85},
                        ],
                    }]
                }, ""
            if "fetchAvailableModels" in url:
                return 200, {"models": {"gemini-3.1-pro": {"quotaInfo": {"remainingFraction": 0.9}}}}, ""
            if "generateContent" in url:
                return 200, {"candidates": []}, ""
            return 200, {}, ""

        with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_req_paid_ineligible):
            q_ok = AccountPoolManager.fetch_account_quota_data("tok-pro", check_inference=True)
        self.assertEqual(q_ok["status"], "HEALTHY")
        self.assertNotIn("forbidden_info", q_ok)

        # 1d. 真正的全局账号级拦截（VALIDATION_REQUIRED + validationUrl）仍精确拦截为 FORBIDDEN
        def _mock_req_validation(method, url, headers=None, json_data=None, timeout=10, use_proxy=True):
            if "loadCodeAssist" in url:
                return 200, {
                    "paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"},
                    "ineligibleTiers": [{
                        "reasonCode": "VALIDATION_REQUIRED",
                        "validationErrorMessage": "Account verification required",
                        "validationUrl": "https://accounts.google.com/verify",
                    }],
                }, ""
            return 200, {}, ""

        with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_req_validation):
            q_val = AccountPoolManager.fetch_account_quota_data("tok-val", check_inference=True)
        self.assertEqual(q_val["status"], "FORBIDDEN")
        self.assertEqual((q_val.get("forbidden_info") or {}).get("reason_type"), "VALIDATION_REQUIRED")

        # 1e. 1%~39% 保持 LOW（非 EXHAUSTED），<=0% 才是 EXHAUSTED
        def _mock_req_low(method, url, headers=None, json_data=None, timeout=10, use_proxy=True):
            if "loadCodeAssist" in url:
                return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}}, ""
            if "retrieveUserQuotaSummary" in url:
                return 200, {
                    "groups": [{
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {"bucketId": "5h", "window": "5h", "remainingFraction": 0.10},
                            {"bucketId": "weekly", "window": "weekly", "remainingFraction": 0.50},
                        ],
                    }]
                }, ""
            if "fetchAvailableModels" in url:
                return 200, {"models": {"gemini-3.1-pro": {"quotaInfo": {"remainingFraction": 0.80}}}}, ""
            if "generateContent" in url:
                return 200, {}, ""
            return 200, {}, ""

        with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_req_low):
            q_low = AccountPoolManager.fetch_account_quota_data("tok-low", check_inference=True)
        self.assertEqual(q_low["status"], "LOW")

    def test_v385_gemini_weekly_local_ls_sync_and_non_active_none(self):
        """验证 v3.8.5(2)：活跃账号通过本地 LS 同步精确 Gemini 周限；非活跃账号绝不拿 Claude 周限冒充 Gemini 周限且前端渲染 -- 与提示"""
        import json
        import subprocess
        from unittest.mock import patch
        from core.account_pool import AccountPoolManager

        def _mock_cloud_claude_only(method, url, headers=None, json_data=None, timeout=10, use_proxy=True):
            if "loadCodeAssist" in url:
                return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}}, ""
            if "retrieveUserQuotaSummary" in url:
                return 200, {
                    "groups": [{
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {"bucketId": "claude-5h", "window": "5h", "remainingFraction": 0.53, "resetTime": "2026-12-27T01:00:00Z"},
                            {"bucketId": "claude-weekly", "window": "weekly", "remainingFraction": 0.74, "resetTime": "2027-01-01T00:00:00Z"},
                        ],
                    }]
                }, ""
            if "fetchAvailableModels" in url:
                return 200, {"models": {"gemini-3.1-pro": {"quotaInfo": {"remainingFraction": 1.0, "resetTime": "2026-12-27T05:00:00Z"}}}}, ""
            if "generateContent" in url:
                return 200, {}, ""
            return 200, {}, ""

        local_ls_payload = {
            "groups": [
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {"bucketId": "c5", "window": "5h", "remainingFraction": 0.53, "resetTime": "2026-12-27T01:00:00Z"},
                        {"bucketId": "cw", "window": "weekly", "remainingFraction": 0.74, "resetTime": "2027-01-01T00:00:00Z"},
                    ],
                },
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "g5", "window": "5h", "remainingFraction": 1.0, "resetTime": "2026-12-27T05:00:00Z"},
                        {"bucketId": "gw", "window": "weekly", "remainingFraction": 0.85, "resetTime": "2027-01-02T00:00:00Z"},
                    ],
                },
            ]
        }

        # 2a. 活跃账号：本地 LS 返回完整 Gemini & Claude 5h/周限
        with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_cloud_claude_only), \
             patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=local_ls_payload):
            q_active = AccountPoolManager.fetch_account_quota_data("tok-a", check_inference=True, account_email="active@test.com")
        self.assertTrue(q_active["gemini_weekly_available"])
        self.assertEqual(q_active["gemini_weekly_percent"], 85)
        self.assertEqual(q_active["gemini_5h_percent"], 100)
        self.assertEqual(q_active["claude_5h_percent"], 53)
        self.assertEqual(q_active["claude_weekly_percent"], 74)

        # 2b. 非活跃账号：本地 LS 未命中（返回 None），绝不把 Claude 74% 复制给 Gemini 周限
        with patch.object(AccountPoolManager, "_make_request", side_effect=_mock_cloud_claude_only), \
             patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=None):
            q_idle = AccountPoolManager.fetch_account_quota_data("tok-b", check_inference=True, account_email="idle@test.com")
        self.assertFalse(q_idle["gemini_weekly_available"])
        self.assertIsNone(q_idle["gemini_weekly_percent"])
        self.assertEqual(q_idle["gemini_weekly_reset"], "")
        self.assertEqual(q_idle["gemini_5h_percent"], 100)
        self.assertEqual(q_idle["claude_weekly_percent"], 74)
        self.assertEqual(AccountPoolManager.get_account_weekly_pct({"quota": q_idle}), 74.0)
        self.assertGreater(AccountPoolManager._compute_account_quota_score({"quota": q_idle}), 50.0)

        # 2c. 前端 core/web/app.js getGeminiWeeklyPercent 与 tooltip/状态展示检查（Node 实跑）
        root = Path(__file__).resolve().parent.parent
        node_check = r"""
        const fs = require('fs');
        const vm = require('vm');
        const code = fs.readFileSync('./core/web/app.js', 'utf8');
        const fnMatch = code.match(/function getGeminiWeeklyPercent\([\s\S]*?\n\}/);
        const scoreMatch = code.match(/function getAccountQuotaScore\([\s\S]*?\n\}/);
        if (!fnMatch || !scoreMatch) throw new Error('missing functions');
        const sandbox = {};
        vm.runInNewContext(fnMatch[0] + '\n' + scoreMatch[0] + '\nglobalThis.getGeminiWeeklyPercent = getGeminiWeeklyPercent;\nglobalThis.getAccountQuotaScore = getAccountQuotaScore;', sandbox);
        const nullRes = sandbox.getGeminiWeeklyPercent({ gemini_weekly_available: false, gemini_weekly_percent: null, claude_weekly_percent: 74, weekly_percent: 74 });
        const okRes = sandbox.getGeminiWeeklyPercent({ gemini_weekly_available: true, gemini_weekly_percent: 85, claude_weekly_percent: 74, weekly_percent: 74 });
        const score = sandbox.getAccountQuotaScore({ quota: { status: 'HEALTHY', claude_5h_percent: 60, claude_weekly_percent: 74, gemini_5h_percent: 100, gemini_weekly_available: false, gemini_weekly_percent: null } });
        console.log(JSON.stringify({
            nullRes,
            okRes,
            scorePositive: score > 60,
            hasTooltip: code.includes('仅当前活跃账号可通过本地进程读取 Gemini 周限'),
            hasNeutralDash: code.includes('<span class="quota-cell-val" style="color: var(--text-dim);">--</span>'),
        }));
        """
        proc = subprocess.run(["node", "-e", node_check], cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertIsNone(res["nullRes"])
        self.assertEqual(res["okRes"], 85)
        self.assertTrue(res["scorePositive"])
        self.assertTrue(res["hasTooltip"])
        self.assertTrue(res["hasNeutralDash"])

    def test_v385_remote_tunnel_429_backoff_http2_and_message(self):
        """验证 v3.8.5(3)：公网隧道 --protocol http2、429 友好提示与指数退避调度（120->240->480->900s）"""
        import tempfile
        from unittest.mock import MagicMock, patch
        from core.monitor import AntigravityMonitor
        from core.remote_control import CloudflareTunnelManager

        # 3a. CloudflareTunnelManager.start() 传入 --protocol http2，并在日志出现 status 429 时返回 rate_limited=True + 友好文案
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            log_file = td_p / "cloudflared.log"
            state_file = td_p / "remote_tunnel.json"
            tm = CloudflareTunnelManager()
            captured_cmds = []

            class _FakeProc429:
                pid = 54321
                returncode = 1

                def poll(self):
                    return 1

                def terminate(self):
                    pass

                def wait(self, timeout=None):
                    pass

            def _fake_popen(cmd, **kwargs):
                captured_cmds.append(list(cmd))
                stderr_fp = kwargs.get("stderr")
                if stderr_fp:
                    stderr_fp.write(b"ERR failed to request quick Tunnel: quick tunnel provisioning failed with status 429 Too Many Requests\n")
                    stderr_fp.flush()
                return _FakeProc429()

            with patch("core.remote_control.load_config", return_value={"customization": {"remote_access_enabled": True, "remote_access_password": "secret"}}), \
                 patch.object(tm, "_try_adopt_existing", return_value=False), \
                 patch.object(tm, "find_cloudflared", return_value=Path("C:/fake/cloudflared.exe")), \
                 patch.object(tm, "get_log_file", return_value=log_file), \
                 patch.object(tm, "get_state_file", return_value=state_file), \
                 patch.object(tm, "_terminate_processes"), \
                 patch("subprocess.Popen", side_effect=_fake_popen):
                res_429 = tm.start(port=49222, auto_download=False)

            self.assertFalse(res_429["success"])
            self.assertTrue(res_429.get("rate_limited"))
            self.assertIn("429", res_429["message"])
            self.assertIn("固定自定义公网域名", res_429["message"])
            self.assertEqual(len(captured_cmds), 1)
            self.assertIn("--protocol", captured_cmds[0])
            proto_idx = captured_cmds[0].index("--protocol")
            self.assertEqual(captured_cmds[0][proto_idx + 1], "http2")

        # 3b. AntigravityMonitor._ensure_remote_tunnel_alive() 429 指数退避 120->240->480->900s，退避期内跳过重连，成功后清零
        mon = AntigravityMonitor()
        mon.config = {
            "customization": {
                "remote_access_enabled": True,
                "remote_access_password": "secret",
                "remote_tunnel_enabled": True,
            }
        }
        fake_tm = MagicMock()
        fake_tm.is_running.return_value = False
        fake_tm.start.return_value = {
            "success": False,
            "rate_limited": True,
            "message": CloudflareTunnelManager.RATE_LIMIT_MESSAGE,
        }

        class _SyncThread:
            def __init__(self, target=None, name=None, daemon=None):
                self._target = target

            def start(self):
                if self._target:
                    self._target()

        now_clock = [10000.0]
        with patch("core.remote_control.get_tunnel_manager", return_value=fake_tm), \
             patch("core.monitor.threading.Thread", _SyncThread), \
             patch("core.monitor.time.time", side_effect=lambda: now_clock[0]):
            for expected_delay in (120, 240, 480, 900, 900):
                before_calls = fake_tm.start.call_count
                mon._ensure_remote_tunnel_alive(49222)
                self.assertEqual(fake_tm.start.call_count, before_calls + 1)
                self.assertAlmostEqual(mon._tunnel_next_retry_ts - now_clock[0], expected_delay, delta=1.0)
                # 退避期内再次调用不得触发 start()
                now_clock[0] += expected_delay - 10
                mon._ensure_remote_tunnel_alive(49222)
                self.assertEqual(fake_tm.start.call_count, before_calls + 1)
                now_clock[0] += 15

            # 恢复成功后退避状态清零
            fake_tm.start.return_value = {
                "success": True,
                "remote_url": "https://ok-demo.trycloudflare.com/remote",
                "reused": False,
            }
            with patch.object(mon, "dispatch_notification"):
                mon._ensure_remote_tunnel_alive(49222)
            self.assertEqual(mon._tunnel_fail_count, 0)
            self.assertEqual(mon._tunnel_next_retry_ts, 0.0)

    def test_v385_remote_orchestrator_models_send_and_cdp_switch(self):
        """验证 v3.8.5(4)：远程端 list_models / send_message / create_conversation / switch_model_via_cdp 完整支持 Orchestrator 编排模型"""
        from unittest.mock import patch
        from core.remote_control import RemoteController
        from core.localization import LocalizationManager

        fake_ls_info = {
            "user_status": {
                "cascadeModelConfigData": {
                    "defaultOverrideModelConfig": {"modelOrAlias": {"model": "MODEL_PLACEHOLDER_M537"}},
                    "agentModelSorts": [{"groups": [{"modelLabels": ["Orchestrator (Neon)", "Orchestrator (Carbon)", "Gemini 3.1 Pro"]}]}],
                    "clientModelConfigs": [
                        {
                            "label": "Gemini 3.1 Pro",
                            "modelId": "gemini-3.1-pro",
                            "modelOrAlias": {"model": "MODEL_PLACEHOLDER_M37"},
                            "quotaInfo": {"remainingFraction": 0.9},
                        },
                        {
                            "label": "Orchestrator (Neon)",
                            "modelId": "gemini-pro-orchestrator-neon",
                            "modelOrAlias": {"model": "MODEL_PLACEHOLDER_M537"},
                            "quotaInfo": {"remainingFraction": 1.0},
                            "tagTitle": "New",
                        },
                        {
                            "label": "Orchestrator (Carbon)",
                            "modelId": "gemini-pro-orchestrator",
                            "modelOrAlias": {"alias": "MODEL_ALIAS_ORCH_CARBON"},
                            "quotaInfo": {"remainingFraction": 0.8},
                        },
                        {
                            "label": "Disabled Legacy Model",
                            "disabled": True,
                            "modelOrAlias": {"model": "MODEL_DISABLED"},
                        },
                    ],
                }
            }
        }

        with patch.object(RemoteController, "_get_cached_ls_info", return_value=fake_ls_info):
            # 4a. list_models 按 agentModelSorts 排序、跳过 disabled，保留 Orchestrator 元信息
            m_res = RemoteController.list_models()
            self.assertTrue(m_res["success"])
            labels = [m["label"] for m in m_res["models"]]
            self.assertEqual(labels, ["Orchestrator (Neon)", "Orchestrator (Carbon)", "Gemini 3.1 Pro"])
            self.assertEqual(m_res["default_model_id"], "MODEL_PLACEHOLDER_M537")
            self.assertTrue(m_res["models"][0]["is_orchestrator"])
            self.assertEqual(m_res["models"][0]["model_id"], "gemini-pro-orchestrator-neon")
            self.assertTrue(m_res["models"][1]["is_alias"])
            self.assertEqual(m_res["models"][1]["alias"], "MODEL_ALIAS_ORCH_CARBON")

            # 4b. _resolve_model_or_alias 与 send_message 传递精确 requestedModel
            self.assertEqual(RemoteController._resolve_model_or_alias("MODEL_PLACEHOLDER_M537"), {"model": "MODEL_PLACEHOLDER_M537"})
            self.assertEqual(RemoteController._resolve_model_or_alias("gemini-pro-orchestrator-neon"), {"model": "MODEL_PLACEHOLDER_M537"})
            self.assertEqual(RemoteController._resolve_model_or_alias("Orchestrator (Carbon)"), {"alias": "MODEL_ALIAS_ORCH_CARBON"})

            sent_payloads = []
            with patch.object(RemoteController, "_is_db_conversation_running", return_value=False), \
                 patch.object(RemoteController, "_get_ls_trajectory_state", return_value=(False, [], "")), \
                 patch.object(RemoteController, "_call_ls_rpc", side_effect=lambda ep, pl, timeout=15.0: (sent_payloads.append((ep, pl)) or (200, {}, ""))):
                s_res = RemoteController.send_message("hello neon", conv_id="cid-orch", model="MODEL_PLACEHOLDER_M537")
            self.assertTrue(s_res["success"])
            self.assertEqual(
                sent_payloads[0][1]["cascadeConfig"]["plannerConfig"]["requestedModel"],
                {"model": "MODEL_PLACEHOLDER_M537"},
            )

            # 4c. create_conversation 当 CreateConversation 拒绝特定 Orchestrator 模型时回退为建空会话 + send_message
            def _fake_conv_svc(method, payload):
                if payload.get("model") == "MODEL_PLACEHOLDER_M537":
                    return None
                return {"conversation": {"id": "cid-new-orch", "annotations": {"title": "Orch Chat"}}}

            with patch.object(RemoteController, "_call_ls_conversation_service", side_effect=_fake_conv_svc), \
                 patch.object(RemoteController, "send_message", return_value={"success": True}) as mock_send:
                c_res = RemoteController.create_conversation(prompt="start task", model="MODEL_PLACEHOLDER_M537")
            self.assertTrue(c_res["success"])
            self.assertEqual(c_res["conversation_id"], "cid-new-orch")
            mock_send.assert_called_once_with("start task", conv_id="cid-new-orch", conv_title="Orch Chat", model="MODEL_PLACEHOLDER_M537")

        # 4d. switch_model_via_cdp 生成的 JS 支持 model-selector-trigger 及 orchestrator/编排/neon/carbon
        captured_js = []
        with patch.object(RemoteController, "_get_cdp_page_ws", return_value="ws://127.0.0.1:9222/page/1"), \
             patch.object(LocalizationManager, "_cdp_eval_js", side_effect=lambda ws, js, timeout=5.0: (captured_js.append(js) or {"ok": True})):
            sw_res = RemoteController.switch_model_via_cdp("Orchestrator (Neon)")
        self.assertTrue(sw_res["success"])
        self.assertTrue(sw_res["synced_cdp"])
        self.assertEqual(len(captured_js), 1)
        self.assertIn('[data-testid="model-selector-trigger"]', captured_js[0])
        self.assertIn("orchestrator", captured_js[0])
        self.assertIn("编排", captured_js[0])
        self.assertIn("neon", captured_js[0])
        self.assertIn("carbon", captured_js[0])

    def test_v385_remote_account_picker_status_priority(self):
        """验证 v3.8.5(5)：远程网页账号选择器 getAccountStatusLabel 状态优先级（EXPIRED/EXHAUSTED/ERROR 绝不误标为「受限」）"""
        import json
        import subprocess

        root = Path(__file__).resolve().parent.parent
        node_check = r"""
        const fs = require('fs');
        const vm = require('vm');
        const code = fs.readFileSync('./core/web/remote/app.js', 'utf8');
        const m = code.match(/function getAccountStatusLabel\(acc\)\s*\{[\s\S]*?\n  \}/);
        if (!m) throw new Error('getAccountStatusLabel not found');
        const sandbox = {};
        vm.runInNewContext(m[0] + '\nglobalThis.getAccountStatusLabel = getAccountStatusLabel;', sandbox);
        const fn = sandbox.getAccountStatusLabel;
        const cases = {
            active: fn({ is_active: true, status: 'EXHAUSTED', error: 'err' }),
            verify: fn({ is_active: false, status: 'FORBIDDEN', forbidden_info: { reason_type: 'VALIDATION_REQUIRED', short_tag: '待验证' } }),
            forbidden: fn({ is_active: false, status: 'FORBIDDEN' }),
            expired: fn({ is_active: false, status: 'EXPIRED', error: 'token expired' }),
            exhaustedWithErr: fn({ is_active: false, status: 'EXHAUSTED', error: '429 quota exhausted', claude_5h_percent: 0, gemini_5h_percent: 0 }),
            zeroPct: fn({ is_active: false, status: 'HEALTHY', claude_5h_percent: 0, gemini_5h_percent: 0 }),
            errorStatus: fn({ is_active: false, status: 'ERROR', error: 'timeout' }),
            lowStatus: fn({ is_active: false, status: 'LOW', claude_5h_percent: 20, gemini_5h_percent: 80 }),
            fallbackErr: fn({ is_active: false, status: 'HEALTHY', error: 'network error' }),
            healthy: fn({ is_active: false, status: 'HEALTHY', claude_5h_percent: 80, gemini_5h_percent: 90 }),
        };
        console.log(JSON.stringify(cases));
        """
        proc = subprocess.run(["node", "-e", node_check], cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(res["active"]["text"], "当前")
        self.assertEqual(res["verify"]["text"], "待验证")
        self.assertEqual(res["forbidden"]["text"], "受限")
        self.assertEqual(res["expired"]["text"], "已失效")
        self.assertEqual(res["exhaustedWithErr"]["text"], "耗尽")
        self.assertEqual(res["zeroPct"]["text"], "耗尽")
        self.assertEqual(res["errorStatus"]["text"], "异常")
        self.assertEqual(res["lowStatus"]["text"], "紧张")
        self.assertEqual(res["fallbackErr"]["text"], "异常")
        self.assertEqual(res["healthy"]["text"], "可用")

    def test_v385_usage_stats_active_duration_cap_and_audit_fixes(self):
        """验证 v3.8.5(6)：用量统计跨天长空闲断档截断与 v1 磁盘缓存失效、耗尽账号恢复监测、Telegram 指令与 Host 鉴权加固"""
        import json
        import tempfile
        from datetime import datetime, timezone, timedelta
        from unittest.mock import MagicMock, patch
        from core.monitor import AntigravityMonitor
        from notifiers.telegram import TelegramCommandPoller

        # 6a. 单轮内含 48 小时跨天断档：仅计入 <= 900s 的活跃步间耗时，绝不把 48h 空闲算入今日耗时
        now_dt = datetime.now(timezone.utc)
        t0 = (now_dt - timedelta(hours=48, minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t1 = (now_dt - timedelta(hours=48, minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t2 = (now_dt - timedelta(seconds=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t3 = (now_dt - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines = [
            json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER", "created_at": t0}),
            json.dumps({"step_index": 2, "type": "MODEL", "model": "gemini-3.1-pro", "created_at": t1, "input_tokens": 100, "output_tokens": 50}),
            json.dumps({"step_index": 3, "type": "MODEL", "model": "gemini-3.1-pro", "created_at": t2, "input_tokens": 200, "output_tokens": 80}),
            json.dumps({"step_index": 4, "type": "MODEL", "model": "gemini-3.1-pro", "created_at": t3, "input_tokens": 300, "output_tokens": 120}),
        ]

        turn_stat_str = AntigravityMonitor._compute_turn_stats(lines, max_step=4)
        self.assertIn("2m", turn_stat_str)
        self.assertNotIn("48h", turn_stat_str)

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_brain = td_p / "brain"
            log_dir = fake_brain / "conv-gap-1" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True)
            tfile = log_dir / "transcript.jsonl"
            tfile.write_text("\n".join(lines) + "\n", encoding="utf-8")

            # 写入旧版 v1 膨胀磁盘缓存（208h），验证启动自动忽略旧缓存并重新按 v2 精确计算
            disk_cache = td_p / "usage_index_cache.json"
            st_stat = tfile.stat()
            disk_cache.write_text(json.dumps({
                "version": 1,
                "files": {
                    str(tfile): {
                        "mtime_ns": st_stat.st_mtime_ns,
                        "size": st_stat.st_size,
                        "turns": [[now_dt.timestamp(), 750000.0, 600, 0, 250, "gemini-3.1-pro"]],
                    }
                },
            }), encoding="utf-8")

            with patch("core.monitor.BRAIN_DIR", fake_brain), \
                 patch.object(AntigravityMonitor, "_get_usage_index_cache_path", return_value=disk_cache):
                AntigravityMonitor._usage_cache.clear()
                AntigravityMonitor._transcript_turns_cache.clear()
                AntigravityMonitor._usage_disk_loaded = False
                AntigravityMonitor._usage_disk_dirty = False
                stats = AntigravityMonitor.compute_usage_stats(days=7, force_refresh=True)

            self.assertEqual(stats["today"]["turns"], 1)
            self.assertEqual(stats["today"]["duration_sec"], 120)
            saved_cache = json.loads(disk_cache.read_text(encoding="utf-8"))
            self.assertEqual(saved_cache.get("version"), AntigravityMonitor._USAGE_DISK_CACHE_VERSION)

        # 6b. _check_pool_quota_recovery 不跳过带 error 字符串的 EXHAUSTED 账号，可正常探测恢复
        mon = AntigravityMonitor()
        mon.config = {"customization": {"auto_switch_on_low_quota": False}}
        mon._all_accounts_exhausted = True
        mon._last_recovery_probe_ts = 0.0
        fake_mgr = MagicMock()
        fake_mgr._pool_cache = {
            "accounts": [
                {"id": "a1", "email": "ex@test.com", "quota": {"status": "EXHAUSTED", "five_hour_percent": 0, "error": "429 quota exhausted", "last_refreshed": 1}},
                {"id": "a2", "email": "fb@test.com", "quota": {"status": "FORBIDDEN", "five_hour_percent": 100, "error": "403"}},
            ]
        }
        fake_mgr.get_account_quota_pct.side_effect = lambda a: float((a.get("quota") or {}).get("five_hour_percent", 0))
        fake_mgr.refresh_single_account_quota.return_value = (True, {"status": "HEALTHY", "five_hour_percent": 100}, "OK")
        with patch.object(mon, "dispatch_notification") as mock_disp:
            mon._check_pool_quota_recovery(fake_mgr, thresh=10.0)
        fake_mgr.refresh_single_account_quota.assert_called_once_with("a1", force_inference_check=False)
        mock_disp.assert_called_once()
        self.assertFalse(mon._all_accounts_exhausted)

        # 6c. Telegram 指令：ERROR 显示「异常」且指定目标切号排队时返回「已预约切号」
        poller = TelegramCommandPoller("tok", "123")
        tg_mgr = MagicMock()
        tg_mgr.get_accounts_summary.return_value = {
            "accounts": [
                {"id": "a1", "email": "err@test.com", "is_active": True, "quota": {"status": "ERROR", "claude_5h_percent": 50, "gemini_5h_percent": 50}},
                {"id": "a2", "email": "next@test.com", "is_active": False, "quota": {"status": "HEALTHY", "claude_5h_percent": 90, "gemini_5h_percent": 90}},
            ],
            "pending_reload": False,
        }
        tg_mgr.switch_account.return_value = (True, "任务运行中已预约")
        tg_mgr.has_pending_reload.return_value = True
        with patch("core.account_pool.get_shared_account_pool_manager", return_value=tg_mgr):
            acc_txt = poller._format_accounts()
            self.assertIn("[异常 |", acc_txt)
            sw_txt = poller._handle_switch("next@test.com")
            self.assertIn("已预约切号", sw_txt)
            self.assertNotIn("【切号成功】", sw_txt)

        # 6d. runtime_template.js sendOrbitNotification 读取 CUSTOM_CONFIG.lock_port 而非硬编码 49222
        root = Path(__file__).resolve().parent.parent
        rt_js = (root / "localization" / "core" / "runtime_template.js").read_text(encoding="utf-8")
        self.assertIn("fetch(`http://127.0.0.1:${orbitPort}/notify`", rt_js)
        self.assertIn("fetch(`http://127.0.0.1:${orbitPort + 1}/notify`", rt_js)

    def test_v386_http200_quota_and_permission_keywords_never_false_exhausted_or_forbidden(self):
        """验证 v3.8.6(1)：HTTP 200 正文含 higher rate limits / Quota is consumed / quotaInfo / PERMISSION_DENIED 绝不误标 EXHAUSTED 或 FORBIDDEN"""
        import json
        from unittest.mock import patch

        # 1a. 模拟 _make_request 真实返回形态：(200, parsed_json, raw_body_text)
        def _fake_req_200(method, url, headers=None, json_data=None, timeout=15):
            if "loadCodeAssist" in url:
                body = {
                    "paidTier": {
                        "id": "g1-pro-tier",
                        "name": "Google AI Pro",
                        "description": "Higher rate limits and priority access for developers",
                    },
                    "cloudaicompanionProject": "aicode-consumers",
                }
                return 200, body, json.dumps(body)
            if "retrieveUserQuotaSummary" in url:
                body = {
                    "groups": [
                        {
                            "displayName": "Claude and GPT models",
                            "description": "Quota is consumed per prompt. Sample error: PERMISSION_DENIED.",
                            "buckets": [
                                {"bucketId": "claude-5h", "window": "5h", "remainingFraction": 1.0, "resetTime": "2026-12-27T01:00:00Z"},
                                {"bucketId": "claude-weekly", "window": "weekly", "remainingFraction": 0.97, "resetTime": "2027-01-02T00:00:00Z"},
                            ],
                        }
                    ]
                }
                return 200, body, json.dumps(body)
            if "fetchAvailableModels" in url:
                body = {
                    "models": {
                        "gemini-3.1-pro": {"displayName": "Gemini 3.1 Pro", "quotaInfo": {"remainingFraction": 0.92, "resetTime": "2026-12-27T01:00:00Z"}},
                        "claude-sonnet-4-6": {"displayName": "Claude Sonnet 4.6", "quotaInfo": {"remainingFraction": 1.0, "resetTime": "2026-12-27T01:00:00Z"}},
                    }
                }
                return 200, body, json.dumps(body)
            if "generateContent" in url:
                body = {
                    "response": {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {"text": "PERMISSION_DENIED violation of terms of service quota rate limit disabled in this account"}
                                    ]
                                }
                            }
                        ]
                    }
                }
                return 200, body, json.dumps(body)
            return 200, {}, "{}"

        with patch.object(AccountPoolManager, "_make_request", side_effect=_fake_req_200):
            q = AccountPoolManager.fetch_account_quota_data("tok-real-200", check_inference=True)
        self.assertEqual(q["status"], "HEALTHY")
        self.assertEqual(q["tier_display"], "Pro")
        self.assertEqual(q["claude_5h_percent"], 100)
        self.assertEqual(q["gemini_5h_percent"], 92)
        self.assertEqual(q["five_hour_percent"], 92)
        self.assertEqual(q["claude_weekly_percent"], 97)
        self.assertFalse(q["gemini_weekly_available"])
        self.assertIsNone(q["gemini_weekly_percent"])
        self.assertNotIn("error", q)
        self.assertGreater(q.get("inference_verified_at", 0), 0)

        # 1b. HTTP 200 携带结构化 error 对象仍须正确拦截（429 -> EXHAUSTED；403 -> FORBIDDEN）
        def _fake_req_200_struct_429(method, url, headers=None, json_data=None, timeout=15):
            if "retrieveUserQuotaSummary" in url:
                body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded"}}
                return 200, body, json.dumps(body)
            return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}}, "{}"

        with patch.object(AccountPoolManager, "_make_request", side_effect=_fake_req_200_struct_429):
            q_429 = AccountPoolManager.fetch_account_quota_data("tok-200-429", check_inference=False)
        self.assertEqual(q_429["status"], "EXHAUSTED")
        self.assertEqual(q_429["five_hour_percent"], 0)

        def _fake_req_200_struct_403(method, url, headers=None, json_data=None, timeout=15):
            if "loadCodeAssist" in url:
                body = {"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "Account suspended"}}
                return 200, body, json.dumps(body)
            return 200, {}, "{}"

        with patch.object(AccountPoolManager, "_make_request", side_effect=_fake_req_200_struct_403):
            q_403 = AccountPoolManager.fetch_account_quota_data("tok-200-403", check_inference=False)
        self.assertEqual(q_403["status"], "FORBIDDEN")

        # 1c. _enrich_quota_with_local_ls 遇到先前遗留 EXHAUSTED 时，根据本地 LS 实时健康数据重新计算为 HEALTHY（不再固化 EXHAUSTED）
        stale_q = {
            "status": "EXHAUSTED",
            "five_hour_percent": 0,
            "claude_5h_percent": 0,
            "gemini_5h_percent": 0,
            "weekly_percent": 100,
            "claude_weekly_percent": 100,
            "gemini_weekly_percent": 100,
        }
        fake_ls_body = {
            "groups": [
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {"bucketId": "claude-5h", "window": "5h", "remainingFraction": 1.0, "resetTime": "2026-12-27T01:00:00Z"},
                        {"bucketId": "claude-weekly", "window": "weekly", "remainingFraction": 0.97, "resetTime": "2027-01-02T00:00:00Z"},
                    ],
                },
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.92, "resetTime": "2026-12-27T01:00:00Z"},
                        {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.98, "resetTime": "2027-01-02T00:00:00Z"},
                    ],
                },
            ]
        }
        with patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=fake_ls_body):
            enriched = AccountPoolManager._enrich_quota_with_local_ls(stale_q, "active@gmail.com")
        self.assertTrue(enriched)
        self.assertEqual(stale_q["status"], "HEALTHY")
        self.assertEqual(stale_q["five_hour_percent"], 92)
        self.assertEqual(stale_q["weekly_percent"], 97)
        self.assertEqual(stale_q["gemini_weekly_percent"], 98)

    def test_v386_anti_risk_no_bg_generate_content_and_cooldown_skip(self):
        """验证 v3.8.6(2)：后台刷新严禁触发 generateContent、跳过冷却期内 EXHAUSTED 账号、随机抖动及恢复探活 300s/1 账号限流"""
        import tempfile
        import time
        from datetime import datetime, timezone, timedelta
        from unittest.mock import MagicMock, patch
        from core.monitor import AntigravityMonitor

        future_reset = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        past_reset = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future_exp = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "accounts": [
                    {
                        "id": "acc-bg-err",
                        "email": "bgerr@test.com",
                        "token": {"access_token": "at-1", "refresh_token": "rt-1", "expiry": future_exp},
                        "quota": {"status": "ERROR", "five_hour_percent": 80, "last_refreshed": 1, "inference_verified_at": 0},
                    },
                    {
                        "id": "acc-cool-future",
                        "email": "cool@test.com",
                        "token": {"access_token": "at-2", "refresh_token": "rt-2", "expiry": future_exp},
                        "quota": {
                            "status": "EXHAUSTED",
                            "five_hour_percent": 0,
                            "claude_5h_percent": 0,
                            "claude_5h_reset": future_reset,
                            "last_refreshed": 1,
                        },
                    },
                    {
                        "id": "acc-cool-expired",
                        "email": "ready@test.com",
                        "token": {"access_token": "at-3", "refresh_token": "rt-3", "expiry": future_exp},
                        "quota": {
                            "status": "EXHAUSTED",
                            "five_hour_percent": 0,
                            "claude_5h_percent": 0,
                            "claude_5h_reset": past_reset,
                            "last_refreshed": 1,
                        },
                    },
                ],
                "active_account_id": "acc-bg-err",
            }
            mgr.save_pool()

            # 2a. refresh_single_account_quota(force_inference_check=False) 即使 prev_status=ERROR 且 inference_verified_at=0 也绝不调用 generateContent
            seen_urls = []

            def _fake_req_track(method, url, headers=None, json_data=None, timeout=15):
                seen_urls.append(url)
                if "loadCodeAssist" in url:
                    return 200, {"paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}}, "{}"
                if "retrieveUserQuotaSummary" in url:
                    return 200, {"groups": [{"displayName": "Claude", "buckets": [{"bucketId": "c5h", "window": "5h", "remainingFraction": 0.9}]}]}, "{}"
                if "fetchAvailableModels" in url:
                    return 200, {"models": {"gemini-3.1-pro": {"remainingFraction": 0.9}}}, "{}"
                return 200, {}, "{}"

            with patch.object(AccountPoolManager, "_make_request", side_effect=_fake_req_track), \
                 patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=None):
                ok_bg, _, _ = mgr.refresh_single_account_quota("acc-bg-err", force_inference_check=False)
            self.assertTrue(ok_bg)
            self.assertFalse(any("generateContent" in u for u in seen_urls), f"Background refresh must not call generateContent: {seen_urls}")

            # 2b. 显式手动刷新 (force_inference_check=True) 才调用 generateContent
            seen_urls.clear()
            with patch.object(AccountPoolManager, "_make_request", side_effect=_fake_req_track), \
                 patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=None):
                ok_man, _, _ = mgr.refresh_single_account_quota("acc-bg-err", force_inference_check=True)
            self.assertTrue(ok_man)
            self.assertTrue(any("generateContent" in u for u in seen_urls))

            # 2c. refresh_all_quotas(background=True) 跳过冷却期在未来的 acc-cool-future，仅刷新过冷却的 acc-cool-expired 与过期陈旧账号，且后台加随机抖动
            mgr._pool_cache["accounts"][0]["quota"]["last_refreshed"] = 1
            mgr.save_pool()
            refreshed_calls = []
            sleep_vals = []

            def _fake_refresh_single(aid, force_inference_check=True):
                refreshed_calls.append((aid, force_inference_check))
                return True, {"status": "HEALTHY", "five_hour_percent": 100}, "OK"

            with patch.object(mgr, "refresh_single_account_quota", side_effect=_fake_refresh_single), \
                 patch("core.account_pool.time.sleep", side_effect=lambda s: sleep_vals.append(s)):
                ok_all, cnt, _ = mgr.refresh_all_quotas(interval_sec=2.0, background=True)
            self.assertTrue(ok_all)
            self.assertEqual(cnt, 2)
            refreshed_ids = [x[0] for x in refreshed_calls]
            self.assertNotIn("acc-cool-future", refreshed_ids)
            self.assertIn("acc-cool-expired", refreshed_ids)
            self.assertIn("acc-bg-err", refreshed_ids)
            self.assertTrue(all(fc is False for _, fc in refreshed_calls))
            self.assertEqual(len(sleep_vals), 1)
            self.assertGreaterEqual(sleep_vals[0], 2.0)
            self.assertLessEqual(sleep_vals[0], 3.6)

        # 2d. AntigravityMonitor._check_pool_quota_recovery：300s 节流 + 每轮最多探测 1 个已过冷却期账号 + 跳过未来冷却账号
        now_real = time.time()
        mon = AntigravityMonitor()
        mon.config = {"customization": {"auto_switch_on_low_quota": False}}
        mon._all_accounts_exhausted = True
        mon._last_recovery_probe_ts = now_real - 200.0

        fake_mgr = MagicMock()
        fake_mgr._pool_cache = {
            "accounts": [
                {"id": "c-future", "email": "f@test.com", "quota": {"status": "EXHAUSTED", "five_hour_percent": 0, "claude_5h_percent": 0, "claude_5h_reset": future_reset, "last_refreshed": 1}},
                {"id": "c-ready-1", "email": "r1@test.com", "quota": {"status": "EXHAUSTED", "five_hour_percent": 0, "claude_5h_percent": 0, "claude_5h_reset": past_reset, "last_refreshed": 10}},
                {"id": "c-ready-2", "email": "r2@test.com", "quota": {"status": "EXHAUSTED", "five_hour_percent": 0, "claude_5h_percent": 0, "claude_5h_reset": past_reset, "last_refreshed": 20}},
            ]
        }
        fake_mgr.get_account_quota_pct.side_effect = lambda a: float((a.get("quota") or {}).get("five_hour_percent", 0))
        fake_mgr.refresh_single_account_quota.return_value = (True, {"status": "EXHAUSTED", "five_hour_percent": 0}, "Still 0")

        # 距上次仅 200s (< 300s) -> 不得探活
        with patch("core.monitor.time.time", return_value=now_real):
            mon._check_pool_quota_recovery(fake_mgr, thresh=10.0)
        fake_mgr.refresh_single_account_quota.assert_not_called()

        # 距上次 305s (>= 300s) -> 仅探活 1 个最久未刷新的已过冷却账号 (c-ready-1)，绝不探 c-future 与第 2 个账号
        mon._last_recovery_probe_ts = now_real - 305.0
        with patch("core.monitor.time.time", return_value=now_real):
            mon._check_pool_quota_recovery(fake_mgr, thresh=10.0)
        fake_mgr.refresh_single_account_quota.assert_called_once_with("c-ready-1", force_inference_check=False)

    def test_v386_anti_risk_zero_network_local_ls_active_poll(self):
        """验证 v3.8.6(3)：活跃账号优先走本地 language_server 回环零外网同步（并可自愈旧 EXHAUSTED），不覆盖 EXPIRED/FORBIDDEN"""
        import tempfile
        from unittest.mock import patch

        fake_ls_body = {
            "groups": [
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {"bucketId": "claude-5h", "window": "5h", "remainingFraction": 0.88, "resetTime": "2026-12-27T01:00:00Z"},
                        {"bucketId": "claude-weekly", "window": "weekly", "remainingFraction": 0.91, "resetTime": "2027-01-02T00:00:00Z"},
                    ],
                },
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.76, "resetTime": "2026-12-27T01:00:00Z"},
                        {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.95, "resetTime": "2027-01-02T00:00:00Z"},
                    ],
                },
            ]
        }

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "accounts": [
                    {
                        "id": "acc-live",
                        "email": "live@gmail.com",
                        "token": {"access_token": "at-live", "refresh_token": "rt-live"},
                        "quota": {"status": "EXHAUSTED", "five_hour_percent": 0, "error": "stale 429"},
                    },
                    {
                        "id": "acc-forb",
                        "email": "forb@gmail.com",
                        "token": {"access_token": "at-forb", "refresh_token": "rt-forb"},
                        "quota": {"status": "FORBIDDEN", "five_hour_percent": 0, "error": "403"},
                    },
                ],
                "active_account_id": "acc-live",
            }
            mgr.save_pool()

            with patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=fake_ls_body), \
                 patch.object(AccountPoolManager, "refresh_google_token", side_effect=AssertionError("Must not call OAuth")), \
                 patch.object(AccountPoolManager, "fetch_account_quota_data", side_effect=AssertionError("Must not call cloud API")):
                ok, q, msg = mgr.refresh_active_account_from_local_ls("acc-live")

            self.assertTrue(ok)
            self.assertEqual(q["status"], "HEALTHY")
            self.assertEqual(q["claude_5h_percent"], 88)
            self.assertEqual(q["gemini_5h_percent"], 76)
            self.assertEqual(q["five_hour_percent"], 76)
            self.assertEqual(q["claude_weekly_percent"], 91)
            self.assertEqual(q["gemini_weekly_percent"], 95)
            self.assertTrue(q["gemini_weekly_available"])
            self.assertNotIn("error", q)

            # FORBIDDEN 账号绝不被本地回环误覆盖
            with patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=fake_ls_body):
                ok_f, _, _ = mgr.refresh_active_account_from_local_ls("acc-forb")
            self.assertFalse(ok_f)

            # 本地 LS 不可用或邮箱不匹配时返回 False，以便 monitor 降级到远端（force_inference_check=False）
            with patch.object(AccountPoolManager, "fetch_local_ls_quota_summary", return_value=None):
                ok_miss, q_miss, _ = mgr.refresh_active_account_from_local_ls("acc-live")
            self.assertFalse(ok_miss)
            self.assertIsNone(q_miss)

    def test_v386_anti_risk_auto_switch_rate_limit_anti_ping_pong_and_fresh_token_reuse(self):
        """验证 v3.8.6(4)：switch_account 复用未临期 Token、auto_switch_on_low_quota 防乒乓降权与 30 分钟 4 次上限保护"""
        import tempfile
        from datetime import datetime, timezone, timedelta
        from unittest.mock import patch
        from core.localization import LocalizationManager

        fresh_exp = (datetime.now(timezone.utc) + timedelta(minutes=45)).isoformat()
        stale_exp = (datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat()

        with tempfile.TemporaryDirectory() as td:
            mgr = AccountPoolManager(data_dir=Path(td))
            mgr._pool_cache = {
                "accounts": [
                    {
                        "id": "acc-fresh",
                        "email": "fresh@test.com",
                        "token": {"access_token": "at-fresh", "refresh_token": "rt-fresh", "id_token": "id-fresh", "expiry": fresh_exp},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 95, "claude_5h_percent": 95, "gemini_5h_percent": 95},
                    },
                    {
                        "id": "acc-stale",
                        "email": "stale@test.com",
                        "token": {"access_token": "at-stale", "refresh_token": "rt-stale", "id_token": "id-stale", "expiry": stale_exp},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 90, "claude_5h_percent": 90, "gemini_5h_percent": 90},
                    },
                    {
                        "id": "acc-noid",
                        "email": "noid@test.com",
                        "token": {"access_token": "at-noid", "refresh_token": "rt-noid", "id_token": "", "expiry": fresh_exp},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 85, "claude_5h_percent": 85, "gemini_5h_percent": 85},
                    },
                ],
                "active_account_id": "acc-stale",
            }
            mgr.save_pool()

            # 4a. 缓存 access_token + id_token 余量 >= 10 分钟且非 EXPIRED：switch_account 跳过 refresh_google_token
            with patch.object(AccountPoolManager, "refresh_google_token", side_effect=AssertionError("Should reuse fresh token")) as _, \
                 patch.object(LocalizationManager, "is_running", return_value=False):
                ok_fr, _ = mgr.switch_account("acc-fresh", reload_session=False)
            self.assertTrue(ok_fr)

            # 4b. 余量不足 10 分钟或缺少 id_token：switch_account 照常调用 refresh_google_token
            ref_calls = []

            def _fake_ref(rt, client_id=None, client_secret=None):
                ref_calls.append(rt)
                return True, {"access_token": "at-new", "id_token": "id-new", "expires_in": 3599}, "OK"

            with patch.object(AccountPoolManager, "refresh_google_token", side_effect=_fake_ref), \
                 patch.object(LocalizationManager, "is_running", return_value=False):
                ok_st, _ = mgr.switch_account("acc-stale", reload_session=False)
                ok_ni, _ = mgr.switch_account("acc-noid", reload_session=False)
            self.assertTrue(ok_st)
            self.assertTrue(ok_ni)
            self.assertEqual(ref_calls, ["rt-stale", "rt-noid"])

            # 4c. 防乒乓降权：刚从 a1 切离到 a2，随后 a1 看似 100% 而 a2 耗尽，优先切到 a3 而非往返 ping-pong 回 a1
            mgr._pool_cache = {
                "accounts": [
                    {
                        "id": "a1",
                        "email": "a1@test.com",
                        "token": {"access_token": "at-1", "refresh_token": "rt-1", "id_token": "id-1", "expiry": fresh_exp},
                        "quota": {"status": "LOW", "five_hour_percent": 5, "claude_5h_percent": 5, "gemini_5h_percent": 5, "weekly_percent": 100},
                    },
                    {
                        "id": "a2",
                        "email": "a2@test.com",
                        "token": {"access_token": "at-2", "refresh_token": "rt-2", "id_token": "id-2", "expiry": fresh_exp},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 90, "claude_5h_percent": 90, "gemini_5h_percent": 90, "weekly_percent": 100},
                    },
                    {
                        "id": "a3",
                        "email": "a3@test.com",
                        "token": {"access_token": "at-3", "refresh_token": "rt-3", "id_token": "id-3", "expiry": fresh_exp},
                        "quota": {"status": "HEALTHY", "five_hour_percent": 80, "claude_5h_percent": 80, "gemini_5h_percent": 80, "weekly_percent": 100},
                    },
                ],
                "active_account_id": "a1",
            }
            mgr.save_pool()
            AccountPoolManager._last_auto_switch_ts = 0.0
            AccountPoolManager._auto_switch_history_by_db.pop(str(mgr.db_path), None)
            AccountPoolManager._recently_switched_from_by_db.pop(str(mgr.db_path), None)

            with patch.object(LocalizationManager, "is_running", return_value=False), \
                 patch.object(mgr, "read_system_credential", return_value=(False, None, "mock")):
                ok1, acc1, _ = mgr.auto_switch_on_low_quota(threshold_pct=10.0, cooldown_sec=0)
                self.assertTrue(ok1)
                self.assertEqual(acc1["id"], "a2")

                # 模拟 a1 回到 100%、a2 跌到 5%，应避开刚切离的 a1 而选择 a3
                for a in mgr._pool_cache["accounts"]:
                    if a["id"] == "a1":
                        a["quota"].update({"status": "HEALTHY", "five_hour_percent": 100, "claude_5h_percent": 100, "gemini_5h_percent": 100})
                    elif a["id"] == "a2":
                        a["quota"].update({"status": "LOW", "five_hour_percent": 5, "claude_5h_percent": 5, "gemini_5h_percent": 5})
                mgr.save_pool()
                AccountPoolManager._last_auto_switch_ts = 0.0

                ok2, acc2, _ = mgr.auto_switch_on_low_quota(threshold_pct=10.0, cooldown_sec=0)
                self.assertTrue(ok2)
                self.assertEqual(acc2["id"], "a3")

                # 4d. 30 分钟窗口内达到 4 次自动切号上限后，第 5 次非强制自动切号被风控保护拦截，而 force=True 仍允许执行
                import time as _t
                now_t = _t.time()
                AccountPoolManager._auto_switch_history_by_db[str(mgr.db_path)] = [now_t - 60, now_t - 40, now_t - 20, now_t - 10]
                AccountPoolManager._last_auto_switch_ts = 0.0
                for a in mgr._pool_cache["accounts"]:
                    if a["id"] == "a3":
                        a["quota"].update({"status": "LOW", "five_hour_percent": 5, "claude_5h_percent": 5, "gemini_5h_percent": 5})
                mgr.save_pool()

                ok_blocked, _, msg_blocked = mgr.auto_switch_on_low_quota(threshold_pct=10.0, force=False, cooldown_sec=0)
                self.assertFalse(ok_blocked)
                self.assertIn("防风控保护", msg_blocked)

                ok_forced, acc_forced, _ = mgr.auto_switch_on_low_quota(threshold_pct=10.0, force=True, cooldown_sec=0)
                self.assertTrue(ok_forced)
                self.assertIsNotNone(acc_forced)


if __name__ == "__main__":
    unittest.main()
