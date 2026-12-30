"""群聊热门表情包频次统计与缩略图缓存模块

为「活泼手记贴纸（scrapbook）」主题提供「当天使用最多的表情包」数据与本地持久化缩略图：
1. 基于图片内容 MD5（OneBot `file` 字段如 `0DD74638...jpg`）或唯一表情 ID 去重计数，
   解决同一张表情包每次发送时临时下载 URL `fileid`/`rkey` 不同而无法合并计数的问题。
2. 首次遇到新表情包时在后台异步下载并压缩为 <= 200x200 的轻量透明缩略图（约 6~15KB），
   避免 OneBot/NTQQ 临时 `rkey` 链接几小时后过期 404，也确保 T2I 跨容器渲染可直接内嵌 `data:` URI。
3. 自动清理超过 30 天的历史日期计数，并限制缩略图总缓存数量上限，磁盘与内存占用严格有界。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import io
import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlsplit

import aiofiles
import aiofiles.os
from astrbot.api import logger as astrbot_logger
from cachetools import TTLCache

from .data_stores import _atomic_write_text, _quarantine_corrupted_file, _read_json_file
from .event_snapshot import is_emoji_reaction_event
from .group_id_utils import group_id_to_filename_stem, normalize_group_id

try:
    import aiohttp

    AIOHTTP_AVAILABLE = True
except ImportError:
    aiohttp = None
    AIOHTTP_AVAILABLE = False

try:
    from PIL import Image as PILImage

    PIL_AVAILABLE = True
except ImportError:
    PILImage = None
    PIL_AVAILABLE = False


MAX_STICKER_SOURCE_BYTES = 5 * 1024 * 1024  # 超过 5MB 的原图视为普通大照片，不作为表情包缓存
THUMBNAIL_MAX_SIDE = 200
MAX_CACHED_STICKER_FILES = 400
KEEP_COUNTS_DAYS = 30

_MD5_HEX_RE = re.compile(r"([0-9a-fA-F]{32})")
_CQ_IMAGE_RE = re.compile(r"\[CQ:(image|mface),([^\]]+)\]", re.IGNORECASE)


def _derive_sticker_key(file_val: str = "", emoji_id: str = "", url_val: str = "") -> str:
    """提取稳定的表情包唯一标识键（优先使用 32 位内容 MD5）。"""
    for candidate in (emoji_id, file_val):
        text = str(candidate or "").strip()
        if not text:
            continue
        m = _MD5_HEX_RE.search(text)
        if m:
            return m.group(1).lower()
        # 非 URL 的稳定短文件名 / emoji_id
        if not text.startswith(("http://", "https://", "base64://", "file://")):
            digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:24]
            return f"id_{digest}"

    raw_url = str(url_val or "").strip()
    if raw_url:
        m = _MD5_HEX_RE.search(raw_url)
        if m:
            return m.group(1).lower()
        if raw_url.startswith("base64://"):
            return "b64_" + hashlib.sha1(raw_url[:4096].encode("utf-8")).hexdigest()[:24]
        parsed = urlsplit(raw_url)
        stable_part = f"{parsed.netloc}{parsed.path}" or raw_url
        return "url_" + hashlib.sha1(stable_part.encode("utf-8")).hexdigest()[:24]
    return ""


def _parse_cq_kv(param_str: str) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for part in param_str.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            result[k.strip()] = html.unescape(v.strip())
    return result


def extract_sticker_items_from_event(event: Any) -> List[Dict[str, Any]]:
    """从消息事件中提取所有可统计的表情包/贴图条目 ``[{"key", "url", "is_meme"}]``。"""
    if event is None or is_emoji_reaction_event(event):
        return []

    message_obj = getattr(event, "message_obj", None)
    if message_obj is None:
        return []

    items: List[Dict[str, Any]] = []
    seen_in_msg: Set[str] = set()

    raw_msg = getattr(message_obj, "raw_message", None)
    if isinstance(raw_msg, dict):
        if str(raw_msg.get("post_type") or "").lower() == "notice":
            return []
        seg_list = raw_msg.get("message")
        if isinstance(seg_list, list):
            for seg in seg_list:
                if not isinstance(seg, dict):
                    continue
                seg_type = str(seg.get("type") or "").lower()
                if seg_type not in ("image", "mface"):
                    continue
                data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
                fsize = data.get("file_size") or data.get("size")
                try:
                    if fsize is not None and int(fsize) > MAX_STICKER_SOURCE_BYTES:
                        continue
                except (TypeError, ValueError):
                    pass

                file_val = str(data.get("file") or "")
                emoji_id = str(data.get("emoji_id") or data.get("file_unique_id") or "")
                url_val = html.unescape(str(data.get("url") or ""))
                if not url_val and file_val.startswith(("http://", "https://", "file://", "base64://")):
                    url_val = file_val

                key = _derive_sticker_key(file_val=file_val, emoji_id=emoji_id, url_val=url_val)
                if not key or key in seen_in_msg:
                    continue
                sub_type = str(data.get("subType", data.get("sub_type", "0")) or "0")
                is_meme = seg_type == "mface" or sub_type not in ("0", "", "None")
                seen_in_msg.add(key)
                items.append({"key": key, "url": url_val or file_val, "is_meme": is_meme})

        if not items and isinstance(raw_msg.get("raw_message"), str):
            raw_msg = raw_msg["raw_message"]

    if not items and isinstance(raw_msg, str) and "[CQ:" in raw_msg:
        for match in _CQ_IMAGE_RE.finditer(raw_msg):
            seg_type = match.group(1).lower()
            kv = _parse_cq_kv(match.group(2))
            fsize = kv.get("file_size")
            try:
                if fsize and int(fsize) > MAX_STICKER_SOURCE_BYTES:
                    continue
            except (TypeError, ValueError):
                pass
            file_val = kv.get("file", "")
            emoji_id = kv.get("emoji_id", "")
            url_val = kv.get("url", "") or (
                file_val if file_val.startswith(("http://", "https://", "file://", "base64://")) else ""
            )
            key = _derive_sticker_key(file_val=file_val, emoji_id=emoji_id, url_val=url_val)
            if not key or key in seen_in_msg:
                continue
            sub_type = kv.get("subType", kv.get("sub_type", "0"))
            is_meme = seg_type == "mface" or sub_type not in ("0", "", "None")
            seen_in_msg.add(key)
            items.append({"key": key, "url": url_val or file_val, "is_meme": is_meme})

    # 跨平台兜底：从 AstrBot 标准消息组件列表提取 Image / Mface
    if not items:
        components = getattr(message_obj, "message", None)
        if isinstance(components, (list, tuple)):
            for comp in components:
                comp_type = str(getattr(comp, "type", "") or "").lower()
                cls_name = type(comp).__name__
                if cls_name not in ("Image", "Mface") and not any(
                    tok in comp_type for tok in ("image", "mface")
                ):
                    continue
                url_val = str(getattr(comp, "url", "") or "").strip()
                file_val = str(getattr(comp, "file", "") or "").strip()
                path_val = str(getattr(comp, "path", "") or "").strip()
                src = url_val or path_val or file_val
                key = _derive_sticker_key(file_val=file_val, url_val=src)
                if not key or key in seen_in_msg:
                    continue
                seen_in_msg.add(key)
                items.append(
                    {
                        "key": key,
                        "url": src,
                        "is_meme": cls_name == "Mface" or "mface" in comp_type,
                    }
                )

    return items


def _convert_image_bytes_to_thumbnail_sync(raw_bytes: bytes) -> Optional[tuple[bytes, str]]:
    """将原始图片字节缩放为轻量透明缩略图，返回 ``(bytes, ext)``。"""
    if not raw_bytes:
        return None
    if PIL_AVAILABLE and PILImage is not None:
        try:
            with PILImage.open(io.BytesIO(raw_bytes)) as img:
                try:
                    img.seek(0)
                except Exception:
                    pass
                rgba = img.convert("RGBA")
                rgba.thumbnail((THUMBNAIL_MAX_SIDE, THUMBNAIL_MAX_SIDE), PILImage.Resampling.LANCZOS)
                out = io.BytesIO()
                try:
                    rgba.save(out, format="WEBP", quality=82, method=4)
                    return out.getvalue(), ".webp"
                except Exception:
                    out = io.BytesIO()
                    rgba.save(out, format="PNG", optimize=True)
                    return out.getvalue(), ".png"
        except Exception:
            return None

    # 无 Pillow 时的安全兜底：仅保留常见图片头且体积很小的图片
    if len(raw_bytes) <= 350 * 1024:
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return raw_bytes, ".png"
        if raw_bytes.startswith(b"\xff\xd8\xff"):
            return raw_bytes, ".jpg"
        if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
            return raw_bytes, ".gif"
        if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            return raw_bytes, ".webp"
    return None


class StickerStatsStore:
    """按群按天统计热门表情包并维护本地缩略图缓存。"""

    _FLUSH_THRESHOLD = 8
    _DOWNLOAD_SEMAPHORE = asyncio.Semaphore(2)

    def __init__(self, stickers_dir: Path, logger=None):
        self.stickers_dir = Path(stickers_dir)
        self.counts_dir = self.stickers_dir / "counts"
        self.images_dir = self.stickers_dir / "images"
        self.logger = logger or astrbot_logger

        self._cache = TTLCache(maxsize=200, ttl=600)
        self._dirty_cache: Dict[str, Dict[str, Dict[str, Dict[str, int]]]] = {}
        self._dirty_count = 0
        self._group_locks: Dict[str, asyncio.Lock] = {}
        self._inflight_downloads: Set[str] = set()
        self._download_tasks: Set[asyncio.Task] = set()
        self._batch_write_task: Optional[asyncio.Task] = None
        self._write_trigger = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._write_counter_for_prune = 0

    def _get_lock(self, group_id: str) -> asyncio.Lock:
        if len(self._group_locks) > 500:
            for k, lk in list(self._group_locks.items())[:250]:
                if not lk.locked():
                    self._group_locks.pop(k, None)
        return self._group_locks.setdefault(group_id, asyncio.Lock())

    def _get_counts_file_path(self, group_id: str) -> Path:
        return self.counts_dir / f"{group_id_to_filename_stem(group_id)}.json"

    async def _ensure_dirs(self):
        await asyncio.to_thread(self.counts_dir.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(self.images_dir.mkdir, parents=True, exist_ok=True)

    def _find_cached_thumbnail_sync(self, key: str) -> Optional[Path]:
        for ext in (".webp", ".png", ".jpg", ".gif"):
            candidate = self.images_dir / f"{key}{ext}"
            if candidate.is_file():
                return candidate
        return None

    async def _load_group_dates_map(self, group_id: str) -> Dict[str, Dict[str, Dict[str, int]]]:
        group_id = normalize_group_id(group_id)
        if not group_id:
            return {}
        if group_id in self._dirty_cache:
            data = self._dirty_cache[group_id]
            self._cache[group_id] = data
            return data
        if group_id in self._cache:
            return self._cache[group_id]

        await self._ensure_dirs()
        fp = self._get_counts_file_path(group_id)
        if not await aiofiles.os.path.exists(fp):
            empty: Dict[str, Dict[str, Dict[str, int]]] = {}
            self._cache[group_id] = empty
            return empty

        try:
            raw = await _read_json_file(fp)
            raw_dates = raw.get("dates", {}) if isinstance(raw, dict) else {}
            dates_map: Dict[str, Dict[str, Dict[str, int]]] = {}
            if isinstance(raw_dates, dict):
                for d_str, entries in raw_dates.items():
                    if not isinstance(entries, dict):
                        continue
                    day_bucket: Dict[str, Dict[str, int]] = {}
                    for skey, info in entries.items():
                        if isinstance(info, dict):
                            cnt = int(info.get("c", 0) or 0)
                            meme = 1 if info.get("m") else 0
                        else:
                            cnt = int(info or 0)
                            meme = 0
                        if cnt > 0:
                            day_bucket[str(skey)] = {"c": cnt, "m": meme}
                    if day_bucket:
                        dates_map[str(d_str)] = day_bucket
            self._cache[group_id] = dates_map
            return dates_map
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            try:
                await _quarantine_corrupted_file(fp)
            except OSError:
                pass
            self.logger.warning(f"群组 {group_id} 表情包统计缓存损坏，已重建: {e}")
            self._cache[group_id] = {}
            return {}
        except OSError:
            return {}

    async def record_stickers(
        self,
        group_id: str,
        items: List[Dict[str, Any]],
        msg_date: Optional[date] = None,
        await_download: bool = False,
    ) -> int:
        """记录一条消息中的表情包使用频次，并在后台按需缓存缩略图。"""
        group_id = normalize_group_id(group_id)
        if not group_id or not items:
            return 0

        date_str = str(msg_date or date.today())
        recorded = 0
        pending_downloads: List[tuple[str, str]] = []

        lock = self._get_lock(group_id)
        async with lock:
            dates_map = await self._load_group_dates_map(group_id)
            day_bucket = dates_map.setdefault(date_str, {})
            for item in items:
                key = str(item.get("key") or "").strip()
                if not key:
                    continue
                url = str(item.get("url") or "").strip()
                is_meme = 1 if item.get("is_meme") else 0
                prev = day_bucket.get(key)
                if prev:
                    prev["c"] = int(prev.get("c", 0)) + 1
                    if is_meme:
                        prev["m"] = 1
                else:
                    day_bucket[key] = {"c": 1, "m": is_meme}
                recorded += 1
                if url:
                    pending_downloads.append((key, url))

            if recorded > 0:
                # 淘汰超过 30 天的旧统计桶
                cutoff = str((msg_date or date.today()) - timedelta(days=KEEP_COUNTS_DAYS))
                for old_d in [d for d in dates_map.keys() if d < cutoff]:
                    dates_map.pop(old_d, None)

                self._cache[group_id] = dates_map
                self._dirty_cache[group_id] = dates_map
                self._dirty_count += 1
                if self._dirty_count >= self._FLUSH_THRESHOLD:
                    self._write_trigger.set()
                if self._batch_write_task is None or self._batch_write_task.done():
                    self._stop_event.clear()
                    self._batch_write_task = asyncio.create_task(self._batch_write_loop())

        for key, url in pending_downloads:
            if await_download:
                await self._ensure_thumbnail_cached(key, url)
            else:
                self._schedule_thumbnail_download(key, url)

        return recorded

    def _schedule_thumbnail_download(self, key: str, url: str) -> None:
        if key in self._inflight_downloads:
            return
        if self._find_cached_thumbnail_sync(key) is not None:
            return
        self._inflight_downloads.add(key)
        task = asyncio.create_task(self._ensure_thumbnail_cached(key, url))
        self._download_tasks.add(task)
        task.add_done_callback(lambda t: (self._download_tasks.discard(t), self._inflight_downloads.discard(key)))

    async def _ensure_thumbnail_cached(self, key: str, source: str) -> Optional[Path]:
        """下载或读取源表情包并保存为本地缩略图（若已缓存则直接跳过）。"""
        try:
            await self._ensure_dirs()
            existing = await asyncio.to_thread(self._find_cached_thumbnail_sync, key)
            if existing is not None:
                return existing

            raw_bytes = await self._read_source_bytes(source)
            if not raw_bytes:
                return None

            converted = await asyncio.to_thread(_convert_image_bytes_to_thumbnail_sync, raw_bytes)
            if not converted:
                return None
            thumb_bytes, ext = converted
            target = self.images_dir / f"{key}{ext}"
            tmp = self.images_dir / f".{key}.{os.getpid()}.tmp"
            await asyncio.to_thread(tmp.write_bytes, thumb_bytes)
            await asyncio.to_thread(os.replace, tmp, target)

            self._write_counter_for_prune += 1
            if self._write_counter_for_prune % 25 == 0:
                await asyncio.to_thread(self._prune_excess_thumbnails_sync)
            return target
        except Exception as e:
            self.logger.debug(f"缓存表情包缩略图跳过({key}): {e}")
            return None

    async def _read_source_bytes(self, source: str) -> Optional[bytes]:
        src = str(source or "").strip()
        if not src:
            return None
        if src.startswith("base64://"):
            b64 = src.removeprefix("base64://")
            return base64.b64decode(b64)
        if src.startswith("data:image/") and ";base64," in src:
            b64 = src.split(";base64,", 1)[1]
            return base64.b64decode(b64)
        if src.startswith("file:///"):
            local_path = Path(src[8:])
            if local_path.is_file() and local_path.stat().st_size <= MAX_STICKER_SOURCE_BYTES:
                return await asyncio.to_thread(local_path.read_bytes)
            return None
        if not src.startswith(("http://", "https://")):
            local_path = Path(src)
            if local_path.is_file() and local_path.stat().st_size <= MAX_STICKER_SOURCE_BYTES:
                return await asyncio.to_thread(local_path.read_bytes)
            return None

        if not AIOHTTP_AVAILABLE or aiohttp is None:
            return None

        async with self._DOWNLOAD_SEMAPHORE:
            timeout = aiohttp.ClientTimeout(total=6)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(src) as resp:
                    if resp.status != 200:
                        return None
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit() and int(cl) > MAX_STICKER_SOURCE_BYTES:
                        return None
                    chunks = []
                    total = 0
                    async for chunk in resp.content.iter_chunked(65536):
                        total += len(chunk)
                        if total > MAX_STICKER_SOURCE_BYTES:
                            return None
                        chunks.append(chunk)
                    return b"".join(chunks)

    def _prune_excess_thumbnails_sync(self) -> None:
        try:
            files = [p for p in self.images_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
            if len(files) <= MAX_CACHED_STICKER_FILES:
                return
            files.sort(key=lambda p: p.stat().st_mtime)
            for stale in files[: len(files) - MAX_CACHED_STICKER_FILES]:
                try:
                    stale.unlink(missing_ok=True)
                except OSError:
                    pass
        except OSError:
            pass

    @staticmethod
    def _encode_file_as_data_uri_sync(path: Path) -> str:
        ext = path.suffix.lower()
        mime = {
            ".webp": "image/webp",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
        }.get(ext, "image/png")
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"

    async def get_top_stickers(
        self,
        group_id: str,
        target_dates: Optional[List[str]] = None,
        limit: int = 6,
    ) -> List[Dict[str, Any]]:
        """获取指定群组在目标日期（默认今日，不足时用近期补足）使用次数最多的表情包列表。

        返回每项格式：``{"key": str, "data_uri": str, "count": int, "is_meme": bool, "in_target": bool}``。
        """
        group_id = normalize_group_id(group_id)
        if not group_id or limit <= 0:
            return []

        target_set = set(target_dates) if target_dates else {str(date.today())}

        lock = self._get_lock(group_id)
        async with lock:
            dates_map = await self._load_group_dates_map(group_id)
            target_totals: Dict[str, List[int]] = {}  # key -> [count, is_meme]
            recent_totals: Dict[str, List[int]] = {}

            for d_str, bucket in dates_map.items():
                for skey, info in bucket.items():
                    cnt = int(info.get("c", 0) or 0)
                    meme = 1 if info.get("m") else 0
                    if cnt <= 0:
                        continue
                    rec = recent_totals.setdefault(skey, [0, 0])
                    rec[0] += cnt
                    rec[1] = max(rec[1], meme)
                    if d_str in target_set:
                        tgt = target_totals.setdefault(skey, [0, 0])
                        tgt[0] += cnt
                        tgt[1] = max(tgt[1], meme)

        # 排序规则：优先目标日期内的高频表情包（同频次优先收藏/动画表情 subType=1），若不足 limit 个则从近期高频补齐
        ordered_candidates: List[tuple[str, int, bool, bool]] = []
        target_sorted = sorted(
            target_totals.items(),
            key=lambda kv: (kv[1][0], kv[1][1], kv[0]),
            reverse=True,
        )
        picked_keys: Set[str] = set()
        for skey, (cnt, meme) in target_sorted:
            ordered_candidates.append((skey, cnt, bool(meme), True))
            picked_keys.add(skey)

        if len(ordered_candidates) < limit:
            recent_sorted = sorted(
                recent_totals.items(),
                key=lambda kv: (kv[1][0], kv[1][1], kv[0]),
                reverse=True,
            )
            for skey, (cnt, meme) in recent_sorted:
                if skey in picked_keys:
                    continue
                ordered_candidates.append((skey, cnt, bool(meme), False))
                picked_keys.add(skey)

        results: List[Dict[str, Any]] = []
        for skey, cnt, is_meme, in_target in ordered_candidates:
            if len(results) >= limit:
                break
            thumb_path = await asyncio.to_thread(self._find_cached_thumbnail_sync, skey)
            if thumb_path is None:
                continue
            try:
                data_uri = await asyncio.to_thread(self._encode_file_as_data_uri_sync, thumb_path)
            except OSError:
                continue
            results.append(
                {
                    "key": skey,
                    "data_uri": data_uri,
                    "count": cnt,
                    "is_meme": is_meme,
                    "in_target": in_target,
                }
            )
        return results

    async def clear_group_stickers(self, group_id: str) -> bool:
        group_id = normalize_group_id(group_id)
        if not group_id:
            return False
        lock = self._get_lock(group_id)
        async with lock:
            self._dirty_cache.pop(group_id, None)
            self._cache.pop(group_id, None)
            fp = self._get_counts_file_path(group_id)
            try:
                if await aiofiles.os.path.exists(fp):
                    await aiofiles.os.remove(fp)
                return True
            except OSError:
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
        await self._ensure_dirs()
        batch = dict(self._dirty_cache)
        self._dirty_cache.clear()
        self._dirty_count = 0

        for group_id, dates_map in batch.items():
            try:
                fp = self._get_counts_file_path(group_id)
                payload = {
                    "group_id": group_id,
                    "last_updated": datetime.now().isoformat(),
                    "dates": dates_map,
                }
                content = await asyncio.to_thread(
                    json.dumps,
                    payload,
                    ensure_ascii=False,
                    indent=None,
                    separators=(",", ":"),
                )
                await _atomic_write_text(fp, content)
            except Exception as e:
                self.logger.warning(f"保存群组 {group_id} 表情包统计失败: {e}")
                if group_id not in self._dirty_cache:
                    self._dirty_cache[group_id] = dates_map

    async def flush_all(self):
        self._stop_event.set()
        if self._batch_write_task and not self._batch_write_task.done():
            self._batch_write_task.cancel()
            try:
                await asyncio.wait_for(self._batch_write_task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        if self._download_tasks:
            await asyncio.gather(*list(self._download_tasks), return_exceptions=True)
        await self._flush_dirty_cache()
