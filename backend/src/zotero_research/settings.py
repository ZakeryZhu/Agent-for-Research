"""Connection settings; API secrets never enter the JSON settings file."""

import copy
import hashlib
import json
import threading
from urllib.parse import urlsplit

from .vault import Vault
from .paths import atomic_json
from thesis_research.model_protocol import request_settings, resolve_protocol

DEFAULT = {
    "connections": [
        {
            "id": "deepseek",
            "name": "DeepSeek",
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com",
        },
        {
            "id": "siliconflow",
            "name": "SiliconFlow",
            "provider": "siliconflow",
            "base_url": "https://api.siliconflow.cn/v1",
        },
    ],
    "roles": {
        "main": {"connection": "deepseek", "model": "deepseek-flash"},
        "memory": {"connection": "deepseek", "model": "deepseek-flash"},
        "expansion": {"connection": "deepseek", "model": "deepseek-flash"},
        "rerank": {"connection": "siliconflow", "model": "Qwen/Qwen3-VL-Reranker-8B"},
        "embedding": {"connection": "siliconflow", "model": "BAAI/bge-m3"},
    },
}

# DEFAULT documents the legacy layout; a new installation has no provider,
# model, or credential assumptions until the user configures a connection.
EMPTY = {
    "connections": [],
    "chat_models": [],
    "roles": {role: {"connection": "", "model": ""} for role in DEFAULT["roles"]},
}
EMPTY["roles"]["memory"]["follow_main"] = True

PROVIDERS = {"deepseek", "siliconflow", "openai_compatible"}
MODEL_LIST_LIMIT = 500
MODEL_RESPONSE_LIMIT = 2 * 1024 * 1024


class ModelDiscoveryError(ValueError):
    """A fixed, user-safe discovery error; never contains provider content."""


def discovery_http_error(status):
    # Show the HTTP classification, never an upstream body, URL, header or key.
    messages = {
        400: "服务商拒绝模型列表请求，请核对 API 地址及接口类型",
        401: "服务商拒绝了此 API Key，请确认它来自当前所选平台，且完整、有效",
        402: "服务商要求检查账户余额或计费状态",
        403: "服务商拒绝访问，请检查此 Key 的权限及账户或地区限制",
        404: "此 API 地址没有模型列表接口，请核对 Base URL",
        405: "此 API 地址不支持获取模型列表，请核对 Base URL",
        429: "服务商限制了请求频率或账户配额，请稍后重试并检查账户配额",
    }
    if 300 <= status < 400:
        reason = (
            "接口要求重定向；为避免密钥发往其他地址，未自动跳转，请填写最终 API 地址"
        )
    elif status >= 500:
        reason = "服务商或网关暂时出错，请稍后重试"
    else:
        reason = messages.get(status, "服务商未成功返回模型列表，请检查接口和账户状态")
    return ModelDiscoveryError(f"{reason}（HTTP {status}）。")


def validated_connection(item):
    """Validate a draft without saving it or looking up any credentials."""
    if not isinstance(item, dict):
        raise ValueError("连接配置无效")
    cid = item.get("id")
    if not isinstance(cid, str) or not cid.strip() or len(cid) > 80:
        raise ValueError("连接 ID 缺失或无效")
    if (
        not isinstance(item.get("name"), str)
        or not item["name"].strip()
        or len(item["name"]) > 180
    ):
        raise ValueError("请填写连接名称（最多 180 字）")
    base = item.get("base_url")
    if (
        not isinstance(base, str)
        or not base.strip()
        or len(base) > 2048
        or any(ord(c) < 32 for c in base)
    ):
        raise ValueError("API 地址无效")
    base = base.strip().rstrip("/")
    try:
        url = urlsplit(base)
        url.port  # Reject malformed ports before any credential lookup.
        if (
            url.username
            or url.password
            or url.query
            or url.fragment
            or not url.hostname
        ):
            raise ValueError()
    except ValueError:
        raise ValueError(
            "API 地址不能包含凭据、查询参数或片段，且须为有效地址"
        ) from None
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}
    ):
        raise ValueError("云端 API 地址必须使用 HTTPS")
    if not isinstance(item.get("provider"), str) or item["provider"] not in PROVIDERS:
        raise ValueError("不支持的接口类型；其他服务请选择 OpenAI 兼容接口")
    key = item.get("api_key")
    if key is not None and (
        not isinstance(key, str) or len(key) > 8192 or any(ord(c) < 32 for c in key)
    ):
        raise ValueError("API Key 必须为有效文本")
    if any(
        key in item and not isinstance(item[key], bool)
        for key in ("clear_key", "session_only")
    ):
        raise ValueError("密钥保存选项无效")
    result = {
        "id": cid,
        "name": item["name"].strip(),
        "provider": item["provider"],
        "base_url": base,
    }
    result.update(request_settings(item))
    # Explicit blanks clear a saved override. Omitted fields from older clients
    # are left alone by save(). Protocol changes do not change key ownership.
    for key in ("api_protocol", "output_token_parameter", "reasoning_effort"):
        if key in item and key not in result:
            result[key] = None
    return result


def same_endpoint(first, second):
    return bool(
        first
        and second
        and first.get("provider") == second.get("provider")
        and first.get("base_url", "").strip().rstrip("/")
        == second.get("base_url", "").strip().rstrip("/")
    )


