"""
Antigravity Orbit 独立第三方模型 Coding Agent 引擎 (CustomAgentManager)

核心安全与隔离铁律：
1. 物理级零耦合：严禁导入或访问 AccountPoolManager、StoredToken、Google OAuth 凭据、
   language_server.exe、~/.gemini/antigravity 数据库或任何反重力原生会话文件；
2. 零凭证泄露：仅使用用户在 Orbit 设置中显式填写的第三方 API Key 向对应 Base URL 发请求；
   子进程执行命令时自动剥离任何可能含 Google / Gemini / Antigravity / Orbit 敏感环境变量；
3. 项目目录沙箱：所有文件读写与搜索严格限定在当前选中项目目录内，并显式拒绝访问凭据与 Orbit/Gemini 配置目录；
4. 命令审批门禁：终端命令 (run_command) 默认需用户明确批准才执行，支持在当前会话按需切换为自动放行。
"""

import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from .config import get_canonical_config_file, load_config, save_config
from .utils import Logger


CUSTOM_MODEL_PREFIX = "custom::"
CUSTOM_CONV_PREFIX = "custom_"
VALID_THINKING_EFFORTS = ("auto", "off", "low", "medium", "high")
ANTHROPIC_THINKING_BUDGETS = {
    "low": 2048,
    "medium": 6144,
    "high": 16384,
}

# 严禁第三方模型读写或搜索的敏感目录名与文件名（小写比对）
BLOCKED_DIR_NAMES = frozenset({
    ".gemini",
    "antigravity-orbit",
    ".antigravity-orbit",
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
})
BLOCKED_FILE_NAMES = frozenset({
    "accounts.json",
    ".remote_salt",
    "remote_tunnel.json",
    "remote_audit.json",
    "conversation_summaries.db",
    "state.vscdb",
    "watch_state.json",
})
# 遍历/搜索跳过的大型或元数据目录
SKIP_WALK_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".idea",
    ".vs",
})
# 子进程执行命令时必须剔除的环境变量前缀/关键字（防任何凭据泄漏给第三方模型输出）
SENSITIVE_ENV_KEYWORDS = (
    "ANTIGRAVITY",
    "GEMINI",
    "GOOGLE_API",
    "GOOGLE_AUTH",
    "GOOGLE_OAUTH",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "CLOUDCODE",
    "CODEIUM",
    "ORBIT_",
)

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "list_dir",
        "description": "列出当前项目目录下指定相对路径的文件和子目录。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "相对于项目根目录的路径，默认为 '.'",
                }
            },
            "required": [],
        },
    },
    {
        "name": "read_file",
        "description": "读取当前项目内的文本文件内容（带行号）。每次最多读取 400 行。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对于项目根目录的文件路径"},
                "start_line": {"type": "integer", "description": "起始行号（从 1 开始），默认 1"},
                "end_line": {"type": "integer", "description": "结束行号（含），默认 300"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "在当前项目内创建新文件或覆写已有文件的完整内容（自动创建父目录）。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对于项目根目录的文件路径"},
                "content": {"type": "string", "description": "完整的文件文本内容"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "对当前项目内已有文件执行精确字符串替换（old_text 必须唯一匹配）。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对于项目根目录的文件路径"},
                "old_text": {"type": "string", "description": "要被替换的原始精确文本片段"},
                "new_text": {"type": "string", "description": "替换后的新文本片段"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    {
        "name": "search_code",
        "description": "在当前项目内按关键词（不区分大小写）全文搜索代码文件，返回匹配文件路径与行号。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词或子串"},
                "path": {"type": "string", "description": "限定搜索的相对子目录，默认为 '.'"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "run_command",
        "description": "在当前项目根目录执行终端命令（如跑测试、查看 git 状态、构建脚本）。受安全审批策略约束。",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令行字符串"},
            },
            "required": ["command"],
        },
    },
]


def is_custom_model_id(model_id: str) -> bool:
    return str(model_id or "").startswith(CUSTOM_MODEL_PREFIX)


def is_custom_conv_id(conv_id: str) -> bool:
    return str(conv_id or "").startswith(CUSTOM_CONV_PREFIX)


def make_custom_model_id(provider_id: str, model_name: str) -> str:
    return f"{CUSTOM_MODEL_PREFIX}{str(provider_id).strip()}::{str(model_name).strip()}"


def parse_custom_model_id(model_id: str) -> Tuple[str, str]:
    raw = str(model_id or "")
    if not raw.startswith(CUSTOM_MODEL_PREFIX):
        return "", ""
    rest = raw[len(CUSTOM_MODEL_PREFIX):]
    pid, sep, mname = rest.partition("::")
    if not sep or not pid or not mname:
        return "", ""
    return pid.strip(), mname.strip()


