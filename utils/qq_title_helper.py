"""QQ 群专属头衔同步、原始头衔备份与恢复辅助模块（OneBot v11 / aiocqhttp）

在插件通过 LLM 为群成员生成新头衔时，通过 AstrBot 的 aiocqhttp 平台适配器
调用 OneBot v11 标准接口 `set_group_special_title`，将新头衔同步下发为群友真实的
QQ 群专属头衔；同时支持在启用/下发前自动备份成员原有专属头衔，并在关闭该功能或
成员加入「头衔生成黑名单」时自动恢复其原始专属头衔。

限制与保护：
- 仅支持 OneBot v11（`aiocqhttp`，如 NapCat、Lagrange、LLOneBot 等）协议平台；
  QQ 官方 Bot、Telegram、Discord、飞书等平台会自动跳过。
- QQ 仅允许 **群主（role == "owner"）** 设置群成员专属头衔；下发与恢复前均先通过
  `get_group_member_info` 校验机器人自身在该群的身份，非群主自动跳过，避免无效请求。
- 原始头衔备份具备写保护锁：一旦某成员被插件写入过新头衔（`plugin_modified=True`），
  在恢复回原头衔之前绝不覆盖其备份的 `original_title`，防止次日刷新时把插件生成的头衔误当成原头衔。
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import unicodedata
import weakref
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from astrbot.api import logger

from .group_id_utils import extract_numeric_group_id, is_official_qq_openid, normalize_group_id

AIOCQHTTP_PLATFORM_NAME = "aiocqhttp"

# QQ 群专属头衔长度上限：最多 6 个汉字（等价 12 半角宽度单位，UTF-8 编码不超过 18 字节）
MAX_QQ_TITLE_WIDTH_UNITS = 12
MAX_QQ_TITLE_UTF8_BYTES = 18

# 默认下发/恢复间隔（秒）：适当放慢并叠加随机抖动，降低批量写操作触发 QQ 风控的概率
DEFAULT_QQ_TITLE_DELAY_SECONDS = 3.0
DEFAULT_MAX_CONSECUTIVE_FAILURES = 3

# 触发风控熔断的常见错误关键词（一旦命中立即中止本批次剩余写请求）
_RISK_CONTROL_KEYWORDS = (
    "风控",
    "频繁",
    "过于频繁",
    "冻结",
    "受限",
    "限制",
    "封禁",
    "spam",
    "rate limit",
    "too fast",
    "too many",
    "retcode=45",
    "retcode: 45",
    "retcode=10003",
)

# 按事件循环隔离的全局串行写锁，确保多群同时定时推送时不会并发高频调用 QQ 群头衔写接口
_LOOP_WRITE_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _get_qq_title_write_lock() -> asyncio.Lock:
    """获取绑定到当前事件循环的全局串行写锁。"""
    loop = asyncio.get_running_loop()
    lock = _LOOP_WRITE_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _LOOP_WRITE_LOCKS[loop] = lock
    return lock


def _is_qq_risk_control_error(exc: BaseException) -> bool:
    """判断异常文本是否疑似命中 QQ/OneBot 频控或风控限制。"""
    text = str(exc or "").lower()
    if not text:
        return False
    return any(kw in text for kw in _RISK_CONTROL_KEYWORDS)


async def _sleep_with_jitter(delay_seconds: float, jitter: bool = True) -> None:
    """按安全间隔休眠；开启抖动时在 [0.85x, 1.35x] 区间随机浮动，模拟人工操作节奏。"""
    if delay_seconds <= 0:
        return
    actual = (
        random.uniform(delay_seconds * 0.85, delay_seconds * 1.35)
        if jitter
        else delay_seconds
    )
    await asyncio.sleep(actual)

# 合法的 QQ 号 / QQ 群号数字长度范围（5~15 位正整数）
_QQ_NUMERIC_ID_RE = re.compile(r"^[1-9]\d{4,14}$")
# 控制字符清理正则
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _is_valid_qq_id(value: Any) -> bool:
    """判断是否为合法的正整数 QQ 号 / QQ 群号。"""
    text = str(value or "").strip()
    if not text or is_official_qq_openid(text):
        return False
    return bool(_QQ_NUMERIC_ID_RE.fullmatch(text))


def _extract_qq_group_id(group_id: Any) -> Optional[int]:
    """从群标识中提取合法的 QQ 群号整数；非 QQ 数字群号（如 TG 负数 ID、官方 openid）返回 None。"""
    raw = normalize_group_id(group_id)
    if not raw or is_official_qq_openid(raw):
        return None
    if _is_valid_qq_id(raw):
        return int(raw)
    if ":" in raw:
        tail = raw.rsplit(":", 1)[-1].strip()
        if "_" in tail:
            tail = tail.rsplit("_", 1)[-1].strip()
        if _is_valid_qq_id(tail):
            return int(tail)
        extracted = extract_numeric_group_id(tail)
        if _is_valid_qq_id(extracted):
            return int(extracted)
    return None


def _char_width_units(ch: str) -> int:
    """计算单个 Unicode 字符在 QQ 头衔中的显示宽度单位（ASCII/半角=1，汉字/全角/Emoji=2，组合标记=0）。"""
    category = unicodedata.category(ch)
    if category in ("Mn", "Me", "Cf"):
        return 0
    if ord(ch) < 128 or unicodedata.east_asian_width(ch) in ("Na", "H"):
        return 1
    return 2


def normalize_qq_special_title(raw_title: Any) -> str:
    """清洗并截断头衔文本，使其符合 QQ 群专属头衔长度与字符规范。

    Args:
        raw_title: 字符串或包含 ``title`` 字段的字典。

    Returns:
        合法的非空头衔字符串；若输入为空或无效则返回 ``""``。
    """
    if isinstance(raw_title, dict):
        raw_title = raw_title.get("title", "")
    if raw_title is None:
        return ""

    cleaned = _CONTROL_CHARS_RE.sub("", str(raw_title)).strip()
    if not cleaned:
        return ""

    chars: List[str] = []
    used_width = 0
    used_bytes = 0

    for ch in cleaned:
        ch_width = _char_width_units(ch)
        ch_bytes = len(ch.encode("utf-8"))
        if used_width + ch_width > MAX_QQ_TITLE_WIDTH_UNITS:
            break
        if used_bytes + ch_bytes > MAX_QQ_TITLE_UTF8_BYTES:
            break
        chars.append(ch)
        used_width += ch_width
        used_bytes += ch_bytes

    # 避免截断在复合 Emoji 的零宽连接符（ZWJ / 变体选择符）之后留下残缺尾部
    while chars and chars[-1] in ("\u200d", "\ufe0f", "\ufe0e"):
        chars.pop()

    return "".join(chars).strip()


def _extract_member_special_title(member_info: Any) -> str:
    """从 OneBot 群成员信息字典提取当前专属头衔（无头衔时返回 ``""``）。"""
    if not isinstance(member_info, dict):
        return ""
    raw = member_info.get("title")
    if raw is None:
        raw = member_info.get("special_title", "")
    return _CONTROL_CHARS_RE.sub("", str(raw or "")).strip()


class QQTitleBackupStore:
    """持久化管理各 QQ 群成员在插件介入前的原始专属头衔备份。

    存储结构::

        {
          "version": 1,
          "groups": {
            "<group_id>": {
              "backed_up_at": "2026-12-30T04:20:00",
              "users": {
                "<user_id>": {
                  "original_title": "元老",
                  "plugin_modified": true,
                  "last_synced_title": "首席摸鱼官",
                  "updated_at": "2026-12-30T04:25:00"
                }
              }
            }
          }
        }
    """

    def __init__(self, path: Union[str, Path]):
        p = Path(path)
        if p.suffix.lower() != ".json":
            p = p / "qq_title_backups.json"
        self.file_path: Path = p
        self._lock = asyncio.Lock()
        self._loaded = False
        self._data: Dict[str, Any] = {"version": 1, "groups": {}}

    @staticmethod
    def _norm_gid(group_id: Any) -> str:
        qq_gid = _extract_qq_group_id(group_id)
        if qq_gid is not None:
            return str(qq_gid)
        return normalize_group_id(group_id)

    @staticmethod
    def _norm_uid(user_id: Any) -> str:
        return str(user_id or "").strip()

    def _load_sync(self) -> None:
        if not self.file_path.is_file():
            self._data = {"version": 1, "groups": {}}
            self._loaded = True
            return
        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("groups"), dict):
                self._data = raw
            else:
                self._data = {"version": 1, "groups": {}}
        except Exception as e:
            logger.warning(f"读取 QQ 群原头衔备份文件失败，将重新初始化备份表: {e}")
            self._data = {"version": 1, "groups": {}}
        self._loaded = True

    def _save_sync(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.file_path.with_suffix(".json.tmp")
        payload = json.dumps(self._data, ensure_ascii=False, indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(str(tmp_path), str(self.file_path))

    async def ensure_loaded(self) -> None:
        if self._loaded:
            return
        async with self._lock:
            if not self._loaded:
                await asyncio.to_thread(self._load_sync)

    async def save(self) -> None:
        async with self._lock:
            if not self._loaded:
                await asyncio.to_thread(self._load_sync)
            await asyncio.to_thread(self._save_sync)

    def _get_user_entry(self, group_id: Any, user_id: Any) -> Optional[Dict[str, Any]]:
        gid = self._norm_gid(group_id)
        uid = self._norm_uid(user_id)
        grp = self._data.get("groups", {}).get(gid)
        if not isinstance(grp, dict):
            return None
        users = grp.get("users")
        if not isinstance(users, dict):
            return None
        entry = users.get(uid)
        return entry if isinstance(entry, dict) else None

    def has_backup_for_user(self, group_id: Any, user_id: Any) -> bool:
        return self._get_user_entry(group_id, user_id) is not None

    def is_plugin_modified(self, group_id: Any, user_id: Any) -> bool:
        entry = self._get_user_entry(group_id, user_id)
        return bool(entry and entry.get("plugin_modified"))

    def get_original_title(self, group_id: Any, user_id: Any) -> Optional[str]:
        entry = self._get_user_entry(group_id, user_id)
        if entry is None:
            return None
        return str(entry.get("original_title", "") or "")

    def record_original_title(
        self,
        group_id: Any,
        user_id: Any,
        original_title: Any,
        *,
        overwrite_unmodified: bool = True,
    ) -> bool:
        """记录群成员在被插件修改前的原始 QQ 专属头衔。

        若该成员当前处于 ``plugin_modified == True`` 状态（身上戴着插件下发的头衔），
        绝不覆盖已备份的 ``original_title``。
        """
        gid = self._norm_gid(group_id)
        uid = self._norm_uid(user_id)
        if not gid or not uid:
            return False

        clean_orig = _CONTROL_CHARS_RE.sub("", str(original_title or "")).strip()
        now_iso = datetime.now().isoformat(timespec="seconds")
        groups = self._data.setdefault("groups", {})
        grp = groups.setdefault(gid, {"backed_up_at": now_iso, "users": {}})
        users = grp.setdefault("users", {})
        existing = users.get(uid)

        if isinstance(existing, dict):
            if existing.get("plugin_modified"):
                return False
            if not overwrite_unmodified:
                return False
            if existing.get("original_title", "") == clean_orig:
                return False
            existing["original_title"] = clean_orig
            existing["updated_at"] = now_iso
            grp["backed_up_at"] = now_iso
            return True

        users[uid] = {
            "original_title": clean_orig,
            "plugin_modified": False,
            "last_synced_title": "",
            "updated_at": now_iso,
        }
        grp["backed_up_at"] = now_iso
        return True

    def mark_plugin_synced(
        self,
        group_id: Any,
        user_id: Any,
        synced_title: str,
        fallback_original_title: str = "",
    ) -> None:
        """标记该成员的 QQ 群专属头衔已被插件修改，锁定其 ``original_title`` 备份。"""
        gid = self._norm_gid(group_id)
        uid = self._norm_uid(user_id)
        if not gid or not uid:
            return
        now_iso = datetime.now().isoformat(timespec="seconds")
        groups = self._data.setdefault("groups", {})
        grp = groups.setdefault(gid, {"backed_up_at": now_iso, "users": {}})
        users = grp.setdefault("users", {})
        existing = users.get(uid)
        if not isinstance(existing, dict):
            users[uid] = {
                "original_title": _CONTROL_CHARS_RE.sub("", str(fallback_original_title or "")).strip(),
                "plugin_modified": True,
                "last_synced_title": synced_title,
                "updated_at": now_iso,
            }
        else:
            existing["plugin_modified"] = True
            existing["last_synced_title"] = synced_title
            existing["updated_at"] = now_iso

    def mark_restored(self, group_id: Any, user_id: Any) -> None:
        """标记该成员的原始 QQ 群专属头衔已恢复完成，解除写保护锁。"""
        entry = self._get_user_entry(group_id, user_id)
        if entry is not None:
            entry["plugin_modified"] = False
            entry["last_synced_title"] = ""
            entry["updated_at"] = datetime.now().isoformat(timespec="seconds")

    def has_any_plugin_modified(self) -> bool:
        return bool(self.get_modified_groups())

    def get_modified_groups(self) -> List[str]:
        result: List[str] = []
        for gid, grp in (self._data.get("groups") or {}).items():
            if not isinstance(grp, dict):
                continue
            users = grp.get("users") or {}
            if any(isinstance(info, dict) and info.get("plugin_modified") for info in users.values()):
                result.append(str(gid))
        return result

    def get_modified_users_in_group(
        self,
        group_id: Any,
        only_user_ids: Optional[Iterable[Any]] = None,
    ) -> List[Tuple[str, str, str]]:
        """返回指定群内所有待恢复的 ``(user_id, original_title, last_synced_title)`` 列表。"""
        gid = self._norm_gid(group_id)
        grp = (self._data.get("groups") or {}).get(gid)
        if not isinstance(grp, dict):
            return []
        filter_set: Optional[Set[str]] = None
        if only_user_ids is not None:
            filter_set = {str(u).strip() for u in only_user_ids if str(u).strip()}

        items: List[Tuple[str, str, str]] = []
        for uid, info in (grp.get("users") or {}).items():
            if not isinstance(info, dict) or not info.get("plugin_modified"):
                continue
            uid_str = str(uid).strip()
            if filter_set is not None and uid_str not in filter_set:
                continue
            items.append(
                (
                    uid_str,
                    str(info.get("original_title", "") or ""),
                    str(info.get("last_synced_title", "") or ""),
                )
            )
        return items

    def get_group_backup_summary(self, group_id: Any) -> Dict[str, int]:
        gid = self._norm_gid(group_id)
        grp = (self._data.get("groups") or {}).get(gid)
        users = (grp.get("users") if isinstance(grp, dict) else None) or {}
        total = 0
        nonempty = 0
        modified = 0
        for info in users.values():
            if not isinstance(info, dict):
                continue
            total += 1
            if str(info.get("original_title", "") or "").strip():
                nonempty += 1
            if info.get("plugin_modified"):
                modified += 1
        return {
            "total_backed_up": total,
            "with_nonempty_original": nonempty,
            "currently_plugin_modified": modified,
        }


def _get_event_platform_name(event: Any) -> str:
    """从事件对象获取规范化平台名称（小写）。"""
    if event is None:
        return ""
    get_platform_name = getattr(event, "get_platform_name", None)
    if callable(get_platform_name):
        try:
            name = str(get_platform_name() or "").strip().lower()
            if name:
                return name
        except Exception:
            pass
    meta = getattr(event, "platform_meta", None)
    name = str(getattr(meta, "name", "") or "").strip().lower()
    if name:
        return name
    if event.__class__.__name__ == "AiocqhttpMessageEvent":
        return AIOCQHTTP_PLATFORM_NAME
    return ""


def _get_adapter_platform_name(adapter: Any) -> str:
    """从平台适配器实例获取规范化平台类型名（如 ``aiocqhttp``）。"""
    if adapter is None:
        return ""
    meta_fn = getattr(adapter, "meta", None)
    meta = None
    if callable(meta_fn):
        try:
            meta = meta_fn()
        except Exception:
            meta = None
    if meta is None:
        meta = getattr(adapter, "metadata", None)
    name = str(getattr(meta, "name", "") or "").strip().lower()
    if name:
        return name
    if adapter.__class__.__name__ == "AiocqhttpAdapter":
        return AIOCQHTTP_PLATFORM_NAME
    return ""


def _get_adapter_platform_id(adapter: Any) -> str:
    """从平台适配器实例获取其实例 ID（对应 unified_msg_origin 首段）。"""
    if adapter is None:
        return ""
    meta_fn = getattr(adapter, "meta", None)
    meta = None
    if callable(meta_fn):
        try:
            meta = meta_fn()
        except Exception:
            meta = None
    if meta is None:
        meta = getattr(adapter, "metadata", None)
    return str(getattr(meta, "id", "") or "").strip()


def _extract_client_from_adapter(adapter: Any) -> Any:
    """从 AiocqhttpAdapter 提取底层 CQHttp 客户端实例。"""
    get_client = getattr(adapter, "get_client", None)
    if callable(get_client):
        try:
            client = get_client()
            if client is not None:
                return client
        except Exception:
            pass
    return getattr(adapter, "bot", None) or getattr(adapter, "client", None)


def _iter_context_adapters(context: Any) -> List[Any]:
    """兼容不同 AstrBot 版本枚举已注册的平台适配器实例。"""
    if context is None:
        return []
    platform_manager = getattr(context, "platform_manager", None)
    if platform_manager is not None:
        get_insts = getattr(platform_manager, "get_insts", None)
        if callable(get_insts):
            try:
                insts = get_insts()
                if insts:
                    return list(insts)
            except Exception:
                pass
        raw_insts = getattr(platform_manager, "platform_insts", None)
        if isinstance(raw_insts, (list, tuple)):
            return list(raw_insts)
    return []


def resolve_aiocqhttp_clients(
    context: Any = None,
    unified_msg_origin: str = "",
    event: Any = None,
) -> List[Any]:
    """解析可用于当前群聊的 OneBot v11（aiocqhttp）底层客户端列表。"""
    if event is not None:
        ev_platform = _get_event_platform_name(event)
        if ev_platform and ev_platform != AIOCQHTTP_PLATFORM_NAME:
            return []
        ev_client = getattr(event, "bot", None) or getattr(event, "client", None)
        if ev_client is not None:
            return [ev_client]

    umo = str(unified_msg_origin or "").strip()
    if umo and ":" in umo and context is not None:
        platform_id = umo.split(":", 1)[0].strip()
        if platform_id:
            matched_adapter = None
            get_platform_inst = getattr(context, "get_platform_inst", None)
            if callable(get_platform_inst):
                try:
                    matched_adapter = get_platform_inst(platform_id)
                except Exception as e:
                    logger.debug(f"get_platform_inst('{platform_id}') 调用异常: {e}")

            if matched_adapter is None:
                for adapter in _iter_context_adapters(context):
                    if _get_adapter_platform_id(adapter) == platform_id:
                        matched_adapter = adapter
                        break

            if matched_adapter is not None:
                if _get_adapter_platform_name(matched_adapter) != AIOCQHTTP_PLATFORM_NAME:
                    return []
                client = _extract_client_from_adapter(matched_adapter)
                return [client] if client is not None else []

    clients: List[Any] = []
    for adapter in _iter_context_adapters(context):
        if _get_adapter_platform_name(adapter) != AIOCQHTTP_PLATFORM_NAME:
            continue
        client = _extract_client_from_adapter(adapter)
        if client is not None and client not in clients:
            clients.append(client)

    # 兼容 AstrBot 旧版 context.get_platform(PlatformAdapterType.AIOCQHTTP)
    if not clients and context is not None:
        get_platform = getattr(context, "get_platform", None)
        if callable(get_platform):
            try:
                from astrbot.api.event import filter as event_filter

                adapter_type = getattr(
                    getattr(event_filter, "PlatformAdapterType", None),
                    "AIOCQHTTP",
                    None,
                )
                if adapter_type is not None:
                    legacy_adapter = get_platform(adapter_type)
                    client = _extract_client_from_adapter(legacy_adapter)
                    client_ok = client is not None
                    if client_ok:
                        clients.append(client)
            except Exception:
                pass

    return clients


async def _call_onebot_action(client: Any, action: str, **params: Any) -> Any:
    """调用 OneBot v11 客户端的 ``call_action``（兼容 ``client.api.call_action`` 与 ``client.call_action``）。"""
    api = getattr(client, "api", None)
    api_call = getattr(api, "call_action", None)
    if callable(api_call):
        return await api_call(action, **params)
    direct_call = getattr(client, "call_action", None)
    if callable(direct_call):
        return await direct_call(action, **params)
    raise AttributeError("OneBot 客户端不支持 call_action 接口")


def _expand_client_connections(client: Any, event: Any = None) -> List[Tuple[Any, Optional[str], Dict[str, Any]]]:
    """展开单个 CQHttp 客户端上的连接候选 ``(client, known_self_id, extra_call_params)``。"""
    event_self_id: Optional[str] = None
    if event is not None:
        get_self_id = getattr(event, "get_self_id", None)
        if callable(get_self_id):
            try:
                sid = str(get_self_id() or "").strip()
                if _is_valid_qq_id(sid):
                    event_self_id = sid
            except Exception:
                pass

    wsr_clients = getattr(client, "_wsr_api_clients", None)
    if isinstance(wsr_clients, dict) and len(wsr_clients) > 1:
        if event_self_id and event_self_id in wsr_clients:
            return [(client, event_self_id, {"self_id": int(event_self_id)})]
        candidates = []
        for sid in list(wsr_clients.keys()):
            sid_str = str(sid).strip()
            if _is_valid_qq_id(sid_str):
                candidates.append((client, sid_str, {"self_id": int(sid_str)}))
        if candidates:
            return candidates

    fallback_sid = event_self_id
    if not fallback_sid and isinstance(wsr_clients, dict) and len(wsr_clients) == 1:
        only_sid = str(next(iter(wsr_clients.keys())) or "").strip()
        if _is_valid_qq_id(only_sid):
            fallback_sid = only_sid

    return [(client, fallback_sid, {})]


def _unwrap_onebot_dict(resp: Any) -> Dict[str, Any]:
    """兼容直接返回字典或包裹在 ``{"data": {...}}`` 中的 OneBot 响应。"""
    if not isinstance(resp, dict):
        return {}
    nested = resp.get("data")
    if isinstance(nested, dict):
        return nested
    return resp


def _unwrap_onebot_list(resp: Any) -> List[Dict[str, Any]]:
    """兼容直接返回列表或包裹在 ``{"data": [...]}`` 中的 OneBot 列表响应。"""
    if isinstance(resp, list):
        return [item for item in resp if isinstance(item, dict)]
    if isinstance(resp, dict) and isinstance(resp.get("data"), list):
        return [item for item in resp["data"] if isinstance(item, dict)]
    return []


async def _resolve_bot_self_id(
    client: Any,
    known_self_id: Optional[str],
    extra_params: Dict[str, Any],
) -> Optional[int]:
    """获取机器人自身的 QQ 号。"""
    if known_self_id and _is_valid_qq_id(known_self_id):
        return int(known_self_id)

    login_info = _unwrap_onebot_dict(
        await _call_onebot_action(client, "get_login_info", **extra_params)
    )
    uid = login_info.get("user_id")
    if _is_valid_qq_id(uid):
        return int(str(uid).strip())
    return None


async def _check_bot_group_role(
    client: Any,
    group_id: int,
    bot_user_id: int,
    extra_params: Dict[str, Any],
) -> str:
    """查询机器人在目标 QQ 群内的身份角色（``owner`` / ``admin`` / ``member``）。"""
    member_info = _unwrap_onebot_dict(
        await _call_onebot_action(
            client,
            "get_group_member_info",
            group_id=group_id,
            user_id=bot_user_id,
            no_cache=True,
            **extra_params,
        )
    )
    return str(member_info.get("role") or "").strip().lower()


async def _find_owner_onebot_client(
    context: Any,
    qq_group_id: int,
    unified_msg_origin: str = "",
    event: Any = None,
) -> Tuple[Any, Optional[int], Dict[str, Any], str]:
    """定位在目标 QQ 群拥有群主权限的 OneBot 客户端 ``(client, bot_uid, extra_params, last_seen_role)``。"""
    clients = resolve_aiocqhttp_clients(
        context=context,
        unified_msg_origin=unified_msg_origin,
        event=event,
    )
    if not clients:
        return None, None, {}, "no_client"

    last_seen_role = ""
    for client in clients:
        for cand_client, known_sid, extra_params in _expand_client_connections(client, event=event):
            try:
                bot_uid = await _resolve_bot_self_id(cand_client, known_sid, extra_params)
                if bot_uid is None:
                    logger.debug(f"群 {qq_group_id} 无法获取机器人自身 QQ 号，跳过当前客户端")
                    continue
                role = await _check_bot_group_role(cand_client, qq_group_id, bot_uid, extra_params)
                if role == "owner":
                    return cand_client, bot_uid, extra_params, "owner"
                if role:
                    last_seen_role = role
            except Exception as e:
                logger.debug(f"校验群 {qq_group_id} 机器人群主权限失败: {e}")

    return None, None, {}, last_seen_role


async def snapshot_qq_group_original_titles(
    context: Any = None,
    group_id: Any = "",
    backup_store: Optional[QQTitleBackupStore] = None,
    unified_msg_origin: str = "",
    event: Any = None,
    overwrite_unmodified: bool = True,
) -> Dict[str, Any]:
    """在开启或执行头衔同步前，主动拉取并缓存目标 QQ 群成员的原始专属头衔。

    仅在机器人在该群身份为 **群主（owner）** 时拉取备份；已被插件修改且尚未恢复的成员
    （`plugin_modified=True`）会自动跳过，绝不覆盖其早期备份的原头衔。
    """
    if backup_store is None:
        return {"ok": False, "reason": "no_store", "backed_up": 0}

    raw_gid_str = normalize_group_id(group_id)
    effective_umo = str(unified_msg_origin or "").strip()
    if not effective_umo and ":" in raw_gid_str:
        effective_umo = raw_gid_str

    qq_group_id = _extract_qq_group_id(raw_gid_str)
    if qq_group_id is None:
        return {"ok": False, "reason": "not_qq_group", "backed_up": 0}

    owner_client, bot_uid, extra_params, last_role = await _find_owner_onebot_client(
        context=context,
        qq_group_id=qq_group_id,
        unified_msg_origin=effective_umo,
        event=event,
    )
    if owner_client is None:
        return {"ok": False, "reason": last_role or "not_owner", "backed_up": 0}

    await backup_store.ensure_loaded()
    try:
        raw_members = await _call_onebot_action(
            owner_client,
            "get_group_member_list",
            group_id=qq_group_id,
            no_cache=True,
            **extra_params,
        )
        members = _unwrap_onebot_list(raw_members)
    except Exception as e:
        logger.debug(f"拉取群 {qq_group_id} 成员列表备份原头衔失败: {e}")
        return {"ok": False, "reason": "api_error", "backed_up": 0}

    changed_count = 0
    total_recorded = 0
    skipped_modified = 0
    for m in members:
        uid_val = m.get("user_id")
        if not _is_valid_qq_id(uid_val):
            continue
        if bot_uid is not None and int(str(uid_val).strip()) == bot_uid:
            continue
        uid_str = str(uid_val).strip()
        if backup_store.is_plugin_modified(qq_group_id, uid_str):
            skipped_modified += 1
            continue
        orig_title = _extract_member_special_title(m)
        if backup_store.record_original_title(
            qq_group_id,
            uid_str,
            orig_title,
            overwrite_unmodified=overwrite_unmodified,
        ):
            changed_count += 1
        total_recorded += 1

    if changed_count > 0:
        await backup_store.save()

    return {
        "ok": True,
        "group_id": str(qq_group_id),
        "backed_up": total_recorded,
        "updated": changed_count,
        "skipped_modified": skipped_modified,
    }


async def _ensure_targets_backed_up_before_sync(
    owner_client: Any,
    qq_group_id: int,
    bot_uid: Optional[int],
    pending_items: List[Tuple[int, str]],
    backup_store: QQTitleBackupStore,
    extra_params: Dict[str, Any],
) -> Dict[int, str]:
    """在下发新头衔前，确保所有尚未被插件接管的成员先完成原头衔缓存备份并落盘。

    Returns:
        本次实时查询到的 ``{user_id: current_qq_title}`` 映射（用于跳过头衔已一致的成员，减少写请求）。
    """
    await backup_store.ensure_loaded()
    live_titles: Dict[int, str] = {}
    unmodified_uids = [
        target_uid
        for target_uid, _ in pending_items
        if not backup_store.is_plugin_modified(qq_group_id, target_uid)
    ]
    if not unmodified_uids:
        return live_titles

    changed = False
    need_single_lookup = list(unmodified_uids)

    # 待备份人数较多时优先一次性调用 get_group_member_list 批量备份全群原头衔
    if len(unmodified_uids) > 3:
        try:
            raw_members = await _call_onebot_action(
                owner_client,
                "get_group_member_list",
                group_id=qq_group_id,
                no_cache=True,
                **extra_params,
            )
            members = _unwrap_onebot_list(raw_members)
            if members:
                seen_uids: Set[int] = set()
                for m in members:
                    uid_val = m.get("user_id")
                    if not _is_valid_qq_id(uid_val):
                        continue
                    uid_int = int(str(uid_val).strip())
                    if bot_uid is not None and uid_int == bot_uid:
                        continue
                    seen_uids.add(uid_int)
                    orig_title = _extract_member_special_title(m)
                    live_titles[uid_int] = orig_title
                    if backup_store.record_original_title(
                        qq_group_id,
                        str(uid_int),
                        orig_title,
                        overwrite_unmodified=True,
                    ):
                        changed = True
                need_single_lookup = [u for u in unmodified_uids if u not in seen_uids]
        except Exception as e:
            logger.debug(f"批量拉取群 {qq_group_id} 原头衔备份回退至逐人查询: {e}")

    for target_uid in need_single_lookup:
        try:
            member_info = _unwrap_onebot_dict(
                await _call_onebot_action(
                    owner_client,
                    "get_group_member_info",
                    group_id=qq_group_id,
                    user_id=target_uid,
                    no_cache=True,
                    **extra_params,
                )
            )
            orig_title = _extract_member_special_title(member_info)
            live_titles[target_uid] = orig_title
            if backup_store.record_original_title(
                qq_group_id,
                str(target_uid),
                orig_title,
                overwrite_unmodified=True,
            ):
                changed = True
        except Exception as e:
            logger.debug(f"下发前查询群 {qq_group_id} 成员 {target_uid} 原头衔失败: {e}")

    if changed:
        await backup_store.save()
    return live_titles


async def sync_qq_group_special_titles(
    context: Any = None,
    group_id: Any = "",
    titles: Optional[Dict[str, Any]] = None,
    unified_msg_origin: str = "",
    event: Any = None,
    blocked_users: Optional[Iterable[Any]] = None,
    delay_seconds: float = DEFAULT_QQ_TITLE_DELAY_SECONDS,
    backup_store: Optional[QQTitleBackupStore] = None,
    jitter: bool = True,
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
) -> int:
    """将新生成的头衔同步下发为 QQ 群成员专属头衔（含防风控限速、随机抖动、去重跳过、串行锁与熔断保护）。

    仅在 OneBot v11（`aiocqhttp`）平台且机器人在该群的身份为 **群主（owner）** 时执行下发；
    任何异常均在内部捕获并记录日志，不会中断排行榜生成与推送主流程。
    """
    if not titles or not isinstance(titles, dict):
        return 0

    raw_gid_str = normalize_group_id(group_id)
    effective_umo = str(unified_msg_origin or "").strip()
    if not effective_umo and ":" in raw_gid_str:
        effective_umo = raw_gid_str

    qq_group_id = _extract_qq_group_id(raw_gid_str)
    if qq_group_id is None:
        logger.debug(f"群组 {raw_gid_str} 非合法的 QQ 群号，跳过 QQ 群专属头衔下发")
        return 0

    blocked_set: Set[str] = {
        str(uid).strip() for uid in (blocked_users or []) if uid is not None and str(uid).strip()
    }

    pending_items: List[Tuple[int, str]] = []
    for raw_uid, title_info in titles.items():
        uid_str = str(raw_uid or "").strip()
        if not uid_str or uid_str in blocked_set or not _is_valid_qq_id(uid_str):
            continue
        special_title = normalize_qq_special_title(title_info)
        if not special_title:
            continue
        pending_items.append((int(uid_str), special_title))

    if not pending_items:
        return 0

    async with _get_qq_title_write_lock():
        owner_client, bot_uid, owner_extra_params, last_seen_role = await _find_owner_onebot_client(
            context=context,
            qq_group_id=qq_group_id,
            unified_msg_origin=effective_umo,
            event=event,
        )
        if owner_client is None:
            if last_seen_role == "no_client":
                logger.debug(f"群 {qq_group_id} 未匹配到 aiocqhttp(OneBot v11) 平台客户端，跳过专属头衔下发")
            elif last_seen_role:
                logger.warning(
                    f"群 {qq_group_id} 中机器人身份为 '{last_seen_role}'（仅 QQ 群主可设置专属头衔），"
                    f"已跳过本次 {len(pending_items)} 人的群头衔同步"
                )
            else:
                logger.warning(
                    f"群 {qq_group_id} 未能确认机器人具有 QQ 群主权限，已跳过本次 {len(pending_items)} 人的群头衔同步"
                )
            return 0

        # 下发前先缓存备份原头衔，确保后续关闭或拉黑可无损恢复，同时拿回实时头衔用于去重跳过
        live_titles: Dict[int, str] = {}
        if backup_store is not None:
            live_titles = await _ensure_targets_backed_up_before_sync(
                owner_client=owner_client,
                qq_group_id=qq_group_id,
                bot_uid=bot_uid,
                pending_items=pending_items,
                backup_store=backup_store,
                extra_params=owner_extra_params,
            )

        # 过滤掉当前 QQ 群内头衔已经完全一致的成员，避免无意义的重复写接口请求
        filtered_items: List[Tuple[int, str]] = []
        skipped_same = 0
        for target_uid, special_title in pending_items:
            current_live = live_titles.get(target_uid)
            if current_live is None and backup_store is not None:
                entry = backup_store._get_user_entry(qq_group_id, str(target_uid))
                if isinstance(entry, dict) and entry.get("plugin_modified"):
                    current_live = str(entry.get("last_synced_title", "") or "").strip()
            if current_live is not None and current_live == special_title:
                skipped_same += 1
                continue
            filtered_items.append((target_uid, special_title))

        if not filtered_items:
            if skipped_same > 0:
                logger.info(
                    f"QQ 群 {qq_group_id} {skipped_same} 名成员的群专属头衔已与目标一致，无需重复调用下发接口"
                )
            return 0

        success_count = 0
        fail_count = 0
        consecutive_failures = 0
        aborted_by_guard = False
        total = len(filtered_items)
        safe_delay = max(0.0, float(delay_seconds or 0.0))

        for idx, (target_uid, special_title) in enumerate(filtered_items):
            try:
                await _call_onebot_action(
                    owner_client,
                    "set_group_special_title",
                    group_id=qq_group_id,
                    user_id=target_uid,
                    special_title=special_title,
                    duration=-1,
                    **owner_extra_params,
                )
                success_count += 1
                consecutive_failures = 0
                if backup_store is not None:
                    backup_store.mark_plugin_synced(qq_group_id, str(target_uid), special_title)
            except Exception as e:
                fail_count += 1
                consecutive_failures += 1
                logger.warning(
                    f"为群 {qq_group_id} 成员 {target_uid} 下发专属头衔「{special_title}」失败: {e}"
                )
                if _is_qq_risk_control_error(e) or (
                    max_consecutive_failures > 0
                    and consecutive_failures >= max_consecutive_failures
                ):
                    aborted_by_guard = True
                    remaining = total - idx - 1
                    logger.warning(
                        f"🛡️ 触发 QQ 头衔下发风控/连续失败熔断保护（连续失败 {consecutive_failures} 次），"
                        f"已中止群 {qq_group_id} 剩余 {remaining} 人的头衔下发以保护账号安全"
                    )
                    break

            if safe_delay > 0 and idx + 1 < total:
                await _sleep_with_jitter(safe_delay, jitter=jitter)

        if backup_store is not None and success_count > 0:
            await backup_store.save()

        extra_notes = []
        if skipped_same:
            extra_notes.append(f"跳过已一致 {skipped_same} 人")
        if fail_count:
            extra_notes.append(f"失败 {fail_count} 人")
        if aborted_by_guard:
            extra_notes.append("已触发熔断中止")
        note_suffix = f"（{'，'.join(extra_notes)}）" if extra_notes else ""
        logger.info(
            f"✅ QQ 群 {qq_group_id} 专属头衔同步完成: 成功 {success_count}/{total} 人{note_suffix}"
        )

        return success_count


async def restore_qq_group_special_titles(
    context: Any = None,
    backup_store: Optional[QQTitleBackupStore] = None,
    group_id: Any = None,
    user_ids: Optional[Iterable[Any]] = None,
    unified_msg_origin: str = "",
    group_umo_map: Optional[Dict[str, str]] = None,
    event: Any = None,
    delay_seconds: float = DEFAULT_QQ_TITLE_DELAY_SECONDS,
    jitter: bool = True,
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
) -> int:
    """将插件曾修改过的 QQ 群成员专属头衔恢复为备份的原头衔（原无头衔则清空还原）。

    Args:
        context: AstrBot ``Context`` 对象。
        backup_store: 原始头衔备份存储实例。
        group_id: 指定要恢复的群号；为 ``None`` 时自动遍历所有存在待恢复记录的群聊。
        user_ids: 可选的目标用户 ID 列表（如仅恢复刚加入头衔黑名单的某位群友）。
        unified_msg_origin: 当前会话标识。
        group_umo_map: 群号到 ``unified_msg_origin`` 的映射字典。
        event: 可选消息事件对象。
        delay_seconds: 批量恢复间隔秒数（默认 3 秒，带随机抖动防风控）。
        jitter: 是否启用随机抖动。
        max_consecutive_failures: 连续失败熔断阈值。

    Returns:
        成功恢复原头衔的成员总人数。
    """
    if backup_store is None:
        return 0

    await backup_store.ensure_loaded()
    if group_id is not None and str(group_id).strip():
        target_groups = [str(group_id).strip()]
    else:
        target_groups = backup_store.get_modified_groups()

    if not target_groups:
        return 0

    restored_total = 0
    safe_delay = max(0.0, float(delay_seconds or 0.0))

    async with _get_qq_title_write_lock():
        for gid_raw in target_groups:
            qq_group_id = _extract_qq_group_id(gid_raw)
            if qq_group_id is None:
                continue
            modified_entries = backup_store.get_modified_users_in_group(
                qq_group_id, only_user_ids=user_ids
            )
            if not modified_entries:
                continue

            eff_umo = str(unified_msg_origin or "").strip()
            if not eff_umo and group_umo_map:
                eff_umo = str(group_umo_map.get(str(qq_group_id), "") or "").strip()

            owner_client, _, owner_extra_params, last_role = await _find_owner_onebot_client(
                context=context,
                qq_group_id=qq_group_id,
                unified_msg_origin=eff_umo,
                event=event,
            )
            if owner_client is None:
                logger.warning(
                    f"群 {qq_group_id} 无法恢复原始专属头衔（机器人当前状态: {last_role or '非群主/离线'}）"
                )
                continue

            total_in_group = len(modified_entries)
            group_restored = 0
            consecutive_failures = 0
            for idx, (uid_str, orig_title, _) in enumerate(modified_entries):
                if not _is_valid_qq_id(uid_str):
                    continue
                # 原有专属头衔为空字符串时传 ""（OneBot 标准：删除插件之前赋予的专属头衔，恢复无头衔状态）
                restore_title = normalize_qq_special_title(orig_title) if orig_title else ""
                try:
                    await _call_onebot_action(
                        owner_client,
                        "set_group_special_title",
                        group_id=qq_group_id,
                        user_id=int(uid_str),
                        special_title=restore_title,
                        duration=-1,
                        **owner_extra_params,
                    )
                    backup_store.mark_restored(qq_group_id, uid_str)
                    group_restored += 1
                    restored_total += 1
                    consecutive_failures = 0
                except Exception as e:
                    consecutive_failures += 1
                    logger.warning(
                        f"恢复群 {qq_group_id} 成员 {uid_str} 原头衔「{restore_title}」失败: {e}"
                    )
                    if _is_qq_risk_control_error(e) or (
                        max_consecutive_failures > 0
                        and consecutive_failures >= max_consecutive_failures
                    ):
                        logger.warning(
                            f"🛡️ 恢复群 {qq_group_id} 头衔时触发风控/连续失败熔断保护，已暂停剩余成员恢复"
                        )
                        break

                if safe_delay > 0 and idx + 1 < total_in_group:
                    await _sleep_with_jitter(safe_delay, jitter=jitter)

            if group_restored > 0:
                logger.info(
                    f"✅ QQ 群 {qq_group_id} 已恢复 {group_restored}/{total_in_group} 名成员的原始专属头衔"
                )

        if restored_total > 0:
            await backup_store.save()

    return restored_total