def model_choice_id(connection, model):
    """Stable identity for migrated/default choices, independent of display names."""
    value = json.dumps([connection, model], ensure_ascii=False, separators=(",", ":"))
    return "model-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


CAPABILITY_FIELDS = (
    "context_window",
    "max_output_tokens",
    "tokenizer_encoding",
    "capabilities_source",
    "capabilities_note",
)


def model_capabilities(item):
    """Validate explicit capabilities without inferring them from a model name."""
    result = {}
    for key in ("context_window", "max_output_tokens"):
        value = item.get(key)
        if value in (None, ""):
            continue
        if type(value) is not int or not 1 <= value <= 100_000_000:
            raise ValueError(
                "模型上下文窗口和最大输出必须填写服务商确认的正整数 Token 数"
            )
        result[key] = value
    encoding = item.get("tokenizer_encoding")
    if encoding:
        if (
            not isinstance(encoding, str)
            or len(encoding) > 100
            or any(ord(c) < 32 for c in encoding)
        ):
            raise ValueError("模型 Tokenizer 配置无效")
        result["tokenizer_encoding"] = encoding
    source = item.get("capabilities_source")
    if source:
        if source not in {
            "manual",
            "provider",
            "verified_documentation",
            "verified_request",
        }:
            raise ValueError("模型能力信息来源无效")
        result["capabilities_source"] = source
    note = item.get("capabilities_note")
    if note:
        if (
            not isinstance(note, str)
            or len(note) > 500
            or any(ord(c) < 32 for c in note)
        ):
            raise ValueError("模型能力说明无效")
        result["capabilities_note"] = note
    return result


def discovered_capabilities(row):
    """Only consume explicit numeric capability fields returned by the provider."""
    result = {}
    for target, names in (
        (
            "context_window",
            ("context_window", "context_length", "max_context_tokens", "max_model_len"),
        ),
        (
            "max_output_tokens",
            ("max_output_tokens", "max_completion_tokens", "output_limit"),
        ),
    ):
        for name in names:
            value = row.get(name)
            if type(value) is int and 1 <= value <= 100_000_000:
                result[target] = value
                break
    if result:
        result["capabilities_source"] = "provider"
    return result


def with_chat_models(data):
    """Upgrade old settings in memory only; retain user choices and their IDs."""
    data = copy.deepcopy(data)
    main = data["roles"]["main"]
    choices = data.get("chat_models")
    configured = bool(
        main.get("connection")
        and main.get("model")
        and any(c["id"] == main["connection"] for c in data["connections"])
    )
    if choices is None:
        choices = []
        connection = next(
            (c for c in data["connections"] if c["id"] == main["connection"]), None
        )
        if (
            configured
            and connection is not None
            and connection["provider"] == "deepseek"
        ):
            for model, name in (
                ("deepseek-flash", "DeepSeek Flash"),
                ("deepseek-v4-pro", "DeepSeek Pro"),
            ):
                choices.append(
                    {
                        "id": model_choice_id(connection["id"], model),
                        "name": name,
                        "connection": connection["id"],
                        "model": model,
                    }
                )
    if configured and not any(
        c["connection"] == main["connection"] and c["model"] == main["model"]
        for c in choices
    ):
        cid = model_choice_id(main["connection"], main["model"])
        existing = {c["id"] for c in choices}
        base, suffix = cid, 1
        while cid in existing:
            cid = base + "-" + str(suffix)
            suffix += 1
        choices.append({"id": cid, "name": main["model"], **main})
    data["chat_models"] = choices
    return data