def normalize_openai_endpoint(base_url: str) -> str:
    u = str(base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    if u.lower().endswith("/chat/completions"):
        return u
    parsed = urllib.parse.urlparse(u)
    if not parsed.path or parsed.path == "/":
        return f"{u}/v1/chat/completions"
    return f"{u}/chat/completions"


def normalize_anthropic_endpoint(base_url: str) -> str:
    u = str(base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    if u.lower().endswith("/messages"):
        return u
    parsed = urllib.parse.urlparse(u)
    if not parsed.path or parsed.path == "/":
        return f"{u}/v1/messages"
    return f"{u}/messages"


def normalize_models_endpoint(base_url: str, protocol: str = "openai") -> str:
    """推导 OpenAI / Anthropic 兼容服务商的模型列表接口 URL (/v1/models 或 /models)"""
    u = str(base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    low = u.lower()
    if low.endswith("/chat/completions"):
        u = u[: -len("/chat/completions")]
    elif low.endswith("/messages"):
        u = u[: -len("/messages")]
    elif low.endswith("/models"):
        return u
    u = u.rstrip("/")
    parsed = urllib.parse.urlparse(u)
    if not parsed.path or parsed.path == "/":
        return f"{u}/v1/models"
    return f"{u}/models"


def is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").strip().lower()
        return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
    except Exception:
        return False


def _default_sdk_user_agent(protocol: str = "openai") -> str:
    """使用标准 SDK User-Agent，避免 Cloudflare / API 网关拦截 python-requests 默认 UA 导致 HTTP 520/403"""
    return "Anthropic/JS 0.34.0" if str(protocol or "").lower() == "anthropic" else "OpenAI/JS 4.77.0"


def _request_with_safe_proxy(method: str, url: str, proxy_url: str = "", **kwargs):
    """
    发起第三方 HTTP 请求：
    - 自动补全标准 SDK User-Agent，规避 Cloudflare/网关对 python-requests UA 的异常拦截（HTTP 520）；
    - 若目标为本机回环地址 (Ollama / LM Studio 等) 且未显式指定专属代理，则强制禁用系统代理
      (trust_env=False)，防止本机 Clash/v2rayN 劫持 127.0.0.1 导致 502；
    - 遇到系统代理抖动/断连 (ProxyError / RemoteDisconnected) 时自动降级直连或短重试 1 次，大幅提升本地稳定性；
    - 绝不注入任何 Google/Orbit 凭据。
    """
    hdrs = dict(kwargs.get("headers") or {})
    if not any(k.lower() == "user-agent" for k in hdrs):
        proto_hint = "anthropic" if any(k.lower() == "anthropic-version" for k in hdrs) else "openai"
        hdrs["User-Agent"] = _default_sdk_user_agent(proto_hint)
    kwargs["headers"] = hdrs

    proxies = _normalize_proxy_dict(proxy_url)

    def _do_direct():
        sess = requests.Session()
        sess.trust_env = False
        try:
            return sess.request(method, url, **kwargs)
        finally:
            sess.close()

    if not proxies and is_loopback_url(url):
        return _do_direct()

    def _do_default():
        if method.upper() == "GET":
            return requests.get(url, proxies=proxies, **kwargs)
        return requests.post(url, proxies=proxies, **kwargs)

    try:
        return _do_default()
    except requests.exceptions.ProxyError:
        # 未强制指定专属代理时，若系统代理断连/拒绝，立即自动回退直连
        if not proxies:
            return _do_direct()
        time.sleep(0.4)
        return _do_default()
    except (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError):
        time.sleep(0.4)
        try:
            return _do_default()
        except Exception:
            if not proxies:
                return _do_direct()
            raise


def normalize_thinking_effort(val: Any) -> str:
    s = str(val or "auto").strip().lower()
    return s if s in VALID_THINKING_EFFORTS else "auto"


def _decode_process_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for enc in ("gbk", "cp936", "mbcs"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _normalize_proxy_dict(proxy_url: str) -> Optional[Dict[str, str]]:
    p = str(proxy_url or "").strip()
    if not p:
        return None
    if p.isdigit():
        p = f"http://127.0.0.1:{p}"
    elif "://" not in p:
        p = f"http://{p}"
    if p.startswith("socks5://"):
        p = "socks5h://" + p[len("socks5://"):]
    return {"http": p, "https": p}


def sanitize_subprocess_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """构造脱敏子进程环境：剔除任何可能包含 Google / Antigravity / Orbit 凭据的环境变量"""
    src = dict(base_env if base_env is not None else os.environ)
    clean: Dict[str, str] = {}
    for k, v in src.items():
        ku = str(k).upper()
        if any(bad in ku for bad in SENSITIVE_ENV_KEYWORDS):
            continue
        clean[k] = v
    return clean


def _is_sensitive_path(path: Path) -> bool:
    for part in path.parts:
        low = part.lower()
        if low in BLOCKED_DIR_NAMES:
            return True
    if path.name.lower() in BLOCKED_FILE_NAMES:
        return True
    return False


def resolve_jailed_path(workspace_root: Path, rel_path: str) -> Tuple[Optional[Path], str]:
    """严格将文件路径限定在项目根目录内，阻断目录穿越与敏感凭据文件访问"""
    if not workspace_root or not workspace_root.exists() or not workspace_root.is_dir():
        return None, "未绑定有效的本地项目目录，无法访问文件"
    root_res = workspace_root.resolve()
    raw = str(rel_path or ".").strip() or "."
    try:
        cand = Path(raw)
        if not cand.is_absolute():
            cand = root_res / cand
        target = cand.resolve()
        target.relative_to(root_res)
    except Exception:
        return None, f"安全拦截：禁止访问项目目录之外的路径 ({raw})"

    if _is_sensitive_path(target):
        return None, f"安全拦截：禁止第三方模型访问敏感配置或凭据路径 ({raw})"
    return target, ""


def _build_system_prompt(workspace_path: str) -> str:
    ws_hint = f"当前工作区目录：{workspace_path}" if workspace_path else "当前未绑定项目目录（仅对话模式，不可读写本地文件）"
    return (
        "你是一个务实、严谨的高级软件工程助手，正在用户本地项目目录中协助开发。\n"
        f"{ws_hint}\n"
        "工作规范：\n"
        "1. 修改代码前先使用 list_dir / search_code / read_file 核查真实代码，严禁臆造不存在的文件或接口；\n"
        "2. 局部改动优先使用 edit_file，新建或整体重写使用 write_file；\n"
        "3. 需要运行测试或验证命令时使用 run_command（用户开启审批时会等待确认）；\n"
        "4. 回复简洁清晰，使用中文说明改动点与验证结果。"
    )


class CustomAgentManager:
    """独立第三方 API 配置管理、模型列表、安全工具沙箱与多轮 Agent 会话调度器"""

    MAX_AGENT_STEPS = 16
    MAX_TOOL_OUTPUT_CHARS = 16000
    DEFAULT_CMD_TIMEOUT = 60

    def __init__(self):
        self._lock = threading.RLock()
        self._active_runs: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def get_chats_dir() -> Path:
        d = get_canonical_config_file().parent / "custom_chats"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ------------------------------------------------------------------
    # 1. 第三方 Provider 配置读写与连通性测试
    # ------------------------------------------------------------------
    @staticmethod
    def _sanitize_provider(item: Dict[str, Any], keep_secret: bool = True) -> Dict[str, Any]:
        pid = str(item.get("id") or "").strip() or f"prov_{uuid.uuid4().hex[:8]}"
        name = str(item.get("name") or "").strip() or "第三方 API"
        proto = str(item.get("protocol") or "openai").strip().lower()
        if proto not in ("openai", "anthropic"):
            proto = "openai"
        base_url = str(item.get("base_url") or "").strip()
        api_key = str(item.get("api_key") or "").strip()
        proxy = str(item.get("proxy") or "").strip()
        enabled = bool(item.get("enabled", True))
        raw_models = item.get("models")
        models: List[str] = []
        if isinstance(raw_models, str):
            for tok in re.split(r"[\r\n,;]+", raw_models):
                t = tok.strip()
                if t and t not in models:
                    models.append(t)
        elif isinstance(raw_models, list):
            for tok in raw_models:
                t = str(tok or "").strip()
                if t and t not in models:
                    models.append(t)
        out = {
            "id": pid,
            "name": name,
            "protocol": proto,
            "base_url": base_url,
            "models": models,
            "enabled": enabled,
            "proxy": proxy,
        }
        if keep_secret:
            out["api_key"] = api_key
        else:
            out["has_api_key"] = bool(api_key)
            out["api_key_masked"] = (
                f"{api_key[:4]}...{api_key[-4:]}" if len(api_key) > 10 else ("***" if api_key else "")
            )
        return out

    @classmethod
    def get_providers(cls, include_secrets: bool = False) -> List[Dict[str, Any]]:
        cfg = load_config()
        raw_list = (cfg.get("customization") or {}).get("custom_api_providers") or []
        if not isinstance(raw_list, list):
            return []
        return [
            cls._sanitize_provider(p, keep_secret=include_secrets)
            for p in raw_list
            if isinstance(p, dict)
        ]

    @classmethod
    def get_default_approval_mode(cls) -> str:
        cfg = load_config()
        mode = str((cfg.get("customization") or {}).get("custom_agent_command_approval") or "ask").strip().lower()
        return "auto" if mode == "auto" else "ask"

    @classmethod
    def get_default_thinking_effort(cls) -> str:
        cfg = load_config()
        return normalize_thinking_effort((cfg.get("customization") or {}).get("custom_agent_thinking_effort") or "auto")

    @classmethod
    def save_providers(
        cls,
        providers: List[Dict[str, Any]],
        command_approval_mode: Optional[str] = None,
        thinking_effort: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not isinstance(providers, list):
            return {"success": False, "message": "无效的提供商列表"}
        existing_map = {p["id"]: p for p in cls.get_providers(include_secrets=True)}
        cleaned: List[Dict[str, Any]] = []
        for raw in providers:
            if not isinstance(raw, dict):
                continue
            item = cls._sanitize_provider(raw, keep_secret=True)
            # 若前端未修改密钥（传空或占位符），保留原已存储密钥
            in_key = str(raw.get("api_key") or "").strip()
            if (not in_key or in_key == "__KEEP__" or in_key == "__REDACTED__") and item["id"] in existing_map:
                if not raw.get("clear_api_key"):
                    item["api_key"] = existing_map[item["id"]].get("api_key", "")
            if not item["base_url"]:
                return {"success": False, "message": f"服务商「{item['name']}」缺少 Base URL"}
            if not item["models"]:
                return {"success": False, "message": f"服务商「{item['name']}」至少需要填写 1 个模型名称"}
            cleaned.append(item)

        cfg = load_config()
        cust = cfg.setdefault("customization", {})
        cust["custom_api_providers"] = cleaned
        if command_approval_mode in ("ask", "auto"):
            cust["custom_agent_command_approval"] = command_approval_mode
        if thinking_effort is not None:
            cust["custom_agent_thinking_effort"] = normalize_thinking_effort(thinking_effort)
        try:
            save_config(cfg)
        except Exception as err:
            return {"success": False, "message": f"保存配置文件失败：{err}"}
        return {
            "success": True,
            "message": f"已保存 {len(cleaned)} 个第三方 API 服务商",
            "providers": [cls._sanitize_provider(p, keep_secret=False) for p in cleaned],
            "command_approval_mode": cls.get_default_approval_mode(),
            "thinking_effort": cls.get_default_thinking_effort(),
        }

    @classmethod
    def list_enabled_models(cls) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for p in cls.get_providers(include_secrets=True):
            if not p.get("enabled", True):
                continue
            if not p.get("base_url") or not p.get("models"):
                continue
            proto = p.get("protocol", "openai")
            proto_tag = "Anthropic" if proto == "anthropic" else "OpenAI"
            for m in p["models"]:
                mid = make_custom_model_id(p["id"], m)
                out.append({
                    "id": mid,
                    "label": m,
                    "display_label": f"{m} ({p['name']})",
                    "provider_id": p["id"],
                    "provider_name": p["name"],
                    "protocol": proto,
                    "protocol_tag": proto_tag,
                    "is_custom": True,
                })
        return out

    @classmethod
    def resolve_provider_and_model(cls, model_id: str) -> Tuple[Optional[Dict[str, Any]], str, str]:
        pid, mname = parse_custom_model_id(model_id)
        if not pid or not mname:
            return None, "", "无效的第三方模型 ID"
        for p in cls.get_providers(include_secrets=True):
            if p["id"] == pid:
                if not p.get("enabled", True):
                    return None, "", f"服务商「{p['name']}」已被禁用"
                if not p.get("base_url"):
                    return None, "", f"服务商「{p['name']}」未配置 Base URL"
                return p, mname, ""
        return None, "", "未找到对应的第三方 API 服务商配置"

    @classmethod
    def _hydrate_provider_secret(cls, provider_payload: Dict[str, Any]) -> Dict[str, Any]:
        item = cls._sanitize_provider(provider_payload, keep_secret=True)
        if (not item["api_key"] or item["api_key"] in ("__KEEP__", "__REDACTED__")) and item["id"]:
            for ex in cls.get_providers(include_secrets=True):
                if ex["id"] == item["id"]:
                    item["api_key"] = ex.get("api_key", "")
                    break
        return item

    @classmethod
    def fetch_provider_models(cls, provider_payload: Dict[str, Any]) -> Dict[str, Any]:
        """自动向用户填写的第三方 API 拉取可用模型列表（支持 OpenAI 兼容 / Anthropic 原生 / Ollama）"""
        if not isinstance(provider_payload, dict):
            return {"success": False, "message": "无效的服务商配置", "models": []}
        item = cls._hydrate_provider_secret(provider_payload)
        if not item["base_url"]:
            return {"success": False, "message": "请先填写 Base URL", "models": []}

        proto = item.get("protocol", "openai")
        url = normalize_models_endpoint(item["base_url"], protocol=proto)
        headers: Dict[str, str] = {"Accept": "application/json"}
        if proto == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
            if item["api_key"]:
                headers["x-api-key"] = item["api_key"]
        else:
            if item["api_key"]:
                headers["Authorization"] = f"Bearer {item['api_key']}"

        try:
            resp = _request_with_safe_proxy("GET", url, proxy_url=item.get("proxy", ""), headers=headers, timeout=20)
            if resp.status_code >= 400:
                return {
                    "success": False,
                    "message": f"获取模型列表失败 (HTTP {resp.status_code})：{resp.text[:220]}",
                    "models": [],
                    "endpoint": url,
                }
            data = resp.json()
            raw_items: List[Any] = []
            if isinstance(data, dict):
                if isinstance(data.get("data"), list):
                    raw_items = data["data"]
                elif isinstance(data.get("models"), list):
                    raw_items = data["models"]
            elif isinstance(data, list):
                raw_items = data

            found: List[str] = []
            for entry in raw_items:
                mid = ""
                if isinstance(entry, str):
                    mid = entry.strip()
                elif isinstance(entry, dict):
                    mid = str(entry.get("id") or entry.get("name") or entry.get("model") or "").strip()
                if mid and mid not in found:
                    found.append(mid)
            found.sort(key=lambda s: s.lower())
            if not found:
                return {
                    "success": False,
                    "message": f"接口 {url} 返回成功，但未解析到可用模型 ID，请手动填写",
                    "models": [],
                    "endpoint": url,
                }
            return {
                "success": True,
                "message": f"已自动获取 {len(found)} 个可用模型",
                "models": found,
                "endpoint": url,
            }
        except Exception as err:
            return {"success": False, "message": f"拉取模型列表异常：{err}", "models": [], "endpoint": url}

    @classmethod
    def test_provider(cls, provider_payload: Dict[str, Any]) -> Dict[str, Any]:
        """独立向用户指定的第三方 API 发送极小探测请求（不携带任何 Google/Orbit 信息）"""
        if not isinstance(provider_payload, dict):
            return {"success": False, "message": "无效的配置参数"}
        item = cls._hydrate_provider_secret(provider_payload)
        if not item["base_url"]:
            return {"success": False, "message": "请先填写 Base URL"}
        if not item["models"]:
            return {"success": False, "message": "请先填写或获取至少一个模型名称"}

        test_model = item["models"][0]
        t0 = time.time()
        try:
            res = cls._call_llm_raw(
                provider=item,
                model_name=test_model,
                system_prompt="You are a connectivity test endpoint. Reply with OK.",
                llm_history=[{"role": "user", "content": "Reply with OK"}],
                tools=[],
                timeout=25,
                max_tokens=128,
                thinking_effort="off",
            )
            ms = int((time.time() - t0) * 1000)
            reply_preview = str(res.get("text") or res.get("reasoning") or "").strip()[:60] or "OK"
            return {
                "success": True,
                "message": f"连接成功 ({test_model}，耗时 {ms}ms，回复: {reply_preview})",
                "latency_ms": ms,
                "model": test_model,
            }
        except Exception as err:
            return {"success": False, "message": f"连接失败：{err}"}

    # ------------------------------------------------------------------
    # 2. 双协议 LLM 调用适配器（OpenAI 兼容 + Anthropic 原生 + SSE 流式 + 上下文压缩）
    # ------------------------------------------------------------------
    @staticmethod
    def _compact_llm_history(
        llm_history: List[Dict[str, Any]],
        keep_recent_tools: int = 6,
        max_old_tool_chars: int = 600,
    ) -> List[Dict[str, Any]]:
        """
        压缩历史长对话中的早期大段工具输出，保留最近若干轮完整内容：
        - 显著降低多轮开发 Token 消耗并防止触发上下文超限 (HTTP 400)；
        - 不修改磁盘原始历史，仅作用于出站请求副本。
        """
        if not llm_history:
            return []
        tool_indices = [idx for idx, item in enumerate(llm_history) if item.get("role") == "tool"]
        keep_set = set(tool_indices[-keep_recent_tools:]) if keep_recent_tools > 0 else set()
        compacted: List[Dict[str, Any]] = []
        for idx, item in enumerate(llm_history):
            if item.get("role") == "tool" and idx not in keep_set:
                raw = str(item.get("content") or "")
                if len(raw) > max_old_tool_chars:
                    preview = raw[:280].replace("\r", "")
                    new_item = dict(item)
                    new_item["content"] = f"[历史工具输出已自动压缩，原长 {len(raw)} 字符]\n{preview}\n...(已省略中间内容)"
                    compacted.append(new_item)
                    continue
            compacted.append(item)
        return compacted

    @staticmethod
    def _parse_openai_sse(resp, on_delta=None, cancel_event=None) -> Dict[str, Any]:
        text_parts: List[str] = []
        think_parts: List[str] = []
        tc_map: Dict[int, Dict[str, Any]] = {}
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        last_emit = 0.0

        for raw_line in resp.iter_lines(decode_unicode=True):
            if cancel_event is not None and cancel_event.is_set():
                break
            if not raw_line:
                continue
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                ev = json.loads(data_str)
            except Exception:
                continue
            if not isinstance(ev, dict):
                continue
            if isinstance(ev.get("usage"), dict):
                u = ev["usage"]
                if u.get("prompt_tokens"):
                    usage["prompt_tokens"] = int(u.get("prompt_tokens") or 0)
                if u.get("completion_tokens"):
                    usage["completion_tokens"] = int(u.get("completion_tokens") or 0)
            choices = ev.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                continue
            delta = choices[0].get("delta") or {}
            if not isinstance(delta, dict):
                continue
            changed = False
            c_txt = delta.get("content")
            if isinstance(c_txt, str) and c_txt:
                text_parts.append(c_txt)
                changed = True
            r_txt = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(r_txt, str) and r_txt:
                think_parts.append(r_txt)
                changed = True
            for tc in delta.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                idx = int(tc.get("index", 0))
                slot = tc_map.setdefault(idx, {"id": "", "name": "", "args_parts": []})
                if tc.get("id"):
                    slot["id"] = str(tc["id"])
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += str(fn["name"])
                if fn.get("arguments"):
                    slot["args_parts"].append(str(fn["arguments"]))
            if changed and callable(on_delta):
                now_t = time.time()
                if now_t - last_emit >= 0.12:
                    last_emit = now_t
                    try:
                        on_delta("".join(text_parts), "".join(think_parts))
                    except Exception:
                        pass

        full_text = "".join(text_parts)
        full_think = "".join(think_parts)
        if callable(on_delta) and (full_text or full_think):
            try:
                on_delta(full_text, full_think)
            except Exception:
                pass

        tool_calls: List[Dict[str, Any]] = []
        for idx in sorted(tc_map.keys()):
            slot = tc_map[idx]
            raw_args = "".join(slot["args_parts"]).strip()
            parsed_args: Dict[str, Any] = {}
            if raw_args:
                try:
                    loaded = json.loads(raw_args)
                    if isinstance(loaded, dict):
                        parsed_args = loaded
                except Exception:
                    parsed_args = {}
            if slot["name"]:
                tool_calls.append({
                    "id": slot["id"] or f"call_{uuid.uuid4().hex[:8]}",
                    "name": slot["name"],
                    "arguments": parsed_args,
                })
        return {"text": full_text, "reasoning": full_think, "tool_calls": tool_calls, "usage": usage}

    @staticmethod
    def _parse_anthropic_sse(resp, on_delta=None, cancel_event=None) -> Dict[str, Any]:
        text_parts: List[str] = []
        think_parts: List[str] = []
        blocks: Dict[int, Dict[str, Any]] = {}
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        last_emit = 0.0

        for raw_line in resp.iter_lines(decode_unicode=True):
            if cancel_event is not None and cancel_event.is_set():
                break
            if not raw_line:
                continue
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str or data_str == "[DONE]":
                continue
            try:
                ev = json.loads(data_str)
            except Exception:
                continue
            if not isinstance(ev, dict):
                continue
            etype = ev.get("type")
            changed = False
            if etype == "message_start":
                u = (ev.get("message") or {}).get("usage") or {}
                if u.get("input_tokens"):
                    usage["prompt_tokens"] = int(u.get("input_tokens") or 0)
            elif etype == "message_delta":
                u = ev.get("usage") or {}
                if u.get("output_tokens"):
                    usage["completion_tokens"] = int(u.get("output_tokens") or 0)
            elif etype == "content_block_start":
                idx = int(ev.get("index", 0))
                cb = ev.get("content_block") or {}
                blocks[idx] = {
                    "type": cb.get("type", ""),
                    "id": str(cb.get("id") or ""),
                    "name": str(cb.get("name") or ""),
                    "json_parts": [],
                }
                if cb.get("type") == "text" and cb.get("text"):
                    text_parts.append(str(cb["text"]))
                    changed = True
                elif cb.get("type") == "thinking" and cb.get("thinking"):
                    think_parts.append(str(cb["thinking"]))
                    changed = True
            elif etype == "content_block_delta":
                idx = int(ev.get("index", 0))
                delta = ev.get("delta") or {}
                dtype = delta.get("type")
                if dtype == "text_delta" and delta.get("text"):
                    text_parts.append(str(delta["text"]))
                    changed = True
                elif dtype == "thinking_delta" and delta.get("thinking"):
                    think_parts.append(str(delta["thinking"]))
                    changed = True
                elif dtype == "input_json_delta" and delta.get("partial_json"):
                    blk = blocks.setdefault(idx, {"type": "tool_use", "id": "", "name": "", "json_parts": []})
                    blk["json_parts"].append(str(delta["partial_json"]))
            if changed and callable(on_delta):
                now_t = time.time()
                if now_t - last_emit >= 0.12:
                    last_emit = now_t
                    try:
                        on_delta("".join(text_parts), "".join(think_parts))
                    except Exception:
                        pass

        full_text = "".join(text_parts)
        full_think = "".join(think_parts)
        if callable(on_delta) and (full_text or full_think):
            try:
                on_delta(full_text, full_think)
            except Exception:
                pass

        tool_calls: List[Dict[str, Any]] = []
        for idx in sorted(blocks.keys()):
            blk = blocks[idx]
            if blk.get("type") == "tool_use" and blk.get("name"):
                raw_json = "".join(blk.get("json_parts") or []).strip()
                parsed_args: Dict[str, Any] = {}
                if raw_json:
                    try:
                        loaded = json.loads(raw_json)
                        if isinstance(loaded, dict):
                            parsed_args = loaded
                    except Exception:
                        parsed_args = {}
                tool_calls.append({
                    "id": blk["id"] or f"toolu_{uuid.uuid4().hex[:8]}",
                    "name": blk["name"],
                    "arguments": parsed_args,
                })
        return {"text": full_text, "reasoning": full_think, "tool_calls": tool_calls, "usage": usage}

    @staticmethod
    def _build_openai_messages(system_prompt: str, llm_history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        msgs: List[Dict[str, Any]] = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        for turn in llm_history:
            role = turn.get("role")
            if role == "user":
                msgs.append({"role": "user", "content": str(turn.get("content") or "")})
            elif role == "assistant":
                m: Dict[str, Any] = {"role": "assistant", "content": turn.get("content") or ""}
                tcs = turn.get("tool_calls") or []
                rc = str(turn.get("reasoning_content") or "").strip()
                if tcs:
                    if rc:
                        m["reasoning_content"] = rc
                    m["tool_calls"] = [
                        {
                            "id": str(tc["id"]),
                            "type": "function",
                            "function": {
                                "name": str(tc["name"]),
                                "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                            },
                        }
                        for tc in tcs
                    ]
                    if not m["content"]:
                        m["content"] = None
                msgs.append(m)
            elif role == "tool":
                msgs.append({
                    "role": "tool",
                    "tool_call_id": str(turn.get("tool_call_id") or ""),
                    "content": str(turn.get("content") or ""),
                })
        return msgs

    @staticmethod
    def _build_anthropic_messages(llm_history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        msgs: List[Dict[str, Any]] = []
        i = 0
        n = len(llm_history)
        while i < n:
            turn = llm_history[i]
            role = turn.get("role")
            if role == "user":
                msgs.append({"role": "user", "content": str(turn.get("content") or "")})
                i += 1
            elif role == "assistant":
                blocks: List[Dict[str, Any]] = []
                txt = str(turn.get("content") or "")
                if txt:
                    blocks.append({"type": "text", "text": txt})
                for tc in turn.get("tool_calls") or []:
                    blocks.append({
                        "type": "tool_use",
                        "id": str(tc["id"]),
                        "name": str(tc["name"]),
                        "input": tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {},
                    })
                if not blocks:
                    blocks.append({"type": "text", "text": ""})
                msgs.append({"role": "assistant", "content": blocks})
                i += 1
            elif role == "tool":
                # 连续 tool_result 必须合并进同一个 user 消息（Anthropic 协议要求）
                tr_blocks: List[Dict[str, Any]] = []
                while i < n and llm_history[i].get("role") == "tool":
                    t_item = llm_history[i]
                    tr_blocks.append({
                        "type": "tool_result",
                        "tool_use_id": str(t_item.get("tool_call_id") or ""),
                        "content": str(t_item.get("content") or ""),
                    })
                    i += 1
                msgs.append({"role": "user", "content": tr_blocks})
            else:
                i += 1
        return msgs

    @classmethod
    def _call_llm_raw(
        cls,
        provider: Dict[str, Any],
        model_name: str,
        system_prompt: str,
        llm_history: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        timeout: int = 120,
        max_tokens: int = 4096,
        thinking_effort: str = "auto",
        on_delta=None,
        cancel_event=None,
    ) -> Dict[str, Any]:
        proto = str(provider.get("protocol") or "openai").lower()
        api_key = str(provider.get("api_key") or "").strip()
        proxy_url = str(provider.get("proxy") or "").strip()
        effort = normalize_thinking_effort(thinking_effort)
        want_stream = callable(on_delta)
        compacted_hist = cls._compact_llm_history(llm_history)

        if proto == "anthropic":
            url = normalize_anthropic_endpoint(provider.get("base_url", ""))
            headers = {
                "Content-Type": "application/json",
                "anthropic-version": "2023-06-01",
            }
            if api_key:
                headers["x-api-key"] = api_key
            eff_max_tokens = int(max_tokens)
            body: Dict[str, Any] = {
                "model": model_name,
                "max_tokens": eff_max_tokens,
                "messages": cls._build_anthropic_messages(compacted_hist),
            }
            if want_stream:
                body["stream"] = True
            if effort in ANTHROPIC_THINKING_BUDGETS:
                budget = ANTHROPIC_THINKING_BUDGETS[effort]
                body["thinking"] = {"type": "enabled", "budget_tokens": budget}
                body["max_tokens"] = max(eff_max_tokens, budget + 4096)
            if system_prompt:
                body["system"] = system_prompt
            if tools:
                body["tools"] = [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "input_schema": t["parameters"],
                    }
                    for t in tools
                ]
            resp = _request_with_safe_proxy("POST", url, proxy_url=proxy_url, headers=headers, json=body, timeout=timeout, **({"stream": True} if want_stream else {}))
            # 若目标模型或中转站不支持 thinking 参数导致 HTTP 400，自动降级重试一次
            if resp.status_code == 400 and "thinking" in body:
                err_low = (resp.text or "").lower()
                if any(k in err_low for k in ("thinking", "budget_tokens", "not supported", "invalid", "unknown")):
                    body.pop("thinking", None)
                    body["max_tokens"] = eff_max_tokens
                    resp = _request_with_safe_proxy("POST", url, proxy_url=proxy_url, headers=headers, json=body, timeout=timeout, **({"stream": True} if want_stream else {}))
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            ctype = str((getattr(resp, "headers", None) or {}).get("Content-Type") or (getattr(resp, "headers", None) or {}).get("content-type") or "").lower()
            if want_stream and "text/event-stream" in ctype:
                return cls._parse_anthropic_sse(resp, on_delta=on_delta, cancel_event=cancel_event)
            data = resp.json()
            text_parts: List[str] = []
            think_parts: List[str] = []
            tool_calls: List[Dict[str, Any]] = []
            for blk in data.get("content") or []:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "text":
                    text_parts.append(str(blk.get("text") or ""))
                elif btype == "thinking":
                    think_parts.append(str(blk.get("thinking") or ""))
                elif btype == "tool_use":
                    tool_calls.append({
                        "id": str(blk.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                        "name": str(blk.get("name") or ""),
                        "arguments": blk.get("input") if isinstance(blk.get("input"), dict) else {},
                    })
            usage = data.get("usage") or {}
            return {
                "text": "\n".join(p for p in text_parts if p),
                "reasoning": "\n".join(p for p in think_parts if p),
                "tool_calls": tool_calls,
                "usage": {
                    "prompt_tokens": int(usage.get("input_tokens") or 0),
                    "completion_tokens": int(usage.get("output_tokens") or 0),
                },
            }

        # OpenAI 兼容协议
        url = normalize_openai_endpoint(provider.get("base_url", ""))
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": model_name,
            "messages": cls._build_openai_messages(system_prompt, compacted_hist),
            "max_tokens": int(max_tokens),
        }
        if want_stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        if effort in ("low", "medium", "high"):
            body["reasoning_effort"] = effort
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
                for t in tools
            ]
            body["tool_choice"] = "auto"

        resp = _request_with_safe_proxy("POST", url, proxy_url=proxy_url, headers=headers, json=body, timeout=timeout, **({"stream": True} if want_stream else {}))
        # 兼容严格第三方服务商：若因 stream_options / reasoning_effort / max_tokens 触发 HTTP 400，自动降级重试
        if resp.status_code == 400:
            err_low = (resp.text or "").lower()
            retry_changed = False
            if "stream_options" in body and any(k in err_low for k in ("stream_options", "unrecognized", "unknown", "extra_forbidden", "unsupported")):
                body.pop("stream_options", None)
                retry_changed = True
            if "reasoning_effort" in body and any(k in err_low for k in ("reasoning_effort", "unrecognized", "unknown", "extra_forbidden", "unsupported")):
                body.pop("reasoning_effort", None)
                retry_changed = True
            if "max_tokens" in body and "max_completion_tokens" in err_low:
                body["max_completion_tokens"] = body.pop("max_tokens")
                retry_changed = True
            if retry_changed:
                resp = _request_with_safe_proxy("POST", url, proxy_url=proxy_url, headers=headers, json=body, timeout=timeout, **({"stream": True} if want_stream else {}))
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        ctype = str((getattr(resp, "headers", None) or {}).get("Content-Type") or (getattr(resp, "headers", None) or {}).get("content-type") or "").lower()
        if want_stream and "text/event-stream" in ctype:
            return cls._parse_openai_sse(resp, on_delta=on_delta, cancel_event=cancel_event)
        data = resp.json()
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError(f"响应缺少 choices 字段: {str(data)[:240]}")
        msg = choices[0].get("message") or {}
        text = str(msg.get("content") or "")
        reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments")
            parsed_args: Dict[str, Any] = {}
            if isinstance(raw_args, dict):
                parsed_args = raw_args
            elif isinstance(raw_args, str) and raw_args.strip():
                try:
                    loaded = json.loads(raw_args)
                    if isinstance(loaded, dict):
                        parsed_args = loaded
                except Exception:
                    parsed_args = {}
            tool_calls.append({
                "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                "name": str(fn.get("name") or ""),
                "arguments": parsed_args,
            })
        usage = data.get("usage") or {}
        return {
            "text": text,
            "reasoning": reasoning,
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
            },
        }

    # ------------------------------------------------------------------
    # 3. 安全工具执行器（严格沙箱在项目目录内）
    # ------------------------------------------------------------------
    @classmethod
    def execute_workspace_tool(cls, workspace_path: str, tool_name: str, args: Dict[str, Any]) -> str:
        ws = Path(str(workspace_path or "").strip()) if workspace_path else None
        if not ws or not ws.exists() or not ws.is_dir():
            return "错误：当前会话未绑定有效的本地项目目录，请先在顶部选择项目目录。"

        if tool_name == "list_dir":
            target, err = resolve_jailed_path(ws, str(args.get("path") or "."))
            if err:
                return err
            if not target.exists() or not target.is_dir():
                return f"目录不存在：{args.get('path') or '.'}"
            entries: List[str] = []
            try:
                for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                    if _is_sensitive_path(child):
                        continue
                    if child.is_dir() and child.name in SKIP_WALK_DIRS:
                        continue
                    suffix = "/" if child.is_dir() else f" ({child.stat().st_size} B)"
                    entries.append(f"{child.name}{suffix}")
                    if len(entries) >= 200:
                        entries.append("... (已截断，仅展示前 200 项)")
                        break
            except Exception as e:
                return f"读取目录失败：{e}"
            return "\n".join(entries) if entries else "(空目录)"

        if tool_name == "read_file":
            target, err = resolve_jailed_path(ws, str(args.get("path") or ""))
            if err:
                return err
            if not target.exists() or not target.is_file():
                return f"文件不存在：{args.get('path')}"
            try:
                start_l = max(1, int(args.get("start_line") or 1))
                end_l = int(args.get("end_line") or (start_l + 299))
                end_l = min(end_l, start_l + 399)
                lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
                total = len(lines)
                slice_lines = lines[start_l - 1 : end_l]
                numbered = [f"{idx}: {ln}" for idx, ln in enumerate(slice_lines, start=start_l)]
                out = f"文件 {args.get('path')} (共 {total} 行，显示 {start_l}-{min(end_l, total)} 行):\n" + "\n".join(numbered)
                return out[:cls.MAX_TOOL_OUTPUT_CHARS]
            except Exception as e:
                return f"读取文件失败：{e}"

        if tool_name == "write_file":
            target, err = resolve_jailed_path(ws, str(args.get("path") or ""))
            if err:
                return err
            content = str(args.get("content") if args.get("content") is not None else "")
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                return f"已成功写入文件：{args.get('path')} ({len(content)} 字符)"
            except Exception as e:
                return f"写入文件失败：{e}"

        if tool_name == "edit_file":
            target, err = resolve_jailed_path(ws, str(args.get("path") or ""))
            if err:
                return err
            if not target.exists() or not target.is_file():
                return f"文件不存在：{args.get('path')}"
            old_text = str(args.get("old_text") or "")
            new_text = str(args.get("new_text") if args.get("new_text") is not None else "")
            if not old_text:
                return "错误：old_text 不能为空"
            try:
                src = target.read_text(encoding="utf-8")
                cnt = src.count(old_text)
                if cnt == 0:
                    return f"替换失败：未在 {args.get('path')} 中找到精确匹配的 old_text"
                if cnt > 1:
                    return f"替换失败：old_text 在 {args.get('path')} 中出现了 {cnt} 次，请提供更多上下文使其唯一"
                target.write_text(src.replace(old_text, new_text, 1), encoding="utf-8")
                return f"已成功更新文件：{args.get('path')}"
            except Exception as e:
                return f"编辑文件失败：{e}"

        if tool_name == "search_code":
            query = str(args.get("query") or "").strip()
            if not query:
                return "错误：query 不能为空"
            target, err = resolve_jailed_path(ws, str(args.get("path") or "."))
            if err:
                return err
            if not target.exists():
                return f"路径不存在：{args.get('path') or '.'}"
            root_res = ws.resolve()
            needle = query.lower()
            hits: List[str] = []
            max_hits = 60
            files_to_scan: List[Path] = []
            if target.is_file():
                files_to_scan = [target]
            else:
                for dirpath, dirnames, filenames in os.walk(target):
                    dirnames[:] = [
                        d for d in dirnames
                        if d not in SKIP_WALK_DIRS and d.lower() not in BLOCKED_DIR_NAMES
                    ]
                    for fn in filenames:
                        if fn.lower() in BLOCKED_FILE_NAMES:
                            continue
                        fp = Path(dirpath) / fn
                        files_to_scan.append(fp)
                        if len(files_to_scan) >= 2000:
                            break
                    if len(files_to_scan) >= 2000:
                        break
            for fp in files_to_scan:
                try:
                    if fp.stat().st_size > 512 * 1024:
                        continue
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                    if needle not in txt.lower():
                        continue
                    rel = fp.resolve().relative_to(root_res).as_posix()
                    for idx, ln in enumerate(txt.splitlines(), 1):
                        if needle in ln.lower():
                            hits.append(f"{rel}:{idx}: {ln.strip()[:180]}")
                            if len(hits) >= max_hits:
                                break
                    if len(hits) >= max_hits:
                        break
                except Exception:
                    continue
            if not hits:
                return f"未找到匹配「{query}」的结果。"
            return "\n".join(hits)[:cls.MAX_TOOL_OUTPUT_CHARS]

        if tool_name == "run_command":
            cmd = str(args.get("command") or "").strip()
            if not cmd:
                return "错误：command 不能为空"
            try:
                proc = subprocess.run(
                    cmd,
                    shell=True,
                    cwd=str(ws.resolve()),
                    env=sanitize_subprocess_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=cls.DEFAULT_CMD_TIMEOUT,
                )
                stdout_txt = _decode_process_bytes(proc.stdout or b"").strip()
                stderr_txt = _decode_process_bytes(proc.stderr or b"").strip()
                parts = [f"退出码: {proc.returncode}"]
                if stdout_txt:
                    parts.append("STDOUT:\n" + stdout_txt)
                if stderr_txt:
                    parts.append("STDERR:\n" + stderr_txt)
                return "\n\n".join(parts)[:cls.MAX_TOOL_OUTPUT_CHARS]
            except subprocess.TimeoutExpired:
                return f"命令执行超时（>{cls.DEFAULT_CMD_TIMEOUT}s）已终止"
            except Exception as e:
                return f"命令执行异常：{e}"

        return f"未知工具：{tool_name}"

    # ------------------------------------------------------------------
    # 4. 独立会话持久化管理（custom_chats/<conv_id>.json）
    # ------------------------------------------------------------------
    def _session_file(self, conv_id: str) -> Optional[Path]:
        cid = str(conv_id or "").strip()
        if not cid or not re.fullmatch(r"custom_[a-zA-Z0-9_-]{4,48}", cid):
            return None
        return self.get_chats_dir() / f"{cid}.json"

    def _load_session(self, conv_id: str) -> Optional[Dict[str, Any]]:
        fp = self._session_file(conv_id)
        if not fp or not fp.exists():
            return None
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _save_session(self, sess: Dict[str, Any]):
        fp = self._session_file(sess.get("id", ""))
        if not fp:
            return
        sess["updated_at"] = time.time()
        tmp = fp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(sess, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(fp)

    def create_session(
        self,
        model_id: str,
        workspace_path: str = "",
        title: str = "",
        command_approval_mode: Optional[str] = None,
        thinking_effort: Optional[str] = None,
    ) -> Dict[str, Any]:
        provider, model_name, err = self.resolve_provider_and_model(model_id)
        if err:
            return {"success": False, "message": err}
        ws_clean = str(workspace_path or "").strip()
        ws_name = Path(ws_clean).name if ws_clean else "通用对话"
        cid = f"{CUSTOM_CONV_PREFIX}{uuid.uuid4().hex[:12]}"
        now = time.time()
        mode = command_approval_mode if command_approval_mode in ("ask", "auto") else self.get_default_approval_mode()
        effort = normalize_thinking_effort(thinking_effort) if thinking_effort is not None else self.get_default_thinking_effort()
        sess = {
            "id": cid,
            "title": str(title or "").strip() or f"{model_name} · 新任务",
            "workspace_path": ws_clean,
            "workspace_name": ws_name,
            "model_id": model_id,
            "model_label": f"{model_name} ({provider['name']})",
            "command_approval_mode": mode,
            "thinking_effort": effort,
            "status": "idle",
            "pending_approval": None,
            "created_at": now,
            "updated_at": now,
            "messages": [],
            "llm_history": [],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "turns": 0},
        }
        with self._lock:
            self._save_session(sess)
        return {"success": True, "session": self._public_session_summary(sess)}

    def _public_session_summary(self, sess: Dict[str, Any]) -> Dict[str, Any]:
        cid = sess.get("id", "")
        is_running = cid in self._active_runs
        status = sess.get("status") or "idle"
        if not is_running and status in ("running", "waiting_approval"):
            status = "idle"
        return {
            "id": cid,
            "title": sess.get("title") or "未命名任务",
            "workspace_path": sess.get("workspace_path") or "",
            "workspace_name": sess.get("workspace_name") or "通用对话",
            "model_id": sess.get("model_id") or "",
            "model_label": sess.get("model_label") or "",
            "command_approval_mode": sess.get("command_approval_mode") or "ask",
            "thinking_effort": normalize_thinking_effort(sess.get("thinking_effort") or "auto"),
            "status": status,
            "is_running": is_running,
            "pending_approval": sess.get("pending_approval") if is_running else None,
            "updated_at": sess.get("updated_at") or 0,
            "message_count": len(sess.get("messages") or []),
            "usage": sess.get("usage") or {"prompt_tokens": 0, "completion_tokens": 0, "turns": 0},
            "is_custom": True,
        }

    def list_sessions(self, limit: int = 40) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        with self._lock:
            for fp in self.get_chats_dir().glob("custom_*.json"):
                try:
                    data = json.loads(fp.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("id"):
                        items.append(self._public_session_summary(data))
                except Exception:
                    continue
        items.sort(key=lambda x: float(x.get("updated_at") or 0), reverse=True)
        return items[:limit]

    def get_session_messages(self, conv_id: str, after_step: int = -1) -> Dict[str, Any]:
        with self._lock:
            sess = self._load_session(conv_id)
            if not sess:
                return {"success": False, "message": "未找到该第三方模型会话"}
            msgs = sess.get("messages") or []
            filtered = [m for m in msgs if int(m.get("step_index") or 0) > int(after_step)]
            max_step = max((int(m.get("step_index") or 0) for m in msgs), default=0)
            summary = self._public_session_summary(sess)
            run_ctrl = self._active_runs.get(conv_id)
            draft = None
            if run_ctrl:
                d_txt = str(run_ctrl.get("draft_text") or "")
                d_rea = str(run_ctrl.get("draft_reasoning") or "")
                if d_txt or d_rea:
                    draft = {"text": d_txt, "reasoning": d_rea}
            return {
                "success": True,
                "session": summary,
                "messages": filtered,
                "max_step": max_step,
                "is_running": summary["is_running"],
                "status": summary["status"],
                "pending_approval": summary["pending_approval"],
                "streaming_draft": draft,
            }

    def delete_session(self, conv_id: str) -> Dict[str, Any]:
        self.stop_session(conv_id)
        fp = self._session_file(conv_id)
        if not fp or not fp.exists():
            return {"success": False, "message": "会话不存在"}
        try:
            fp.unlink()
            return {"success": True, "message": "已删除会话"}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def update_session_settings(
        self,
        conv_id: str,
        model_id: Optional[str] = None,
        workspace_path: Optional[str] = None,
        command_approval_mode: Optional[str] = None,
        thinking_effort: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            sess = self._load_session(conv_id)
            if not sess:
                return {"success": False, "message": "会话不存在"}
            if model_id:
                prov, mname, err = self.resolve_provider_and_model(model_id)
                if err:
                    return {"success": False, "message": err}
                sess["model_id"] = model_id
                sess["model_label"] = f"{mname} ({prov['name']})"
            if workspace_path is not None:
                ws = str(workspace_path).strip()
                sess["workspace_path"] = ws
                sess["workspace_name"] = Path(ws).name if ws else "通用对话"
            if command_approval_mode in ("ask", "auto"):
                sess["command_approval_mode"] = command_approval_mode
            if thinking_effort is not None:
                sess["thinking_effort"] = normalize_thinking_effort(thinking_effort)
            if title is not None and str(title).strip():
                sess["title"] = str(title).strip()[:80]
            self._save_session(sess)
            return {"success": True, "session": self._public_session_summary(sess)}

    # ------------------------------------------------------------------
    # 5. 多轮 Agent 执行循环 + 审批控制 + 随时中断
    # ------------------------------------------------------------------
    def _append_msg(self, sess: Dict[str, Any], role: str, text: str, **extra) -> Dict[str, Any]:
        msgs = sess.setdefault("messages", [])
        next_step = (max((int(m.get("step_index") or 0) for m in msgs), default=0) + 1)
        entry = {
            "step_index": next_step,
            "role": role,
            "text": text,
            "timestamp": time.strftime("%H:%M:%S"),
            **extra,
        }
        msgs.append(entry)
        return entry

    def send_message(
        self,
        text: str,
        conv_id: str = "",
        model_id: str = "",
        workspace_path: str = "",
        command_approval_mode: Optional[str] = None,
        thinking_effort: Optional[str] = None,
    ) -> Dict[str, Any]:
        prompt = str(text or "").strip()
        if not prompt:
            return {"success": False, "message": "消息内容不能为空"}

        with self._lock:
            sess = self._load_session(conv_id) if conv_id else None
            if sess is None:
                if not model_id:
                    return {"success": False, "message": "请先选择第三方模型"}
                created = self.create_session(
                    model_id=model_id,
                    workspace_path=workspace_path,
                    title=prompt[:36],
                    command_approval_mode=command_approval_mode,
                    thinking_effort=thinking_effort,
                )
                if not created.get("success"):
                    return created
                conv_id = created["session"]["id"]
                sess = self._load_session(conv_id)
            else:
                if conv_id in self._active_runs:
                    return {"success": False, "message": "当前任务正在执行中，请先等待完成或点击停止"}
                if model_id and model_id != sess.get("model_id"):
                    prov, mname, err = self.resolve_provider_and_model(model_id)
                    if err:
                        return {"success": False, "message": err}
                    sess["model_id"] = model_id
                    sess["model_label"] = f"{mname} ({prov['name']})"
                if workspace_path and not sess.get("workspace_path"):
                    sess["workspace_path"] = workspace_path
                    sess["workspace_name"] = Path(workspace_path).name
                if command_approval_mode in ("ask", "auto"):
                    sess["command_approval_mode"] = command_approval_mode
                if thinking_effort is not None:
                    sess["thinking_effort"] = normalize_thinking_effort(thinking_effort)

            prov, mname, err = self.resolve_provider_and_model(sess.get("model_id", ""))
            if err:
                return {"success": False, "message": err}

            if not sess.get("messages"):
                sess["title"] = prompt[:40]
            self._append_msg(sess, "user", prompt)
            sess.setdefault("llm_history", []).append({"role": "user", "content": prompt})
            sess["status"] = "running"
            sess["pending_approval"] = None
            self._save_session(sess)

            run_ctrl = {
                "cancel": threading.Event(),
                "approval_event": threading.Event(),
                "approval_decision": None,
                "approval_id": "",
                "draft_text": "",
                "draft_reasoning": "",
            }
            self._active_runs[conv_id] = run_ctrl

        t = threading.Thread(
            target=self._run_agent_loop,
            args=(conv_id, prov, mname, run_ctrl),
            name=f"OrbitCustomAgent-{conv_id[-6:]}",
            daemon=True,
        )
        t.start()
        return {"success": True, "conv_id": conv_id, "message": "已提交给第三方模型执行"}

    def approve_command(self, conv_id: str, approval_id: str, decision: str = "approve") -> Dict[str, Any]:
        dec = str(decision or "approve").strip().lower()
        if dec not in ("approve", "reject", "approve_all"):
            return {"success": False, "message": "无效的审批决策"}
        with self._lock:
            run_ctrl = self._active_runs.get(conv_id)
            if not run_ctrl:
                return {"success": False, "message": "当前会话没有运行中的审批任务"}
            if approval_id and run_ctrl.get("approval_id") and approval_id != run_ctrl["approval_id"]:
                return {"success": False, "message": "审批单号已过期"}
            if dec == "approve_all":
                sess = self._load_session(conv_id)
                if sess:
                    sess["command_approval_mode"] = "auto"
                    self._save_session(sess)
            run_ctrl["approval_decision"] = dec
            run_ctrl["approval_event"].set()
        return {"success": True, "decision": dec}

    def stop_session(self, conv_id: str) -> Dict[str, Any]:
        with self._lock:
            run_ctrl = self._active_runs.get(conv_id)
            if not run_ctrl:
                return {"success": True, "message": "会话未在运行"}
            run_ctrl["cancel"].set()
            run_ctrl["approval_decision"] = "reject"
            run_ctrl["approval_event"].set()
        return {"success": True, "message": "已发送停止信号"}

    def _run_agent_loop(
        self,
        conv_id: str,
        provider: Dict[str, Any],
        model_name: str,
        run_ctrl: Dict[str, Any],
    ):
        try:
            for _step in range(self.MAX_AGENT_STEPS):
                if run_ctrl["cancel"].is_set():
                    break
                with self._lock:
                    sess = self._load_session(conv_id)
                    if not sess:
                        break
                    ws_path = str(sess.get("workspace_path") or "").strip()
                    history_snapshot = list(sess.get("llm_history") or [])
                    cur_effort = normalize_thinking_effort(sess.get("thinking_effort") or "auto")

                tools_for_call = TOOL_DEFINITIONS if (ws_path and Path(ws_path).is_dir()) else []
                run_ctrl["draft_text"] = ""
                run_ctrl["draft_reasoning"] = ""

                def _on_stream_delta(txt_so_far: str, rea_so_far: str):
                    run_ctrl["draft_text"] = txt_so_far
                    run_ctrl["draft_reasoning"] = rea_so_far

                res = self._call_llm_raw(
                    provider=provider,
                    model_name=model_name,
                    system_prompt=_build_system_prompt(ws_path),
                    llm_history=history_snapshot,
                    tools=tools_for_call,
                    thinking_effort=cur_effort,
                    on_delta=_on_stream_delta,
                    cancel_event=run_ctrl["cancel"],
                )
                run_ctrl["draft_text"] = ""
                run_ctrl["draft_reasoning"] = ""

                if run_ctrl["cancel"].is_set():
                    break

                text = str(res.get("text") or "").strip()
                reasoning = str(res.get("reasoning") or "").strip()
                tool_calls = res.get("tool_calls") or []
                usage = res.get("usage") or {}

                with self._lock:
                    sess = self._load_session(conv_id)
                    if not sess:
                        break
                    u = sess.setdefault("usage", {"prompt_tokens": 0, "completion_tokens": 0, "turns": 0})
                    u["prompt_tokens"] = int(u.get("prompt_tokens") or 0) + int(usage.get("prompt_tokens") or 0)
                    u["completion_tokens"] = int(u.get("completion_tokens") or 0) + int(usage.get("completion_tokens") or 0)
                    if not tool_calls:
                        u["turns"] = int(u.get("turns") or 0) + 1

                    sess.setdefault("llm_history", []).append({
                        "role": "assistant",
                        "content": text,
                        "reasoning_content": reasoning,
                        "tool_calls": tool_calls,
                    })
                    if text or reasoning:
                        self._append_msg(sess, "assistant", text, reasoning=reasoning)
                    self._save_session(sess)

                if not tool_calls:
                    break

                # 顺序执行每个工具调用（run_command 按审批策略门控）
                for tc in tool_calls:
                    if run_ctrl["cancel"].is_set():
                        break
                    t_id = str(tc.get("id") or "")
                    t_name = str(tc.get("name") or "")
                    t_args = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}

                    tool_out = ""
                    if t_name == "run_command":
                        with self._lock:
                            sess = self._load_session(conv_id)
                            cur_mode = (sess or {}).get("command_approval_mode") or "ask"
                        if cur_mode == "ask":
                            ap_id = f"ap_{uuid.uuid4().hex[:8]}"
                            run_ctrl["approval_event"].clear()
                            run_ctrl["approval_decision"] = None
                            run_ctrl["approval_id"] = ap_id
                            with self._lock:
                                sess = self._load_session(conv_id)
                                if sess:
                                    sess["status"] = "waiting_approval"
                                    sess["pending_approval"] = {
                                        "id": ap_id,
                                        "tool": "run_command",
                                        "command": str(t_args.get("command") or ""),
                                        "cwd": ws_path,
                                        "created_at": time.strftime("%H:%M:%S"),
                                    }
                                    self._save_session(sess)

                            # 等待用户审批或超时（10 分钟）或取消
                            waited = run_ctrl["approval_event"].wait(timeout=600)
                            decision = run_ctrl.get("approval_decision")
                            with self._lock:
                                sess = self._load_session(conv_id)
                                if sess:
                                    sess["status"] = "running"
                                    sess["pending_approval"] = None
                                    self._save_session(sess)

                            if run_ctrl["cancel"].is_set():
                                break
                            if not waited or decision not in ("approve", "approve_all"):
                                tool_out = "用户拒绝执行该终端命令，请勿重复尝试或改为提供手动执行建议。"
                            else:
                                tool_out = self.execute_workspace_tool(ws_path, t_name, t_args)
                        else:
                            tool_out = self.execute_workspace_tool(ws_path, t_name, t_args)
                    else:
                        tool_out = self.execute_workspace_tool(ws_path, t_name, t_args)

                    with self._lock:
                        sess = self._load_session(conv_id)
                        if not sess:
                            break
                        sess.setdefault("llm_history", []).append({
                            "role": "tool",
                            "tool_call_id": t_id,
                            "content": tool_out,
                        })
                        self._append_msg(
                            sess,
                            "tool",
                            tool_out[:3000],
                            tool_name=t_name,
                            tool_args=t_args,
                        )
                        self._save_session(sess)
        except Exception as err:
            Logger.log(f"[CustomAgent] 会话 {conv_id} 执行异常: {err}", echo=False)
            with self._lock:
                sess = self._load_session(conv_id)
                if sess:
                    self._append_msg(sess, "error", f"第三方模型调用失败：{err}")
                    sess["status"] = "error"
                    sess["pending_approval"] = None
                    self._save_session(sess)
        finally:
            with self._lock:
                self._active_runs.pop(conv_id, None)
                sess = self._load_session(conv_id)
                if sess:
                    if run_ctrl["cancel"].is_set():
                        self._append_msg(sess, "error", "已手动停止当前任务。")
                    if sess.get("status") != "error":
                        sess["status"] = "idle"
                    sess["pending_approval"] = None
                    self._save_session(sess)


_CUSTOM_AGENT_MANAGER = CustomAgentManager()


def get_custom_agent_manager() -> CustomAgentManager:
    return _CUSTOM_AGENT_MANAGER
