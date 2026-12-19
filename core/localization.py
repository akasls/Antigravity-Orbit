import os
import sys
import json
import shutil
import platform
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Dict, Any, Tuple, Optional

from core.config import RESOURCE_DIR, CONFIG_FILE

# 项目静态资源目录与本地化目录
LOCALIZATION_DIR = RESOURCE_DIR / "localization"
ENGINE_SCRIPT = LOCALIZATION_DIR / "engine.js"

class LocalizationManager:
    """Antigravity 界面汉化与本地化管理核心类"""

    @staticmethod
    def _run_subp(cmd, cwd=None, capture_output=True, timeout=None):
        """跨平台执行子进程，Windows 下强力抑制黑控制台窗口弹出"""
        kwargs = {"cwd": str(cwd) if cwd else None}
        if timeout:
            kwargs["timeout"] = timeout
        if capture_output:
            kwargs["capture_output"] = True
            kwargs["text"] = True
            kwargs["encoding"] = "utf-8"
            kwargs["errors"] = "replace"
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0  # SW_HIDE
            kwargs["startupinfo"] = startupinfo
        return subprocess.run(cmd, **kwargs)

    @classmethod
    def check_node_environment(cls, fast: bool = True) -> Tuple[bool, str]:
        """检测系统是否存在 Node.js 环境 (fast=True 仅探测 PATH，0毫秒无开销)"""
        node_exe = shutil.which("node")
        if not node_exe:
            return False, "未在系统中检测到 Node.js 环境"
        if fast:
            return True, "已就绪"
        try:
            res = cls._run_subp([node_exe, "-v"], capture_output=True, timeout=5)
            version = (res.stdout or "").strip()
            return True, version
        except Exception as e:
            return False, f"检测 Node.js 异常: {e}"

    @staticmethod
    def is_asar_patched(asar_path: Path) -> bool:
        """直接检测 app.asar 二进制内容中是否包含 Orbit 注入签名 (耗时 ~1.5ms，100% 精准识别反重力自动更新覆盖)"""
        try:
            if not asar_path or not asar_path.exists():
                return False
            data = asar_path.read_bytes()
            return (
                b"ANTIGRAVITY_LOCALIZATION_START" in data
                or b"ANTIGRAVITY_DYNAMIC_PROXY_START" in data
                or b"ANTIGRAVITY_OPTIMIZATION_START" in data
            )
        except Exception:
            return False

    @classmethod
    def get_status(cls, install_dir: Optional[str] = None, fast: bool = True) -> Dict[str, Any]:
        """获取 Antigravity 客户端及其汉化状态 (默认极速秒级纯 Python 检测)"""
        node_ok, node_ver = cls.check_node_environment(fast=fast)

        status: Dict[str, Any] = {
            "installed": False,
            "install_dir": "",
            "resources_dir": "",
            "client_version": "",
            "is_v2": False,
            "is_localized": False,
            "asar_patched": False,
            "lang": None,
            "has_backup": False,
            "node_available": node_ok,
            "node_version": node_ver if node_ok else None,
        }

        # 快速纯 Python 检测 (毫秒级响应，无子进程阻塞)
        found_dir = cls._fallback_detect_dir(install_dir)
        if found_dir and Path(found_dir).exists():
            status["installed"] = True
            status["install_dir"] = str(found_dir)
            status["client_version"] = cls.get_installed_antigravity_version(str(found_dir))

            res_dir = Path(found_dir) / "resources"
            if not res_dir.exists():
                res_dir = Path(found_dir) / "Contents" / "Resources"
            if not res_dir.exists():
                res_dir = Path(found_dir)

            status["resources_dir"] = str(res_dir)
            asar = res_dir / "app.asar"
            asar_bak = res_dir / "app.asar.bak"
            meta_file = res_dir / ".localization_info.json"

            status["is_v2"] = asar.exists()
            status["has_backup"] = asar_bak.exists()
            asar_patched = cls.is_asar_patched(asar)
            status["asar_patched"] = asar_patched

            if meta_file.exists():
                try:
                    with open(meta_file, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                        status["is_localized"] = bool(meta.get("localized", False)) and asar_patched
                        status["lang"] = meta.get("lang")
                except Exception:
                    pass
            elif asar_patched:
                status["is_localized"] = True
                status["lang"] = "zh-CN"

            if fast:
                return status

        # 若 fast=False，才通过 node engine.js 深入检测
        if not fast and node_ok and ENGINE_SCRIPT.exists():
            cmd = ["node", str(ENGINE_SCRIPT), "--status", "--json"]
            if CONFIG_FILE.exists():
                cmd.extend(["--config-file", str(CONFIG_FILE)])
            if install_dir:
                cmd.extend(["--install-dir", install_dir])
            try:
                res = cls._run_subp(cmd, capture_output=True, timeout=10, cwd=str(RESOURCE_DIR))
                if res.returncode == 0:
                    data = json.loads(res.stdout.strip())
                    status["installed"] = data.get("installed", False)
                    status["install_dir"] = data.get("installDir", "")
                    status["resources_dir"] = data.get("resourcesDir", "")
                    status["is_v2"] = data.get("isV2", False)
                    status["is_localized"] = data.get("isLocalized", False)
                    status["lang"] = data.get("lang")
                    status["has_backup"] = data.get("hasBackup", False)
                    return status
            except Exception:
                pass

        return status

    @staticmethod
    def _save_orbit_launch_manifest():
        """记录无头后台守护启动指令至 %APPDATA%\\Antigravity-Orbit\\.orbit_launch.json，供反重力启动时自动静默拉起嵌入式设置后端"""
        try:
            from core.config import get_canonical_config_file, load_config
            cfg = load_config()
            port = int(cfg.get("lock_port", 49222))
            if getattr(sys, "frozen", False):
                cmd = [str(Path(sys.executable).resolve()), "run"]
                cwd = str(Path(sys.executable).resolve().parent)
            else:
                py_exe = Path(sys.executable).resolve()
                pyw = py_exe.parent / "pythonw.exe"
                runner = str(pyw) if (sys.platform == "win32" and pyw.exists()) else str(py_exe)
                main_py = (Path(__file__).resolve().parent.parent / "main.py").resolve()
                cmd = [runner, str(main_py), "run"]
                cwd = str(main_py.parent)
            manifest_path = get_canonical_config_file().parent / ".orbit_launch.json"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(
                json.dumps({"cmd": cmd, "cwd": cwd, "port": port}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @classmethod
    def install(
        cls,
        tw: bool = False,
        en: bool = False,
        install_dir: Optional[str] = None,
        no_kill: bool = True,
        stream_output: bool = True,
        stage_only: bool = False
    ) -> Tuple[bool, str]:
        """安装或更新汉化包与优化配置 (强力抑制黑窗口，支持 stage_only 原子暂存打包)"""
        cls._save_orbit_launch_manifest()
        node_ok, node_msg = cls.check_node_environment()
        if not node_ok:
            return False, f"无法执行部署: {node_msg}。\n请先安装 Node.js (https://nodejs.org) 并配置 PATH。"

        if not ENGINE_SCRIPT.exists():
            return False, f"未找到核心汉化引擎脚本: {ENGINE_SCRIPT}"

        cmd = ["node", str(ENGINE_SCRIPT)]
        if tw:
            cmd.append("--tw")
        elif en:
            cmd.append("--en")
        from core.config import find_active_config_file
        active_cfg = find_active_config_file()
        if active_cfg.exists():
            cmd.extend(["--config-file", str(active_cfg)])
        elif CONFIG_FILE.exists():
            cmd.extend(["--config-file", str(CONFIG_FILE)])
        if install_dir:
            cmd.extend(["--install-dir", install_dir])
        if no_kill:
            cmd.append("--no-kill")
        if stage_only:
            cmd.append("--stage-only")

        try:
            res = cls._run_subp(cmd, cwd=str(RESOURCE_DIR), capture_output=True)
            output = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            return (res.returncode == 0, output.strip() if output.strip() else ("部署成功" if res.returncode == 0 else "部署失败"))
        except Exception as e:
            return False, f"执行汉化引擎异常: {e}"

    @classmethod
    def commit_staged_asar(cls, install_dir: Optional[str] = None) -> Tuple[bool, str]:
        """将已打包暂存的 app.asar.new 原子替换至 app.asar (仅耗时数毫秒，杜绝未注入窗口期)"""
        import time
        target_dir = cls._fallback_detect_dir(install_dir)
        if not target_dir:
            return False, "未找到 Antigravity 安装目录"
        res_dir = Path(target_dir) / "resources"
        if not res_dir.exists():
            res_dir = Path(target_dir) / "Contents" / "Resources"
        if not res_dir.exists():
            res_dir = Path(target_dir)
        staged = res_dir / "app.asar.new"
        target = res_dir / "app.asar"
        if not staged.exists():
            return False, "未找到暂存补丁包 app.asar.new"
        last_err = ""
        def _promote_staged_meta():
            try:
                meta_p = res_dir / ".localization_info.json"
                if meta_p.exists():
                    md = json.loads(meta_p.read_text(encoding="utf-8"))
                    if isinstance(md, dict) and md.get("staged_runtime_version"):
                        md["runtime_version"] = md.pop("staged_runtime_version")
                        md["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                        meta_p.write_text(json.dumps(md, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

        for _ in range(15):
            try:
                os.replace(str(staged), str(target))
                _promote_staged_meta()
                return True, "补丁包已原子替换生效"
            except Exception as e:
                last_err = str(e)
                try:
                    shutil.copy2(str(staged), str(target))
                    try:
                        staged.unlink()
                    except Exception:
                        pass
                    _promote_staged_meta()
                    return True, "补丁包已写入生效"
                except Exception as e2:
                    last_err = str(e2)
                time.sleep(0.2)
        return False, f"替换 app.asar 失败: {last_err}"

    @classmethod
    def has_staged_asar(cls, install_dir: Optional[str] = None) -> bool:
        """极速检测是否存在待提交的 app.asar.new 暂存补丁包"""
        try:
            target_dir = cls._fallback_detect_dir(install_dir)
            if not target_dir:
                return False
            for res_dir in (Path(target_dir) / "resources", Path(target_dir) / "Contents" / "Resources", Path(target_dir)):
                if (res_dir / "app.asar.new").exists():
                    return True
        except Exception:
            pass
        return False

    @classmethod
    def _is_antigravity_running_fast(cls) -> bool:
        """免子进程极速检测 Antigravity 是否正在运行（优先 psutil，兜底 is_running）"""
        if sys.platform == "win32":
            try:
                import psutil
                for p in psutil.process_iter(["name"]):
                    if (p.info.get("name") or "").lower() == "antigravity.exe":
                        return True
                return False
            except Exception:
                pass
        return cls.is_running()

    @classmethod
    def commit_staged_asar_if_idle(cls, install_dir: Optional[str] = None) -> Tuple[bool, str]:
        """快速检测是否存在暂存补丁包 app.asar.new；仅在存在且客户端已退出时毫秒级原子替换（无暂存包时零子进程开销）"""
        try:
            target_dir = cls._fallback_detect_dir(install_dir)
            if not target_dir:
                return False, ""
            res_dir = Path(target_dir) / "resources"
            if not res_dir.exists():
                res_dir = Path(target_dir) / "Contents" / "Resources"
            if not res_dir.exists():
                res_dir = Path(target_dir)
            staged = res_dir / "app.asar.new"
            if not staged.exists():
                return False, ""
            if cls._is_antigravity_running_fast():
                return False, ""
            return cls.commit_staged_asar(str(target_dir))
        except Exception:
            return False, ""

    @classmethod
    def restore(
        cls,
        install_dir: Optional[str] = None,
        no_kill: bool = True,
        stream_output: bool = True
    ) -> Tuple[bool, str]:
        """卸载汉化，恢复官方原版英文 (强力抑制黑窗口)"""
        node_ok, node_msg = cls.check_node_environment()
        if not node_ok:
            return False, f"无法还原官方英文: {node_msg}。"

        if not ENGINE_SCRIPT.exists():
            return False, f"未找到核心汉化引擎脚本: {ENGINE_SCRIPT}"

        cmd = ["node", str(ENGINE_SCRIPT), "--restore"]
        if install_dir:
            cmd.extend(["--install-dir", install_dir])
        if no_kill:
            cmd.append("--no-kill")

        try:
            res = cls._run_subp(cmd, cwd=str(RESOURCE_DIR), capture_output=True)
            output = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            return (res.returncode == 0, "官方原版英文已成功恢复！" if res.returncode == 0 else f"恢复失败: {output.strip()}")
        except Exception as e:
            return False, f"执行还原操作异常: {e}"

    @classmethod
    def is_running(cls) -> bool:
        """检查 Antigravity 客户端是否正在运行"""
        try:
            if sys.platform == "win32":
                res = cls._run_subp(["tasklist", "/fi", "imagename eq Antigravity.exe", "/nh"], capture_output=True)
                return "antigravity.exe" in (res.stdout or "").lower()
            elif sys.platform == "darwin":
                res = cls._run_subp(["pgrep", "-f", "Antigravity"], capture_output=True)
                return res.returncode == 0
            else:
                res = cls._run_subp(["pgrep", "-fi", "antigravity"], capture_output=True)
                return res.returncode == 0
        except Exception:
            pass
        return False

    @classmethod
    def kill_running_antigravity(cls) -> bool:
        """安全终止运行中的 Antigravity 客户端 (不带 /T，绝不误杀由反重力拉起的 Orbit 无头守护进程)"""
        try:
            if sys.platform == "win32":
                # 仅精准终止 Antigravity.exe 主/渲染/GPU 进程，禁止使用 /T 防止误杀子进程树中的 pythonw.exe 守护进程
                cls._run_subp(["taskkill", "/F", "/IM", "Antigravity.exe"], capture_output=True)
                # 轮询等待所有 Antigravity.exe 进程完全退出，彻底释放 app.asar 文件锁与端口
                for _ in range(30):
                    if not cls.is_running():
                        break
                    import time
                    time.sleep(0.15)
            elif sys.platform == "darwin":
                cls._run_subp(["pkill", "-x", "Antigravity"], capture_output=True)
                for _ in range(30):
                    if not cls.is_running():
                        break
                    import time
                    time.sleep(0.15)
            return True
        except Exception:
            return False

    @classmethod
    def is_any_task_running(cls, check_live_ls: bool = False) -> bool:
        """
        探测当前 Antigravity 客户端是否有长任务/子代理/后台任务正在活跃执行中。
        优先通过只读模式查询 conversation_summaries.db（忽略已 killed 会话）；
        当 check_live_ls=True 时，若 SQLite 瞬时显示空闲，会再交叉核验 language_server 内存实时运行态，
        彻底避免步骤间隙或 WAL 刷盘延迟导致的假空闲误判。
        """
        try:
            from core.config import DB_PATH
            if not DB_PATH.exists():
                return False
            import sqlite3
            with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.5)) as con:
                cur = con.cursor()
                cols = {r[1] for r in cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                killed_clause = "AND COALESCE(killed, 0) = 0" if "killed" in cols else ""
                cur.execute(
                    f"SELECT 1 FROM conversation_summaries WHERE (status != 'CASCADE_RUN_STATUS_IDLE' OR not_fully_idle = 1) {killed_clause} LIMIT 1;"
                )
                row = cur.fetchone()
                if row:
                    return True
            if check_live_ls:
                try:
                    from core.remote_control import RemoteController
                    sums = RemoteController._get_cached_trajectory_summaries(ttl_sec=0.0, force=True)
                    if isinstance(sums, dict):
                        for item in sums.values():
                            if not isinstance(item, dict):
                                continue
                            st_u = str(item.get("status") or "").upper()
                            if st_u in ("CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_CANCELLING"):
                                return True
                except Exception:
                    pass
            return False
        except Exception:
            return False

    @classmethod
    def get_running_main_conversation_ids(cls, limit: int = 5) -> list[str]:
        """获取当前正在活跃运行中的顶层主会话 ID 列表（融合 SQLite + LS 实时内存态，防止 WAL 延迟漏抓）"""
        max_n = max(1, int(limit))
        result_ids: list[str] = []
        seen: set[str] = set()
        try:
            from core.config import DB_PATH
            if DB_PATH.exists():
                import sqlite3
                with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.5)) as con:
                    cur = con.cursor()
                    cols = {r[1] for r in cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                    killed_clause = "AND COALESCE(killed, 0) = 0" if "killed" in cols else ""
                    parent_clause = "AND COALESCE(parent_conversation_id, '') = ''" if "parent_conversation_id" in cols else ""
                    order_clause = "ORDER BY last_modified_time DESC" if "last_modified_time" in cols else ""
                    rows = cur.execute(
                        f"SELECT conversation_id FROM conversation_summaries "
                        f"WHERE (status != 'CASCADE_RUN_STATUS_IDLE' OR not_fully_idle = 1) {killed_clause} {parent_clause} "
                        f"{order_clause} LIMIT ?;",
                        (max_n,),
                    ).fetchall()
                    for r in rows:
                        cid = str(r[0]).strip() if r and r[0] else ""
                        if cid and cid not in seen:
                            seen.add(cid)
                            result_ids.append(cid)
        except Exception:
            pass

        if len(result_ids) < max_n:
            try:
                from core.remote_control import RemoteController
                sums = RemoteController._get_cached_trajectory_summaries(ttl_sec=0.0, force=True)
                if isinstance(sums, dict):
                    for cid_raw, item in sums.items():
                        if len(result_ids) >= max_n:
                            break
                        if not isinstance(item, dict):
                            continue
                        st_u = str(item.get("status") or "").upper()
                        if st_u not in ("CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_CANCELLING"):
                            continue
                        if str(item.get("parentConversationId") or item.get("parent_conversation_id") or "").strip():
                            continue
                        cid = str(cid_raw or "").strip()
                        if cid and cid not in seen:
                            seen.add(cid)
                            result_ids.append(cid)
            except Exception:
                pass
        return result_ids

    @classmethod
    def is_task_running_for_conv(cls, conv_id: str) -> bool:
        """检查指定会话或其派生子代理是否正在运行长任务"""
        try:
            from core.config import DB_PATH
            if not DB_PATH.exists():
                return False
            import sqlite3
            with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.5)) as con:
                cur = con.cursor()
                cols = {r[1] for r in cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                killed_clause = "AND COALESCE(killed, 0) = 0" if "killed" in cols else ""
                cur.execute(
                    f"SELECT 1 FROM conversation_summaries WHERE conversation_id = ? AND (status != 'CASCADE_RUN_STATUS_IDLE' OR not_fully_idle = 1) {killed_clause} LIMIT 1;",
                    (conv_id,)
                )
                row = cur.fetchone()
                if not row and "parent_conversation_id" in cols:
                    cur.execute(
                        f"SELECT 1 FROM conversation_summaries WHERE parent_conversation_id = ? AND (status != 'CASCADE_RUN_STATUS_IDLE' OR not_fully_idle = 1) {killed_clause} LIMIT 1;",
                        (conv_id,)
                    )
                    row = cur.fetchone()
                if not row:
                    try:
                        cur.execute(
                            f"SELECT 1 FROM conversation_parents p JOIN conversation_summaries s ON p.conversation_id = s.conversation_id "
                            f"WHERE p.parent_id = ? AND (s.status != 'CASCADE_RUN_STATUS_IDLE' OR s.not_fully_idle = 1) {killed_clause} LIMIT 1;",
                            (conv_id,)
                        )
                        row = cur.fetchone()
                    except sqlite3.OperationalError:
                        pass
                return bool(row)
        except Exception:
            return False

    _ls_patch_cache: Dict[Tuple[str, int, int], Dict[str, Any]] = {}
    _in_memory_reload_lock = threading.Lock()

    @classmethod
    def _get_reload_lock(cls):
        return cls._in_memory_reload_lock

    @classmethod
    def get_installed_antigravity_version(cls, install_dir: Optional[str] = None) -> str:
        """读取已安装的 Antigravity 客户端真实版本号 (优先解析 app.asar 内 package.json，如 2.36.0)"""
        try:
            import struct
            base = Path(install_dir) if install_dir else cls._fallback_detect_dir()
            if not base or not base.exists():
                return ""
            for asar in (base / "resources" / "app.asar", base / "Contents" / "Resources" / "app.asar", base / "app.asar"):
                if asar.exists() and asar.is_file():
                    with open(asar, "rb") as f:
                        hdr = f.read(16)
                        if len(hdr) == 16:
                            header_size = struct.unpack_from("<I", hdr, 4)[0]
                            str_len = struct.unpack_from("<I", hdr, 12)[0]
                            header_json = json.loads(f.read(str_len).decode("utf-8", errors="ignore"))
                            pkg_node = (header_json.get("files") or {}).get("package.json")
                            if isinstance(pkg_node, dict) and not pkg_node.get("unpacked"):
                                data_off = 8 + header_size + int(pkg_node["offset"])
                                f.seek(data_off)
                                pkg = json.loads(f.read(int(pkg_node["size"])).decode("utf-8", errors="ignore"))
                                if pkg.get("version"):
                                    return str(pkg["version"])
        except Exception:
            pass
        return ""

    @classmethod
    def does_native_sync_cancel_running_tasks(cls) -> bool:
        """
        检测当前已安装的 Antigravity language_server 是否会在原生切号同步时取消所有运行中的任务。
        Antigravity 2.42.0+ 在 onAuthSessionReplacedWithScope 中调用 cancelAuthSessionWork，
        一旦系统凭据变更为新账号，会立即 Cancel 所有活跃会话 (kill_background_tasks=true)。
        """
        try:
            target_dir = cls._fallback_detect_dir()
            if not target_dir:
                return False
            ls_exe = Path(target_dir) / "resources" / "bin" / ("language_server.exe" if sys.platform == "win32" else "language_server")
            if not ls_exe.exists():
                return False
            spec = cls._resolve_ls_hotreload_patches(ls_exe)
            return bool(spec and spec.get("mode") == "native_sync" and spec.get("cancels_running_tasks"))
        except Exception:
            return False

    @classmethod
    def _resolve_ls_hotreload_patches(cls, exe_path: Path) -> Optional[Dict[str, Any]]:
        """
        动态解析 language_server.exe 的 Go 1.20+ pclntab 符号表，
        定位 (*AuthClient).Logout / (*AuthClient).endSession 与 (*Server).AuthLogout 的热重载补丁偏移点。
        同时兼容旧版 Antigravity 2.x 与新版 Antigravity 2.36.0+ 架构。
        结果按 (exe_path, mtime_ns, size) 缓存，首次耗时 ~20ms，后续 0ms。
        """
        try:
            import struct
            import re

            st = exe_path.stat()
            cache_key = (str(exe_path), st.st_mtime_ns, st.st_size)
            if cache_key in cls._ls_patch_cache:
                return cls._ls_patch_cache[cache_key]

            data = exe_path.read_bytes()
            e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
            size_opt_hdr = struct.unpack_from("<H", data, e_lfanew + 20)[0]
            sec_off = e_lfanew + 24 + size_opt_hdr
            _, _, text_rva, _, text_raw_ptr = struct.unpack_from("<8sIIII", data, sec_off)

            pcln_pos = None
            nfunc = 0
            text_start = 0
            funcname_offset = 0
            pcln_offset = 0
            for m in re.finditer(b"\xf1\xff\xff\xff\x00\x00\x01\x08", data):
                pos = m.start()
                nf, _, ts, fn_off, _, _, _, pc_off = struct.unpack_from("<QQQQQQQQ", data, pos + 8)
                if 1000 < nf < 500000:
                    pcln_pos = pos
                    nfunc = nf
                    text_start = ts
                    funcname_offset = fn_off
                    pcln_offset = pc_off
                    break

            if pcln_pos is None:
                return None

            ftab_off = pcln_pos + pcln_offset
            funcnames_base = pcln_pos + funcname_offset

            target_suffixes = {
                "authclient.(*AuthClient).Logout": "logout",
                "authclient.(*AuthClient).endSession": "endsession",
                "authclient.(*AuthClient).tryRestoreToken": "restore",
                "authclient.(*AuthClient).syncWithStoredToken": "syncwithstoredtoken",
                "codeassistclient.(*AntigravityHubAuthProvider).SetWIFProvider": "setwif",
                "authclient.(*AuthClient).clearEnterpriseMetadata": "clearent",
                "authclient.(*AuthClient).clearInMemoryEnterpriseMetadata": "clearent_mem",
                "codeassistclient.(*CodeAssistClient).ClearCaches": "clearcaches",
                "language_server.(*Server).AuthLogout": "authlogout",
                "language_server.(*Server).stopRemoteControlConnectionAfterLogout": "stopremote",
                "language_server.(*Server).stopDesktopRemoteControlAsync": "stopdesktopremote",
                "language_server.(*Server).cancelAuthSessionWork": "cancelauthwork",
                "language_server.(*Server).onAuthSessionReplacedWithScope": "onauthreplaced",
            }
            found_funcs: Dict[str, Tuple[int, int]] = {}

            for i in range(nfunc):
                entry_rel, func_off = struct.unpack_from("<II", data, ftab_off + i * 8)
                _, name_off = struct.unpack_from("<Ii", data, ftab_off + func_off)
                end_str = data.find(b"\x00", funcnames_base + name_off)
                fname = data[funcnames_base + name_off:end_str].decode("utf-8", errors="ignore")
                for suffix, key in target_suffixes.items():
                    if fname.endswith(suffix):
                        next_entry_rel, _ = struct.unpack_from("<II", data, ftab_off + (i + 1) * 8)
                        va = text_start + entry_rel
                        sz = next_entry_rel - entry_rel
                        found_funcs[key] = (va, sz)
                        break
                if len(found_funcs) == len(target_suffixes):
                    break

            # Antigravity 2.38.0+ / 2.42.0+ 内置 (*AuthClient).syncWithStoredToken：
            # 调用原生 GetAuthStatus / HasAuthToken RPC 即可直接同步系统凭据库；
            # 2.42.0+ 同时引入了 onAuthSessionReplacedWithScope -> cancelAuthSessionWork，切换不同账号时会取消运行中的任务。
            # 这里同步解析 onAuthSessionReplacedWithScope 内唯一的 5 字节 CALL cancelAuthSessionWork 偏移，
            # 以便切号瞬间临时 NOP（约 100~300ms）后立即还原，实现任意场景真·零中断实时切号！
            if "syncwithstoredtoken" in found_funcs:
                cancel_bypass_patches = []
                if "onauthreplaced" in found_funcs and "cancelauthwork" in found_funcs:
                    rep_va, rep_sz = found_funcs["onauthreplaced"]
                    cancel_va, _ = found_funcs["cancelauthwork"]
                    rep_foff = text_raw_ptr + (rep_va - text_start)
                    rep_bytes = data[rep_foff:rep_foff + rep_sz]
                    for off in range(len(rep_bytes) - 5):
                        if rep_bytes[off] == 0xE8:
                            rel = struct.unpack_from("<i", rep_bytes, off + 1)[0]
                            if rep_va + off + 5 + rel == cancel_va:
                                va_off = (rep_va - text_start) + off
                                cancel_bypass_patches.append((va_off, rep_bytes[off:off + 5], b"\x90" * 5))
                                break
                result = {
                    "mode": "native_sync",
                    "cancels_running_tasks": "cancelauthwork" in found_funcs,
                    "cancel_bypass_patches": cancel_bypass_patches,
                    "text_rva": text_rva,
                    "patches": [],
                }
                cls._ls_patch_cache[cache_key] = result
                return result

            required_base = ("restore", "setwif", "authlogout", "stopremote")
            if not all(k in found_funcs for k in required_base):
                return None

            restore_va, _ = found_funcs["restore"]
            setwif_va, _ = found_funcs["setwif"]
            authlogout_va, authlogout_sz = found_funcs["authlogout"]
            stopremote_va, _ = found_funcs["stopremote"]
            stopdesktop_va = found_funcs.get("stopdesktopremote", (None, 0))[0]

            # 优先检测新版 2.36+ 的 (*AuthClient).endSession，若不存在或未匹配则回退旧版 (*AuthClient).Logout
            session_fn_candidates = []
            if "endsession" in found_funcs and "clearent_mem" in found_funcs:
                session_fn_candidates.append(("endsession", found_funcs["endsession"], found_funcs["clearent_mem"][0]))
            if "logout" in found_funcs and "clearent" in found_funcs:
                session_fn_candidates.append(("logout", found_funcs["logout"], found_funcs["clearent"][0]))

            setwif_patch = None
            clearent_patch = None
            cleartoken_patch = None

            for mode, (fn_va, fn_sz), target_clearent_va in session_fn_candidates:
                fn_foff = text_raw_ptr + (fn_va - text_start)
                fn_bytes = data[fn_foff:fn_foff + fn_sz]

                cand_setwif = None
                cand_clearent = None
                cand_cleartoken = None
                clearcaches_off = -1
                clearcaches_va = found_funcs.get("clearcaches", (None, 0))[0]

                for off in range(len(fn_bytes) - 5):
                    if fn_bytes[off] == 0xE8:
                        rel = struct.unpack_from("<i", fn_bytes, off + 1)[0]
                        call_va = fn_va + off
                        dest_va = call_va + 5 + rel
                        if dest_va == setwif_va and cand_setwif is None:
                            cand_setwif = (call_va, fn_bytes[off:off + 5], b"\x90\x90\x90\x90\x90")
                        elif dest_va == target_clearent_va and cand_clearent is None:
                            new_rel = restore_va - (call_va + 5)
                            cand_clearent = (call_va, fn_bytes[off:off + 5], b"\xe8" + struct.pack("<i", new_rel))
                        elif clearcaches_va is not None and dest_va == clearcaches_va:
                            clearcaches_off = off

                # 定位 tokenStore.Clear() 间接调用 (兼容旧版 mov rcx,[rdx+0x28]; call rcx 与 2.36+ endSession 中 ClearCaches 后的 call reg; test rax, rax)
                idx_clear = fn_bytes.find(b"\x48\x8b\x4a\x28\xff\xd1")
                if idx_clear != -1:
                    call_va_ind = fn_va + idx_clear + 4
                    cand_cleartoken = (call_va_ind, b"\xff\xd1", b"\x31\xc0")
                elif mode == "endsession":
                    search_start = max(0, clearcaches_off)
                    for off in range(search_start, len(fn_bytes) - 4):
                        if fn_bytes[off] == 0xFF and (0xD0 <= fn_bytes[off + 1] <= 0xD7) and fn_bytes[off + 2:off + 4] == b"\x48\x85":
                            cand_cleartoken = (fn_va + off, fn_bytes[off:off + 2], b"\x31\xc0")
                            break

                if cand_setwif and cand_clearent and cand_cleartoken:
                    setwif_patch = cand_setwif
                    clearent_patch = cand_clearent
                    cleartoken_patch = cand_cleartoken
                    break

            authlogout_foff = text_raw_ptr + (authlogout_va - text_start)
            authlogout_bytes = data[authlogout_foff:authlogout_foff + authlogout_sz]
            stopremote_patch = None
            stopdesktop_patch = None
            for off in range(len(authlogout_bytes) - 5):
                if authlogout_bytes[off] == 0xE8:
                    rel = struct.unpack_from("<i", authlogout_bytes, off + 1)[0]
                    call_va = authlogout_va + off
                    dest_va = call_va + 5 + rel
                    if dest_va == stopremote_va and stopremote_patch is None:
                        stopremote_patch = (call_va, authlogout_bytes[off:off + 5], b"\x90\x90\x90\x90\x90")
                    elif stopdesktop_va is not None and dest_va == stopdesktop_va and stopdesktop_patch is None:
                        stopdesktop_patch = (call_va, authlogout_bytes[off:off + 5], b"\x90\x90\x90\x90\x90")

            if not (setwif_patch and clearent_patch and cleartoken_patch and stopremote_patch):
                return None

            patches = [setwif_patch, clearent_patch, cleartoken_patch, stopremote_patch]
            if stopdesktop_patch:
                patches.append(stopdesktop_patch)

            result = {
                "text_rva": text_rva,
                "patches": patches,
            }
            cls._ls_patch_cache[cache_key] = result
            return result
        except Exception:
            return None

    @staticmethod
    def _read_orbit_ls_runtime_state() -> Optional[Dict[str, Any]]:
        """读取由 Orbit 补丁写入的 2.36+ language_server 运行时状态文件 (.ls_runtime.json)"""
        try:
            candidates = []
            appdata = os.environ.get("APPDATA")
            if appdata:
                candidates.append(Path(appdata) / "Antigravity-Orbit" / ".ls_runtime.json")
            candidates.append(Path.home() / ".antigravity-orbit" / ".ls_runtime.json")
            for p in candidates:
                if p.exists() and p.is_file():
                    data = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(data, dict) and data.get("csrf"):
                        return data
        except Exception:
            pass
        return None

    @staticmethod
    def _read_daemon_hub_states() -> Dict[int, Dict[str, Any]]:
        """读取 Antigravity 原生守护注册文件 (~/.gemini/antigravity/daemon/hub_*.json)，兼容 2.42.0+ 纯 HTTP 端口与环境变量 CSRF"""
        result: Dict[int, Dict[str, Any]] = {}
        try:
            daemon_dir = Path.home() / ".gemini" / "antigravity" / "daemon"
            if not daemon_dir.exists() or not daemon_dir.is_dir():
                return result
            hub_files = sorted(
                daemon_dir.glob("hub_*.json"),
                key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
                reverse=True,
            )
            for hf in hub_files[:30]:
                try:
                    data = json.loads(hf.read_text(encoding="utf-8", errors="ignore"))
                    if not isinstance(data, dict):
                        continue
                    pid_val = int(data.get("pid") or 0)
                    csrf_val = str(data.get("csrfToken") or "").strip()
                    if pid_val <= 0 or not csrf_val or pid_val in result:
                        continue
                    result[pid_val] = {
                        "pid": pid_val,
                        "csrf": csrf_val,
                        "http_port": int(data.get("httpPort") or 0),
                        "https_port": int(data.get("httpsPort") or 0),
                        "ls_version": str(data.get("lsVersion") or ""),
                    }
                except Exception:
                    continue
        except Exception:
            pass
        return result

    @classmethod
    def get_live_language_server_info(cls) -> Optional[Dict[str, Any]]:
        """获取正在运行的 language_server.exe 的 PID、路径、端口、协议(http/https)与 CSRF Token (兼容 2.x / 2.36+ / 2.42+)"""
        if sys.platform != "win32":
            return None
        try:
            import ssl
            import urllib.request
            import psutil

            daemon_states = cls._read_daemon_hub_states()
            ls_candidates = []
            for p in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
                name = (p.info.get("name") or "").lower()
                if "language_server" in name:
                    pid = p.info["pid"]
                    exe = p.info.get("exe")
                    cmd = p.info.get("cmdline") or []
                    csrf = None
                    preferred_endpoints = []
                    # 1. 旧版 2.x：从命令行参数 --csrf_token 提取
                    for i, arg in enumerate(cmd):
                        if arg == "--csrf_token" and i + 1 < len(cmd):
                            csrf = cmd[i + 1]
                            break
                        elif arg.startswith("--csrf_token="):
                            csrf = arg.split("=", 1)[1]
                            break
                    # 2. 尝试从进程环境变量读取 ANTIGRAVITY_SERVER_CSRF_TOKEN
                    if not csrf:
                        try:
                            env = p.environ()
                            csrf = env.get("ANTIGRAVITY_SERVER_CSRF_TOKEN") or None
                        except Exception:
                            pass
                    # 3. Antigravity 2.36+ / 2.42+ 原生 daemon/hub_*.json 注册表（支持纯 HTTP 端口且免补丁生效）
                    ds = daemon_states.get(int(pid))
                    if ds:
                        if not csrf and ds.get("csrf"):
                            csrf = ds["csrf"]
                        if ds.get("https_port", 0) > 0:
                            preferred_endpoints.append(("https", int(ds["https_port"])))
                        if ds.get("http_port", 0) > 0:
                            preferred_endpoints.append(("http", int(ds["http_port"])))
                    ls_candidates.append({
                        "pid": pid,
                        "exe": exe,
                        "csrf": csrf,
                        "preferred_endpoints": preferred_endpoints,
                    })

            if not ls_candidates:
                return None

            # 4. 结合 Orbit 运行时桥接状态 (.ls_runtime.json) 精准匹配对应 language_server.exe
            rt = cls._read_orbit_ls_runtime_state()
            if rt and rt.get("csrf"):
                rt_pid = rt.get("pid")
                rt_port = int(rt["port"]) if rt.get("port") else None
                rt_scheme = str(rt.get("scheme") or "").strip().lower()
                if rt_pid:
                    ls_candidates.sort(key=lambda c: 0 if int(c["pid"]) == int(rt_pid) else 1)
                for c in ls_candidates:
                    if not c["csrf"]:
                        c["csrf"] = rt.get("csrf")
                    if rt_port and (not rt_pid or int(c["pid"]) == int(rt_pid)):
                        rt_schemes = (rt_scheme,) if rt_scheme in ("http", "https") else ("https", "http")
                        for sc in rt_schemes:
                            ep = (sc, rt_port)
                            if ep not in c["preferred_endpoints"]:
                                c["preferred_endpoints"].append(ep)

            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))

            def _probe_candidate(cand, endpoints_list):
                ls_pid = cand["pid"]
                ls_exe = cand["exe"]
                ls_csrf = cand["csrf"]
                if not ls_csrf:
                    return None
                headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": ls_csrf,
                    "x-codeium-csrf-token": ls_csrf,
                }
                for scheme, port in endpoints_list:
                    req = urllib.request.Request(
                        f"{scheme}://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/GetUserStatus",
                        data=b"{}",
                        headers=headers,
                        method="POST",
                    )
                    try:
                        with opener.open(req, timeout=1.5) as resp:
                            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
                            if isinstance(body, dict) and "userStatus" in body:
                                return {
                                    "pid": ls_pid,
                                    "exe": Path(ls_exe) if ls_exe else None,
                                    "port": port,
                                    "scheme": scheme,
                                    "csrf": ls_csrf,
                                    "user_status": body["userStatus"],
                                }
                    except Exception:
                        continue
                return None

            # 1. 优先直接探测 daemon/hub_*.json 与 .ls_runtime.json 提供的已知端点，免去每 15s 全系统 net_connections 枚举
            probed_by_pid: dict[int, set[tuple[str, int]]] = {}
            for cand in ls_candidates:
                pref = list(cand["preferred_endpoints"])
                if not pref:
                    continue
                probed_by_pid[cand["pid"]] = set(pref)
                hit = _probe_candidate(cand, pref)
                if hit:
                    return hit

            # 2. 仅当首选端点未命中时才懒加载 psutil.net_connections 扫描监听端口
            all_conns = []
            try:
                all_conns = [cn for cn in psutil.net_connections(kind="inet") if cn.status == "LISTEN"]
            except Exception:
                pass

            for cand in ls_candidates:
                ls_pid = cand["pid"]
                seen = probed_by_pid.get(ls_pid, set())
                fallback_eps = []
                for conn in all_conns:
                    if conn.pid == ls_pid:
                        for sc in ("https", "http"):
                            ep = (sc, int(conn.laddr.port))
                            if ep not in seen and ep not in fallback_eps:
                                fallback_eps.append(ep)
                if fallback_eps:
                    hit = _probe_candidate(cand, fallback_eps)
                    if hit:
                        return hit
        except Exception:
            pass
        return None

    @classmethod
    def get_live_active_account_email(cls) -> Optional[str]:
        """实时查询反重力后台服务当前生效的账号邮箱"""
        info = cls.get_live_language_server_info()
        if info and isinstance(info.get("user_status"), dict):
            return info["user_status"].get("email") or None
        return None

    @classmethod
    def _cdp_eval_js(cls, ws_url: str, expression: str, timeout: float = 4.0) -> Any:
        """在指定 CDP WebSocket 目标中执行 JS 表达式 (优先使用 websocket-client，内置原生 socket 兜底)"""
        payload = json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {
                "expression": expression,
                "awaitPromise": True,
                "returnByValue": True,
            },
        })
        deadline = time.time() + max(0.5, float(timeout))
        try:
            import websocket
            ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
            try:
                ws.send(payload)
                while time.time() < deadline:
                    raw_msg = ws.recv()
                    if not raw_msg:
                        break
                    resp = json.loads(raw_msg)
                    if isinstance(resp, dict) and resp.get("id") == 1:
                        return resp.get("result", {}).get("result", {}).get("value")
                return None
            finally:
                ws.close()
        except Exception:
            pass

        # 纯 Python 标准库 socket WebSocket 客户端兜底 (兼容打包环境无 websocket-client，完整支持分片帧与事件过滤)
        try:
            import socket
            import base64
            import struct
            import urllib.parse

            parsed = urllib.parse.urlparse(ws_url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or 80
            path = parsed.path or "/"
            key = base64.b64encode(os.urandom(16)).decode("ascii")

            sock = socket.create_connection((host, port), timeout=timeout)
            try:
                handshake = (
                    f"GET {path} HTTP/1.1\r\n"
                    f"Host: {host}:{port}\r\n"
                    f"Upgrade: websocket\r\n"
                    f"Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    f"Sec-WebSocket-Version: 13\r\n\r\n"
                )
                sock.sendall(handshake.encode("ascii"))
                buf = b""
                while b"\r\n\r\n" not in buf:
                    chunk = sock.recv(4096)
                    if not chunk:
                        return None
                    buf += chunk
                leftover = buf.split(b"\r\n\r\n", 1)[1]

                raw_bytes = payload.encode("utf-8")
                mask_key = os.urandom(4)
                header = bytearray([0x81])
                length = len(raw_bytes)
                if length < 126:
                    header.append(0x80 | length)
                elif length < 65536:
                    header.append(0x80 | 126)
                    header.extend(struct.pack("!H", length))
                else:
                    header.append(0x80 | 127)
                    header.extend(struct.pack("!Q", length))
                header.extend(mask_key)
                masked = bytearray(b ^ mask_key[i % 4] for i, b in enumerate(raw_bytes))
                sock.sendall(header + masked)

                def _recv_exact(n: int) -> bytes:
                    nonlocal leftover
                    out = bytearray()
                    if leftover:
                        take = min(n, len(leftover))
                        out.extend(leftover[:take])
                        leftover = leftover[take:]
                    while len(out) < n:
                        part = sock.recv(min(65536, n - len(out)))
                        if not part:
                            break
                        out.extend(part)
                    return bytes(out)

                while time.time() < deadline:
                    hdr = _recv_exact(2)
                    if len(hdr) < 2:
                        break
                    opcode = hdr[0] & 0x0F
                    masked_bit = hdr[1] & 0x80
                    plen = hdr[1] & 0x7F
                    if plen == 126:
                        ext = _recv_exact(2)
                        if len(ext) < 2:
                            break
                        plen = struct.unpack("!H", ext)[0]
                    elif plen == 127:
                        ext = _recv_exact(8)
                        if len(ext) < 8:
                            break
                        plen = struct.unpack("!Q", ext)[0]
                    mask_bytes = _recv_exact(4) if masked_bit else b""
                    body_bytes = _recv_exact(plen)
                    if masked_bit and len(mask_bytes) == 4:
                        body_bytes = bytes(b ^ mask_bytes[i % 4] for i, b in enumerate(body_bytes))
                    if opcode == 0x8:
                        break
                    if opcode not in (0x1, 0x2):
                        continue
                    try:
                        obj = json.loads(body_bytes.decode("utf-8", errors="ignore"))
                    except Exception:
                        continue
                    if isinstance(obj, dict) and obj.get("id") == 1:
                        return obj.get("result", {}).get("result", {}).get("value")
            finally:
                sock.close()
        except Exception:
            return None

    @classmethod
    def show_desktop_floating_toast(cls, message: str, duration_ms: int = 4200) -> bool:
        """在电脑桌面顶部居中弹出轻量悬浮提醒条（无焦点抢占、自动消失、仅本地提醒不发外部通知）"""
        text = str(message or "").strip()
        if not text:
            return False
        if os.environ.get("ORBIT_DISABLE_DESKTOP_TOAST") == "1" or "unittest" in sys.modules:
            return False

        import threading

        def _show_worker():
            shown_desktop = False
            if sys.platform == "win32":
                try:
                    import ctypes
                    import tkinter as tk

                    root = tk.Tk()
                    root.overrideredirect(True)
                    root.attributes("-topmost", True)
                    root.configure(bg="#18181b")

                    frame = tk.Frame(
                        root,
                        bg="#18181b",
                        highlightbackground="#3f3f46",
                        highlightthickness=1,
                        padx=16,
                        pady=10,
                    )
                    frame.pack(fill="both", expand=True)

                    dot = tk.Canvas(frame, width=8, height=8, bg="#18181b", highlightthickness=0)
                    dot.create_oval(1, 1, 7, 7, fill="#22c55e", outline="")
                    dot.pack(side="left", padx=(0, 9), pady=(1, 0))

                    lbl = tk.Label(
                        frame,
                        text=text,
                        bg="#18181b",
                        fg="#f4f4f5",
                        font=("Microsoft YaHei UI", 10),
                        justify="left",
                        wraplength=460,
                    )
                    lbl.pack(side="left")

                    root.update_idletasks()
                    w = max(240, root.winfo_reqwidth())
                    h = max(38, root.winfo_reqheight())
                    sw = root.winfo_screenwidth()
                    x = max(16, (sw - w) // 2)
                    y = 22
                    root.geometry(f"{w}x{h}+{x}+{y}")

                    try:
                        root.attributes("-alpha", 0.94)
                    except Exception:
                        pass

                    # Win32 无焦点抢占 + 圆角窗口（不出现在任务栏和 Alt+Tab）
                    try:
                        hwnd = root.winfo_id()
                        user32 = ctypes.windll.user32
                        gdi32 = ctypes.windll.gdi32
                        GWL_EXSTYLE = -20
                        WS_EX_TOOLWINDOW = 0x00000080
                        WS_EX_TOPMOST = 0x00000008
                        WS_EX_NOACTIVATE = 0x08000000
                        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE)
                        rgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, 16, 16)
                        user32.SetWindowRgn(hwnd, rgn, True)
                    except Exception:
                        pass

                    for widget in (root, frame, lbl, dot):
                        widget.bind("<Button-1>", lambda _e: root.destroy())
                    root.after(max(1500, int(duration_ms)), root.destroy)
                    shown_desktop = True
                    root.mainloop()
                except Exception:
                    shown_desktop = False

            if not shown_desktop:
                cls.show_in_app_toast_via_cdp(text, duration_ms=duration_ms)

        threading.Thread(target=_show_worker, name="OrbitDesktopToast", daemon=True).start()
        return True

    @classmethod
    def show_in_app_toast_via_cdp(cls, message: str, duration_ms: int = 4200) -> bool:
        """通过 CDP 在 Antigravity 客户端右上角展示非阻塞轻提示（自动消失，无需用户点击确认）"""
        text = str(message or "").strip()
        if not text:
            return False
        try:
            targets = cls._filter_hub_cdp_targets(cls._get_cdp_targets())
            if not targets:
                return False
            msg_json = json.dumps(text, ensure_ascii=False)
            dur = max(1500, int(duration_ms))
            js = f"""
            (() => {{
                const ID = 'orbit-nonblocking-toast-box';
                let box = document.getElementById(ID);
                if (!box) {{
                    box = document.createElement('div');
                    box.id = ID;
                    box.style.cssText = 'position:fixed;top:16px;right:16px;z-index:2147483647;display:flex;flex-direction:column;gap:8px;pointer-events:none;';
                    (document.body || document.documentElement).appendChild(box);
                }}
                const el = document.createElement('div');
                el.textContent = {msg_json};
                el.style.cssText = 'background:rgba(24,24,27,0.92);color:#f4f4f5;border:1px solid rgba(255,255,255,0.12);border-radius:10px;padding:9px 14px;font-size:12.5px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;box-shadow:0 8px 24px rgba(0,0,0,0.22);max-width:380px;word-break:break-word;opacity:0;transform:translateY(-6px);transition:opacity .18s ease,transform .18s ease;';
                box.appendChild(el);
                requestAnimationFrame(() => {{ el.style.opacity = '1'; el.style.transform = 'translateY(0)'; }});
                setTimeout(() => {{
                    el.style.opacity = '0';
                    el.style.transform = 'translateY(-6px)';
                    setTimeout(() => el.remove(), 220);
                }}, {dur});
                return true;
            }})()
            """
            res = cls._cdp_eval_js(targets[0]["webSocketDebuggerUrl"], js, timeout=2.0)
            return bool(res)
        except Exception:
            return False

    @classmethod
    def pause_renderer_auth_focus_probe_via_cdp(cls, pause_ms: int = 10000) -> int:
        """
        在写入新凭据前的瞬间，通过 CDP 临时延后 Antigravity 2.42+ 渲染进程 AuthManager.lastFocusProbeMs，
        彻底封闭「凭据已写入 ~ sessionGeneration 同步完成」之间的窗口聚焦误触发 reloadWindow() 竞态窗口（自动过期、零副作用）。
        """
        if "unittest" in sys.modules:
            return 0
        try:
            targets = cls._filter_hub_cdp_targets(cls._get_cdp_targets())
            if not targets:
                return 0
            ms = max(2000, min(30000, int(pause_ms)))
            js_pause = f"""
            (() => {{
                let rootFiber = null;
                for (const el of [document.getElementById('root'), document.getElementById('app'), document.body, ...(document.body ? document.body.children : [])]) {{
                    if (!el) continue;
                    const k = Object.keys(el).find(k => k.startsWith('__reactContainer$') || k.startsWith('__reactFiber$'));
                    if (k && el[k]) {{
                        rootFiber = el[k];
                        while (rootFiber.return) rootFiber = rootFiber.return;
                        break;
                    }}
                }}
                if (!rootFiber) return 0;
                const visited = new Set();
                let count = 0;
                const untilMs = Date.now() + {ms};
                function inspectObj(obj, depth = 0) {{
                    if (!obj || typeof obj !== 'object' || depth > 6 || visited.has(obj)) return;
                    visited.add(obj);
                    if ('sessionGeneration' in obj && (obj._lsClient || typeof obj.reloadWindow === 'function')) {{
                        try {{ obj.lastFocusProbeMs = untilMs; count++; }} catch (e) {{}}
                        return;
                    }}
                    for (const k of Object.keys(obj)) {{
                        if (k.startsWith('_') && k !== '_context' && k !== '_currentValue' && k !== '_currentValue2') continue;
                        try {{ inspectObj(obj[k], depth + 1); }} catch (e) {{}}
                    }}
                }}
                const queue = [rootFiber];
                const seenFibers = new Set();
                while (queue.length > 0) {{
                    const f = queue.shift();
                    if (!f || seenFibers.has(f)) continue;
                    seenFibers.add(f);
                    if (f.memoizedProps) inspectObj(f.memoizedProps, 0);
                    if (f.type && f.type._context) inspectObj(f.type._context, 0);
                    let msState = f.memoizedState;
                    while (msState) {{
                        inspectObj(msState.memoizedState, 0);
                        msState = msState.next;
                    }}
                    if (f.child) queue.push(f.child);
                    if (f.sibling) queue.push(f.sibling);
                }}
                return count;
            }})()
            """
            paused_total = 0
            for t in targets:
                res = cls._cdp_eval_js(t["webSocketDebuggerUrl"], js_pause, timeout=1.5)
                if isinstance(res, int):
                    paused_total += res
            return paused_total
        except Exception:
            return 0

    @classmethod
    def sync_renderer_user_status_via_cdp(cls) -> Optional[str]:
        """
        通过 CDP 实时通知 Antigravity 渲染进程刷新 PollingUserStatusProvider 与顶栏额度胶囊，
        使界面设置页与状态栏无需刷新网页即可秒级显示新切换的账号。
        """
        try:
            import urllib.request
            port_candidates = []
            appdata = os.environ.get("APPDATA")
            if appdata:
                port_candidates.append(Path(appdata) / "Antigravity" / "DevToolsActivePort")
            port_candidates.append(Path.home() / "AppData" / "Roaming" / "Antigravity" / "DevToolsActivePort")

            cdp_port = None
            for pf in port_candidates:
                if pf.exists():
                    lines = pf.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if lines and lines[0].strip().isdigit():
                        cdp_port = int(lines[0].strip())
                        break
            if not cdp_port:
                return None

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{cdp_port}/json", timeout=2.0) as resp:
                targets = json.loads(resp.read().decode("utf-8", errors="ignore"))

            js_sync = r"""
            (async () => {
                let updatedEmail = null;
                try {
                    if (typeof window.__agRefreshQuota === 'function') {
                        window.__agRefreshQuota();
                    }
                } catch (e) {}

                let rootFiber = null;
                for (const el of [document.getElementById('root'), document.getElementById('app'), document.body, ...(document.body ? document.body.children : [])]) {
                    if (!el) continue;
                    const k = Object.keys(el).find(k => k.startsWith('__reactContainer$') || k.startsWith('__reactFiber$'));
                    if (k && el[k]) {
                        rootFiber = el[k];
                        while (rootFiber.return) rootFiber = rootFiber.return;
                        break;
                    }
                }
                if (!rootFiber) return null;

                const visited = new Set();
                const foundProviders = [];
                const foundAuthManagers = [];
                function inspectObj(obj, depth = 0) {
                    if (!obj || typeof obj !== 'object' || depth > 6 || visited.has(obj)) return;
                    visited.add(obj);
                    if (obj.lsClient && obj.provider && typeof obj.provider.setState === 'function' && typeof obj.lsClient.getUserStatus === 'function') {
                        foundProviders.push(obj);
                        return;
                    }
                    if ('sessionGeneration' in obj && (obj._lsClient || typeof obj.reloadWindow === 'function')) {
                        foundAuthManagers.push(obj);
                        return;
                    }
                    for (const k of Object.keys(obj)) {
                        if (k.startsWith('_') && k !== '_context' && k !== '_currentValue' && k !== '_currentValue2') continue;
                        try { inspectObj(obj[k], depth + 1); } catch (e) {}
                    }
                }

                const queue = [rootFiber];
                const seenFibers = new Set();
                while (queue.length > 0) {
                    const f = queue.shift();
                    if (!f || seenFibers.has(f)) continue;
                    seenFibers.add(f);
                    if (f.memoizedProps) inspectObj(f.memoizedProps, 0);
                    if (f.type && f.type._context) inspectObj(f.type._context, 0);
                    let ms = f.memoizedState;
                    while (ms) {
                        inspectObj(ms.memoizedState, 0);
                        ms = ms.next;
                    }
                    if (f.child) queue.push(f.child);
                    if (f.sibling) queue.push(f.sibling);
                }

                for (const p of foundProviders) {
                    try {
                        const resp = await p.lsClient.getUserStatus({});
                        if (resp && resp.userStatus) {
                            p.provider.setState(resp.userStatus);
                            updatedEmail = resp.userStatus.email || updatedEmail;
                        }
                    } catch (e) {}
                }

                // 兼容 Antigravity 2.42.0+：原地同步前端 AuthManager.sessionGeneration 并刷新最后探测时间，防止窗口切回前台时触发 handleWindowFocusOrVisibility -> reloadWindow() 整页重载！
                for (const am of foundAuthManagers) {
                    try {
                        if (am._lsClient && typeof am._lsClient.hasAuthToken === 'function') {
                            const authResp = await am._lsClient.hasAuthToken({});
                            if (authResp && authResp.sessionGeneration != null) {
                                const rawGen = authResp.sessionGeneration;
                                am.sessionGeneration = (typeof am.sessionGeneration === 'bigint') ? BigInt(rawGen) : rawGen;
                            }
                            try { am.lastFocusProbeMs = Date.now(); } catch (_) {}
                        }
                        if (!updatedEmail && am._lsClient && typeof am._lsClient.getUserStatus === 'function') {
                            const stResp = await am._lsClient.getUserStatus({});
                            if (stResp && stResp.userStatus && stResp.userStatus.email) {
                                updatedEmail = stResp.userStatus.email;
                            }
                        }
                    } catch (e) {}
                }

                // 切号同步后立即刷新右上角概览双环配额，避免等待 10s 轮询周期
                try {
                    if (typeof window.__orbitRefreshOverview === 'function') {
                        window.__orbitRefreshOverview();
                    }
                } catch (e) {}

                // 切号后 10 秒内自动静默处理反重力客户端可能弹出的引导/账号变更确认弹窗及右下角推广卡片，避免打断任务（严禁自动点击 reload/重新加载 按钮）
                try {
                    if (typeof window.__orbitDismissPopups === 'function') {
                        window.__orbitDismissPopups();
                    }
                    const ACC_DIALOG_RE = /(?:One last thing before getting started|Telemetry is turned off for your account|Optimized for you[\s\S]{0,600}You are in control|account|different\s+account|signed?\s*(?:in|out)|session|switched|开始前的最后一步|账号|账户|登录|会话|切换|继续使用)/i;
                    const PROMO_RE = /(?:\bnow available\b!?|现已可用|现已推出|全新上线|Introducing\s+Gemini)/i;
                    const ACTION_BTN_RE = /^(?:continue(?:\s+with\s+different\s+account)?|confirm|ok|got\s+it|switch|yes|accept|dismiss|继续|继续使用|使用其他账号继续|确认|确定|知道了|切换|好的)$/i;
                    const DISMISS_RE = /^(?:忽略|关闭|跳过|以后再说|不再提示|dismiss|ignore|close|skip|not now|maybe later)$/i;
                    const tryAutoDismissSwitchDialog = () => {
                        if (typeof window.__orbitDismissPopups === 'function' && window.__orbitDismissPopups()) {
                            return true;
                        }
                        const pool = new Set(document.querySelectorAll('[role="dialog"], [role="alertdialog"], .modal, [data-radix-dialog-content], [aria-modal="true"], div[class*="fixed"]'));
                        if (document.body) {
                            document.body.querySelectorAll('div, section, aside').forEach(d => {
                                if (window.getComputedStyle(d).position === 'fixed') pool.add(d);
                            });
                        }
                        for (const dlg of pool) {
                            if (!dlg || dlg.id === 'orbit-nonblocking-toast-box' || dlg.querySelector('#orbit-embedded-iframe') || (dlg.textContent || '').includes('Antigravity Orbit')) continue;
                            const txt = (dlg.innerText || dlg.textContent || '').trim();
                            if (!txt || /(?:permanently\s+delete|永久删除|不可撤销|cannot\s+be\s+undone|terminal\s+command)/i.test(txt)) continue;
                            if (txt.length <= 4500 && ACC_DIALOG_RE.test(txt)) {
                                const btns = Array.from(dlg.querySelectorAll('button, [role="button"]')).filter(b => !b.disabled);
                                const hit = btns.find(b => ACTION_BTN_RE.test((b.innerText || b.textContent || '').trim()));
                                if (hit) {
                                    hit.click();
                                    return true;
                                }
                            } else if (txt.length <= 450 && PROMO_RE.test(txt)) {
                                const btns = Array.from(dlg.querySelectorAll('button, [role="button"], a')).filter(b => !b.disabled);
                                const hit = btns.find(b => DISMISS_RE.test((b.innerText || b.textContent || '').trim()));
                                if (hit) {
                                    hit.click();
                                    return true;
                                }
                            }
                        }
                        return false;
                    };
                    if (!tryAutoDismissSwitchDialog()) {
                        let attempts = 0;
                        const guardTimer = setInterval(() => {
                            attempts++;
                            if (tryAutoDismissSwitchDialog() || attempts >= 33) {
                                clearInterval(guardTimer);
                            }
                        }, 300);
                    }
                } catch (e) {}

                return updatedEmail;
            })()
            """
            synced_email = None
            for t in cls._filter_hub_cdp_targets(targets):
                res = cls._cdp_eval_js(t["webSocketDebuggerUrl"], js_sync, timeout=4.0)
                if res:
                    synced_email = res
            return synced_email
        except Exception:
            return None

    @classmethod
    def _get_known_active_ls_ports(cls) -> set:
        """快速获取当前活跃 language_server 监听端口集合（用于 CDP 目标精准匹配，避免命中内置浏览器 localhost 页面）"""
        ports = set()
        try:
            rt = cls._read_orbit_ls_runtime_state()
            if rt and rt.get("port"):
                ports.add(int(rt["port"]))
        except Exception:
            pass
        try:
            import psutil
            alive_ls_pids = {
                int(p.info["pid"])
                for p in psutil.process_iter(["pid", "name"])
                if "language_server" in (p.info.get("name") or "").lower()
            }
            if alive_ls_pids:
                for pid_val, info in cls._read_daemon_hub_states().items():
                    if pid_val in alive_ls_pids:
                        if int(info.get("http_port") or 0) > 0:
                            ports.add(int(info["http_port"]))
                        if int(info.get("https_port") or 0) > 0:
                            ports.add(int(info["https_port"]))
        except Exception:
            pass
        return ports

    @classmethod
    def _filter_hub_cdp_targets(cls, targets: list) -> list:
        """从 CDP 目标中筛出真正的 Antigravity Hub 页面，排除 2.42+ curtainView/catcherView (data:)、Orbit iframe 及内置浏览器标签页"""
        if not isinstance(targets, list):
            return []
        ls_ports = cls._get_known_active_ls_ports()
        hub_exact = []
        hub_loopback = []
        hub_secondary = []
        for t in targets:
            if not isinstance(t, dict):
                continue
            if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
                continue
            url = str(t.get("url") or "").strip()
            ul = url.lower()
            if (
                not ul
                or ul.startswith("data:")
                or ul.startswith("about:")
                or ul.startswith("devtools://")
                or ul.startswith("chrome-extension://")
                or "127.0.0.1:49222" in ul
            ):
                continue
            is_exact_ls = False
            if ls_ports:
                for lp in ls_ports:
                    if ul.startswith(f"http://127.0.0.1:{lp}/") or ul.startswith(f"https://127.0.0.1:{lp}/") or ul in (f"http://127.0.0.1:{lp}", f"https://127.0.0.1:{lp}"):
                        is_exact_ls = True
                        break
            if is_exact_ls:
                hub_exact.append(t)
            elif ul.startswith("http://127.0.0.1:") or ul.startswith("https://127.0.0.1:"):
                # 优先将路径为 /c/ 或标题含 Antigravity 的回环页排在前列，避免误命中内置浏览器开的 localhost:5173 等开发页
                title_l = str(t.get("title") or "").lower()
                if "/c/" in ul or "antigravity" in title_l:
                    hub_loopback.insert(0, t)
                else:
                    hub_loopback.append(t)
            elif ul.startswith("http://localhost:") or ul.startswith("https://localhost:"):
                title_l = str(t.get("title") or "").lower()
                if "/c/" in ul or "antigravity" in title_l:
                    hub_loopback.append(t)
                else:
                    hub_secondary.append(t)
            else:
                hub_secondary.append(t)
        if hub_exact:
            return hub_exact
        if hub_loopback:
            return hub_loopback
        return hub_secondary

    @classmethod
    def _get_cdp_targets(cls) -> list:
        """读取 DevToolsActivePort 并获取当前存活的 CDP 目标列表"""
        try:
            import urllib.request
            port_candidates = []
            appdata = os.environ.get("APPDATA")
            if appdata:
                port_candidates.append(Path(appdata) / "Antigravity" / "DevToolsActivePort")
            port_candidates.append(Path.home() / "AppData" / "Roaming" / "Antigravity" / "DevToolsActivePort")

            cdp_port = None
            for pf in port_candidates:
                if pf.exists():
                    lines = pf.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if lines and lines[0].strip().isdigit():
                        cdp_port = int(lines[0].strip())
                        break
            if not cdp_port:
                return []

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{cdp_port}/json", timeout=1.5) as resp:
                targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
                return targets if isinstance(targets, list) else []
        except Exception:
            return []

    @classmethod
    def is_cdp_alive(cls) -> bool:
        """检测当前运行中的 Antigravity 是否存在活跃的 CDP 渲染窗口连接"""
        return bool(cls._filter_hub_cdp_targets(cls._get_cdp_targets()))

    @classmethod
    def sync_electron_session_proxy_via_cdp(cls) -> bool:
        """
        通过 CDP 实时通知运行中的 Antigravity Electron 进程调用 session.defaultSession.setProxy 立即生效代理，
        实现秒级零重启代理热生效。
        """
        try:
            targets = cls._filter_hub_cdp_targets(cls._get_cdp_targets())
            if not targets:
                return False

            js_proxy = """
            (() => {
                if (typeof globalThis.__applyOrbitDynamicProxy === 'function') {
                    globalThis.__applyOrbitDynamicProxy();
                    return true;
                }
                return false;
            })()
            """
            for t in targets:
                cls._cdp_eval_js(t["webSocketDebuggerUrl"], js_proxy, timeout=3.0)
            return True
        except Exception:
            return False

    @classmethod
    def hot_inject_runtime_via_cdp(cls, cfg: Optional[Dict[str, Any]] = None, targets: Optional[list] = None) -> bool:
        """
        【核心能力】免重启、零断连 CDP 实时热注入汉化与界面优化引擎：
        当反重力自动更新导致 preload.js 补丁被重置，或用户在 Orbit 中修改了界面/汉化/额度胶囊开关时，
        直接通过 CDP 向当前运行中的渲染进程注入最新编译的 runtime.js，立刻恢复汉化、极简侧栏、左上角设置与额度胶囊！
        """
        try:
            targets = list(targets) if targets is not None else cls._filter_hub_cdp_targets(cls._get_cdp_targets())
            if not targets:
                return False

            if cfg is None:
                from core.config import load_config
                cfg = load_config()
            custom = cfg.get("customization", {})
            lang = custom.get("language", "zh-CN")
            is_tw = (lang == "zh-TW")
            is_en = (lang == "en")

            from core.config import find_active_config_file
            active_cfg = find_active_config_file()
            cfg_path_js = json.dumps(str(active_cfg).replace("\\", "/"))

            node_script = (
                f"const {{ LocalizationEngine }} = require('./localization/core/engine');"
                f"const engine = new LocalizationEngine();"
                f"const script = engine.generateRuntimeScript({str(is_tw).lower()}, null, {str(is_en).lower()}, {cfg_path_js});"
                f"process.stdout.write(script);"
            )
            res = cls._run_subp(["node", "-e", node_script], cwd=str(RESOURCE_DIR), capture_output=True, timeout=8)
            runtime_js = res.stdout if res.returncode == 0 else ""
            if not runtime_js or len(runtime_js) < 100:
                return False

            injected = False
            for t in targets:
                cls._cdp_eval_js(t["webSocketDebuggerUrl"], runtime_js, timeout=6.0)
                injected = True
            return injected
        except Exception:
            return False

    ORBIT_RUNTIME_VERSION = "3.8.4"

    _auto_heal_lock = threading.Lock()

    @classmethod
    def _get_auto_heal_lock(cls):
        return cls._auto_heal_lock

    @classmethod
    def auto_heal_if_updated(cls, cfg: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
        """
        自动检测反重力客户端是否因自动更新覆盖了 app.asar 或丢失了运行时补丁，
        若是则在不杀进程、不中断任务的前提下静默重打 app.asar 补丁并通过 CDP 实时热恢复所有配置！
        """
        lock = cls._get_auto_heal_lock()
        if not lock.acquire(blocking=False):
            return False, "自愈任务已在执行中"
        try:
            if cfg is None:
                from core.config import load_config
                cfg = load_config()
            custom = cfg.get("customization", {})
            lang = custom.get("language", "zh-CN")
            is_tw = (lang == "zh-TW")
            is_en = (lang == "en")

            # 清理后台待安装更新目录 (防止预下载安装包在下次启动时覆盖)
            if custom.get("disable_auto_update", True) is not False:
                try:
                    local_appdata = os.environ.get("LOCALAPPDATA")
                    if local_appdata:
                        pending_dir = Path(local_appdata) / "antigravity-updater" / "pending"
                        if pending_dir.exists():
                            shutil.rmtree(pending_dir, ignore_errors=True)
                except Exception:
                    pass

            st = cls.get_status(fast=True)
            if not st.get("installed"):
                return False, "未检测到 Antigravity 安装目录"

            res_dir = Path(st["resources_dir"])
            staged_asar = res_dir / "app.asar.new"
            meta_file = res_dir / ".localization_info.json"
            installed_rt_ver = ""
            staged_rt_ver = ""
            if meta_file.exists():
                try:
                    meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
                    installed_rt_ver = str(meta_obj.get("runtime_version") or "")
                    staged_rt_ver = str(meta_obj.get("staged_runtime_version") or "")
                except Exception:
                    pass

            # 若已有暂存补丁包且当前反重力未运行，毫秒级原子替换生效
            if staged_asar.exists() and not cls.is_running():
                c_ok, _ = cls.commit_staged_asar(st.get("install_dir"))
                if c_ok:
                    return True, "已自动应用暂存的最新客户端补丁"

            repatched_asar = False
            needs_rebuild = (not st.get("asar_patched")) or (not st.get("is_localized")) or (installed_rt_ver != cls.ORBIT_RUNTIME_VERSION)
            if needs_rebuild:
                if not cls.is_running():
                    ok, _ = cls.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False)
                    repatched_asar = ok
                elif (not staged_asar.exists()) or ((staged_rt_ver or installed_rt_ver) != cls.ORBIT_RUNTIME_VERSION):
                    # 反重力运行中时只后台打包暂存，不打断当前任务；区分 staged_runtime_version 避免误判与重复打包
                    cls.install(tw=is_tw, en=is_en, no_kill=True, stream_output=False, stage_only=True)

            # 若反重力正在运行，逐窗口探测 Hub 渲染进程是否已挂载最新 Orbit Runtime（二次确认防瞬时繁忙误触发），仅对缺失窗口精准热注入
            if cls.is_running():
                targets = cls._filter_hub_cdp_targets(cls._get_cdp_targets())
                stale_targets = []
                if repatched_asar:
                    stale_targets = list(targets)
                else:
                    probe_expr = (
                        f"(() => {{ if (!window.__orbitRuntimeActive || !window.__orbitRuntimeVersion) return false; "
                        f"const a = String(window.__orbitRuntimeVersion).split('.').map(Number); "
                        f"const b = '{cls.ORBIT_RUNTIME_VERSION}'.split('.').map(Number); "
                        f"for (let i = 0; i < Math.max(a.length, b.length); i++) {{ "
                        f"const d = (a[i] || 0) - (b[i] || 0); if (d !== 0) return d > 0; }} return true; }})()"
                    )
                    for t in targets:
                        ws_url = t.get("webSocketDebuggerUrl")
                        if not ws_url:
                            continue
                        probe_res = cls._cdp_eval_js(ws_url, probe_expr, timeout=2.5)
                        if probe_res is True:
                            continue
                        # 瞬时繁忙返回 None 时短延迟复测一次，避免误判触发重复热注入
                        if probe_res is None:
                            time.sleep(0.25)
                            probe_res = cls._cdp_eval_js(ws_url, probe_expr, timeout=2.5)
                            if probe_res is True or probe_res is None:
                                continue
                        stale_targets.append(t)
                if stale_targets:
                    cls.hot_inject_runtime_via_cdp(cfg, targets=stale_targets)
                    cls.sync_electron_session_proxy_via_cdp()
                    return True, "已通过零中断热修复恢复反重力汉化、弹窗清理、代理与界面优化配置"

            if repatched_asar:
                return True, "已自动更新反重力客户端补丁 (app.asar)"
            return False, "当前补丁状态正常"
        except Exception as e:
            return False, f"自动自愈异常: {e}"
        finally:
            lock.release()

    @classmethod
    def execute_native_zero_cancel_switch(
        cls,
        write_cred_fn,
        expected_email: Optional[str] = None,
    ) -> Tuple[str, bool, str]:
        """
        【Antigravity 2.42.0+ 真·全场景零中断热切号核心】
        在写入系统凭据与调用原生 GetAuthStatus/HasAuthToken 同步的极短窗口内（通常 < 1s），
        临时将 language_server.exe 内存中 (*Server).onAuthSessionReplacedWithScope 对
        (*Server).cancelAuthSessionWork 的唯一 5 字节 CALL 指令置为 NOP，同步确认新账号后在 finally 中毫秒级还原原字节：
        - 正在流式输出的会话继续无缝完成，下一轮自动切到新账号 Token；
        - 同一进程内并发运行的其他会话 100% 不受任何影响；
        - 配合切号前 pause_renderer_auth_focus_probe_via_cdp 与切号后 sessionGeneration 原地同步，杜绝任何页面重载。
        返回: (status, ok, msg)，其中 status ∈ {"applied", "write_failed", "unavailable"}
        """
        if sys.platform != "win32":
            return "unavailable", False, "仅 Windows 支持内存零取消拦截"

        lock = cls._get_reload_lock()
        with lock:
            try:
                import ctypes
                from ctypes import wintypes
                import ssl
                import urllib.request

                ls_info = cls.get_live_language_server_info()
                if not ls_info:
                    return "unavailable", False, "未探测到运行中的 language_server.exe 实例"

                ls_pid = ls_info["pid"]
                ls_port = ls_info["port"]
                ls_scheme = str(ls_info.get("scheme") or "https").strip().lower()
                if ls_scheme not in ("http", "https"):
                    ls_scheme = "https"
                ls_csrf = ls_info["csrf"]
                ls_exe = ls_info.get("exe")
                if not ls_exe or not ls_exe.exists():
                    target_dir = cls._fallback_detect_dir()
                    if target_dir:
                        ls_exe = Path(target_dir) / "resources" / "bin" / "language_server.exe"
                if not ls_exe or not ls_exe.exists():
                    return "unavailable", False, "未找到 language_server.exe 二进制文件"

                patch_spec = cls._resolve_ls_hotreload_patches(ls_exe)
                if not patch_spec or patch_spec.get("mode") != "native_sync":
                    return "unavailable", False, "当前版本非 2.42+ native_sync 架构"
                bypass_patches = patch_spec.get("cancel_bypass_patches") or []
                if not bypass_patches:
                    return "unavailable", False, "未定位到 cancelAuthSessionWork 调用偏移"

                PROCESS_VM_OPERATION = 0x0008
                PROCESS_VM_READ = 0x0010
                PROCESS_VM_WRITE = 0x0020
                PROCESS_QUERY_INFORMATION = 0x0400
                PAGE_EXECUTE_READWRITE = 0x40

                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                psapi = ctypes.WinDLL("psapi", use_last_error=True)

                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
                k32.ReadProcessMemory.restype = wintypes.BOOL
                k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
                k32.WriteProcessMemory.restype = wintypes.BOOL
                k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
                k32.VirtualProtectEx.restype = wintypes.BOOL
                k32.FlushInstructionCache.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
                k32.FlushInstructionCache.restype = wintypes.BOOL
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                psapi.EnumProcessModulesEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
                psapi.EnumProcessModulesEx.restype = wintypes.BOOL

                h_proc = k32.OpenProcess(
                    PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION,
                    False,
                    ls_pid,
                )
                if not h_proc:
                    return "unavailable", False, f"打开 language_server.exe 进程失败 (错误码: {ctypes.get_last_error()})"

                ls_headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": ls_csrf,
                    "x-codeium-csrf-token": ls_csrf,
                }
                ls_schemes = ("http", "https") if ls_scheme == "http" else ("https", "http")

                def _call_local_ls(opener_obj, rpc_name: str, req_timeout: float = 5.0) -> Optional[bytes]:
                    for sc in ls_schemes:
                        req_obj = urllib.request.Request(
                            f"{sc}://127.0.0.1:{ls_port}/exa.language_server_pb.LanguageServerService/{rpc_name}",
                            data=b"{}",
                            headers=ls_headers,
                            method="POST",
                        )
                        try:
                            with opener_obj.open(req_obj, timeout=req_timeout) as r_obj:
                                return r_obj.read()
                        except Exception:
                            continue
                    return None

                active_email = ""
                try:
                    h_mods = (wintypes.HMODULE * 1024)()
                    cb_needed = wintypes.DWORD()
                    if not psapi.EnumProcessModulesEx(h_proc, h_mods, ctypes.sizeof(h_mods), ctypes.byref(cb_needed), 0x03):
                        return "unavailable", False, "枚举进程模块基址失败"

                    base_addr = h_mods[0]
                    delta = base_addr + patch_spec["text_rva"]
                    runtime_patches = [
                        (delta + va_off, orig_b, patch_b)
                        for va_off, orig_b, patch_b in bypass_patches
                    ]

                    # 严格校验原始 5 字节 CALL 指令，确保 100% 精确命中
                    for addr, orig_b, _ in runtime_patches:
                        buf = ctypes.create_string_buffer(len(orig_b))
                        n_read = ctypes.c_size_t()
                        if not k32.ReadProcessMemory(h_proc, ctypes.c_void_p(addr), buf, len(orig_b), ctypes.byref(n_read)):
                            return "unavailable", False, f"读取内存校验失败 @ 0x{addr:x}"
                        if buf.raw != orig_b:
                            return "unavailable", False, f"内存指令特征不匹配 @ 0x{addr:x}"

                    # 1. 临时延后渲染进程 AuthManager 焦点探测，封闭切号期间窗口聚焦触发 reloadWindow() 的竞态
                    cls.pause_renderer_auth_focus_probe_via_cdp(pause_ms=12000)

                    # 2. 临时将 CALL cancelAuthSessionWork 置为 5 字节 NOP
                    old_prots = []
                    for addr, _, patch_b in runtime_patches:
                        old_prot = wintypes.DWORD()
                        if not k32.VirtualProtectEx(h_proc, ctypes.c_void_p(addr), len(patch_b), PAGE_EXECUTE_READWRITE, ctypes.byref(old_prot)):
                            return "unavailable", False, f"修改内存页属性失败 @ 0x{addr:x}"
                        old_prots.append((addr, len(patch_b), old_prot))
                        n_written = ctypes.c_size_t()
                        if not k32.WriteProcessMemory(h_proc, ctypes.c_void_p(addr), patch_b, len(patch_b), ctypes.byref(n_written)):
                            return "unavailable", False, f"写入临时 NOP 失败 @ 0x{addr:x}"
                        k32.FlushInstructionCache(h_proc, ctypes.c_void_p(addr), len(patch_b))

                    try:
                        # 3. 写入 Windows 系统凭据管理器
                        w_ok, w_msg = write_cred_fn()
                        if not w_ok:
                            return "write_failed", False, w_msg

                        # 4. 触发原生 syncWithStoredToken 同步新凭据（此时 cancelAuthSessionWork 已被跳过，所有活跃任务零中断！）
                        ctx_n = ssl.create_default_context()
                        ctx_n.check_hostname = False
                        ctx_n.verify_mode = ssl.CERT_NONE
                        opener_n = urllib.request.build_opener(
                            urllib.request.ProxyHandler({}),
                            urllib.request.HTTPSHandler(context=ctx_n),
                        )
                        for rpc_name in ("GetAuthStatus", "HasAuthToken"):
                            _call_local_ls(opener_n, rpc_name, req_timeout=5.0)
                        for _ in range(16):
                            raw_st = _call_local_ls(opener_n, "GetUserStatus", req_timeout=2.0)
                            if raw_st:
                                try:
                                    st_body = json.loads(raw_st.decode("utf-8", errors="ignore"))
                                    active_email = st_body.get("userStatus", {}).get("email", "")
                                    if not expected_email or (active_email and active_email.lower() == expected_email.lower()):
                                        break
                                except Exception:
                                    pass
                            time.sleep(0.25)
                        _call_local_ls(opener_n, "HasAuthToken", req_timeout=3.0)
                    finally:
                        # 5. 无论成败立即还原原始 5 字节 CALL 指令与内存页属性，保持进程内存 100% 纯净
                        for (addr, orig_b, _), (_, sz, old_prot) in zip(runtime_patches, old_prots):
                            n_written = ctypes.c_size_t()
                            k32.WriteProcessMemory(h_proc, ctypes.c_void_p(addr), orig_b, len(orig_b), ctypes.byref(n_written))
                            k32.FlushInstructionCache(h_proc, ctypes.c_void_p(addr), len(orig_b))
                            dummy = wintypes.DWORD()
                            k32.VirtualProtectEx(h_proc, ctypes.c_void_p(addr), sz, old_prot.value, ctypes.byref(dummy))
                finally:
                    k32.CloseHandle(h_proc)

                # 6. 原地同步前端 AuthManager.sessionGeneration 并刷新右上角概览双环
                cls.sync_renderer_user_status_via_cdp()
                if "unittest" not in sys.modules:
                    def _delayed_gen_sync():
                        try:
                            time.sleep(2.5)
                            cls.sync_renderer_user_status_via_cdp()
                        except Exception:
                            pass
                    threading.Thread(target=_delayed_gen_sync, name="OrbitDelayedGenSync", daemon=True).start()

                return "applied", True, f"已通过真·零中断内存拦截热切换实时生效 (当前生效: {active_email or expected_email or '新账号'})"
            except Exception as e:
                return "unavailable", False, f"真·零中断热切换异常: {e}"

    @classmethod
    def reload_language_server_in_memory(cls, expected_email: Optional[str] = None) -> Tuple[bool, str]:
        """
        【核心突破】内存级零中断热重载反重力账号 (Zero-Kill In-Memory Hot-Switch)：
        不终止 language_server.exe、不刷新客户端窗口、不打断正在执行的长/短任务流，
        直接在进程内存中驱动 AuthClient.tryRestoreToken + CodeAssistClient.ResetCaches 重新加载系统凭据，
        并通过 CDP 同步更新前端 UI 状态。
        """
        if sys.platform != "win32":
            return False, "仅 Windows 支持内存级热重载"

        lock = cls._get_reload_lock()
        with lock:
            try:
                import ctypes
                from ctypes import wintypes
                import ssl
                import urllib.request

                ls_info = cls.get_live_language_server_info()
                if not ls_info:
                    return False, "未探测到运行中的 language_server.exe 实例"

                ls_pid = ls_info["pid"]
                ls_port = ls_info["port"]
                ls_scheme = str(ls_info.get("scheme") or "https").strip().lower()
                if ls_scheme not in ("http", "https"):
                    ls_scheme = "https"
                ls_csrf = ls_info["csrf"]
                ls_exe = ls_info.get("exe")
                if not ls_exe or not ls_exe.exists():
                    target_dir = cls._fallback_detect_dir()
                    if target_dir:
                        ls_exe = Path(target_dir) / "resources" / "bin" / "language_server.exe"
                if not ls_exe or not ls_exe.exists():
                    return False, "未找到 language_server.exe 二进制文件"

                patch_spec = cls._resolve_ls_hotreload_patches(ls_exe)
                if not patch_spec:
                    return False, "未能解析 language_server.exe 符号表偏移"

                ls_headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": ls_csrf,
                    "x-codeium-csrf-token": ls_csrf,
                }
                ls_schemes = ("http", "https") if ls_scheme == "http" else ("https", "http")

                def _call_local_ls(opener_obj, rpc_name: str, req_timeout: float = 5.0) -> Optional[bytes]:
                    for sc in ls_schemes:
                        req_obj = urllib.request.Request(
                            f"{sc}://127.0.0.1:{ls_port}/exa.language_server_pb.LanguageServerService/{rpc_name}",
                            data=b"{}",
                            headers=ls_headers,
                            method="POST",
                        )
                        try:
                            with opener_obj.open(req_obj, timeout=req_timeout) as r_obj:
                                return r_obj.read()
                        except Exception:
                            continue
                    return None

                # Antigravity 2.38.0+ / 2.42.0+ 内置 (*AuthClient).syncWithStoredToken：直接调用原生 RPC 同步凭据，零内存写入、零杀软误报
                if patch_spec.get("mode") == "native_sync":
                    ctx_n = ssl.create_default_context()
                    ctx_n.check_hostname = False
                    ctx_n.verify_mode = ssl.CERT_NONE
                    opener_n = urllib.request.build_opener(
                        urllib.request.ProxyHandler({}),
                        urllib.request.HTTPSHandler(context=ctx_n),
                    )
                    for rpc_name in ("GetAuthStatus", "HasAuthToken"):
                        _call_local_ls(opener_n, rpc_name, req_timeout=5.0)
                    # 首轮立即同步一次 sessionGeneration，防止等待 GetUserStatus 期间窗口切回前台触发重载
                    cls.sync_renderer_user_status_via_cdp()
                    active_email = ""
                    for _ in range(12):
                        raw_st = _call_local_ls(opener_n, "GetUserStatus", req_timeout=2.0)
                        if raw_st:
                            try:
                                st_body = json.loads(raw_st.decode("utf-8", errors="ignore"))
                                active_email = st_body.get("userStatus", {}).get("email", "")
                                if not expected_email or (active_email and active_email.lower() == expected_email.lower()):
                                    break
                            except Exception:
                                pass
                        import time
                        time.sleep(0.25)
                    _call_local_ls(opener_n, "HasAuthToken", req_timeout=3.0)
                    cls.sync_renderer_user_status_via_cdp()
                    if "unittest" not in sys.modules:
                        def _delayed_gen_sync():
                            try:
                                time.sleep(2.5)
                                cls.sync_renderer_user_status_via_cdp()
                            except Exception:
                                pass
                        threading.Thread(target=_delayed_gen_sync, name="OrbitDelayedGenSync", daemon=True).start()
                    return True, f"已通过原生凭据同步实时生效 (当前生效: {active_email or expected_email or '新账号'})"

                PROCESS_VM_OPERATION = 0x0008
                PROCESS_VM_READ = 0x0010
                PROCESS_VM_WRITE = 0x0020
                PROCESS_QUERY_INFORMATION = 0x0400
                PAGE_EXECUTE_READWRITE = 0x40

                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                psapi = ctypes.WinDLL("psapi", use_last_error=True)

                k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k32.OpenProcess.restype = wintypes.HANDLE
                k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
                k32.ReadProcessMemory.restype = wintypes.BOOL
                k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
                k32.WriteProcessMemory.restype = wintypes.BOOL
                k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
                k32.VirtualProtectEx.restype = wintypes.BOOL
                k32.FlushInstructionCache.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
                k32.FlushInstructionCache.restype = wintypes.BOOL
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                psapi.EnumProcessModulesEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD]
                psapi.EnumProcessModulesEx.restype = wintypes.BOOL

                h_proc = k32.OpenProcess(
                    PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION,
                    False,
                    ls_pid,
                )
                if not h_proc:
                    return False, f"打开 language_server.exe 进程失败 (错误码: {ctypes.get_last_error()})"

                try:
                    h_mods = (wintypes.HMODULE * 1024)()
                    cb_needed = wintypes.DWORD()
                    if not psapi.EnumProcessModulesEx(h_proc, h_mods, ctypes.sizeof(h_mods), ctypes.byref(cb_needed), 0x03):
                        return False, "枚举进程模块基址失败"

                    base_addr = h_mods[0]
                    delta = base_addr + patch_spec["text_rva"]
                    runtime_patches = [
                        (delta + va_off, orig_b, patch_b)
                        for va_off, orig_b, patch_b in patch_spec["patches"]
                    ]

                    # 校验原始机器码指令
                    for addr, orig_b, _ in runtime_patches:
                        buf = ctypes.create_string_buffer(len(orig_b))
                        n_read = ctypes.c_size_t()
                        if not k32.ReadProcessMemory(h_proc, ctypes.c_void_p(addr), buf, len(orig_b), ctypes.byref(n_read)):
                            return False, f"读取内存校验失败 @ 0x{addr:x}"
                        if buf.raw != orig_b:
                            return False, f"内存指令特征不匹配 @ 0x{addr:x}"

                    old_prots = []
                    for addr, _, patch_b in runtime_patches:
                        old_prot = wintypes.DWORD()
                        k32.VirtualProtectEx(h_proc, ctypes.c_void_p(addr), len(patch_b), PAGE_EXECUTE_READWRITE, ctypes.byref(old_prot))
                        old_prots.append((addr, len(patch_b), old_prot))
                        n_written = ctypes.c_size_t()
                        k32.WriteProcessMemory(h_proc, ctypes.c_void_p(addr), patch_b, len(patch_b), ctypes.byref(n_written))
                        k32.FlushInstructionCache(h_proc, ctypes.c_void_p(addr), len(patch_b))

                    try:
                        ctx = ssl.create_default_context()
                        ctx.check_hostname = False
                        ctx.verify_mode = ssl.CERT_NONE
                        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
                        _call_local_ls(opener, "AuthLogout", req_timeout=8.0)
                    finally:
                        # 无论如何立即还原原始指令字节与内存页属性
                        for (addr, orig_b, _), (_, sz, old_prot) in zip(runtime_patches, old_prots):
                            n_written = ctypes.c_size_t()
                            k32.WriteProcessMemory(h_proc, ctypes.c_void_p(addr), orig_b, len(orig_b), ctypes.byref(n_written))
                            k32.FlushInstructionCache(h_proc, ctypes.c_void_p(addr), len(orig_b))
                            dummy = wintypes.DWORD()
                            k32.VirtualProtectEx(h_proc, ctypes.c_void_p(addr), sz, old_prot.value, ctypes.byref(dummy))
                finally:
                    k32.CloseHandle(h_proc)

                # 验证新账号在 language_server.exe 中已实际生效，并同步前端 UI 状态 (轮询最多 2 秒等待异步凭据加载)
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
                active_email = ""
                for _ in range(8):
                    raw_status = _call_local_ls(opener, "GetUserStatus", req_timeout=2.0)
                    if raw_status:
                        try:
                            status_body = json.loads(raw_status.decode("utf-8", errors="ignore"))
                            active_email = status_body.get("userStatus", {}).get("email", "")
                            if not expected_email or (active_email and active_email.lower() == expected_email.lower()):
                                break
                        except Exception:
                            pass
                    import time
                    time.sleep(0.25)

                cls.sync_renderer_user_status_via_cdp()

                return True, f"已通过内存零中断热切换实时生效 (当前生效: {active_email or expected_email or '新账号'})"
            except Exception as e:
                return False, f"内存级热重载异常: {e}"

    @classmethod
    def reload_language_server(
        cls,
        force: bool = False,
        expected_email: Optional[str] = None,
        allow_kill: bool = False,
    ) -> Tuple[bool, str]:
        """
        优先通过内存零中断热重载 (reload_language_server_in_memory) 实现免重启反重力窗口、不中断运行中任务的秒级切号；
        在 Antigravity 2.42+ (native_sync) 上默认严格禁止 taskkill language_server.exe（防止 Electron 主进程触发 Port changed 整窗重载），
        且任何版本在存在运行中任务时未经 allow_kill=True 均严禁杀进程。
        """
        if sys.platform == "win32":
            mem_ok, mem_msg = cls.reload_language_server_in_memory(expected_email=expected_email)
            if mem_ok:
                return True, mem_msg
            if not force:
                return False, f"已自动启用零中断保护，内存热重载跳过杀进程以保护执行中的任务: {mem_msg}"
            if not allow_kill:
                if cls.does_native_sync_cancel_running_tasks():
                    return False, f"已禁止终止 language_server.exe 以防反重力 2.42+ 整窗重载（系统凭据已更新，原生同步将在下次请求自动生效）: {mem_msg}"
                if cls.is_any_task_running(check_live_ls=True):
                    return False, f"检测到仍有任务在运行，已禁止终止 language_server.exe 以保护任务: {mem_msg}"

        if not force:
            return False, "检测到当前有任务正在运行，已自动启用零中断保护，跳过重载以保护任务"

        if not allow_kill and cls.is_any_task_running(check_live_ls=True):
            return False, "检测到当前有任务正在运行，已禁止终止后台服务以保护任务"

        try:
            if sys.platform == "win32":
                res = cls._run_subp(["taskkill", "/F", "/IM", "language_server.exe"], capture_output=True)
                if res.returncode == 0:
                    return True, "已成功触发反重力后台会话平滑重载"
                return False, "未发现运行中的反重力后台服务"
            elif sys.platform == "darwin":
                res = cls._run_subp(["pkill", "-f", "language_server"], capture_output=True)
                if res.returncode == 0:
                    return True, "已成功触发反重力后台会话平滑热重载"
                return False, "未发现运行中的反重力后台服务"
            return True, "当前系统无需单独重载后台服务"
        except Exception as e:
            return False, f"热重载后台服务异常: {e}"

    @classmethod
    def is_antigravity_foreground(cls) -> bool:
        """检测 Antigravity 客户端窗口当前是否处于系统前台活动窗口"""
        try:
            if sys.platform == "win32":
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = user32.GetForegroundWindow()
                if not hwnd:
                    return False
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not pid.value:
                    return False
                try:
                    import psutil
                    pname = (psutil.Process(pid.value).name() or "").lower()
                    return pname == "antigravity.exe"
                except Exception:
                    pass
                # 兜底：使用窗口标题判断
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                return "antigravity" in (buf.value or "").lower()
        except Exception:
            pass
        return False

    @classmethod
    def is_antigravity_minimized(cls) -> bool:
        """
        检测 Antigravity 客户端主窗口是否已最小化（或隐藏至托盘/未显示）。
        若存在任意可见且未最小化的 Antigravity 主窗口，返回 False；否则返回 True。
        """
        try:
            if sys.platform == "win32":
                import ctypes
                from ctypes import wintypes
                import psutil

                ag_pids = {
                    int(p.info["pid"])
                    for p in psutil.process_iter(["pid", "name"])
                    if (p.info.get("name") or "").lower() == "antigravity.exe"
                }
                if not ag_pids:
                    return True

                user32 = ctypes.windll.user32
                has_unminimized_visible = False

                @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
                def _enum_cb(hwnd, _lparam):
                    nonlocal has_unminimized_visible
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    pid = ctypes.c_ulong(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if int(pid.value) not in ag_pids:
                        return True
                    cls_buf = ctypes.create_unicode_buffer(128)
                    user32.GetClassNameW(hwnd, cls_buf, 128)
                    cls_name = cls_buf.value or ""
                    # 仅检查真实的 Electron 主窗口 (Chrome_WidgetWin_1) 或带标题的顶层窗口，排除隐藏工具/IME 窗口
                    title_len = user32.GetWindowTextLengthW(hwnd)
                    if cls_name != "Chrome_WidgetWin_1" and title_len <= 0:
                        return True
                    if not user32.IsIconic(hwnd):
                        has_unminimized_visible = True
                        return False
                    return True

                user32.EnumWindows(_enum_cb, 0)
                return not has_unminimized_visible
        except Exception:
            pass
        return False

    @classmethod
    def focus_antigravity(cls) -> bool:
        """若 Antigravity 正在运行且有可见窗口，将其主窗口唤醒并置顶到前台"""
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            user32 = ctypes.windll.user32
            found_hwnd = None

            # 获取所有 Antigravity.exe 进程的 PID 集合
            pids = set()
            try:
                res = cls._run_subp(["tasklist", "/fi", "imagename eq Antigravity.exe", "/fo", "csv", "/nh"], capture_output=True)
                for line in (res.stdout or "").splitlines():
                    line = line.strip().strip('"')
                    parts = [p.strip().strip('"') for p in line.split('","')]
                    if len(parts) >= 2 and parts[1].isdigit():
                        pids.add(int(parts[1]))
            except Exception:
                pass

            def _enum_win_proc(hwnd, extra):
                nonlocal found_hwnd
                win_pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))

                # 必须归属于 Antigravity 进程且不能是 Orbit 自己的窗口
                if pids and win_pid.value not in pids:
                    return True
                if win_pid.value == os.getpid():
                    return True

                length = user32.GetWindowTextLengthW(hwnd)
                title = ""
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buff, length + 1)
                    title = buff.value
                
                if "Antigravity Orbit" in title:
                    return True

                cls_buff = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls_buff, 256)
                cls_name = cls_buff.value

                # 识别 Electron 顶层窗口 (Chrome_WidgetWin_1 且处于正常可见或最小化状态)
                is_visible = bool(user32.IsWindowVisible(hwnd))
                is_iconic = bool(user32.IsIconic(hwnd))

                if (is_visible or is_iconic) and (cls_name == "Chrome_WidgetWin_1" or "Antigravity" in title):
                    found_hwnd = hwnd
                    return False
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            user32.EnumWindows(WNDENUMPROC(_enum_win_proc), 0)
            if found_hwnd:
                # 9 = SW_RESTORE (恢复最小化并显示窗口)
                user32.ShowWindow(found_hwnd, 9)
                user32.SetForegroundWindow(found_hwnd)
                try:
                    user32.SwitchToThisWindow(found_hwnd, True)
                except Exception:
                    pass
                return True
        except Exception:
            pass
        return False

    @classmethod
    def launch_antigravity(cls, install_dir: Optional[str] = None) -> Tuple[bool, str]:
        """拉起启动 Antigravity 客户端 (杜绝 CREATE_NO_WINDOW 导致的 Chromium 白屏与卡死)"""
        target_dir = cls._fallback_detect_dir(install_dir)
        if not target_dir:
            return False, "未能探测到 Antigravity 安装目录"

        try:
            if sys.platform == "win32":
                exe_path = Path(target_dir) / "Antigravity.exe"
                if exe_path.exists():
                    # 检查是否配置了最大化启动
                    start_maximized = False
                    try:
                        from core.config import load_config
                        cfg = load_config()
                        start_maximized = bool(cfg.get("customization", {}).get("start_maximized", False))
                    except Exception:
                        pass

                    cmd = [str(exe_path)]
                    if start_maximized:
                        cmd.append("--start-maximized")

                    # 如果反重力已经在运行，先尝试激活前台窗口
                    if cls.is_running():
                        if cls.focus_antigravity():
                            return True, "已唤醒并聚焦 Antigravity 客户端窗口"
                        elif not cls.is_cdp_alive() and not cls.get_live_language_server_info() and not cls.is_any_task_running():
                            # 仅当既无可见窗口、又无存活 CDP 渲染目标且无运行中任务时，才判定为休眠后假死的孤儿僵尸进程
                            # 清理无窗口无响应的僵尸进程 (不加 /T，绝对不误杀后台活跃的语言服务)，释放单实例锁后重新拉起
                            try:
                                cls._run_subp(["taskkill", "/F", "/IM", "Antigravity.exe"], capture_output=True)
                                for _ in range(15):
                                    if not cls.is_running():
                                        break
                                    import time
                                    time.sleep(0.1)
                                appdata_dir = os.environ.get("APPDATA")
                                if appdata_dir:
                                    lock_f = Path(appdata_dir) / "Antigravity" / "lockfile"
                                    for _ in range(5):
                                        if lock_f.exists():
                                            try:
                                                lock_f.unlink()
                                                break
                                            except Exception:
                                                import time
                                                time.sleep(0.1)
                                        else:
                                            break
                            except Exception:
                                pass
                    else:
                        # 进程未运行时，主动清理可能因休眠/断电残留的陈旧单实例锁文件，杜绝启动卡死
                        try:
                            appdata_dir = os.environ.get("APPDATA")
                            if appdata_dir:
                                lock_f = Path(appdata_dir) / "Antigravity" / "lockfile"
                                if lock_f.exists():
                                    lock_f.unlink()
                        except Exception:
                            pass

                    # 优先使用 Windows 原生 ShellExecuteW 启动 (等同于资源管理器双击，从 pythonw.exe 无头后台拉起 100% 稳定且支持 --start-maximized)
                    try:
                        import ctypes
                        args_str = "--start-maximized" if start_maximized else None
                        show_cmd = 3 if start_maximized else 1  # SW_SHOWMAXIMIZED=3, SW_SHOWNORMAL=1
                        rc = ctypes.windll.shell32.ShellExecuteW(
                            None, "open", str(exe_path), args_str, str(target_dir), show_cmd
                        )
                        if rc and int(rc) > 32:
                            return True, "已启动 Antigravity 客户端"
                    except Exception:
                        pass

                    try:
                        os.startfile(str(exe_path))
                        return True, "已启动 Antigravity 客户端"
                    except Exception:
                        pass

                    # 备选使用 subprocess.Popen (完全脱离 pythonw 继承句柄，防止静默拉起失败)
                    subprocess.Popen(
                        cmd,
                        cwd=str(target_dir),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                    )
                    return True, "已启动 Antigravity 客户端"
            elif sys.platform == "darwin":
                if cls.is_running():
                    if cls.focus_antigravity():
                        return True, "已唤醒并聚焦 Antigravity 客户端窗口"
                    elif not cls.is_cdp_alive() and not cls.is_any_task_running():
                        cls._run_subp(["pkill", "-x", "Antigravity"], capture_output=True)
                        import time
                        time.sleep(0.5)
                cls._run_subp(["open", str(target_dir)], capture_output=True)
                return True, "已启动 Antigravity 客户端"
        except Exception as e:
            return False, f"拉起客户端失败: {e}"
        return False, "未找到客户端可执行文件"


    @staticmethod
    def _fallback_detect_dir(manual_dir: Optional[str] = None) -> Optional[Path]:
        """跨平台备选路径探测"""
        if manual_dir and Path(manual_dir).exists():
            p = Path(manual_dir).resolve()
            if p.is_file() and p.name == "app.asar":
                p = p.parent
            return p

        candidates = []
        sys_name = platform.system().lower()

        if sys_name == "windows":
            # 常见 Windows 目录
            for drive in ["C", "D", "E", "F"]:
                candidates.append(Path(f"{drive}:/Programs/Antigravity"))
                candidates.append(Path(f"{drive}:/Antigravity"))
            candidates.append(Path("C:/Program Files/Antigravity"))
            local_appdata = os.environ.get("LOCALAPPDATA")
            if local_appdata:
                candidates.append(Path(local_appdata) / "Programs" / "antigravity")

        elif sys_name == "darwin":
            candidates.append(Path("/Applications/Antigravity.app"))
            candidates.append(Path.home() / "Applications" / "Antigravity.app")

        for c in candidates:
            if c.exists():
                if (c / "resources" / "app.asar").exists() or (c / "app.asar").exists() or (c / "Contents" / "Resources" / "app.asar").exists():
                    return c
        return None

    @classmethod
    def format_status(cls, status: Dict[str, Any]) -> str:
        """格式化展示状态报告"""
        lines = [
            "=" * 50,
            "🌐【Google Antigravity 客户端与汉化状态】",
            "=" * 50,
        ]

        if not status.get("installed"):
            lines.append("• 客户端状态: 🔴 未检测到 Antigravity 安装目录")
            lines.append("  (提示: 如果已安装，请使用 --dir 参数指定客户端安装路径)")
        else:
            lines.append(f"• 软件路径: {status.get('install_dir')}")
            arch = "Antigravity 2.0+ (ASAR)" if status.get("is_v2") else "Antigravity 1.0 (HTML)"
            lines.append(f"• 架构类型: {arch}")

            is_loc = status.get("is_localized")
            lang = status.get("lang")
            lang_str = "繁体中文 (zh-TW)" if lang == "zh-TW" else ("简体中文 (zh-CN)" if lang == "zh-CN" else ("官方英文 (en)" if lang == "en" else "中文语言包"))
            brand = status.get("brand_title") or "english"

            if is_loc and lang == "en":
                lines.append("• 界面语言: 🟢 已部署 Orbit 补丁 [官方英文 (en)]")
            elif is_loc:
                lines.append(f"• 界面语言: 🟢 已汉化 [{lang_str}]")
            else:
                lines.append("• 界面语言: ⚪ 官方原版英文")

            backup = "🟢 存在 (可随时一键卸载还原)" if status.get("has_backup") else "⚪ 未创建"
            lines.append(f"• 原始备份: {backup}")

        node_ok = status.get("node_available")
        node_ver = status.get("node_version") or "未安装"
        lines.append(f"• Node.js 环境: {'🟢 ' + node_ver if node_ok else '🔴 未检测到 (需安装以执行注入)'}")
        lines.append("=" * 50)
        return "\n".join(lines)
