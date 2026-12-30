"""群成员近期消息内容环形缓存存储模块

仅在插件配置开启 `llm_cache_message_content` 时生效：
- 将每位群成员近期的纯文本发言清洗后保存在独立的 `message_contents/<group_id>.json` 中，
  不污染原有的 `groups/<group_id>.json` 计数文件，保证排行榜与统计面板轻量高速。
- 每位成员仅保留最近 N 条（环形队列淘汰最早消息，单条超长自动截断），内存与磁盘占用严格有界。
- 自动剥离 CQ 码、URL 链接、机器人 @ 标签、JSON 卡片与代码块控制符，防止噪音和提示词注入。
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiofiles
import aiofiles.os
from astrbot.api import logger as astrbot_logger
from cachetools import TTLCache

from .data_stores import _atomic_write_text, _quarantine_corrupted_file, _read_json_file
from .event_snapshot import is_emoji_reaction_event
from .group_id_utils import group_id_to_filename_stem, normalize_group_id, normalize_user_id

DEFAULT_MAX_CACHED_MESSAGES = 30
MIN_CACHED_MESSAGES = 5
MAX_CACHED_MESSAGES = 100
MAX_SINGLE_MESSAGE_CHARS = 80

_CQ_CODE_RE = re.compile(r"\[CQ:[^\]]+\]", re.IGNORECASE)
_QQBOT_AT_RE = re.compile(r"<qqbot-at-[^>]+>", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")


def clamp_max_cached_messages(value: Any) -> int:
    """将每人最大缓存消息条数限制在合理区间 [5, 100]。"""
    try:
        num = int(value)
    except (TypeError, ValueError):
        return DEFAULT_MAX_CACHED_MESSAGES
    return max(MIN_CACHED_MESSAGES, min(MAX_CACHED_MESSAGES, num))


def sanitize_cached_message_text(raw_text: Any, max_chars: int = MAX_SINGLE_MESSAGE_CHARS) -> str:
    """清洗单条聊天文本，去除链接、CQ 码、控制字符与超长刷屏内容。"""
    if raw_text is None:
        return ""
    text = str(raw_text)
    if not text.strip():
        return ""

    text = _CQ_CODE_RE.sub(" ", text)
    text = _QQBOT_AT_RE.sub(" ", text)
    text = _URL_RE.sub(" ", text)
    # 剥离可能破坏提示词边界的代码围栏与引号括号
    text = text.replace("```", " ").replace("「", "“").replace("」", "”")
    text = _CONTROL_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()

    if not text:
        return ""

    # 跳过小程序 / 卡片的原始 JSON 或 XML 负载
    if (text.startswith("{") and text.endswith("}") and '":' in text) or text.startswith("<?xml"):
        return ""

    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text


def extract_clean_message_text(event: Any, max_chars: int = MAX_SINGLE_MESSAGE_CHARS) -> str:
    """从 AstrBot 消息事件中提取纯用户发言文本（自动过滤贴表情通知、纯图片与 @ 噪音）。"""
    if event is None or is_emoji_reaction_event(event):
        return ""

    message_obj = getattr(event, "message_obj", None)
    raw_msg = getattr(message_obj, "raw_message", None)
    if isinstance(raw_msg, dict) and str(raw_msg.get("post_type") or "").lower() == "notice":
        return ""

    components = getattr(message_obj, "message", None)
    if isinstance(components, (list, tuple)):
        plain_parts: List[str] = []
        for comp in components:
            comp_type = str(getattr(comp, "type", "") or "").lower()
            class_name = type(comp).__name__
            if class_name == "Plain" or comp_type in ("plain", "text"):
                seg_text = getattr(comp, "text", None)
                if seg_text:
                    plain_parts.append(str(seg_text))
        if not plain_parts:
            return ""
        return sanitize_cached_message_text(" ".join(plain_parts), max_chars=max_chars)

    # 兼容无组件列表的事件桩或精简适配器
    get_msg_str = getattr(event, "get_message_str", None)
    raw_str = get_msg_str() if callable(get_msg_str) else getattr(event, "message_str", "")
    return sanitize_cached_message_text(raw_str, max_chars=max_chars)


class MessageContentStore:
    """按群存储群友近期发言文本的异步环形缓存管理器。"""

    _FLUSH_THRESHOLD = 10
    _DIRTY_CACHE_MAXSIZE = 300

    def __init__(self, contents_dir: Path, logger=None):
        self.contents_dir = Path(contents_dir)
        self.logger = logger or astrbot_logger
        self._cache = TTLCache(maxsize=200, ttl=600)
        self._dirty_cache: Dict[str, Dict[str, List[Dict[str, str]]]] = {}
        self._dirty_count = 0
        self._group_locks: Dict[str, asyncio.Lock] = {}
        self._batch_write_task: Optional[asyncio.Task] = None
        self._write_trigger = asyncio.Event()
        self._stop_event = asyncio.Event()

    def _get_lock(self, group_id: str) -> asyncio.Lock:
        if len(self._group_locks) > 500:
            unlocked = [k for k, lk in list(self._group_locks.items()) if not lk.locked()]
            for k in unlocked[:250]:
                self._group_locks.pop(k, None)
        return self._group_locks.setdefault(group_id, asyncio.Lock())

    def _get_file_path(self, group_id: str) -> Path:
        return self.contents_dir / f"{group_id_to_filename_stem(group_id)}.json"

    async def _ensure_dir(self):
        await asyncio.to_thread(self.contents_dir.mkdir, parents=True, exist_ok=True)

    async def _load_group_users_map(self, group_id: str) -> Dict[str, List[Dict[str, str]]]:
        group_id = normalize_group_id(group_id)
        if not group_id:
            return {}
        if group_id in self._dirty_cache:
            data = self._dirty_cache[group_id]
            self._cache[group_id] = data
            return data
        if group_id in self._cache:
            return self._cache[group_id]

        await self._ensure_dir()
        file_path = self._get_file_path(group_id)
        if not await aiofiles.os.path.exists(file_path):
            users_map: Dict[str, List[Dict[str, str]]] = {}
            self._cache[group_id] = users_map
            return users_map

        try:
            raw = await _read_json_file(file_path)
            raw_users = raw.get("users", {}) if isinstance(raw, dict) else {}
            users_map = {}
            if isinstance(raw_users, dict):
                for uid, items in raw_users.items():
                    if not isinstance(items, list):
                        continue
                    cleaned_items = []
                    for item in items:
                        if isinstance(item, dict) and item.get("t"):
                            cleaned_items.append(
                                {
                                    "d": str(item.get("d") or ""),
                                    "t": str(item["t"]),
                                }
                            )
                        elif isinstance(item, str) and item.strip():
                            cleaned_items.append({"d": "", "t": item.strip()})
                    if cleaned_items:
                        users_map[str(uid)] = cleaned_items
            self._cache[group_id] = users_map
            return users_map
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            try:
                backup = await _quarantine_corrupted_file(file_path)
                self.logger.warning(f"群组 {group_id} 消息内容缓存损坏，已隔离至 {backup}: {e}")
            except OSError:
                pass
            self._cache[group_id] = {}
            return {}
        except OSError as e:
            self.logger.warning(f"读取群组 {group_id} 消息内容缓存失败: {e}")
            return {}

    async def append_message(
        self,
        group_id: str,
        user_id: str,
        text: str,
        max_messages: int = DEFAULT_MAX_CACHED_MESSAGES,
        msg_date: Optional[date] = None,
    ) -> bool:
        """向指定群成员的环形缓存追加一条已清洗发言文本。"""
        group_id = normalize_group_id(group_id)
        user_id = normalize_user_id(user_id)
        if not group_id or not user_id:
            return False

        cleaned = sanitize_cached_message_text(text)
        if not cleaned:
            return False

        cap = clamp_max_cached_messages(max_messages)
        date_str = str(msg_date or date.today())

        lock = self._get_lock(group_id)
        async with lock:
            users_map = await self._load_group_users_map(group_id)
            entries = list(users_map.get(user_id, []))

            # 连续复读相同内容不重复入队，避免单句刷屏挤占有效语料
            if entries and entries[-1].get("t") == cleaned and entries[-1].get("d") == date_str:
                return False

            entries.append({"d": date_str, "t": cleaned})
            if len(entries) > cap:
                entries = entries[-cap:]
            users_map[user_id] = entries

            self._cache[group_id] = users_map
            self._dirty_cache[group_id] = users_map
            self._dirty_count += 1

            if len(self._dirty_cache) >= self._DIRTY_CACHE_MAXSIZE or self._dirty_count >= self._FLUSH_THRESHOLD:
                self._write_trigger.set()

            if self._batch_write_task is None or self._batch_write_task.done():
                self._stop_event.clear()
                self._batch_write_task = asyncio.create_task(self._batch_write_loop())

        return True

    async def get_group_user_messages(
        self,
        group_id: str,
        max_per_user: int = DEFAULT_MAX_CACHED_MESSAGES,
        since_date: Optional[date] = None,
    ) -> Dict[str, List[str]]:
        """获取群内各成员的近期发言样本列表（优先取当前刷新周期内的发言，不足时用近期历史补足）。"""
        group_id = normalize_group_id(group_id)
        if not group_id:
            return {}

        limit = clamp_max_cached_messages(max_per_user)
        since_str = str(since_date) if since_date is not None else ""

        lock = self._get_lock(group_id)
        async with lock:
            users_map = await self._load_group_users_map(group_id)
            result: Dict[str, List[str]] = {}
            for uid, entries in users_map.items():
                if not entries:
                    continue
                if since_str:
                    in_period = [
                        e["t"] for e in entries if e.get("t") and e.get("d", "") >= since_str
                    ]
                    if len(in_period) >= MIN_CACHED_MESSAGES:
                        selected = in_period[-limit:]
                    else:
                        older = [
                            e["t"]
                            for e in entries
                            if e.get("t") and e.get("d", "") < since_str
                        ]
                        needed = max(0, limit - len(in_period))
                        selected = (older[-needed:] if needed else []) + in_period
                else:
                    selected = [e["t"] for e in entries if e.get("t")][-limit:]

                if selected:
                    result[uid] = selected
            return result

    async def clear_group_messages(self, group_id: str) -> bool:
        """清空指定群组的消息内容缓存（随清空群榜单一同调用）。"""
        group_id = normalize_group_id(group_id)
        if not group_id:
            return False
        lock = self._get_lock(group_id)
        async with lock:
            self._dirty_cache.pop(group_id, None)
            self._cache.pop(group_id, None)
            file_path = self._get_file_path(group_id)
            try:
                if await aiofiles.os.path.exists(file_path):
                    await aiofiles.os.remove(file_path)
                return True
            except OSError as e:
                self.logger.warning(f"删除群组 {group_id} 消息内容缓存文件失败: {e}")
                return False

    async def _batch_write_loop(self):
        try:
            while self._dirty_cache:
                if self._stop_event.is_set():
                    break
                try:
                    await asyncio.wait_for(self._write_trigger.wait(), timeout=60.0)
                except asyncio.TimeoutError:
                    pass
                except asyncio.CancelledError:
                    raise
                if self._stop_event.is_set():
                    break
                self._write_trigger.clear()
                await self._flush_dirty_cache()
        except asyncio.CancelledError:
            pass
        finally:
            if self._dirty_cache:
                await self._flush_dirty_cache()

    async def _flush_dirty_cache(self):
        if not self._dirty_cache:
            return
        await self._ensure_dir()
        batch = dict(self._dirty_cache)
        self._dirty_cache.clear()
        self._dirty_count = 0

        for group_id, users_map in batch.items():
            try:
                file_path = self._get_file_path(group_id)
                payload = {
                    "group_id": group_id,
                    "last_updated": datetime.now().isoformat(),
                    "users": users_map,
                }
                content = await asyncio.to_thread(
                    json.dumps,
                    payload,
                    ensure_ascii=False,
                    indent=None,
                    separators=(",", ":"),
                )
                await _atomic_write_text(file_path, content)
            except Exception as e:
                self.logger.error(f"写入群组 {group_id} 消息内容缓存失败: {e}")
                if group_id not in self._dirty_cache:
                    self._dirty_cache[group_id] = users_map

    async def flush_all(self):
        """插件卸载或重载时立即将所有未落盘的消息内容缓存刷入磁盘。"""
        self._stop_event.set()
        if self._batch_write_task and not self._batch_write_task.done():
            self._batch_write_task.cancel()
            try:
                await asyncio.wait_for(self._batch_write_task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        await self._flush_dirty_cache()