class Settings:
    def __init__(self, directory, namespace, vault=None):
        self.directory = directory
        self.path = directory / "settings.json"
        self.binding = directory / "embedding-index.json"
        self.vault = vault or Vault(namespace)
        self.openalex_vault = Vault(namespace + ":openalex", self.vault.backend)
        self.tinyfish_vault = Vault(namespace + ":tinyfish", self.vault.backend)
        self.mineru_vault = Vault(namespace + ":mineru", self.vault.backend)
        self.lock = threading.RLock()

    def read(self):
        data = json.loads(self.path.read_text("utf-8")) if self.path.exists() else EMPTY
        return with_chat_models(data)

    def reasoning_capability(self, connection, choice):
        from thesis_research.reasoning_capabilities import (
            identity,
            identity_key,
            resolve_capability,
        )

        path = self.directory / "model-reasoning.json"
        try:
            cache = json.loads(path.read_text("utf-8")) if path.exists() else {}
        except (ValueError, OSError):
            cache = {}
        if not isinstance(cache, dict):
            cache = {}
        return resolve_capability(
            connection,
            choice,
            cache.get(
                identity_key(
                    identity(connection, choice["model"], choice.get("api_protocol"))
                )
            ),
        )

    def public(self):
        data = self.read()
        data.setdefault("rerank_enabled", True)
        connections = {c["id"]: c for c in data["connections"]}
        for choice in data["chat_models"]:
            from .capacity_catalog import defaults_for

            defaults = defaults_for(connections[choice["connection"]], choice["model"])
            if defaults:
                choice["capacity_defaults"] = defaults
            choice["reasoning_capabilities"] = self.reasoning_capability(
                connections[choice["connection"]], choice
            )
            from thesis_research.cache_policy import (
                resolve_capability as cache_capability,
            )

            choice["cache_capabilities"] = cache_capability(
                connections[choice["connection"]], choice
            )
        credential_error = None
        for conn in data["connections"]:
            length = len(self.vault.get(conn["id"]) or "")
            conn["has_key"] = bool(length)
            conn["key_length"] = length
            credential_error = credential_error or getattr(
                self.vault, "last_error", None
            )
            conn["key_storage"] = (
                "session"
                if conn["id"] in self.vault.session
                else "system"
                if conn["has_key"]
                else "none"
            )
        data["credential_store_available"] = self.vault.backend is not None
        data["credential_store_error"] = credential_error
        data["embedding_binding"] = (
            json.loads(self.binding.read_text("utf-8"))
            if self.binding.exists()
            else None
        )
        main = data["roles"]["main"]
        data["default_model_choice"] = next(
            (
                c["id"]
                for c in data["chat_models"]
                if c["connection"] == main["connection"] and c["model"] == main["model"]
            ),
            None,
        )
        data["configured"] = data["default_model_choice"] is not None
        from .client_settings import public as client_preferences

        data["external_clients"] = client_preferences(self.directory)
        data["tinyfish"] = self.tinyfish_status()
        data["openalex"] = self.openalex_status()
        data["mineru"] = self.mineru_status()
        from thesis_research.review_skill import SKILL_PATH

        data["review_skill"] = {
            "enabled": data.get("review_skill_enabled", True),
            "available": SKILL_PATH.is_file(),
        }
        return data

    def save_review_skill(self, payload):
        if not isinstance(payload, dict) or type(payload.get("enabled")) is not bool:
            raise ValueError("综述技能开关必须是布尔值")
        with self.lock:
            data = self.read()
            data["review_skill_enabled"] = payload["enabled"]
            atomic_json(self.path, data)
            return self.public()["review_skill"]

    def remove_processing_model(self, role, expected, registry):
        """Detach only the selected role. Never clear a shared provider or its key."""
        if role not in ("embedding", "rerank") or not isinstance(expected, dict):
            raise ValueError("模型用途配置无效")
        with registry.lock, self.lock:
            data = self.read()
            current = data["roles"][role]
            if not current.get("model") or any(
                expected.get(k) != current.get(k) for k in ("connection", "model")
            ):
                raise ValueError("当前模型已变更，请重新打开设置后再移除。")
            data["roles"][role] = {"connection": "", "model": ""}
            if role == "rerank":
                data["rerank_enabled"] = False
            # Holding the queue lock prevents new vector batches from starting
            # during the save. Already submitted requests may finish normally.
            pause = role == "embedding" and not registry.controls()["vector_paused"]
            if pause:
                registry.pause("vector", True)
            try:
                atomic_json(self.path, data)
            except Exception:
                if pause:
                    registry.pause("vector", False)
                raise
            return data["roles"][role]

    def save_rerank(self, payload):
        enabled = payload.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("精排开关必须是布尔值")
        with self.lock:
            data = self.read()
            if enabled and not data["roles"]["rerank"]["model"]:
                raise ValueError("请先保存文献精排模型。")
            data["rerank_enabled"] = enabled
            atomic_json(self.path, data)
            return {"enabled": enabled}

    def mineru_status(self):
        with self.lock:
            length = len(self.mineru_vault.get("parse") or "")
            has_key = bool(length)
            return {
                "has_key": has_key,
                "key_length": length,
                "key_storage": (
                    "session" if "parse" in self.mineru_vault.session else "system"
                )
                if has_key
                else "none",
                "base_url": "https://mineru.net",
                "model": "vlm",
            }

    def mineru_key(self):
        with self.lock:
            return self.mineru_vault.get("parse")

    def save_mineru(self, payload):
        key = payload.get("api_key", "")
        session = payload.get("session_only", False)
        clear = payload.get("clear", False)
        if (
            not isinstance(key, str)
            or len(key) > 8192
            or type(session) is not bool
            or type(clear) is not bool
            or any(not 33 <= ord(c) <= 126 for c in key.strip())
        ):
            raise ValueError("MinerU API Key 配置无效")
        with self.lock:
            if clear:
                self.mineru_vault.clear("parse")
            elif key.strip():
                self.mineru_vault.put("parse", key.strip(), session)
            return self.mineru_status()

    def openalex_enabled(self):
        return self.read().get("openalex_enabled", True) is True

    def openalex_key(self):
        return self.openalex_vault.get("index") if self.openalex_enabled() else None

    def openalex_status(self):
        with self.lock:
            length = len(self.openalex_vault.get("index") or "")
            has_key = bool(length)
            storage = "session" if "index" in self.openalex_vault.session else "system"
            return {
                "enabled": self.openalex_enabled(),
                "has_key": has_key,
                "key_length": length,
                "key_storage": storage if has_key else "none",
            }

    def save_openalex(self, payload):
        key = payload.get("api_key", "")
        if (
            set(payload) - {"api_key", "clear", "enabled", "session_only"}
            or any(
                type(payload[k]) is not bool
                for k in ("enabled", "clear", "session_only")
                if k in payload
            )
            or not isinstance(key, str)
            or len(key) > 1024
            or any(not 33 <= ord(c) <= 126 for c in key.strip())
            or (payload.get("clear") and key)
        ):
            raise ValueError("OpenAlex Key 配置无效")
        with self.lock:
            if payload.get("clear"):
                self.openalex_vault.clear("index")
            elif key.strip():
                self.openalex_vault.put(
                    "index", key.strip(), payload.get("session_only", False)
                )
            if "enabled" in payload:
                data = self.read()
                data["openalex_enabled"] = payload["enabled"]
                atomic_json(self.path, data)
            return self.openalex_status()

    def tinyfish_status(self):
        with self.lock:
            length = len(self.tinyfish_vault.get("search") or "")
            has_key = bool(length)
            storage = "session" if "search" in self.tinyfish_vault.session else "system"
            return {
                "has_key": has_key,
                "key_length": length,
                "key_storage": storage if has_key else "none",
                "enabled": self.read().get("tinyfish_enabled", True),
            }

    def tinyfish_key(self):
        with self.lock:
            if not self.read().get("tinyfish_enabled", True):
                return None
            return self.tinyfish_vault.get("search")

    def save_tinyfish(self, payload):
        key = payload.get("api_key", "")
        session_only = payload.get("session_only", False)
        clear = payload.get("clear", False)
        if (
            not isinstance(key, str)
            or len(key) > 2048
            or type(session_only) is not bool
            or type(clear) is not bool
            or "enabled" in payload
            and type(payload["enabled"]) is not bool
        ):
            raise ValueError("TinyFish Key 配置无效")
        key = key.strip()
        if any(not 33 <= ord(c) <= 126 for c in key):
            raise ValueError("请粘贴完整的 TinyFish API Key")
        with self.lock:
            if clear:
                self.tinyfish_vault.clear("search")
            elif key:
                self.tinyfish_vault.put("search", key, session_only)
            if "enabled" in payload:
                data = self.read()
                data["tinyfish_enabled"] = payload["enabled"]
                atomic_json(self.path, data)
            return self.tinyfish_status()

    def test_tinyfish(self):
        from thesis_research.tinyfish import test_connection

        # An explicit test may use a disabled service's saved key. It never
        # enables the service for research tasks or changes the saved setting.
        with self.lock:
            key = self.tinyfish_vault.get("search")
        if not key:
            raise ValueError("请先保存 TinyFish API Key")
        # Network I/O must not hold the settings lock or change stored keys.
        return test_connection(key)

    def save(self, payload):
        choice = payload.get("test_chat_model") if isinstance(payload, dict) else None
        role = payload.get("test_role") if isinstance(payload, dict) else None
        if role is not None:
            if (
                role not in ("embedding", "rerank")
                or choice is not None
                or not isinstance(payload.get("roles"), dict)
                or role not in payload["roles"]
            ):
                raise ValueError("模型用途配置无效")
        elif choice is None:
            return self._save(payload)
        elif not isinstance(choice, str) or not choice:
            raise ValueError("聊天模型 ID 缺失或重复")
        # Probe the validated draft before changing either credentials or the
        # active model. The network call runs outside the profile lock.
        target = role or "main"
        candidate = self._save(payload, choice, test_role=target)
        result = self._test_config(target, candidate)
        if not result["ok"]:
            raise ValueError(result["error"])
        return self._save(payload, choice, test_role=target, tested=candidate)

    def _save(self, payload, test_choice=None, *, test_role=None, tested=None):
        with self.lock:
            if not isinstance(payload, dict) or not isinstance(
                payload.get("roles"), dict
            ):
                raise ValueError("模型用途配置无效")
            previous = self.read()
            previous_connections = {c["id"]: c for c in previous["connections"]}
            # A UI which does not know a future/legacy field must not erase it.
            cleaned = copy.deepcopy(previous)
            cleaned["connections"] = []
            seen = set()
            items = payload.get("connections", [])
            if not isinstance(items, list) or not 1 <= len(items) <= 100:
                raise ValueError("请配置 1—100 条服务连接")
            for item in items:
                connection = validated_connection(item)
                cid = connection["id"]
                if cid in seen:
                    raise ValueError("连接 ID 缺失或重复")
                seen.add(cid)
                old = previous_connections.get(cid, {})
                cleaned["connections"].append(copy.deepcopy(old) | connection)
            for role in DEFAULT["roles"]:
                if role == "memory":
                    # Preserve rollback data verbatim. It no longer participates
                    # in runtime validation, credential resolution or UI saves.
                    continue
                item = payload["roles"].get(
                    role, previous["roles"].get(role, EMPTY["roles"][role])
                )
                if (
                    role == "expansion"
                    and role not in payload["roles"]
                    and not item.get("connection")
                ):
                    item = cleaned["roles"]["main"]
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("connection", ""), str)
                    or not isinstance(item.get("model", ""), str)
                    or len(item.get("model", "")) > 180
                    or len(item.get("connection", "")) > 80
                ):
                    raise ValueError(f"请配置 {role} 的连接和模型 ID")
                if (
                    role == "memory"
                    and "follow_main" in item
                    and not isinstance(item["follow_main"], bool)
                ):
                    raise ValueError("Memory 跟随聊天模型选项无效")
                connection, model = (
                    item.get("connection", ""),
                    item.get("model", "").strip(),
                )
                follows = role == "memory" and item.get("follow_main", False)
                optional_blank = (
                    role in {"embedding", "rerank"}
                    and not connection.strip()
                    and not model
                )
                if follows or optional_blank:
                    connection, model = "", ""
                elif role != "expansion" and (connection not in seen or not model):
                    raise ValueError(f"请配置 {role} 的连接和模型 ID")
                cleaned["roles"][role] = copy.deepcopy(
                    previous["roles"].get(role, {})
                ) | {"connection": connection, "model": model}
                if role == "memory":
                    cleaned["roles"][role]["follow_main"] = bool(follows)
            choices = payload.get("chat_models")
            if choices is None:
                # Older clients do not know this field: preserve saved choices.
                choices = (
                    self.read()["chat_models"]
                    if self.path.exists()
                    else with_chat_models(cleaned)["chat_models"]
                )
            if not isinstance(choices, list) or len(choices) > 200:
                raise ValueError("聊天模型列表无效或超过 200 项")
            cleaned["chat_models"] = []
            previous_choices = {c["id"]: c for c in previous.get("chat_models", [])}
            choice_ids = set()
            for item in choices:
                if not isinstance(item, dict):
                    raise ValueError("聊天模型配置无效")
                cid = item.get("id")
                if (
                    not isinstance(cid, str)
                    or not cid.strip()
                    or len(cid) > 180
                    or cid in choice_ids
                ):
                    raise ValueError("聊天模型 ID 缺失或重复")
                choice_ids.add(cid)
                if (
                    not isinstance(item.get("connection"), str)
                    or item["connection"] not in seen
                    or not isinstance(item.get("model"), str)
                    or not item["model"].strip()
                    or len(item["model"]) > 180
                ):
                    raise ValueError("请为每个聊天模型选择有效连接并填写模型 ID")
                if (
                    not isinstance(item.get("name"), str)
                    or not item["name"].strip()
                    or len(item["name"]) > 180
                ):
                    raise ValueError("请为聊天模型填写显示名称（最多 180 字）")
                old = previous_choices.get(cid, {})
                selected = copy.deepcopy(old) | {
                    "id": cid,
                    "name": item["name"].strip(),
                    "connection": item["connection"],
                    "model": item["model"].strip(),
                }
                old_conn = previous_connections.get(old.get("connection"))
                new_conn = next(
                    c
                    for c in cleaned["connections"]
                    if c["id"] == selected["connection"]
                )
                capability_identity = {
                    "connection": selected["connection"],
                    "model": selected["model"],
                    "provider": new_conn["provider"],
                    "base_url": new_conn["base_url"],
                }
                identity_changed = old and (
                    old.get("connection") != selected["connection"]
                    or old.get("model") != selected["model"]
                    or not same_endpoint(old_conn, new_conn)
                )
                if identity_changed:
                    for key in CAPABILITY_FIELDS:
                        selected.pop(key, None)
                # Missing fields from older clients preserve existing values;
                # explicit blanks from the new UI clear them.
                for key in CAPABILITY_FIELDS:
                    if key in item:
                        selected.pop(key, None)
                capability_input = (
                    item
                    if not identity_changed
                    or item.get("capabilities_for") == capability_identity
                    else {}
                )
                selected.update(model_capabilities(capability_input))
                for key in (
                    "api_protocol",
                    "output_token_parameter",
                    "reasoning_effort",
                ):
                    if key in item or identity_changed:
                        selected.pop(key, None)
                selected.update(request_settings(item))
                from thesis_research.reasoning_capabilities import (
                    identity as reasoning_identity,
                    validate_capability,
                    select_reasoning,
                )

                rid = reasoning_identity(
                    new_conn, selected["model"], selected.get("api_protocol")
                )
                if (
                    old
                    and old_conn
                    and reasoning_identity(
                        old_conn, old["model"], old.get("api_protocol")
                    )
                    != rid
                ):
                    selected.pop("reasoning_choice", None)
                if selected.get("reasoning_for") != rid:
                    selected.pop("reasoning_override", None)
                    selected.pop("reasoning_for", None)
                if "reasoning_override" in item:
                    selected.pop("reasoning_override", None)
                    selected.pop("reasoning_for", None)
                    if item["reasoning_override"] is not None:
                        if item.get("reasoning_for") != rid:
                            raise ValueError("推理能力配置与当前模型、服务或协议不匹配")
                        selected["reasoning_override"] = validate_capability(
                            item["reasoning_override"]
                        )
                        selected["reasoning_for"] = rid
                if "reasoning_choice" in item:
                    cap = self.reasoning_capability(new_conn, selected)
                    select_reasoning(cap, item["reasoning_choice"])
                    selected["reasoning_choice"] = item["reasoning_choice"] or "default"
                    selected.pop("reasoning_effort", None)
                from thesis_research.cache_policy import (
                    apply_settings as apply_cache_settings,
                )

                apply_cache_settings(selected, item, new_conn, old_conn, old)
                if selected.get("context_window") or selected.get("max_output_tokens"):
                    selected["capabilities_for"] = capability_identity
                else:
                    selected.pop("capabilities_for", None)
                cleaned["chat_models"].append(selected)
            cleaned = with_chat_models(cleaned)
            identity = self.identity(cleaned)
            # Only the explicit remove action can detach a bound model. Later
            # saves of unrelated settings must also work while it is detached.
            detached = (
                not identity["model"] and not previous["roles"]["embedding"]["model"]
            )
            if self.binding.exists() and not detached:
                bound = json.loads(self.binding.read_text("utf-8"))
                if any(bound[k] != identity[k] for k in identity):
                    raise ValueError(
                        "现有索引已绑定 Embedding 服务和模型，不能直接更换后混用旧向量。"
                    )
            # A saved credential belongs to its endpoint, not merely a reused ID.
            for item, connection in zip(items, cleaned["connections"]):
                if (
                    self.vault.get(item["id"])
                    and not same_endpoint(
                        previous_connections.get(item["id"]), connection
                    )
                    and not (item.get("api_key") or "").strip()
                    and not item.get("clear_key")
                ):
                    raise ValueError(
                        "更改已有连接的 API 地址或接口类型时，请填写新 API Key 或明确清除旧密钥。"
                    )
            if test_role is not None:
                if test_role == "main":
                    choice = next(
                        (m for m in cleaned["chat_models"] if m["id"] == test_choice),
                        None,
                    )
                    if choice is None:
                        raise ValueError("所选聊天模型不存在，请刷新模型列表后重试")
                else:
                    choice = cleaned["roles"][test_role]
                    if not choice["connection"] or not choice["model"]:
                        raise ValueError("模型用途配置无效")
                item = next(i for i in items if i["id"] == choice["connection"])
                key = (item.get("api_key") or "").strip() or self.vault.get(item["id"])
                if not key or item.get("clear_key"):
                    raise ValueError("此连接尚未配置密钥")
                cfg = self.snapshot(
                    model_choice=test_choice,
                    _draft=(copy.deepcopy(cleaned), {item["id"]: key}),
                )[test_role]
                if tested is None:
                    return cfg
                if cfg != tested:
                    if test_role != "main":
                        raise ValueError("服务配置已改变，请重新获取模型列表。")
                    raise ValueError("聊天模型的连接已变更，请刷新模型列表后重新发送")
            # Validate everything before touching credentials or configuration.
            for item, connection in zip(items, cleaned["connections"]):
                if item.get("clear_key"):
                    self.vault.clear(item["id"])
                elif (item.get("api_key") or "").strip():
                    # A session-only replacement must not expose the old
                    # endpoint's persistent key after the next backend restart.
                    if item.get("session_only") and not same_endpoint(
                        previous_connections.get(item["id"]), connection
                    ):
                        self.vault.clear(item["id"])
                    self.vault.put(
                        item["id"],
                        item["api_key"].strip(),
                        bool(item.get("session_only")),
                    )
            atomic_json(self.path, cleaned)
            return self.public()

    @staticmethod
    def identity(data):
        role = data["roles"]["embedding"]
        if not role.get("connection") and not role.get("model"):
            return {"provider": "openai_compatible", "base_url": "", "model": ""}
        conn = next(c for c in data["connections"] if c["id"] == role["connection"])
        return {
            "provider": conn["provider"],
            "base_url": conn["base_url"].rstrip("/"),
            "model": role["model"],
        }

    def index_identity(self):
        """Open the stored collection with its original metadata, never its key."""
        with self.lock:
            identity = self.identity(self.read())
            if not identity["model"] and self.binding.exists():
                bound = json.loads(self.binding.read_text("utf-8"))
                return {k: bound[k] for k in identity}
            return identity

    def snapshot(
        self,
        model_choice=None,
        model=None,
        model_connection=None,
        reasoning_choice=None,
        *,
        _draft=None,
    ):
        with self.lock:
            data = self.read() if _draft is None else _draft[0]
            key_for = self.vault.get if _draft is None else _draft[1].get
            connections = {c["id"]: c for c in data["connections"]}
            choice = None
            if model_choice is not None:
                choice = next(
                    (c for c in data["chat_models"] if c["id"] == model_choice), None
                )
                if choice is None:
                    raise ValueError("所选聊天模型不存在，请刷新模型列表后重试")
                if model is not None and model != choice["model"]:
                    raise ValueError("聊天模型选择与模型 ID 不一致，请刷新后重试")
            elif model is not None:
                # Compatibility with the previous frontend is restricted to the
                # default connection; never guess a credential from a model ID.
                choice = next(
                    (
                        c
                        for c in data["chat_models"]
                        if c["model"] == model
                        and c["connection"] == data["roles"]["main"]["connection"]
                    ),
                    None,
                )
                if choice is None:
                    raise ValueError("此模型不在默认连接的聊天模型列表中，请重新选择")
            if choice:
                data["roles"]["main"] = {
                    "connection": choice["connection"],
                    "model": choice["model"],
                }
            else:
                choice = next(
                    (
                        c
                        for c in data["chat_models"]
                        if c["connection"] == data["roles"]["main"]["connection"]
                        and c["model"] == data["roles"]["main"]["model"]
                    ),
                    None,
                )
            if (
                model_connection is not None
                and model_connection != data["roles"]["main"]["connection"]
            ):
                raise ValueError("聊天模型的连接已变更，请刷新模型列表后重新发送")
            roles = {}
            for role in DEFAULT["roles"]:
                item = data["roles"].get(role, EMPTY["roles"][role])
                if role in {"expansion", "memory"}:
                    continue
                if not item.get("connection") and not item.get("model"):
                    roles[role] = {
                        "id": "",
                        "name": "未配置",
                        "provider": "openai_compatible",
                        "base_url": "",
                        "model": "",
                        "key": None,
                    }
                else:
                    roles[role] = connections[item["connection"]] | {
                        "model": item["model"],
                        "key": key_for(item["connection"]),
                    }
            if data.get("rerank_enabled") is False:
                roles["rerank"]["enabled"] = False
            if choice:
                roles["main"]["model_choice"] = choice["id"]
                from .capacity_catalog import with_defaults

                roles["main"].update(
                    model_capabilities(with_defaults(roles["main"], choice))
                )
                roles["main"].update(request_settings(choice))
            main = roles["main"]
            if main["model"]:
                main["api_protocol"] = resolve_protocol(
                    main["provider"], main["base_url"], main.get("api_protocol")
                )
                from thesis_research.reasoning_capabilities import select_reasoning

                cap = self.reasoning_capability(
                    main, choice or {"model": main["model"]}
                )
                selected = (
                    reasoning_choice
                    if reasoning_choice is not None
                    else (choice or {}).get("reasoning_choice")
                )
                if selected is not None or not main.get("reasoning_effort"):
                    main["reasoning_options"] = select_reasoning(cap, selected)
                    main.pop("reasoning_effort", None)
                from thesis_research.cache_policy import (
                    resolve_capability as cache_capability,
                    select_policy,
                )

                main["cache_options"] = select_policy(
                    cache_capability(main, choice or {"model": main["model"]}),
                    (choice or {}).get("cache_retention"),
                )
            # Preserve legacy expansion settings on disk; each task uses its
            # selected chat connection consistently for query expansion.
            if roles["main"]["model"]:
                roles["main"]["review_skill_enabled"] = data.get(
                    "review_skill_enabled", True
                )
            roles["expansion"] = dict(roles["main"])
            if "cache_options" in roles["expansion"]:
                roles["expansion"]["cache_options"] = None
            return roles

    def discover_models(self, connection, kind="chat"):
        """Explicit read-only model discovery. Never call a generation API."""
        import httpx
        import time

        if not isinstance(kind, str) or kind not in {"chat", "embedding", "rerank"}:
            raise ValueError("请选择有效的模型用途")
        draft = validated_connection(connection)
        with self.lock:
            saved = next(
                (c for c in self.read()["connections"] if c["id"] == draft["id"]), None
            )
            key = (connection.get("api_key") or "").strip()
            if connection.get("clear_key"):
                key = ""
            elif not key:
                if not same_endpoint(saved, draft):
                    raise ValueError(
                        "请为此连接填写 API Key；更改地址或接口类型后不能复用旧密钥。"
                    )
                key = self.vault.get(draft["id"])
        if not key:
            raise ValueError("请先填写此连接的 API Key，再获取模型列表。")
        provider = draft["provider"]
        if provider == "deepseek" and kind != "chat":
            return {
                "models": [],
                "kind": kind,
                "filtered": True,
                "truncated": False,
                "notice": "DeepSeek 连接未提供此用途的模型列表，请选择支持该用途的其他连接。",
            }
        params = (
            {
                "sub_type": {
                    "chat": "chat",
                    "embedding": "embedding",
                    "rerank": "reranker",
                }[kind]
            }
            if provider == "siliconflow"
            else {}
        )
        try:
            started = time.monotonic()
            with httpx.Client(timeout=15, follow_redirects=False) as client:
                with client.stream(
                    "GET",
                    draft["base_url"] + "/models",
                    params=params,
                    headers={"Authorization": "Bearer " + key},
                ) as response:
                    if response.status_code != 200:
                        raise discovery_http_error(response.status_code)
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if (
                            len(body) + len(chunk) > MODEL_RESPONSE_LIMIT
                            or time.monotonic() - started > 20
                        ):
                            raise ModelDiscoveryError(
                                "模型列表响应过大或超时，请稍后重试。"
                            )
                        body.extend(chunk)
            result = json.loads(body)
            rows = result.get("data") if isinstance(result, dict) else None
            if not isinstance(rows, list):
                raise ModelDiscoveryError("模型列表格式不兼容，请核对服务地址。")
        except ModelDiscoveryError:
            raise
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("模型列表格式不兼容，请核对服务地址。") from None
        except Exception:
            raise ValueError("无法获取模型列表，请检查连接或稍后重试。") from None
        models = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            mid = row.get("id")
            if (
                not isinstance(mid, str)
                or not mid.strip()
                or len(mid) > 180
                or any(ord(c) < 32 for c in mid)
                or key in mid
            ):
                continue
            name = row.get("name")
            if (
                not isinstance(name, str)
                or not name.strip()
                or len(name) > 180
                or any(ord(c) < 32 for c in name)
                or key in name
            ):
                name = mid
            models.setdefault(
                mid,
                {"id": mid, "name": name}
                | (discovered_capabilities(row) if kind == "chat" else {}),
            )
        if kind == "chat":
            from .capacity_catalog import defaults_for

            for mid, item in models.items():
                defaults = defaults_for(draft, mid)
                if defaults:
                    item["capacity_defaults"] = defaults
        ordered = [models[mid] for mid in sorted(models)]
        from thesis_research.reasoning_capabilities import (
            discovered_capability,
            identity as reasoning_identity,
            identity_key,
            resolve_capability,
        )

        if kind == "chat":
            path = self.directory / "model-reasoning.json"
            with self.lock:
                try:
                    cache = json.loads(path.read_text("utf-8")) if path.exists() else {}
                except (ValueError, OSError):
                    cache = {}
                if not isinstance(cache, dict):
                    cache = {}
                for row in rows:
                    if not isinstance(row, dict) or row.get("id") not in models:
                        continue
                    mid = row["id"]
                    ident = reasoning_identity(draft, mid)
                    cap = discovered_capability(row, draft, ident["api_protocol"])
                    if cap:
                        cache[identity_key(ident)] = cap
                    else:
                        cache.pop(identity_key(ident), None)
                    models[mid]["reasoning_capabilities"] = resolve_capability(
                        draft, {"model": mid}, cap
                    )
                atomic_json(path, cache)
        answer = {
            "models": ordered[:MODEL_LIST_LIMIT],
            "kind": kind,
            "filtered": provider != "openai_compatible",
            "truncated": len(ordered) > MODEL_LIST_LIMIT,
        }
        if provider == "openai_compatible":
            answer["notice"] = "兼容接口可能返回全部模型，请确认所选模型支持当前用途。"
        elif not ordered:
            answer["notice"] = "此连接未返回可用模型，请检查服务权限。"
        return answer

    def bind_dimension(self, identity, dimension):
        with self.lock:
            value = identity | {"dimension": dimension}
            if (
                self.binding.exists()
                and json.loads(self.binding.read_text("utf-8")) != value
            ):
                raise ValueError("Embedding 模型、服务或维度与索引绑定不一致")
            atomic_json(self.binding, value)

    def test_role(self, role, model_choice=None):
        if role == "memory":
            raise ValueError("独立 Memory 模型已停用；历史压缩跟随本次主模型")
        if role not in DEFAULT["roles"]:
            raise ValueError("unknown_role")
        return self._test_config(role, self.snapshot(model_choice=model_choice)[role])

    @staticmethod
    def _test_config(role, cfg):
        import httpx
        import time
        from thesis_research.model_protocol import (
            connection_test_payload,
            connection_error,
            test_reply,
        )
        from thesis_research.rerank import parse_scores, reported_usage

        if not cfg["key"]:
            raise ValueError("此连接尚未配置密钥")
        base = cfg["base_url"].rstrip("/")
        payload = {"model": cfg["model"]}
        if role == "embedding":
            endpoint = "/embeddings"
            payload.update(
                input=["学术文献测试", "Research test"], encoding_format="float"
            )
        elif role == "rerank":
            endpoint = "/rerank"
            payload.update(
                query="文学修辞",
                documents=["文学作品中的比喻与反讽。", "电子元件的制造流程。"],
                return_documents=False,
            )
        else:
            endpoint, payload = connection_test_payload(cfg, tools=role == "main")
        start = time.monotonic()
        try:
            response = httpx.post(
                base + endpoint,
                json=payload,
                headers={"Authorization": "Bearer " + cfg["key"]},
                timeout=60,
                follow_redirects=False,
            )
            if response.status_code != 200:
                return {
                    "ok": False,
                    "error": connection_error(response, cfg["key"]),
                    "seconds": round(time.monotonic() - start, 2),
                }
            result = response.json()
            if role == "embedding":
                rows = sorted(result["data"], key=lambda x: x["index"])
                if (
                    [r["index"] for r in rows] != [0, 1]
                    or not rows[0]["embedding"]
                    or len(rows[0]["embedding"]) != len(rows[1]["embedding"])
                ):
                    raise ValueError("invalid_embedding_response")
                detail = {"dimension": len(rows[0]["embedding"])}
            elif role == "rerank":
                detail = {"scores": parse_scores(result["results"], 2)}
            else:
                try:
                    detail = test_reply(
                        result, cfg["api_protocol"], tools=role == "main"
                    )
                except (
                    KeyError,
                    IndexError,
                    TypeError,
                    AttributeError,
                    json.JSONDecodeError,
                ):
                    return {
                        "ok": False,
                        "error": "接口已连通，但响应结构或函数工具调用参数无效，请检查 tools / tool_choice 及所选协议。",
                        "seconds": round(time.monotonic() - start, 2),
                    }
                except ValueError as exc:
                    # test_reply errors are fixed local diagnostics, not provider text.
                    return {
                        "ok": False,
                        "error": str(exc),
                        "seconds": round(time.monotonic() - start, 2),
                    }
            return {
                "ok": True,
                **detail,
                "usage": result.get("usage")
                or reported_usage(result.get("meta") or {}),
                "seconds": round(time.monotonic() - start, 2),
            }
        except httpx.TimeoutException:
            return {
                "ok": False,
                "error": "服务响应超时，请检查网络或稍后重试；尚不能判定 Key 无效。",
                "seconds": round(time.monotonic() - start, 2),
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": type(exc).__name__,
                "seconds": round(time.monotonic() - start, 2),
            }
