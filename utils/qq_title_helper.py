"""QQ 群专属头衔同步辅助模块（OneBot v11 / aiocqhttp）

在插件通过 LLM 为群成员生成新头衔时，通过 AstrBot 的 aiocqhttp 平台适配器
调用 OneBot v11 标准接口 `set_group_special_title`，将新头衔同步下发为群友真实的
QQ 群专属头衔。

限制与保护：
- 仅支持 OneBot v11（`aiocqhttp`，如 NapCat、Lagrange、LLOneBot 等）协议平台；
  QQ 官方 Bot、Telegram、Discord、飞书等平台会自动跳过。
- QQ 仅允许 **群主（role == "owner"）** 设置群成员专属头衔；下发前会先通过
  `get_group_member_info` 校验机器人自身在该群的身份，非群主自动跳过，避免无效请求。
- 自动清洗控制字符并按 QQ 专属头衔长度上限（最多 6 个汉字 / 12 半角宽度 / 18 UTF-8 字节）
  安全截断，且绝不下发空字符串（OneBot 中空字符串代表删除头衔）。
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from astrbot.api import logger

from .group_id_utils import extract_numeric_group_id, is_official_qq_openid, normalize_group_id

AIOCQHTTP_PLATFORM_NAME = "aiocqhttp"

# QQ 群专属头衔长度上限：最多 6 个汉字（等价 12 半角宽度单位，UTF-8 编码不超过 18 字节）
MAX_QQ_TITLE_WIDTH_UNITS = 12
MAX_QQ_TITLE_UTF8_BYTES = 18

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
    """解析可用于当前群聊的 OneBot v11（aiocqhttp）底层客户端列表。

    优先级与平台隔离规则：
    1. 若传入了 ``event``：直接检查事件所属平台。若明确不是 ``aiocqhttp``，立即返回空列表，
       绝不误调其他平台或其他机器人的接口。
    2. 若传入了 ``unified_msg_origin``（格式 ``platform_id:MessageType:session_id``）：
       优先通过 ``context.get_platform_inst(platform_id)`` 精确匹配平台实例；若找到了实例但
       其类型不是 ``aiocqhttp``（例如 Discord 的频道 ID 也是纯数字），立即返回空列表。
    3. 若缺少 ``unified_msg_origin`` 或按 ``platform_id`` 未命中任何实例，则回退遍历
       ``context.platform_manager`` 中所有 ``aiocqhttp`` 适配器客户端。
    """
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
                    if client is not None:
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
    """展开单个 CQHttp 客户端上的连接候选 ``(client, known_self_id, extra_call_params)``。

    绝大多数部署下每个 AiocqhttpAdapter 仅连接 1 个协议端，``extra_call_params`` 为空字典；
    当同一反向 WS 端口接入了多个协议端（``len(_wsr_api_clients) > 1``）且无 ``event`` 上下文时，
    按 ``self_id`` 逐一指定，避免 aiocqhttp 无法路由而抛出 ``ApiNotAvailable``。
    """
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


async def sync_qq_group_special_titles(
    context: Any = None,
    group_id: Any = "",
    titles: Optional[Dict[str, Any]] = None,
    unified_msg_origin: str = "",
    event: Any = None,
    blocked_users: Optional[Iterable[Any]] = None,
    delay_seconds: float = 0.2,
) -> int:
    """将新生成的头衔同步下发为 QQ 群成员专属头衔。

    仅在 OneBot v11（`aiocqhttp`）平台且机器人在该群的身份为 **群主（owner）** 时执行下发；
    任何异常均在内部捕获并记录日志，不会中断排行榜生成与推送主流程。

    Args:
        context: AstrBot ``Context`` 对象。
        group_id: 群号（或含群号的会话标识）。
        titles: 本次新生成的头衔映射 ``{user_id: {"title": ..., "color": ...}}`` 或 ``{user_id: "头衔"}``。
        unified_msg_origin: 群组对应的 ``unified_msg_origin``（定时推送无 ``event`` 时用于定位适配器）。
        event: 可选的消息事件对象（手动命令触发时传入）。
        blocked_users: 屏蔽用户 ID 集合/列表。
        delay_seconds: 批量下发时相邻请求之间的间隔秒数，防止触发 QQ 频率风控。

    Returns:
        成功下发头衔的群成员人数。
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

    clients = resolve_aiocqhttp_clients(
        context=context,
        unified_msg_origin=effective_umo,
        event=event,
    )
    if not clients:
        logger.debug(f"群 {qq_group_id} 未匹配到 aiocqhttp(OneBot v11) 平台客户端，跳过专属头衔下发")
        return 0

    owner_client: Any = None
    owner_extra_params: Dict[str, Any] = {}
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
                    owner_client = cand_client
                    owner_extra_params = extra_params
                    break
                if role:
                    last_seen_role = role
            except Exception as e:
                logger.debug(f"校验群 {qq_group_id} 机器人群主权限失败: {e}")
        if owner_client is not None:
            break

    if owner_client is None:
        if last_seen_role:
            logger.warning(
                f"群 {qq_group_id} 中机器人身份为 '{last_seen_role}'（仅 QQ 群主可设置专属头衔），"
                f"已跳过本次 {len(pending_items)} 人的群头衔同步"
            )
        else:
            logger.warning(
                f"群 {qq_group_id} 未能确认机器人具有 QQ 群主权限，已跳过本次 {len(pending_items)} 人的群头衔同步"
            )
        return 0

    success_count = 0
    fail_count = 0
    total = len(pending_items)

    for idx, (target_uid, special_title) in enumerate(pending_items):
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
        except Exception as e:
            fail_count += 1
            logger.warning(
                f"为群 {qq_group_id} 成员 {target_uid} 下发专属头衔「{special_title}」失败: {e}"
            )

        if delay_seconds > 0 and idx + 1 < total:
            await asyncio.sleep(delay_seconds)

    if fail_count:
        logger.info(
            f"✅ QQ 群 {qq_group_id} 专属头衔同步完成: 成功 {success_count}/{total} 人（失败 {fail_count} 人）"
        )
    else:
        logger.info(f"✅ QQ 群 {qq_group_id} 专属头衔同步完成: 成功 {success_count}/{total} 人")

    return success_count
