import os
import time
import json
import glob
import sqlite3
import re
import threading
import urllib.parse
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .config import BRAIN_DIR, DB_PATH, load_config, load_state, save_state
from .utils import Logger, SingleInstanceLock
from notifiers import get_active_notifiers

# 严格配额熔断特征正则（杜绝将普通代码变量名 quota 或随机哈希中的数字 429 误判为报错）
QUOTA_ERROR_REGEX = re.compile(
    r'(?:resource_?exhausted|quota\s*(?:exceeded|exhausted|limit)|rate\s*limit\s*(?:reached|exceeded)|exceeded\s*your\s*(?:current\s*)?quota|\b429\b.*(?:too\s*many|rate|request)|额度.*(?:耗尽|用完|用尽|不足)|配额.*(?:耗尽|用完|超限))',
    re.IGNORECASE
)

class AntigravityMonitor:
    _usage_cache_lock = threading.Lock()
    _usage_compute_lock = threading.Lock()
    _usage_cache: dict[int, tuple[float, str, dict]] = {}
    _transcript_turns_cache_lock = threading.Lock()
    _transcript_turns_cache: dict[str, tuple[int, int, list[tuple[float, float, int, int, int, str]]]] = {}
    _usage_disk_loaded: bool = False
    _usage_disk_dirty: bool = False
    _USAGE_DISK_CACHE_VERSION: int = 2
    # 单轮连续日志条目之间超过 15 分钟 (900s) 的空闲跨度不计入活跃耗时（防止跨天恢复旧会话将数十小时空闲算入今日耗时）
    _MAX_ACTIVE_STEP_GAP_SEC: float = 900.0

    @classmethod
    def _sum_active_duration(cls, timestamps: list[float], max_gap_sec: float | None = None) -> float:
        """按时间顺序累加相邻条目时间差，自动忽略超过 max_gap_sec（默认 900s）的空闲/跨天断档"""
        if len(timestamps) < 2:
            return 0.0
        gap_cap = cls._MAX_ACTIVE_STEP_GAP_SEC if max_gap_sec is None else float(max_gap_sec)
        ordered = sorted(timestamps)
        total = 0.0
        prev = ordered[0]
        for ts in ordered[1:]:
            delta = ts - prev
            if 0.0 < delta <= gap_cap:
                total += delta
            prev = ts
        return total

    @classmethod
    def _get_usage_index_cache_path(cls) -> Path:
        from .config import get_canonical_config_file
        return get_canonical_config_file().parent / "usage_index_cache.json"

    @classmethod
    def _ensure_usage_disk_cache_loaded(cls):
        """首次调用时从 usage_index_cache.json 载入已解析的 transcript 轮次摘要，实现守护进程重启后毫秒级冷启动"""
        with cls._transcript_turns_cache_lock:
            if cls._usage_disk_loaded:
                return
            cls._usage_disk_loaded = True
            try:
                cache_path = cls._get_usage_index_cache_path()
                if not cache_path.exists():
                    return
                raw = json.loads(cache_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or raw.get("version") != cls._USAGE_DISK_CACHE_VERSION:
                    return
                files = raw.get("files")
                if not isinstance(files, dict):
                    return
                for fpath, item in files.items():
                    if not isinstance(item, dict):
                        continue
                    mtime_ns = int(item.get("mtime_ns") or 0)
                    size = int(item.get("size") or 0)
                    raw_turns = item.get("turns")
                    if not isinstance(raw_turns, list):
                        continue
                    parsed_turns = []
                    for t in raw_turns:
                        if isinstance(t, list) and len(t) == 6:
                            parsed_turns.append((float(t[0]), float(t[1]), int(t[2]), int(t[3]), int(t[4]), str(t[5])))
                    cls._transcript_turns_cache[str(fpath)] = (mtime_ns, size, parsed_turns)
            except Exception:
                pass

    @classmethod
    def _flush_usage_disk_cache_if_dirty(cls):
        """将新增或变更的文件轮次索引原子持久化至磁盘（仅在有新解析时写入，控制最多保留 200 个最近文件）"""
        with cls._transcript_turns_cache_lock:
            if not cls._usage_disk_dirty:
                return
            cls._usage_disk_dirty = False
            items = sorted(cls._transcript_turns_cache.items(), key=lambda kv: kv[1][0], reverse=True)[:200]
            payload = {
                "version": cls._USAGE_DISK_CACHE_VERSION,
                "files": {
                    fp: {
                        "mtime_ns": m_ns,
                        "size": sz,
                        "turns": [list(t) for t in turns],
                    }
                    for fp, (m_ns, sz, turns) in items
                },
            }
        try:
            from .config import _atomic_write_json
            _atomic_write_json(cls._get_usage_index_cache_path(), payload)
        except Exception:
            pass

    def __init__(self):
        self.config = load_config()
        self.state = load_state()
        self.last_quota_alerts: dict[str, float] = {}
        self._recent_notifications: dict[tuple[str, str, str], float] = {}
        self._notify_lock = threading.Lock()
        self._running = True
        self._lock = None
        self._tg_poller = None
        self._orbit_auto_updating = False
        self._last_orbit_auto_update_check = 0.0
        self._prev_orbit_auto_update = bool((self.config.get("customization") or {}).get("orbit_auto_update", False))
        self._orbit_started_at = time.time()
        # 待确认空闲稳定的主任务完成缓存: conv_id -> (max_step, first_idle_ts)
        self._pending_completions: dict[str, tuple[int, float]] = {}
        # 已扫描 transcript 文件签名缓存: path -> (mtime_ns, size)，避免无变化文件每 3s 重复读盘
        self._seen_file_sig: dict[str, tuple[int, int]] = {}
        # Cloudflare 公网隧道守护与指数退避状态
        self._tunnel_reconnecting: bool = False
        self._tunnel_fail_count: int = 0
        self._tunnel_next_retry_ts: float = 0.0
        self._tunnel_last_err_key: str = ""

    def get_conversation_info(self, conv_id: str) -> dict | None:
        if not DB_PATH.exists():
            return None
        try:
            # 使用只读模式连接 SQLite，并由 closing 保障异常路径即时释放只读句柄
            with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2.0)) as con:
                cur = con.cursor()
                cols = {r[1] for r in cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                has_hierarchy = {"parent_conversation_id", "nesting_depth", "agent_name"}.issubset(cols)
                has_killed = "killed" in cols

                select_fields = ["title", "status", "not_fully_idle", "workspace_uris"]
                if has_hierarchy:
                    select_fields.extend(["parent_conversation_id", "nesting_depth", "agent_name"])
                if has_killed:
                    select_fields.append("killed")

                cur.execute(
                    f"SELECT {', '.join(select_fields)} FROM conversation_summaries WHERE conversation_id = ?;",
                    (conv_id,)
                )
                row = cur.fetchone()
                if not row:
                    return None

                idx = 4
                title, status, not_fully_idle, workspace_uris = row[:4]
                if has_hierarchy:
                    parent_conv_id, nesting_depth, agent_name = row[idx:idx + 3]
                    idx += 3
                else:
                    parent_conv_id, nesting_depth, agent_name = "", 0, ""

                is_subagent = bool(
                    (parent_conv_id and str(parent_conv_id).strip())
                    or int(nesting_depth or 0) > 0
                    or (agent_name and str(agent_name).strip())
                )
                if not is_subagent:
                    try:
                        cur.execute("SELECT 1 FROM conversation_parents WHERE conversation_id = ? LIMIT 1;", (conv_id,))
                        if cur.fetchone():
                            is_subagent = True
                    except sqlite3.OperationalError:
                        pass

                # 递归检查该主会话及其全部后代子代理（先快速检测是否存在任意未空闲且未终止的行，避免每次全表扫描）
                has_running_children = False
                if not is_subagent:
                    active_ids: set[str] = set()
                    try:
                        killed_clause = "COALESCE(killed, 0) = 0 AND " if has_killed else ""
                        for a_row in cur.execute(
                            f"SELECT conversation_id FROM conversation_summaries WHERE {killed_clause}(status != 'CASCADE_RUN_STATUS_IDLE' OR COALESCE(not_fully_idle, 0) != 0) AND conversation_id != ?;",
                            (conv_id,)
                        ).fetchall():
                            if a_row and a_row[0]:
                                active_ids.add(a_row[0])
                    except sqlite3.OperationalError:
                        active_ids = set()

                    if active_ids:
                        children_map: dict[str, set[str]] = {}
                        if has_hierarchy:
                            try:
                                for c_id, c_parent in cur.execute(
                                    "SELECT conversation_id, parent_conversation_id FROM conversation_summaries WHERE COALESCE(parent_conversation_id, '') != '';"
                                ).fetchall():
                                    cp = str(c_parent or "").strip()
                                    if cp:
                                        children_map.setdefault(cp, set()).add(c_id)
                            except sqlite3.OperationalError:
                                pass
                        try:
                            for p_cid, p_pid in cur.execute("SELECT conversation_id, parent_id FROM conversation_parents;").fetchall():
                                if p_pid:
                                    children_map.setdefault(str(p_pid).strip(), set()).add(p_cid)
                        except sqlite3.OperationalError:
                            pass

                        visited_desc: set[str] = {conv_id}
                        queue = list(children_map.get(conv_id, ()))
                        while queue:
                            child_id = queue.pop(0)
                            if not child_id or child_id in visited_desc:
                                continue
                            visited_desc.add(child_id)
                            if child_id in active_ids:
                                has_running_children = True
                                break
                            for nxt in children_map.get(child_id, ()):
                                if nxt not in visited_desc:
                                    queue.append(nxt)
            proj_name = ""
            if workspace_uris:
                try:
                    uris = json.loads(workspace_uris)
                    if uris and isinstance(uris, list):
                        raw_uri = uris[0]
                        decoded = urllib.parse.unquote(raw_uri)
                        clean = decoded.replace("file:///", "").replace("/", os.sep)
                        proj_name = os.path.basename(os.path.normpath(clean))
                except Exception:
                    pass
            return {
                "title": title or "",
                "status": status or "",
                "is_idle": (status == "CASCADE_RUN_STATUS_IDLE" and not bool(not_fully_idle) and not has_running_children),
                "has_running_children": has_running_children,
                "is_subagent": is_subagent,
                "agent_name": agent_name or "",
                "project_name": proj_name,
            }
        except Exception as e:
            Logger.log(f"读取数据库异常 ({conv_id[:8]}): {e}", echo=False)
        return None

    @staticmethod
    def _format_proj_display(info: dict | None) -> str:
        if info:
            p_name = info.get("project_name")
            p_title = info.get("title")
            if p_name and p_title and p_name != p_title:
                return f"{p_name} ({p_title})"
            return p_name or p_title or "默认工程"
        return "默认工程"

    @staticmethod
    def _decode_tool_arg(val):
        """解码 Antigravity transcript 中序列化为 JSON 字符串的 tool_calls[*].args 字段"""
        if isinstance(val, str):
            s = val.strip()
            if (
                (len(s) >= 2 and s[0] == '"' and s[-1] == '"')
                or (len(s) >= 2 and s[0] in "[{" and s[-1] in "]}")
                or s in ("true", "false", "null")
            ):
                try:
                    return json.loads(s)
                except Exception:
                    return val
        return val

    @classmethod
    def _has_request_feedback(cls, args: dict) -> bool:
        if not isinstance(args, dict):
            return False
        for k, v in args.items():
            dv = cls._decode_tool_arg(v)
            if k == "RequestFeedback" and dv is True:
                return True
            if isinstance(dv, dict) and cls._has_request_feedback(dv):
                return True
        return False

    @classmethod
    def _extract_user_input_request(cls, new_entries: list[dict], is_idle: bool) -> tuple[bool, str]:
        """
        识别主任务当前是否处于「等待用户提交信息 / 确认」状态：
        1. 最新的未完成交互工具调用为 ask_question（即使会话处于 RUNNING 阻塞态也立即提醒）；
        2. 存在 RequestFeedback=True 的交付件（如执行计划等待用户确认 Proceed）；
        3. 会话进入 IDLE 且最终回复明确要求用户提供信息/登录/选择确认。
        """
        if not new_entries:
            return False, ""

        # new_entries 按 step_index 降序排列 (new_entries[0] 是最新一步)
        latest = new_entries[0]
        latest_calls = latest.get("tool_calls") or []
        for tc in latest_calls:
            if not isinstance(tc, dict):
                continue
            name = tc.get("name") or ""
            args = tc.get("args") or {}
            if name == "ask_question":
                # 提取问题文本作为清晰摘要
                q_summary = []
                raw_q = args.get("questions") if isinstance(args, dict) else None
                try:
                    q_list = json.loads(raw_q) if isinstance(raw_q, str) else raw_q
                    if isinstance(q_list, list):
                        for item in q_list:
                            if isinstance(item, dict) and item.get("question"):
                                q_summary.append(str(item["question"]).strip())
                except Exception:
                    pass
                text = "\n".join(f"• {q}" for q in q_summary) if q_summary else "智能体发起了交互式提问，请返回反重力客户端选择或提交信息。"
                return True, text

        if is_idle:
            # 检查本轮是否创建/更新了需要用户审批反馈的交付件 (RequestFeedback=true)
            for entry in new_entries:
                for tc in (entry.get("tool_calls") or []):
                    if not isinstance(tc, dict):
                        continue
                    if tc.get("name") in ("write_file", "edit_file"):
                        if cls._has_request_feedback(tc.get("args") or {}):
                            # 优先附带模型最终说明
                            final_txt = ""
                            for e2 in new_entries:
                                if e2.get("source") == "MODEL" and e2.get("type") == "PLANNER_RESPONSE" and len(e2.get("tool_calls") or []) == 0 and (e2.get("content") or "").strip():
                                    final_txt = e2["content"].strip()
                                    break
                            return True, final_txt or "已生成待确认方案/交付件，请返回反重力客户端审阅并确认继续。"

        return False, ""

    @staticmethod
    def _format_duration_compact(seconds: float) -> str:
        sec = max(0, int(round(seconds)))
        if sec < 60:
            return f"{sec}s"
        mins, rem_s = divmod(sec, 60)
        if mins < 60:
            return f"{mins}m {rem_s}s"
        hours, rem_m = divmod(mins, 60)
        return f"{hours}h {rem_m:02d}m"

    @staticmethod
    def _format_tokens_compact(count: int) -> str:
        n = max(0, int(count))
        if n >= 1_000_000:
            return f"{n / 1_000_000:.2f}M"
        if n >= 1_000:
            return f"{n / 1_000:.1f}k"
        return str(n)

    @staticmethod
    def _parse_iso_ts(val: str) -> float | None:
        if not val or not isinstance(val, str):
            return None
        try:
            s = val.strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            return datetime.fromisoformat(s).timestamp()
        except Exception:
            return None

    @classmethod
    def _extract_latest_turn_entries(cls, lines: list[str], max_step: int | None = None) -> list[dict]:
        """从 transcript.jsonl 尾部逆向截取最新一轮（至最近一次 USER_INPUT/USER 停止），避免在大文件上全量 json.loads"""
        rev_entries: list[dict] = []
        for raw in reversed(lines):
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            if max_step is not None:
                s_idx = obj.get("step_index")
                if s_idx is None or s_idx > max_step:
                    continue
            rev_entries.append(obj)
            if obj.get("type") == "USER_INPUT" or obj.get("source") == "USER":
                break
        rev_entries.reverse()
        return rev_entries

    @classmethod
    def _compute_turn_stats(cls, lines: list[str], max_step: int) -> str:
        """
        从 transcript.jsonl 计算本轮任务统计信息（从最近一次 USER_INPUT 到 max_step）：
        - 耗时（created_at 差值）
        - Token 消耗汇总（input_tokens / cache_read_tokens 命中率 / output_tokens）
        """
        if not lines:
            return ""
        turn_entries = cls._extract_latest_turn_entries(lines, max_step=max_step)
        if not turn_entries:
            return ""
        timestamps = [cls._parse_iso_ts(e.get("created_at")) for e in turn_entries]
        valid_ts = [t for t in timestamps if t is not None]
        duration_sec = cls._sum_active_duration(valid_ts) if len(valid_ts) >= 2 else None

        total_in = 0
        total_cache = 0
        total_out = 0
        for e in turn_entries:
            try:
                total_in += int(e.get("input_tokens") or 0)
                total_cache += int(e.get("cache_read_tokens") or 0)
                total_out += int(e.get("output_tokens") or 0)
            except Exception:
                pass

        parts = []
        if duration_sec is not None and duration_sec >= 0:
            parts.append(f"耗时 {cls._format_duration_compact(duration_sec)}")
        if total_in > 0 or total_out > 0 or total_cache > 0:
            in_total = total_in + total_cache
            if in_total > 0 and total_cache > 0:
                hit_pct = int(round(total_cache * 100.0 / in_total))
                parts.append(f"输入 {cls._format_tokens_compact(in_total)} (缓存命中 {hit_pct}%)")
            elif in_total > 0:
                parts.append(f"输入 {cls._format_tokens_compact(in_total)}")
            if total_out > 0:
                parts.append(f"输出 {cls._format_tokens_compact(total_out)}")

        if not parts:
            return ""
        return "[本轮统计] " + " | ".join(parts)

    @classmethod
    def _has_pending_turn_work(cls, lines: list[str], conv_id: str = "", db_info_fn=None) -> tuple[bool, str]:
        """
        从 transcript.jsonl 当前用户轮次中识别尚未收尾的后台任务 (run_command/run_workflow) 与子代理 (invoke_subagent)。
        仅匹配当前会话自身产生的真实工具执行输出 (GENERIC)，避免命令/日志文本中引用的其他会话 ID 造成误拦截。
        """
        if not lines:
            return False, ""

        turn_entries = cls._extract_latest_turn_entries(lines)
        if not turn_entries:
            return False, ""
        open_tasks: set[str] = set()
        open_subagents: set[str] = set()
        daemon_cmds: set[str] = set()
        has_invoke_subagent = False

        for entry in turn_entries:
            etype = entry.get("type") or ""
            content = entry.get("content") or ""
            calls = entry.get("tool_calls") or []

            for tc in calls:
                if not isinstance(tc, dict):
                    continue
                tname = tc.get("name") or ""
                targs = tc.get("args") or {}
                if not isinstance(targs, dict):
                    continue
                if tname == "invoke_subagent":
                    has_invoke_subagent = True
                elif tname == "run_command" and cls._decode_tool_arg(targs.get("IsDaemon")) is True:
                    cmd_val = cls._decode_tool_arg(targs.get("CommandLine"))
                    cmd_str = str(cmd_val or "").strip()
                    if cmd_str:
                        daemon_cmds.add(cmd_str)
                elif tname == "schedule" and cls._decode_tool_arg(targs.get("IsDaemon")) is True:
                    for fk in ("CronExpression", "Prompt"):
                        fv = str(cls._decode_tool_arg(targs.get(fk)) or "").strip()
                        if fv:
                            daemon_cmds.add(fv)
                elif tname == "manage_task" and cls._decode_tool_arg(targs.get("Action")) == "kill":
                    tid = str(cls._decode_tool_arg(targs.get("TaskId")) or "").strip()
                    if tid:
                        for ot in list(open_tasks):
                            if ot == tid or ot.endswith(f"/{tid}") or tid.endswith(f"/{ot}"):
                                open_tasks.discard(ot)
                elif tname == "manage_subagents":
                    act = cls._decode_tool_arg(targs.get("Action"))
                    if act == "kill_all":
                        open_subagents.clear()
                    elif act == "kill":
                        raw_cids = cls._decode_tool_arg(targs.get("ConversationIds"))
                        if isinstance(raw_cids, list):
                            for cid in raw_cids:
                                if cid:
                                    open_subagents.discard(str(cid).strip())

            # 检测当前会话真实启动的后台任务（行首锚定，且必须归属当前 conv_id）
            if etype == "GENERIC":
                m_task = re.search(r"(?:^|\n)\s*Tool is running as a background task with task id:\s*([^\s<\"']+)", content)
                if m_task:
                    tid = m_task.group(1).strip()
                    belongs_to_conv = (not conv_id) or tid.startswith(f"{conv_id}/")
                    m_desc = re.search(r"Task Description:\s*(.+)", content, re.DOTALL)
                    desc_text = (m_desc.group(1).strip() if m_desc else "")
                    is_daemon = any(desc_text.startswith(dc) for dc in daemon_cmds) if daemon_cmds else False
                    if tid and belongs_to_conv and not is_daemon:
                        open_tasks.add(tid)

                # 检测当前轮次真实创建的子代理（仅在调用过 invoke_subagent 且输出以 Created the following subagent: 块出现时匹配）
                if has_invoke_subagent and re.search(r"(?:^|\n)\s*Created the following subagent:\s*\r?\n\s*\{", content):
                    for m_sub in re.finditer(r'"conversationId"\s*:\s*"([0-9a-zA-Z_-]+)"', content):
                        sub_id = m_sub.group(1).strip()
                        if sub_id and sub_id != conv_id:
                            open_subagents.add(sub_id)

            # SYSTEM_MESSAGE 交付完成/中断回执后关闭对应任务或子代理
            if etype == "SYSTEM_MESSAGE" or entry.get("source") == "SYSTEM":
                for ot in list(open_tasks):
                    if f"sender={ot}" in content or f'Task id "{ot}" finished' in content or (ot in content and "finished with result:" in content):
                        open_tasks.discard(ot)
                for os_id in list(open_subagents):
                    if f"sender={os_id}" in content or f'with id "{os_id}"' in content:
                        open_subagents.discard(os_id)

        if open_tasks:
            return True, f"background task(s) running: {', '.join(sorted(open_tasks))}"

        if open_subagents:
            still_running = []
            for sub_id in sorted(open_subagents):
                if callable(db_info_fn):
                    sub_info = db_info_fn(sub_id)
                    # 只有数据库明确证实该子代理已 IDLE 且无后代运行才可视为结束；否则保守继续等待
                    if sub_info is not None and sub_info.get("is_idle") and not sub_info.get("has_running_children"):
                        continue
                still_running.append(sub_id)
            if still_running:
                return True, f"subagent(s) running: {', '.join(still_running)}"

        return False, ""

    @classmethod
    def _parse_transcript_turns_cached(cls, file_path: str, mtime_ns: int, size: int) -> list[tuple[float, float, int, int, int, str]]:
        """
        按 (path, mtime_ns, size) 缓存单个 transcript.jsonl 的轮次汇总元组：
        [(end_ts, duration_sec, new_input, cache_read, output, model), ...]
        历史未变更会话 O(1) 命中内存/磁盘缓存，大幅消除冷启动/高频轮询全盘重解析开销。
        """
        cls._ensure_usage_disk_cache_loaded()
        with cls._transcript_turns_cache_lock:
            hit = cls._transcript_turns_cache.get(file_path)
            if hit is not None and hit[0] == mtime_ns and hit[1] == size:
                return hit[2]

        turns_summary: list[tuple[float, float, int, int, int, str]] = []
        cur_timestamps: list[float] = []
        cur_max_ts: float | None = None
        cur_in = 0
        cur_cache = 0
        cur_out = 0
        cur_model = ""
        cur_has_any = False

        def _flush_turn():
            nonlocal cur_timestamps, cur_max_ts, cur_in, cur_cache, cur_out, cur_model, cur_has_any
            if cur_has_any and (cur_in > 0 or cur_cache > 0 or cur_out > 0):
                end_ts = cur_max_ts if cur_max_ts is not None else 0.0
                dur = cls._sum_active_duration(cur_timestamps)
                turns_summary.append((end_ts, dur, cur_in, cur_cache, cur_out, cur_model or "unknown"))
            cur_timestamps = []
            cur_max_ts = None
            cur_in = 0
            cur_cache = 0
            cur_out = 0
            cur_model = ""
            cur_has_any = False

        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    # 快速子串预筛：跳过既不含轮次边界也不含时间/Token/模型字段的大块输出行
                    if (
                        "created_at" not in raw
                        and "tokens" not in raw
                        and "USER" not in raw
                        and '"model"' not in raw
                    ):
                        continue
                    try:
                        e = json.loads(raw)
                    except Exception:
                        continue
                    if (e.get("type") == "USER_INPUT" or e.get("source") == "USER") and cur_has_any:
                        _flush_turn()
                    cur_has_any = True
                    ts_val = cls._parse_iso_ts(e.get("created_at"))
                    if ts_val is not None:
                        cur_timestamps.append(ts_val)
                        if cur_max_ts is None or ts_val > cur_max_ts:
                            cur_max_ts = ts_val
                    m_val = str(e.get("model") or "").strip()
                    if m_val:
                        cur_model = m_val
                    try:
                        cur_in += int(e.get("input_tokens") or 0)
                        cur_cache += int(e.get("cache_read_tokens") or 0)
                        cur_out += int(e.get("output_tokens") or 0)
                    except Exception:
                        pass
            _flush_turn()
        except Exception:
            return []

        with cls._transcript_turns_cache_lock:
            if len(cls._transcript_turns_cache) >= 256:
                cls._transcript_turns_cache.clear()
            cls._transcript_turns_cache[file_path] = (mtime_ns, size, turns_summary)
            cls._usage_disk_dirty = True
        return turns_summary

    @classmethod
    def compute_usage_stats(cls, days: int = 7, force_refresh: bool = False) -> dict:
        """零外网开销汇总本地近 N 天与今日的真实任务完成轮次、Token 消耗、缓存命中率、按日序列及按模型拆分"""
        import copy
        days = max(1, min(90, int(days)))
        now_ts = time.time()
        local_tm = time.localtime(now_ts)
        today_start_ts = time.mktime((local_tm.tm_year, local_tm.tm_mon, local_tm.tm_mday, 0, 0, 0, 0, 0, -1))
        period_start_ts = today_start_ts - (days - 1) * 86400

        pattern = str(BRAIN_DIR / "*" / ".system_generated" / "logs" / "transcript.jsonl")
        candidate_files: list[tuple[str, int, int]] = []
        max_mtime_ns = 0
        sum_size = 0
        for p in glob.glob(pattern):
            try:
                st = os.stat(p)
                if st.st_mtime < period_start_ts:
                    continue
                candidate_files.append((p, st.st_mtime_ns, st.st_size))
                if st.st_mtime_ns > max_mtime_ns:
                    max_mtime_ns = st.st_mtime_ns
                sum_size += st.st_size
            except Exception:
                continue

        today_str = time.strftime("%Y-%m-%d", local_tm)
        cache_sig = f"{today_str}|{len(candidate_files)}|{max_mtime_ns}|{sum_size}"
        if not force_refresh:
            with cls._usage_cache_lock:
                cached = cls._usage_cache.get(days)
                if cached and (now_ts - cached[0]) < 60.0 and cached[1] == cache_sig:
                    return copy.deepcopy(cached[2])

        with cls._usage_compute_lock:
            if not force_refresh:
                with cls._usage_cache_lock:
                    cached = cls._usage_cache.get(days)
                    if cached and (now_ts - cached[0]) < 60.0 and cached[1] == cache_sig:
                        return copy.deepcopy(cached[2])

            def _empty_bucket():
                return {"turns": 0, "input": 0, "cache": 0, "output": 0, "duration": 0.0}

            def _add_bucket(b: dict, t_in: int, t_cache: int, t_out: int, dur: float):
                b["turns"] += 1
                b["input"] += t_in
                b["cache"] += t_cache
                b["output"] += t_out
                b["duration"] += dur

            today_b = _empty_bucket()
            period_b = _empty_bucket()
            daily_map: dict[str, dict] = {}
            for offset in range(days - 1, -1, -1):
                d_str = time.strftime("%Y-%m-%d", time.localtime(today_start_ts - offset * 86400))
                daily_map[d_str] = _empty_bucket()
            hourly_map: dict[str, dict] = {f"{h:02d}": _empty_bucket() for h in range(24)}
            model_map: dict[str, dict] = {}
            today_model_map: dict[str, dict] = {}

            for p, mtime_ns, fsize in candidate_files:
                try:
                    turns_summary = cls._parse_transcript_turns_cached(p, mtime_ns, fsize)
                    for end_ts, dur, t_in, t_cache, t_out, turn_model in turns_summary:
                        if end_ts <= 0.0 or end_ts < period_start_ts:
                            continue
                        end_tm = time.localtime(end_ts)
                        _add_bucket(period_b, t_in, t_cache, t_out, dur)

                        d_key = time.strftime("%Y-%m-%d", end_tm)
                        if d_key in daily_map:
                            _add_bucket(daily_map[d_key], t_in, t_cache, t_out, dur)

                        _add_bucket(model_map.setdefault(turn_model, _empty_bucket()), t_in, t_cache, t_out, dur)

                        if end_ts >= today_start_ts:
                            _add_bucket(today_b, t_in, t_cache, t_out, dur)
                            h_key = f"{end_tm.tm_hour:02d}"
                            if h_key in hourly_map:
                                _add_bucket(hourly_map[h_key], t_in, t_cache, t_out, dur)
                            _add_bucket(today_model_map.setdefault(turn_model, _empty_bucket()), t_in, t_cache, t_out, dur)
                except Exception:
                    continue

            def _finalize(b):
                in_total = b["input"] + b["cache"]
                hit_pct = int(round(b["cache"] * 100.0 / in_total)) if in_total > 0 else 0
                return {
                    "turns": b["turns"],
                    "input_tokens": in_total,
                    "new_input_tokens": b["input"],
                    "cache_read_tokens": b["cache"],
                    "output_tokens": b["output"],
                    "cache_hit_pct": hit_pct,
                    "duration_sec": int(round(b["duration"])),
                    "input_str": cls._format_tokens_compact(in_total),
                    "new_input_str": cls._format_tokens_compact(b["input"]),
                    "cache_str": cls._format_tokens_compact(b["cache"]),
                    "output_str": cls._format_tokens_compact(b["output"]),
                    "duration_str": cls._format_duration_compact(b["duration"]),
                }

            daily_list = [
                {"date": d_str, "label": d_str[5:], **_finalize(daily_map[d_str])}
                for d_str in sorted(daily_map.keys())
            ]
            hourly_list = [
                {"date": f"{today_str} {h_key}:00", "label": f"{h_key}:00", **_finalize(hourly_map[h_key])}
                for h_key in sorted(hourly_map.keys())
            ]
            models_list = sorted(
                [{"model": m, **_finalize(mb)} for m, mb in model_map.items()],
                key=lambda x: (x["input_tokens"] + x["output_tokens"], x["turns"]),
                reverse=True,
            )
            today_models_list = sorted(
                [{"model": m, **_finalize(mb)} for m, mb in today_model_map.items()],
                key=lambda x: (x["input_tokens"] + x["output_tokens"], x["turns"]),
                reverse=True,
            )

            result = {
                "days": days,
                "today": _finalize(today_b),
                "period": _finalize(period_b),
                "daily": daily_list,
                "today_hourly": hourly_list,
                "models": models_list,
                "today_models": today_models_list,
            }
            with cls._usage_cache_lock:
                cls._usage_cache[days] = (now_ts, cache_sig, copy.deepcopy(result))
            cls._flush_usage_disk_cache_if_dirty()
            return result

    @classmethod
    def compute_conversation_usage(cls, conv_id: str = "", title_hint: str = "") -> dict:
        """汇总指定（或最近活跃）主会话累计完成的轮次、Token 消耗与缓存命中率"""
        target_cid = (conv_id or "").strip()
        resolved_title = (title_hint or "").strip()
        if resolved_title.endswith(("...", "…")):
            resolved_title = resolved_title.rstrip(".…").strip()
        if " / " in resolved_title:
            resolved_title = resolved_title.split(" / ")[-1].strip()
        if not target_cid and DB_PATH.exists():
            try:
                with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=1.5)) as con:
                    cur = con.cursor()
                    cols = {r[1] for r in cur.execute("PRAGMA table_info(conversation_summaries);").fetchall()}
                    parent_filter = "COALESCE(parent_conversation_id, '') = ''" if "parent_conversation_id" in cols else "1=1"
                    row = None
                    if resolved_title:
                        row = cur.execute(
                            f"SELECT conversation_id, title FROM conversation_summaries WHERE {parent_filter} AND LOWER(title) = LOWER(?) ORDER BY last_modified_time DESC LIMIT 1;",
                            (resolved_title,)
                        ).fetchone()
                        if not row:
                            row = cur.execute(
                                f"SELECT conversation_id, title FROM conversation_summaries WHERE {parent_filter} AND LOWER(title) LIKE LOWER(?) ORDER BY last_modified_time DESC LIMIT 1;",
                                (f"{resolved_title[:48]}%",)
                            ).fetchone()
                        if not row:
                            row = cur.execute(
                                f"SELECT conversation_id, title FROM conversation_summaries WHERE {parent_filter} AND LOWER(title) LIKE LOWER(?) ORDER BY last_modified_time DESC LIMIT 1;",
                                (f"%{resolved_title[:48]}%",)
                            ).fetchone()
                    if not row:
                        row = cur.execute(
                            f"SELECT conversation_id, title FROM conversation_summaries WHERE {parent_filter} ORDER BY last_modified_time DESC LIMIT 1;"
                        ).fetchone()
                if row:
                    target_cid = row[0] or ""
                    resolved_title = row[1] or resolved_title
            except Exception:
                pass

        empty_res = {
            "conv_id": target_cid,
            "title": resolved_title,
            "turns": 0,
            "input_tokens": 0,
            "new_input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "cache_hit_pct": 0,
            "input_str": "0",
            "new_input_str": "0",
            "cache_str": "0",
            "output_str": "0",
            "total_str": "0",
            "duration_str": "0s",
        }
        if not target_cid:
            return empty_res

        t_path = BRAIN_DIR / target_cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not t_path.exists():
            return empty_res

        try:
            st = os.stat(t_path)
            turns_summary = cls._parse_transcript_turns_cached(str(t_path), st.st_mtime_ns, st.st_size)
            if not turns_summary:
                return empty_res

            total_turns = len(turns_summary)
            tot_in = 0
            tot_cache = 0
            tot_out = 0
            tot_dur = 0.0
            for _, dur, t_in, t_cache, t_out, _ in turns_summary:
                tot_in += t_in
                tot_cache += t_cache
                tot_out += t_out
                tot_dur += dur

            in_all = tot_in + tot_cache
            hit_pct = int(round(tot_cache * 100.0 / in_all)) if in_all > 0 else 0
            return {
                "conv_id": target_cid,
                "title": resolved_title,
                "turns": total_turns,
                "input_tokens": in_all,
                "new_input_tokens": tot_in,
                "cache_read_tokens": tot_cache,
                "output_tokens": tot_out,
                "cache_hit_pct": hit_pct,
                "input_str": cls._format_tokens_compact(in_all),
                "new_input_str": cls._format_tokens_compact(tot_in),
                "cache_str": cls._format_tokens_compact(tot_cache),
                "output_str": cls._format_tokens_compact(tot_out),
                "total_str": cls._format_tokens_compact(in_all + tot_out),
                "duration_str": cls._format_duration_compact(tot_dur),
            }
        except Exception:
            return empty_res

    def _sync_telegram_poller(self):
        """根据配置热启停 Telegram 双向远程指令轮询器"""
        try:
            custom = self.config.get("customization", {})
            tg_cfg = self.config.get("channels", {}).get("telegram", {})
            want_poller = bool(
                custom.get("tg_bot_commands_enabled", False)
                and tg_cfg.get("enabled", False)
                and str(tg_cfg.get("bot_token", "")).strip()
                and str(tg_cfg.get("chat_id", "")).strip()
            )
            if want_poller:
                token = str(tg_cfg.get("bot_token", "")).strip()
                chat_id = str(tg_cfg.get("chat_id", "")).strip()
                proxy = str(tg_cfg.get("proxy", "")).strip()
                if self._tg_poller is None or not self._tg_poller.matches_config(token, chat_id, proxy):
                    if self._tg_poller is not None:
                        self._tg_poller.stop()
                    from notifiers.telegram import TelegramCommandPoller
                    self._tg_poller = TelegramCommandPoller(token, chat_id, proxy)
                    self._tg_poller.start()
            elif self._tg_poller is not None:
                self._tg_poller.stop()
                self._tg_poller = None
        except Exception as e:
            Logger.log(f"同步 Telegram 指令轮询器异常: {e}", echo=False)

    def initialize_state_if_needed(self, pattern: str):
        """首次运行时记录现存所有会话的最大 step，避免历史消息刷屏"""
        if len(self.state.get("last_seen_steps", {})) == 0:
            Logger.log("首次启动：正在同步现有会话进度，避免历史通知轰炸...")
            count = 0
            for p in glob.glob(pattern):
                parts = Path(p).parts
                if len(parts) >= 4:
                    conv_id = parts[-4]
                    try:
                        with open(p, "r", encoding="utf-8") as f:
                            lines = f.readlines()
                        if lines:
                            last_obj = json.loads(lines[-1].strip())
                            if "step_index" in last_obj:
                                self.state["last_seen_steps"][conv_id] = last_obj["step_index"]
                                count += 1
                    except Exception:
                        pass
            save_state(self.state)
            Logger.log(f"初始化完毕，已记录 {count} 个历史会话的基准进度。")

    def dispatch_notification(self, proj_display: str, status: str, summary: str, conv_id: str = ""):
        self.config = load_config()
        custom_cfg = self.config.get("customization", {})

        # 按通知隐私与截断设置处理正文内容（系统运维与账号安全类通知不含对话正文，绝不隐藏）
        hide_content = bool(custom_cfg.get("notify_hide_content", False))
        is_system_notice = any(
            k in str(status or "")
            for k in ("远程访问地址", "额度恢复可用", "自动切换", "凭据已失效", "账号受限", "账号异常", "安全告警")
        )
        try:
            max_chars = int(custom_cfg.get("notify_max_summary_chars", 300))
        except Exception:
            max_chars = 300

        if hide_content and not is_system_notice:
            # 若末尾附带 [本轮统计]，保留统计行但不暴露对话正文
            stats_match = re.search(r"(\[本轮统计\][^\n]*)", str(summary or ""))
            summary = stats_match.group(1) if stats_match else "（已开启隐藏对话内容）"
        elif (not is_system_notice) and max_chars > 0 and len(str(summary or "")) > max_chars:
            raw_s = str(summary or "")
            stats_match = re.search(r"(\n*\[本轮统计\][^\n]*)\s*$", raw_s)
            if stats_match:
                stats_tail = stats_match.group(1).strip()
                body_part = raw_s[:stats_match.start()].rstrip()
                if len(body_part) > max_chars:
                    body_part = body_part[:max_chars].rstrip() + "..."
                summary = f"{body_part}\n\n{stats_tail}"
            else:
                summary = raw_s[:max_chars].rstrip() + "..."

        # 45 秒内容指纹去重保护（在自动切号与远程链接追加之前计算指纹，避免同一额度耗尽事件在切号冷却前后产生不同摘要绕过去重）
        now_dedup = time.time()
        dedup_key = (str(proj_display or "").strip(), str(status or "").strip(), str(summary or "").strip()[:160])
        lock = getattr(self, "_notify_lock", None)
        recent = getattr(self, "_recent_notifications", None)
        if lock is not None and recent is not None:
            with lock:
                # 清理过期记录
                expired = [k for k, ts in recent.items() if now_dedup - ts > 60.0]
                for k in expired:
                    recent.pop(k, None)
                last_ts = recent.get(dedup_key)
                if last_ts is not None and (now_dedup - last_ts) < 45.0:
                    Logger.log(f"跳过 45s 内重复通知: 工程={proj_display}, 状态={status}", echo=False)
                    return
                recent[dedup_key] = now_dedup

        # 检查是否为额度耗尽或低额度预警通知（排除「额度恢复可用」），先执行自动热切换并将提示追加到正文，再挂末尾「远程查看」URL 以防破坏 extract_remote_url()
        if ("额度" in status or "耗尽" in status) and "恢复" not in status:
            custom = self.config.get("customization", {})
            if custom.get("auto_switch_on_low_quota", True):
                now_ts = time.time()
                cooldown = custom.get("auto_switch_cooldown_sec", 60)
                if now_ts - getattr(self, "_last_auto_switch_time", 0) >= cooldown:
                    self._last_auto_switch_time = now_ts
                    try:
                        from .account_pool import get_shared_account_pool_manager
                        mgr = getattr(self, "_account_mgr", None) or get_shared_account_pool_manager()
                        sw_ok, new_acc, sw_desc = mgr.auto_switch_on_low_quota(force=True)
                        if sw_ok and new_acc:
                            summary += f"\n【已自动热切换】已免重启热切换至健康账号 {new_acc.get('email')} 接力！"
                            Logger.log(f"触发低额度自动热切换: {sw_desc}")
                        else:
                            summary += f"\n【自动切号提示】{sw_desc}"
                            Logger.log(f"自动热切换提示: {sw_desc}")
                    except Exception as sw_err:
                        Logger.log(f"自动切号异常: {sw_err}")

        # 若开启了远程网页控制，附带该任务会话的直达链接（保持位于摘要最末尾，确保所有通知渠道均可正确提取）
        if conv_id and custom_cfg.get("remote_access_enabled", False):
            try:
                from core.remote_control import RemoteController
                remote_url = RemoteController.get_remote_conv_url(conv_id=conv_id, port=int(self.config.get("lock_port", 49222)))
                if remote_url:
                    summary = f"{summary}\n\n远程查看: {remote_url}"
            except Exception:
                pass

        # 若开启“仅在反重力最小化时通知”且当前 Antigravity 处于桌面可见（未最小化）状态，则免打扰跳过推送
        custom_cfg = self.config.get("customization", {})
        if (not is_system_notice) and custom_cfg.get("notify_only_when_minimized", False):
            try:
                from core.localization import LocalizationManager
                if not LocalizationManager.is_antigravity_minimized():
                    Logger.log(f"反重力窗口当前未最小化，已免打扰跳过推送 (工程={proj_display}, 状态={status})", echo=False)
                    return
            except Exception:
                pass

        # 若开启“反重力在前台时免打扰”且当前 Antigravity 处于活动前台窗口，则跳过普通对话类推送（系统安全/账号预警/远程地址变更豁免）
        if (not is_system_notice) and custom_cfg.get("skip_notify_when_foreground", False):
            try:
                from core.localization import LocalizationManager
                if LocalizationManager.is_antigravity_foreground():
                    Logger.log(f"反重力当前处于前台活动窗口，已免打扰跳过推送 (工程={proj_display}, 状态={status})", echo=False)
                    return
            except Exception:
                pass

        active_notifiers = get_active_notifiers(self.config)
        if not active_notifiers:
            Logger.log(f"未配置或未开启任何通知渠道，跳过推送 ({status})")
            return
        Logger.log(f"正在向 {len(active_notifiers)} 个渠道分发通知: 工程={proj_display}, 状态={status}")
        for notifier in active_notifiers:
            try:
                notifier.send(proj_display, status, summary)
            except Exception as err:
                Logger.log(f"[{notifier.name}] 推送发生异常: {err}")

    def stop(self):
        """优雅停止监控引擎"""
        self._running = False
        if self._tg_poller is not None:
            try:
                self._tg_poller.stop()
            except Exception:
                pass
            self._tg_poller = None
        if self._lock:
            try:
                self._lock.release()
            except Exception:
                pass
        try:
            from .remote_control import get_auth_manager
            get_auth_manager().set_alert_callback(None)
        except Exception:
            pass

    def _on_remote_security_alert(self, client_key: str, attempts: int, lockout_sec: int):
        """远程网页端触发连续输错密码锁定时，同步向所有已启用通知渠道推送安全告警"""
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        summary = (
            f"来源 {client_key} 于 {ts} 连续输错远程访问密码 {attempts} 次，已自动触发 {lockout_sec} 秒锁定。\n"
            "若非本人操作，建议在 Telegram 发送 /kick 一键下线全部已登录设备，或发送 /setpass <新密码> 立即重置访问密码。"
        )
        self.dispatch_notification("Antigravity Orbit", "远程安全告警", summary)

    def _check_account_abnormal_alerts(self, mgr):
        """
        检测账号池中账号是否从正常态新跌入 403 受限或 EXPIRED 失效态：
        - 首次调用仅记录基线，避免服务启动时对历史异常账号重复刷屏；
        - 后续仅在状态首次转为 FORBIDDEN / RESTRICTED / EXPIRED 时发送一次精准预警（含原因分类与验证/申诉链接）。
        """
        try:
            mgr.load_pool()
            accounts = list((mgr._pool_cache or {}).get("accounts", []))
            if not hasattr(self, "_known_account_states") or self._known_account_states is None:
                self._known_account_states = {}
                for acc in accounts:
                    acc_id = str(acc.get("id") or "").strip()
                    if not acc_id:
                        continue
                    q = acc.get("quota") or {}
                    st = str(q.get("status") or acc.get("status") or "HEALTHY").upper()
                    self._known_account_states[acc_id] = st
                return

            abnormal_set = ("FORBIDDEN", "RESTRICTED", "EXPIRED")
            seen_ids = set()
            for acc in accounts:
                acc_id = str(acc.get("id") or "").strip()
                if not acc_id:
                    continue
                seen_ids.add(acc_id)
                q = acc.get("quota") or {}
                cur_st = str(q.get("status") or acc.get("status") or "HEALTHY").upper()
                prev_st = self._known_account_states.get(acc_id)
                self._known_account_states[acc_id] = cur_st

                if prev_st is None or prev_st in abnormal_set or cur_st not in abnormal_set:
                    continue

                email = acc.get("email") or acc.get("name") or acc_id
                if cur_st == "EXPIRED":
                    err_detail = str(q.get("error") or "").strip()
                    detail_line = f"\n诊断详情：{err_detail}" if err_detail else ""
                    Logger.log(f"[AccountAlert] 账号凭据新失效: {email}")
                    self.dispatch_notification(
                        "Antigravity Orbit",
                        "账号凭据已失效",
                        f"账号 {email} 登录凭据已过期失效，请在 Orbit 账号池中重新授权导入。{detail_line}",
                    )
                else:
                    fi = q.get("forbidden_info") if isinstance(q.get("forbidden_info"), dict) else None
                    if not fi:
                        try:
                            from .account_pool import AccountPoolManager
                            fi = AccountPoolManager.classify_forbidden_error(None, str(q.get("error") or ""))
                        except Exception:
                            fi = {}
                    badge = str((fi or {}).get("short_tag") or (fi or {}).get("badge") or "受限").strip()
                    title = str((fi or {}).get("title") or "账号受限 (403 Forbidden)").strip()
                    advice = str((fi or {}).get("summary") or (fi or {}).get("advice") or "").strip()
                    action_url = str((fi or {}).get("action_url") or "").strip()
                    action_label = str((fi or {}).get("action_label") or "官方处理链接").strip()
                    lines = [f"账号 {email} 新触发 403 受限：[{badge}] {title}"]
                    if advice:
                        lines.append(advice)
                    if action_url:
                        lines.append(f"{action_label}：{action_url}")
                    Logger.log(f"[AccountAlert] 账号新触发 403 ({badge}): {email}")
                    self.dispatch_notification(
                        "Antigravity Orbit",
                        f"账号受限预警 ({badge})",
                        "\n".join(lines),
                    )

            # 清理已被删除账号的状态记录
            for stale_id in list(self._known_account_states.keys()):
                if stale_id not in seen_ids:
                    self._known_account_states.pop(stale_id, None)
        except Exception as alert_err:
            Logger.log(f"账号异常状态预警检测异常: {alert_err}", echo=False)

    def _check_pool_quota_recovery(self, mgr, thresh: float):
        """
        全员耗尽后的额度恢复监测：
        - 当账号池内所有有效账号均处于耗尽/低于阈值状态时，标记 _all_accounts_exhausted=True；
        - 当处于全员耗尽状态时，定期探查非受限账号配额，一旦任意账号 5h 额度刷新恢复可用，
          自动发送「账号额度已恢复可用」通知（若当前活跃账号仍耗尽则自动无感切回该恢复账号）。
        """
        try:
            mgr.load_pool()
            accounts = list((mgr._pool_cache or {}).get("accounts", []))
            valid_accs = []
            for a in accounts:
                q = a.get("quota") or {}
                st = str(q.get("status") or "").upper()
                if st in ("EXPIRED", "FORBIDDEN", "RESTRICTED", "ERROR") or (q.get("error") and st != "EXHAUSTED"):
                    continue
                valid_accs.append(a)
            if not valid_accs:
                return

            healthy = [a for a in valid_accs if mgr.get_account_quota_pct(a) > thresh]
            if not healthy:
                if not getattr(self, "_all_accounts_exhausted", False):
                    self._all_accounts_exhausted = True
                    Logger.log("[QuotaRecovery] 账号池内可用账号已全部进入冷却，已开启额度恢复监听", echo=False)
                # 处于全员耗尽时，每 5 分钟最多低频探测 1 个已过冷却期（或无重置时间）且最久未刷新的有效账号，避免高频同 IP 探活风控
                now_ts = time.time()
                if now_ts - getattr(self, "_last_recovery_probe_ts", 0) >= 300.0:
                    self._last_recovery_probe_ts = now_ts
                    from .account_pool import AccountPoolManager
                    ready_accs = [
                        a for a in valid_accs
                        if not AccountPoolManager._is_exhausted_in_cooldown(a, now_ts=now_ts)
                    ]
                    if not ready_accs:
                        return
                    candidates = sorted(
                        ready_accs,
                        key=lambda x: int((x.get("quota") or {}).get("last_refreshed") or 0),
                    )[:1]
                    for cand in candidates:
                        try:
                            ref_ok, q_data, _ = mgr.refresh_single_account_quota(cand["id"], force_inference_check=False)
                            if ref_ok and q_data:
                                rec_pct = mgr.get_account_quota_pct({"quota": q_data})
                                if rec_pct > thresh:
                                    self._all_accounts_exhausted = False
                                    rec_email = cand.get("email") or cand.get("name") or cand["id"]
                                    Logger.log(f"[QuotaRecovery] 账号额度已恢复可用: {rec_email} (剩余约 {rec_pct:.0f}%)")
                                    self.dispatch_notification(
                                        "Antigravity Orbit",
                                        "额度恢复可用",
                                        f"账号额度已恢复可用：{rec_email}（5h 剩余约 {rec_pct:.0f}%）",
                                    )
                                    # 若当前活跃账号仍耗尽，自动无感切回已恢复的账号
                                    if self.config.get("customization", {}).get("auto_switch_on_low_quota", True):
                                        act_id = mgr.get_active_account_id()
                                        if act_id != cand["id"]:
                                            mgr.switch_account(cand["id"], toast_message=f"账号额度已恢复，已自动切换至：{rec_email}")
                                    return
                        except Exception:
                            continue
                return

            # 此前全员耗尽，现在已有账号恢复可用
            if getattr(self, "_all_accounts_exhausted", False):
                self._all_accounts_exhausted = False
                best = max(healthy, key=lambda a: mgr.get_account_quota_pct(a))
                rec_pct = mgr.get_account_quota_pct(best)
                rec_email = best.get("email") or best.get("name") or best.get("id", "")
                Logger.log(f"[QuotaRecovery] 账号额度已恢复可用: {rec_email} (剩余约 {rec_pct:.0f}%)")
                self.dispatch_notification(
                    "Antigravity Orbit",
                    "额度恢复可用",
                    f"账号额度已恢复可用：{rec_email}（5h 剩余约 {rec_pct:.0f}%）",
                )
        except Exception as rec_err:
            Logger.log(f"额度恢复监测异常: {rec_err}", echo=False)

    def _ensure_remote_tunnel_alive(self, lock_port: int):
        """守护 Cloudflare 公网隧道：优先复用原独立进程，掉线按指数退避重连，若公网地址变更则自动推送通知"""
        if getattr(self, "_tunnel_reconnecting", False):
            return
        custom = self.config.get("customization", {})
        if not (
            custom.get("remote_access_enabled", False)
            and str(custom.get("remote_access_password", "")).strip()
            and custom.get("remote_tunnel_enabled", False)
        ):
            self._tunnel_fail_count = 0
            self._tunnel_next_retry_ts = 0.0
            self._tunnel_last_err_key = ""
            return
        try:
            from core.remote_control import get_tunnel_manager
            tm = get_tunnel_manager()
            if tm.is_running(port=int(lock_port)):
                self._tunnel_fail_count = 0
                self._tunnel_next_retry_ts = 0.0
                self._tunnel_last_err_key = ""
                return
        except Exception:
            return

        now_ts = time.time()
        next_retry_ts = float(getattr(self, "_tunnel_next_retry_ts", 0.0) or 0.0)
        if next_retry_ts > now_ts:
            return

        self._tunnel_reconnecting = True

        def _schedule_backoff(err_msg: str, rate_limited: bool = False):
            fail_count = int(getattr(self, "_tunnel_fail_count", 0) or 0) + 1
            self._tunnel_fail_count = fail_count
            low = str(err_msg or "").lower()
            is_rl = bool(
                rate_limited
                or "429" in low
                or "too many requests" in low
                or "rate limit" in low
                or "限流" in str(err_msg or "")
            )
            schedule = (120, 240, 480, 900) if is_rl else (60, 120, 300, 600)
            delay_sec = schedule[min(fail_count - 1, len(schedule) - 1)]
            self._tunnel_next_retry_ts = time.time() + delay_sec
            err_key = f"{'429' if is_rl else 'err'}:{err_msg}"
            prev_key = str(getattr(self, "_tunnel_last_err_key", "") or "")
            self._tunnel_last_err_key = err_key
            # 同一 429/错误达到最大退避后降频打日志，避免刷屏，同时清晰记录下次重试间隔
            if err_key != prev_key or fail_count <= len(schedule) or fail_count % 4 == 0:
                Logger.log(
                    f"[RemoteTunnel] 自动恢复公网隧道未就绪: {err_msg}（第 {fail_count} 次失败，已退避 {delay_sec}s 后重试）",
                    echo=False,
                )

        def _worker():
            try:
                from core.remote_control import get_tunnel_manager
                res = get_tunnel_manager().start(port=int(lock_port), auto_download=False)
                if res.get("success") and res.get("remote_url"):
                    self._tunnel_fail_count = 0
                    self._tunnel_next_retry_ts = 0.0
                    self._tunnel_last_err_key = ""
                    tag = "已复用原公网隧道" if res.get("reused") else "已自动恢复公网隧道"
                    Logger.log(f"[RemoteTunnel] {tag}: {res['remote_url']}")
                    # 若未配置固定自定义域名，且本次重连导致公网临时域名发生变化，自动推送新地址给用户（正文中展示并附带快捷直达按钮）
                    if res.get("url_changed") and not str(custom.get("remote_custom_public_url", "")).strip():
                        new_url = str(res["remote_url"]).strip()
                        self.dispatch_notification(
                            "Antigravity Orbit",
                            "远程访问地址已更新",
                            f"公网隧道已自动重连，新的远程访问地址如下：\n{new_url}\n\n远程查看: {new_url}",
                        )
                else:
                    _schedule_backoff(str(res.get("message", "") or "未知原因"), rate_limited=bool(res.get("rate_limited")))
            except Exception as te:
                _schedule_backoff(f"自动恢复异常: {te}", rate_limited=False)
            finally:
                self._tunnel_reconnecting = False

        threading.Thread(target=_worker, name="OrbitTunnelWatchdog", daemon=True).start()

    _auto_update_status_lock = threading.Lock()
    _auto_update_status: dict = {
        "state": "idle",
        "last_check_time": "",
        "last_message": "",
    }

    @classmethod
    def get_auto_update_status(cls) -> dict:
        with cls._auto_update_status_lock:
            return dict(cls._auto_update_status)

    @classmethod
    def _set_auto_update_status(cls, state: str, message: str):
        with cls._auto_update_status_lock:
            cls._auto_update_status = {
                "state": state,
                "last_check_time": time.strftime("%H:%M:%S"),
                "last_message": message,
            }

    def _ensure_orbit_auto_update(self):
        """当用户开启「自动更新插件」时，定时静默检测 GitHub 新版本并在任务空闲时自动拉取更新与平滑重启"""
        custom = self.config.get("customization", {}) or {}
        enabled = bool(custom.get("orbit_auto_update", False))
        prev_enabled = getattr(self, "_prev_orbit_auto_update", False)
        self._prev_orbit_auto_update = enabled
        if not enabled or getattr(self, "_orbit_auto_updating", False):
            return

        now_ts = time.time()
        last_check = float(getattr(self, "_last_orbit_auto_update_check", 0.0))
        just_enabled = (not prev_enabled) and enabled
        # 刚手动开启立即触发；否则启动后等待 20s 首次检查，之后每 30 分钟检查一次
        if not just_enabled:
            if last_check == 0.0:
                if now_ts - float(getattr(self, "_orbit_started_at", now_ts)) < 20.0:
                    return
            elif now_ts - last_check < 1800.0:
                return

        self._last_orbit_auto_update_check = now_ts
        self._orbit_auto_updating = True
        self._set_auto_update_status("checking", "后台正在自动检查 GitHub 新版本...")

        def _worker():
            try:
                from core.localization import LocalizationManager
                from core.api_bridge import OrbitApi
                if LocalizationManager.is_any_task_running():
                    Logger.log("[AutoUpdate] 检测到任务正在执行，本次自动更新检查延后至空闲期执行", echo=False)
                    self._set_auto_update_status("deferred", "当前有任务正在运行，待空闲后自动检查更新")
                    self._last_orbit_auto_update_check = time.time() - 1740.0
                    return
                api = OrbitApi()
                chk = api.check_orbit_update()
                if not (chk and chk.get("success")):
                    self._set_auto_update_status("error", (chk or {}).get("message") or "自动检查失败")
                    return
                if not chk.get("has_update"):
                    self._set_auto_update_status("up_to_date", chk.get("message") or "当前已是最新版本")
                    return
                if LocalizationManager.is_any_task_running():
                    Logger.log("[AutoUpdate] 检测到新版本，但当前有任务正在执行，延后至空闲期自动应用", echo=False)
                    self._set_auto_update_status("deferred", f"发现新版本 ({chk.get('remote_commit', '')})，等待任务空闲后自动更新")
                    self._last_orbit_auto_update_check = time.time() - 1740.0
                    return
                remote_sha = chk.get("remote_commit", "")
                Logger.log(f"[AutoUpdate] 检测到 Orbit 新版本 ({remote_sha})，开始自动拉取并平滑重启...")
                self._set_auto_update_status("updating", f"正在自动拉取新版本 ({remote_sha})...")
                res = api.apply_orbit_update()
                if res and res.get("updated"):
                    msg = res.get("message") or "Orbit 插件已自动更新至最新版本"
                    Logger.log(f"[AutoUpdate] {msg}")
                    self._set_auto_update_status("updated", msg)
                    try:
                        LocalizationManager.show_desktop_floating_toast(f"Antigravity Orbit 自动更新：{msg}")
                    except Exception:
                        pass
                elif res and not res.get("success"):
                    err_m = res.get("message", "")
                    Logger.log(f"[AutoUpdate] 自动更新未能完成: {err_m}", echo=False)
                    self._set_auto_update_status("error", err_m or "自动更新未能完成")
                else:
                    self._set_auto_update_status("up_to_date", (res or {}).get("message") or "当前已是最新版本")
            except Exception as ue:
                Logger.log(f"[AutoUpdate] 自动更新巡检异常: {ue}", echo=False)
                self._set_auto_update_status("error", f"自动更新巡检异常: {ue}")
            finally:
                self._orbit_auto_updating = False

        threading.Thread(target=_worker, name="OrbitAutoUpdater", daemon=True).start()

    def process_conversation_transcript(self, conv_id: str, lines: list[str], now: float | None = None):
        """
        单会话增量状态机：
        - 严格过滤子代理会话；
        - 数据库存在但临时查询失败/未就绪 (info is None) 时按非空闲处理 (Fail-Closed)；
        - 双重校验 DB 递归子代理状态与 transcript 未闭合后台任务/子代理；
        - “正常完成”通知需满足空闲稳定确认窗口 (默认 4.5s)，防止子代理/后台任务唤醒间隙误发完成。
        """
        if not lines:
            return

        now_ts = time.time() if now is None else float(now)
        last_seen = self.state.get("last_seen_steps", {}).get(conv_id, -1)

        new_entries = []
        for line in reversed(lines):
            try:
                obj = json.loads(line.strip())
                s_idx = obj.get("step_index")
                if s_idx is not None and s_idx > last_seen:
                    new_entries.append(obj)
                else:
                    break
            except Exception:
                continue

        if not new_entries:
            return

        max_step = new_entries[0].get("step_index", last_seen)

        # 优先查询会话元数据，严格过滤子代理会话 (nesting_depth > 0 / parent_conversation_id / agent_name / conversation_parents)
        info = self.get_conversation_info(conv_id)
        if info and info.get("is_subagent"):
            self._pending_completions.pop(conv_id, None)
            self.state["last_seen_steps"][conv_id] = max_step
            save_state(self.state)
            return

        db_exists = DB_PATH.exists()
        # 仅当数据库不存在时才降级默认空闲；若数据库存在但读取失败/未命中记录，保守判定为未空闲 (Fail-Closed)
        is_idle = bool(info["is_idle"]) if info is not None else (not db_exists)
        proj_display = self._format_proj_display(info)

        # 1. 优先识别“等待用户提交信息 / 确认”事件 (ask_question 阻塞提问或 RequestFeedback 待审批方案)
        needs_input, input_summary = self._extract_user_input_request(new_entries, is_idle=is_idle)
        if needs_input:
            self._pending_completions.pop(conv_id, None)
            Logger.log(f"检测到需要用户提交信息！会话={conv_id[:8]}, 工程={proj_display}, Step={max_step}")
            self.dispatch_notification(proj_display, "等待您提交信息", input_summary, conv_id=conv_id)
            self.state["last_seen_steps"][conv_id] = max_step
            save_state(self.state)
            return

        # 2. 仅在最近一次 USER_INPUT 之后寻找主任务模型最终的无工具纯文本回复
        target_response = None
        for entry in new_entries:
            src = entry.get("source")
            mtype = entry.get("type")
            if mtype == "USER_INPUT" or src == "USER":
                break
            calls = entry.get("tool_calls", [])
            cnt = entry.get("content", "").strip()
            if src == "MODEL" and mtype == "PLANNER_RESPONSE" and len(calls) == 0 and len(cnt) >= 2:
                target_response = cnt
                break

        custom = self.config.get("customization", {}) or {}
        auto_switch_enabled = custom.get("auto_switch_on_low_quota", True)

        if target_response:
            # 防线 1：数据库级别未完全空闲或存在活跃后代子代理
            if not is_idle:
                self._pending_completions.pop(conv_id, None)
                return

            # 防线 2：transcript 级别存在尚未完成/未回收的后台任务或子代理
            has_pending_work, pending_reason = self._has_pending_turn_work(
                lines,
                conv_id=conv_id,
                db_info_fn=self.get_conversation_info if db_exists else None,
            )
            if has_pending_work:
                self._pending_completions.pop(conv_id, None)
                if not hasattr(self, "_last_pending_skip_log") or self._last_pending_skip_log is None:
                    self._last_pending_skip_log = {}
                skip_sig = (max_step, pending_reason)
                if self._last_pending_skip_log.get(conv_id) != skip_sig:
                    self._last_pending_skip_log[conv_id] = skip_sig
                    Logger.log(f"跳过完成通知（仍有未结束子代理或后台任务）: 会话={conv_id[:8]}, {pending_reason}", echo=False)
                return
            if hasattr(self, "_last_pending_skip_log") and self._last_pending_skip_log:
                self._last_pending_skip_log.pop(conv_id, None)

            # 若主回复内容明确提示需要用户登录/确认/提交信息（且以问号或确认请求结尾），立即归类为“等待您提交信息”
            tail_txt = target_response[-180:]
            asks_user_action = bool(re.search(
                r'(?:请(?:您)?(?:提供|提交|输入|确认|选择|登录|完成(?:登录|验证|支付)|回复|告知)|需要(?:您|你)(?:提供|提交|确认|登录|完成))',
                tail_txt
            )) and (tail_txt.rstrip().endswith(("？", "?", "：")) or "登录" in tail_txt or "验证码" in tail_txt or "确认" in tail_txt)

            if asks_user_action:
                self._pending_completions.pop(conv_id, None)
                Logger.log(f"检测到需要用户提交信息！会话={conv_id[:8]}, 工程={proj_display}, Step={max_step}")
                self.dispatch_notification(proj_display, "等待您提交信息", target_response, conv_id=conv_id)
            else:
                # 防线 3：空闲稳定确认窗口（防 /goal、子代理消息唤醒或后台任务启动瞬间的短暂空闲抖动）
                confirm_sec = max(0.0, float(custom.get("completion_confirm_sec", 4.5)))
                if confirm_sec > 0:
                    pend = self._pending_completions.get(conv_id)
                    if pend is None or pend[0] != max_step:
                        self._pending_completions[conv_id] = (max_step, now_ts)
                        return
                    if (now_ts - pend[1]) < confirm_sec:
                        return
                self._pending_completions.pop(conv_id, None)

                Logger.log(f"检测到主任务完成！会话={conv_id[:8]}, 工程={proj_display}, Step={max_step}")
                stats_line = self._compute_turn_stats(lines, max_step)
                final_summary = f"{target_response}\n\n{stats_line}" if stats_line else target_response
                self.dispatch_notification(proj_display, "正常完成", final_summary, conv_id=conv_id)

            self.state["last_seen_steps"][conv_id] = max_step
            save_state(self.state)
        else:
            # 如果主会话或子代理仍处于活跃执行中，切勿打扰，等待完全结束或中断
            if not is_idle:
                self._pending_completions.pop(conv_id, None)
                return

            has_pending_work, _ = self._has_pending_turn_work(
                lines,
                conv_id=conv_id,
                db_info_fn=self.get_conversation_info if db_exists else None,
            )
            if has_pending_work:
                self._pending_completions.pop(conv_id, None)
                return

            error_entries = [
                e for e in new_entries
                if e.get("status") == "ERROR" or e.get("type") == "ERROR_MESSAGE"
            ]

            if error_entries:
                is_quota = False
                error_text = ""
                for entry in error_entries:
                    cnt = (entry.get("content") or "")
                    if QUOTA_ERROR_REGEX.search(cnt):
                        is_quota = True
                        error_text = cnt
                        break
                    elif not error_text:
                        error_text = cnt

                p_name = (info.get("project_name") or info.get("title") or "默认工程") if info else "默认工程"

                notify_quota_on = bool(self.config.get("notify_on_quota_exhausted", False) or custom.get("notify_on_quota_exhausted", False))
                if is_quota and (notify_quota_on or auto_switch_enabled):
                    if now_ts - self.last_quota_alerts.get(conv_id, 0) >= 600:
                        self.last_quota_alerts[conv_id] = now_ts
                        Logger.log(f"检测到额度耗尽！会话={conv_id[:8]}, 工程={p_name}, Step={max_step}")
                        if notify_quota_on:
                            self.dispatch_notification(p_name, "任务中断：额度已耗尽", error_text or "模型限额已达上限，任务暂停执行。", conv_id=conv_id)
                        elif auto_switch_enabled:
                            cooldown = float(custom.get("auto_switch_cooldown_sec", 60))
                            if now_ts - getattr(self, "_last_auto_switch_time", 0) >= cooldown:
                                self._last_auto_switch_time = now_ts
                                try:
                                    from .account_pool import get_shared_account_pool_manager
                                    mgr = getattr(self, "_account_mgr", None) or get_shared_account_pool_manager()
                                    sw_ok, new_acc, sw_desc = mgr.auto_switch_on_low_quota(force=True)
                                    Logger.log(f"静默触发额度耗尽自动热切换: {sw_desc}")
                                except Exception as sw_err:
                                    Logger.log(f"静默自动切号异常: {sw_err}")
                elif error_text and (self.config.get("notify_on_error", False) or custom.get("notify_on_error", False)):
                    Logger.log(f"检测到任务执行异常！会话={conv_id[:8]}, 工程={p_name}, Step={max_step}")
                    self.dispatch_notification(p_name, "任务中断：执行异常", error_text[:300], conv_id=conv_id)

            self._pending_completions.pop(conv_id, None)
            self.state["last_seen_steps"][conv_id] = max_step
            save_state(self.state)

    def run_loop(self):
        lock_port = self.config.get("lock_port", 49222)
        api_bridge = None
        try:
            from .api_bridge import OrbitApi
            api_bridge = OrbitApi()
        except Exception as e:
            Logger.log(f"初始化嵌入式 OrbitApi 异常: {e}", echo=False)
        self._lock = SingleInstanceLock(lock_port, notify_callback=self.dispatch_notification, api_bridge=api_bridge)
        if not self._lock.acquire():
            Logger.log(f"服务已在运行中 (端口 {lock_port} 被占用)，当前进程退出。")
            return

        from .config import BASE_DIR
        pid_file = BASE_DIR / ".daemon.pid"
        try:
            pid_file.parent.mkdir(parents=True, exist_ok=True)
            pid_file.write_text(str(os.getpid()), encoding="utf-8")
        except Exception:
            pass

        Logger.log(f"Antigravity 监控引擎已启动 (监听端口: {lock_port})，正在监听任务事件...")

        # 绑定远程登录防爆破告警回调（触发 5 次输错锁定时同步推送到通知渠道）
        try:
            from .remote_control import get_auth_manager
            get_auth_manager().set_alert_callback(self._on_remote_security_alert)
        except Exception:
            pass

        # 记录初始账号状态基线（仅对运行期间新发生的 403 / 失效进行主动推送）
        try:
            from .account_pool import get_shared_account_pool_manager
            if not hasattr(self, "_account_mgr") or not self._account_mgr:
                self._account_mgr = get_shared_account_pool_manager()
            self._check_account_abnormal_alerts(self._account_mgr)
        except Exception:
            pass

        # 若此前已开启公网隧道，启动时立即复用原独立进程或自动恢复
        try:
            self._ensure_remote_tunnel_alive(int(lock_port))
        except Exception as tun_err:
            Logger.log(f"[RemoteTunnel] 启动守护检测异常: {tun_err}", echo=False)

        pattern = str(BRAIN_DIR / "*" / ".system_generated" / "logs" / "transcript.jsonl")
        self.initialize_state_if_needed(pattern)

        def _sleep_and_watch_staged(sec: float):
            sleep_sec = float(sec or 3.0)
            try:
                from core.localization import LocalizationManager
                if LocalizationManager.has_staged_asar():
                    deadline = time.time() + max(0.25, sleep_sec)
                    while self._running and time.time() < deadline:
                        c_ok, c_msg = LocalizationManager.commit_staged_asar_if_idle()
                        if c_ok:
                            Logger.log(f"【补丁秒级生效】{c_msg}")
                            break
                        time.sleep(min(0.25, max(0.05, deadline - time.time())))
                    return
            except Exception:
                pass
            time.sleep(sleep_sec)

        try:
            while self._running:
                try:
                    # 重新载入最新配置（支持热更新）
                    self.config = load_config()
                    self._sync_telegram_poller()
                    if not self.config.get("enabled", True):
                        _sleep_and_watch_staged(self.config.get("scan_interval", 3.0))
                        continue

                    now_ts = time.time()

                    # 1. 检测是否有长任务完成后待执行的平滑热重载（零中断长任务智能接力，互斥防重）
                    try:
                        from .account_pool import AccountPoolManager
                        if AccountPoolManager.has_pending_reload():
                            r_ok, r_desc = AccountPoolManager.execute_pending_reload_if_idle()
                            if r_ok:
                                Logger.log(f"【零中断长任务接力】长任务已结束并进入空闲，后台会话已平滑热重载生效: {r_desc}")
                    except Exception as p_err:
                        Logger.log(f"零中断待重载巡检异常: {p_err}", echo=False)

                    # 1a. 若存在待提交的暂存补丁包 (app.asar.new)，在客户端退出后 1~2 秒内立即原子替换，消除 30 秒巡检空窗期
                    try:
                        from core.localization import LocalizationManager
                        c_ok, c_msg = LocalizationManager.commit_staged_asar_if_idle()
                        if c_ok:
                            Logger.log(f"【补丁秒级生效】{c_msg}")
                    except Exception:
                        pass

                    # 1b. 自动更新后补丁丢失自愈巡检 + 公网隧道 30 秒掉线守护重连 + 插件自动更新检测
                    if now_ts - getattr(self, "_last_patch_heal_check", 0) >= 30.0:
                        self._last_patch_heal_check = now_ts
                        self._ensure_remote_tunnel_alive(int(lock_port))
                        self._ensure_orbit_auto_update()
                        try:
                            from core.localization import LocalizationManager
                            healed, heal_msg = LocalizationManager.auto_heal_if_updated(self.config)
                            if healed:
                                Logger.log(f"【补丁无感自愈】{heal_msg}")
                        except Exception as h_err:
                            Logger.log(f"补丁自愈巡检异常: {h_err}", echo=False)
                    elif bool(self.config.get("customization", {}).get("orbit_auto_update", False)) and not getattr(self, "_prev_orbit_auto_update", False):
                        self._ensure_orbit_auto_update()

                    # 1c. 每小时自动清理超过 7 天的远程网页上传临时附件
                    if now_ts - getattr(self, "_last_upload_clean_ts", 0) >= 3600.0:
                        self._last_upload_clean_ts = now_ts
                        try:
                            from core.storage import StorageManager
                            cnt_rm, _ = StorageManager.cleanup_expired_remote_uploads(max_age_days=7.0)
                            if cnt_rm > 0:
                                Logger.log(f"[Storage] 已自动清理 {cnt_rm} 个过期远程上传附件", echo=False)
                        except Exception:
                            pass

                    # 1d. 侧边栏英文对话标题自动生成中文（每 12 秒轻量化巡检，实时生效）
                    custom_title_cfg = self.config.get("customization", {})
                    if custom_title_cfg.get("auto_chinese_conv_titles", False) and (now_ts - getattr(self, "_last_zh_title_sync_ts", 0) >= 12.0):
                        self._last_zh_title_sync_ts = now_ts
                        try:
                            from core.remote_control import RemoteController
                            lang_pref = str(custom_title_cfg.get("language") or "zh-CN")
                            t_res = RemoteController.sync_chinese_conversation_titles(
                                limit=25,
                                force_existing=False,
                                traditional=(lang_pref == "zh-TW"),
                            )
                            if t_res.get("converted", 0) > 0:
                                Logger.log(f"【中文标题】{t_res.get('message')}", echo=False)
                        except Exception:
                            pass

                    # 2. 定期活跃账号额度巡检与低额度自动无感切号
                    custom = self.config.get("customization", {})
                    auto_switch_enabled = custom.get("auto_switch_on_low_quota", True)
                    if auto_switch_enabled:
                        thresh = float(custom.get("low_quota_threshold_pct", 10))
                        cooldown = float(custom.get("auto_switch_cooldown_sec", 60))

                        # 2a. 本地进程级秒级实时配额嗅探 (每 15 秒通过本地回环 GetUserStatus 读取实时模型剩余比例，零外网开销)
                        if now_ts - getattr(self, "_last_live_ls_poll_time", 0) >= 15.0:
                            self._last_live_ls_poll_time = now_ts
                            try:
                                from core.localization import LocalizationManager
                                from .account_pool import get_shared_account_pool_manager
                                ls_info = LocalizationManager.get_live_language_server_info()
                                if ls_info and isinstance(ls_info.get("user_status"), dict):
                                    us = ls_info["user_status"]
                                    configs = us.get("cascadeModelConfigData", {}).get("clientModelConfigs", [])
                                    min_live_pct = 100.0
                                    for c in configs:
                                        q_info = c.get("quotaInfo")
                                        if isinstance(q_info, dict) and "remainingFraction" in q_info:
                                            frac = float(q_info.get("remainingFraction", 1.0))
                                            min_live_pct = min(min_live_pct, max(0.0, min(100.0, frac * 100.0)))
                                        elif isinstance(q_info, dict) and q_info.get("resetTime"):
                                            min_live_pct = 0.0
                                    if min_live_pct <= thresh and (now_ts - getattr(self, "_last_auto_switch_time", 0) >= cooldown):
                                        self._last_auto_switch_time = now_ts
                                        if not hasattr(self, "_account_mgr") or not self._account_mgr:
                                            self._account_mgr = get_shared_account_pool_manager()
                                        # 周期实时配额巡检绝不强行打断运行中任务（防止某未用模型桶为 0% 时误杀正在跑的另一模型任务），
                                        # 空闲时秒切、忙碌时自动排队待空闲零中断接力；仅真实 429 报错才触发强制切换+续跑
                                        is_zero_exhausted = (min_live_pct <= 0.0)
                                        sw_ok, new_acc, sw_desc = self._account_mgr.auto_switch_on_low_quota(
                                            threshold_pct=thresh,
                                            force=is_zero_exhausted,
                                            allow_interrupt=False,
                                            mark_exhausted=False,
                                        )
                                        if sw_ok and new_acc:
                                            Logger.log(f"【实时进程额度预警】反重力当前账号额度已降至 ({min_live_pct:.0f}% <= {thresh:.0f}%)，{sw_desc}")
                            except Exception:
                                pass

                        # 2b. 活跃账号配额同步巡检 (每 120 秒优先走本地 language_server 回环零外网同步；仅当本地不可用时降级远端且关闭推理探活)
                        poll_interval = 120.0
                        if now_ts - getattr(self, "_last_quota_poll_time", 0) >= poll_interval:
                            self._last_quota_poll_time = now_ts
                            try:
                                from .account_pool import get_shared_account_pool_manager
                                if not hasattr(self, "_account_mgr") or not self._account_mgr:
                                    self._account_mgr = get_shared_account_pool_manager()
                                mgr = self._account_mgr
                                active_id = mgr.get_active_account_id()
                                if active_id:
                                    ref_ok, quota_data = False, None
                                    try:
                                        from core.localization import LocalizationManager
                                        if LocalizationManager.is_running():
                                            ref_ok, quota_data, _ = mgr.refresh_active_account_from_local_ls(active_id)
                                    except Exception:
                                        ref_ok, quota_data = False, None
                                    if not ref_ok:
                                        ref_ok, quota_data, _ = mgr.refresh_single_account_quota(active_id, force_inference_check=False)
                                    if ref_ok and quota_data:
                                        pct = mgr.get_account_quota_pct({"quota": quota_data})
                                        if pct <= thresh:
                                            if now_ts - getattr(self, "_last_auto_switch_time", 0) >= cooldown:
                                                self._last_auto_switch_time = now_ts
                                                sw_ok, new_acc, sw_desc = mgr.auto_switch_on_low_quota(
                                                    threshold_pct=thresh,
                                                    force=False,
                                                    allow_interrupt=False,
                                                    mark_exhausted=False,
                                                )
                                                if sw_ok and new_acc:
                                                    Logger.log(f"【智能额度预警】当前账号额度已降至阈值 ({pct:.0f}% <= {thresh:.0f}%)，{sw_desc}")
                                self._check_pool_quota_recovery(mgr, thresh)
                            except Exception as q_err:
                                Logger.log(f"自动额度巡检异常: {q_err}", echo=False)

                    # 2c. 账号池异常预警检测（不受 auto_switch_on_low_quota 开关限制，每 120 秒巡检一次）
                    if now_ts - getattr(self, "_last_abnormal_alert_poll_time", 0) >= 120.0:
                        self._last_abnormal_alert_poll_time = now_ts
                        try:
                            from .account_pool import get_shared_account_pool_manager
                            if not hasattr(self, "_account_mgr") or not self._account_mgr:
                                self._account_mgr = get_shared_account_pool_manager()
                            self._check_account_abnormal_alerts(self._account_mgr)
                        except Exception as ab_err:
                            Logger.log(f"账号异常状态巡检异常: {ab_err}", echo=False)

                    active_notifiers = get_active_notifiers(self.config)
                    if not active_notifiers and not auto_switch_enabled:
                        _sleep_and_watch_staged(self.config.get("scan_interval", 3.0))
                        continue

                    now = time.time()
                    for p in glob.glob(pattern):
                        try:
                            st = os.stat(p)
                            # 只扫描 24 小时内活跃的文件
                            if now - st.st_mtime > 86400:
                                continue

                            parts = Path(p).parts
                            if len(parts) < 4:
                                continue
                            conv_id = parts[-4]
                            sig = (st.st_mtime_ns, st.st_size)
                            if self._seen_file_sig.get(p) == sig and conv_id not in self._pending_completions:
                                continue
                            with open(p, "r", encoding="utf-8", errors="replace") as f:
                                lines = f.readlines()
                            self._seen_file_sig[p] = sig
                            if not lines:
                                continue
                            self.process_conversation_transcript(conv_id, lines, now=now)

                        except Exception as e:
                            Logger.log(f"扫描异常: {e}", echo=False)

                except Exception as loop_err:
                    Logger.log(f"主循环保护捕获异常: {loop_err}", echo=False)

                _sleep_and_watch_staged(self.config.get("scan_interval", 3.0))
        finally:
            if self._tg_poller is not None:
                try:
                    self._tg_poller.stop()
                except Exception:
                    pass
                self._tg_poller = None
            try:
                if pid_file.exists():
                    pid_file.unlink()
            except Exception:
                pass
            if self._lock:
                try:
                    self._lock.release()
                except Exception:
                    pass
