"""
数据管理模块

提供群组数据的存储、读取、更新和管理功能。
支持异步操作和缓存机制。
"""

import json
import re
import time
from pathlib import Path
from typing import List, Optional, Dict, Any
import aiofiles
import asyncio
from datetime import datetime, timedelta
from cachetools import TTLCache
from astrbot.api import logger as astrbot_logger
from collections import defaultdict

from .models import UserData, PluginConfig, MessageDate
from .data_stores import GroupDataStore, ConfigManager, PluginCache
from .message_content_store import MessageContentStore
from .sticker_stats_store import StickerStatsStore
from .qq_title_helper import QQTitleBackupStore
from .exception_handlers import safe_data_operation, safe_file_operation, safe_cache_operation, safe_config_operation, safe_calculation
from .group_id_utils import is_valid_group_id, is_valid_user_id, normalize_group_id, normalize_user_id

# 从集中管理的常量模块导入缓存配置
from .constants import (
    DATA_CACHE_MAXSIZE,
    DATA_CACHE_TTL,
    CONFIG_CACHE_MAXSIZE,
    CONFIG_CACHE_TTL
)


class DataManager:
    """数据管理器（重构版本）
    
    协调各个专门的组件，提供统一的数据管理接口。
    将原来的单一职责拆分为多个专门的组件：
    - GroupDataStore: 群组数据存储
    - ConfigManager: 配置管理
    - PluginCache: 缓存管理
    
    Example:
        >>> dm = DataManager("/path/to/data")
        >>> await dm.initialize()
        >>> users = await dm.get_group_data("123456789")
    """
    
    def __init__(self, data_dir: Optional[str] = None):
        """初始化数据管理器

        Args:
            data_dir (str): 数据目录路径，由StarTools.get_data_dir()确定
        """
        if data_dir is None:
            raise ValueError("data_dir不能为None。请在插件初始化时提供正确的数据目录路径")
        else:
            self.data_dir = Path(data_dir)
        
        # 初始化各个组件
        self.groups_dir = self.data_dir / "groups"
        self.message_contents_dir = self.data_dir / "message_contents"
        self.stickers_dir = self.data_dir / "stickers"
        self.config_file = self.data_dir / "config.json"
        self.cache_dir = self.data_dir / "cache" / "rank_images"
        
        self.logger = astrbot_logger
        
        # 初始化各个专门的组件
        self.group_store = GroupDataStore(self.groups_dir, self.logger)
        self.message_content_store = MessageContentStore(self.message_contents_dir, self.logger)
        self.sticker_stats_store = StickerStatsStore(self.stickers_dir, self.logger)
        self.qq_title_backup_store = QQTitleBackupStore(self.data_dir / "qq_title_backups.json")
        self.config_manager = ConfigManager(self.config_file, self.logger)
        self.cache_manager = PluginCache(
            data_cache_maxsize=DATA_CACHE_MAXSIZE,
            data_cache_ttl=DATA_CACHE_TTL,
            config_cache_maxsize=CONFIG_CACHE_MAXSIZE,
            config_cache_ttl=CONFIG_CACHE_TTL,
            logger=self.logger
        )
        
        # 群组级别的锁机制，防止同一群组的数据操作并发冲突
        # 使用 TTLCache 自动清理长时间不用的锁，防止内存泄漏
        self._group_locks: Dict[str, asyncio.Lock] = {}
        self._group_lock_ttl = 3600  # 1小时无访问自动清理
        self._group_lock_access: Dict[str, float] = {}
        
        # 确保目录存在
        self._ensure_directories()
        
        # 获取缓存实例的引用，方便使用
        self.data_cache = self.cache_manager.get_data_cache()
        self.config_cache = self.cache_manager.get_config_cache()
        
        # 添加对plugin_config的引用，用于日志控制
        self.plugin_config = None
    
    def set_plugin_config(self, plugin_config):
        """设置插件配置对象，用于日志控制
        
        Args:
            plugin_config: PluginConfig实例
        """
        self.plugin_config = plugin_config
    
    def _ensure_directories(self):
        """确保所有必要的目录存在"""
        directories = [self.data_dir, self.groups_dir, self.cache_dir]
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
    
    def _get_group_lock(self, group_id: str) -> asyncio.Lock:
        """获取群组级别的锁，自动清理长时间不用的锁
        
        使用访问时间记录，超过 _group_lock_ttl（小时）未访问的锁会被清理。
        
        Args:
            group_id: 群组ID
            
        Returns:
            asyncio.Lock: 群组锁
        """
        now = time.time()
        
        # 定期清理过期锁（每 50 次访问或在锁数量达到阈值时清理）
        # 修复：使用 >= 100 确保在 100、101、102... 时都会触发清理，避免累积
        if len(self._group_locks) >= 100 and (len(self._group_lock_access) % 50 == 0 or len(self._group_locks) > 1000):
            expired = [
                gid for gid, last_access in list(self._group_lock_access.items()) 
                if now - last_access > self._group_lock_ttl
            ]
            for gid in expired:
                self._group_locks.pop(gid, None)
                self._group_lock_access.pop(gid, None)
            if expired:
                self.logger.debug(f"清理过期群组锁: {len(expired)}个")
        
        # 获取或创建锁
        if group_id not in self._group_locks:
            self._group_locks[group_id] = asyncio.Lock()
            
        self._group_lock_access[group_id] = now
        return self._group_locks[group_id]
    
    async def initialize(self):
        """初始化数据管理器
        
        异步初始化数据管理器，创建默认配置文件（如果不存在）。
        
        Returns:
            None: 无返回值，初始化结果通过日志输出
            
        Raises:
            OSError: 当目录创建失败时抛出
            IOError: 当配置文件读写失败时抛出
            
        Example:
            >>> dm = DataManager()
            >>> await dm.initialize()
            # 将创建默认配置文件
        """
        self.logger.info("数据管理器初始化中...")
        
        # 创建默认配置
        if not await asyncio.to_thread(self.config_file.exists):
            await self._create_default_config()
        
        self.logger.info("数据管理器初始化完成")
    
    async def _create_default_config(self):
        """创建默认基本配置
        
        创建插件的默认配置文件，包含所有基本配置项和默认值。
        注意：此方法不包含定时配置相关的默认值。
        
        默认配置包含：
        - is_admin_restricted: 0 (不限制管理员操作)
        - rand: 20 (排行榜显示20人)
        - if_send_pic: 1 (启用图片模式)
        
        Returns:
            None: 无返回值，配置文件创建结果通过日志输出
            
        Raises:
            IOError: 当文件写入失败时抛出
            
        Example:
            >>> await self._create_default_config()
            # 将在data目录下创建config.json文件
        """
        default_config = PluginConfig()
        await self.save_config(default_config)
        self.logger.info("已创建默认配置文件")
    
    @staticmethod
    def _is_valid_group_id(group_id: str) -> bool:
        """验证群组ID是否为有效的数字格式（支持负数，如Telegram的群组ID）
        
        Args:
            group_id (str): 群组ID字符串
            
        Returns:
            bool: 是否为有效的数字格式
        """
        return is_valid_group_id(group_id)

    def _validate_json_content(self, content: str) -> bool:
        """验证JSON内容格式
        
        Args:
            content (str): JSON内容字符串
            
        Returns:
            bool: 格式是否有效
        """
        try:
            json.loads(content)
            return True
        except json.JSONDecodeError:
            return False
    
    async def _repair_corrupted_json(self, file_path: Path, content: str) -> List[Dict]:
        """尝试修复损坏的JSON数据
        
        稳健的修复策略：
        1. 尝试简单修复（清理多余逗号）
        2. 如果失败，备份损坏的文件并创建新的空数据文件
        
        Args:
            file_path (Path): 文件路径，用于备份
            content (str): 损坏的JSON内容
            
        Returns:
            List[Dict]: 修复后的数据（空列表表示创建了新文件）
        """
        try:
            # 首先尝试直接解析
            return await asyncio.to_thread(json.loads, content)
        except json.JSONDecodeError:
            pass
        
        try:
            # 尝试简单修复：清理多余的逗号
            cleaned_content = re.sub(r',(\s*[}\]])', r'\1', content)
            return await asyncio.to_thread(json.loads, cleaned_content)
        except (json.JSONDecodeError, UnicodeDecodeError):
            # 简单修复失败，采用稳健策略：备份并重建
            self.logger.warning(f"JSON文件 {file_path} 损坏，创建备份并重建")
            
            try:
                # 创建备份文件
                backup_path = file_path.with_suffix('.backup')
                async with aiofiles.open(backup_path, 'w', encoding='utf-8') as f:
                    await f.write(content)
                
                # 创建新的空数据文件
                async with aiofiles.open(file_path, 'w', encoding='utf-8') as f:
                    await f.write('[]')
                
                self.logger.info(f"已备份损坏文件到 {backup_path}，并创建新的空数据文件")
                return []
                
            except (IOError, OSError, json.JSONDecodeError) as e:
                self.logger.error(f"备份和重建文件失败: {e}")
                return []
    
    async def _save_json_safely(self, file_path: Path, data: List[Dict]) -> bool:
        """安全地保存JSON数据
        
        使用临时文件确保原子性写入。
        
        Args:
            file_path (Path): 目标文件路径
            data (List[Dict]): 要保存的数据
            
        Returns:
            bool: 保存是否成功
        """
        try:
            # 创建临时文件
            temp_file = file_path.with_suffix('.tmp')
            
            # 写入临时文件
            async with aiofiles.open(temp_file, 'w', encoding='utf-8') as f:
                json_content = await asyncio.to_thread(json.dumps, data, ensure_ascii=False, indent=2)
                await f.write(json_content)
            
            # 原子性移动到目标文件
            await asyncio.to_thread(temp_file.replace, file_path)
            return True
            
        except (IOError, OSError) as e:
            self.logger.error(f"安全保存文件失败: {e}")
            # 清理临时文件
            temp_file = file_path.with_suffix('.tmp')
            if await asyncio.to_thread(temp_file.exists):
                await asyncio.to_thread(temp_file.unlink)
            return False
    
    # ========== 群组数据管理 ==========
    
    @safe_data_operation(default_return=[])
    async def get_group_data(self, group_id: str) -> List[UserData]:
        """获取群组数据
        
        从缓存或文件读取指定群组的用户数据。
        优先检查延迟写入缓存（_dirty_cache），确保获取到最新的内存数据。
        
        Args:
            group_id (str): 群组ID，必须是有效的数字字符串（支持负数，如Telegram群组ID）
            
        Returns:
            List[UserData]: 用户数据列表，如果读取失败则返回空列表
            
        Raises:
            ValueError: 当group_id格式不正确时
        """
        group_id = normalize_group_id(group_id)
        if not self._is_valid_group_id(group_id):
            raise ValueError(f"群组ID必须是数字字符串，当前值: {group_id}")
        
        cache_key = f"group_data_{group_id}"
        
        # 优先检查延迟写入缓存（_dirty_cache），确保获取到最新的内存数据
        # 防止 data_cache TTL 过期后从文件重新加载到旧数据
        if group_id in self.group_store._dirty_cache:
            dirty_users, _ = self.group_store._dirty_cache[group_id]
            # 更新 data_cache 并返回
            self.data_cache[cache_key] = dirty_users
            return dirty_users
        
        # 检查 data_cache
        if cache_key in self.data_cache:
            return self.data_cache[cache_key]
        
        # 使用GroupDataStore加载数据
        users = await self.group_store.load_group_data(group_id)
        
        # 缓存结果
        self.data_cache[cache_key] = users
        return users
    
    @safe_data_operation(default_return=None)
    async def save_group_data(self, group_id: str, users: List[UserData], group_name: str = None):
        """保存群组数据
        
        异步保存指定群组的用户数据到JSON文件，并清除相关缓存。
        
        Args:
            group_id (str): 群组ID，必须是有效的数字字符串（支持负数，如Telegram群组ID）
            users (List[UserData]): 用户数据列表，将被序列化为JSON格式保存
            
        Returns:
            None: 无返回值，保存结果通过日志输出
            
        Raises:
            ValueError: 当group_id格式不正确时
        """
        group_id = normalize_group_id(group_id)
        if not self._is_valid_group_id(group_id):
            raise ValueError(f"群组ID必须是数字字符串，当前值: {group_id}")
        
        # 使用GroupDataStore保存数据
        success = await self.group_store.save_group_data(group_id, users, group_name=group_name)
        
        if success:
            # 更新缓存为最新数据（不清除缓存，因为延迟写入时磁盘数据可能不是最新的）
            cache_key = f"group_data_{group_id}"
            self.data_cache[cache_key] = users
            
            # 只在开启详细日志时记录群组数据保存信息
            if self.plugin_config and getattr(self.plugin_config, 'detailed_logging_enabled', True):
                self.logger.info(f"群组 {group_id} 数据已安全保存，共 {len(users)} 个用户")
        else:
            self.logger.error(f"群组 {group_id} 数据保存失败")
    
    @safe_data_operation(default_return=(False, 0))
    async def update_user_message(
        self, group_id: str, user_id: str, nickname: str,
        group_name: str = None, avatar_url: str = None, is_sticker: bool = False,
        *, fallback_avatar_url: Optional[str] = None,
    ) -> tuple:
        """更新用户消息统计
        
        异步更新指定用户在群组中的消息统计，包括新增用户和更新现有用户。
        使用基于群组ID的锁机制防止并发安全问题。
        
        Args:
            group_id (str): 群组ID（支持负数，如Telegram群组ID）
            user_id (str): 用户ID（支持负数，如Telegram用户ID）
            nickname (str): 用户昵称
            
        Returns:
            tuple: (bool, int) - (更新是否成功, 更新后的总发言数)
            
        Raises:
            ValueError: 当参数格式不正确时
        """
        group_id = normalize_group_id(group_id)
        if not self._is_valid_group_id(group_id):
            raise ValueError(f"群组ID必须是数字字符串，当前值: {group_id}")
        
        user_id = normalize_user_id(user_id)
        if not is_valid_user_id(user_id):
            raise ValueError(f"用户ID必须是数字字符串，当前值: {user_id}")
        
        # 获取群组级别的锁，确保同一群组的数据操作串行化
        group_lock = self._get_group_lock(group_id)
        
        async with group_lock:
            # 获取现有数据
            users = await self.get_group_data(group_id)
            current_timestamp = int(datetime.now().timestamp())
            
            # 优化性能：将用户列表转换为字典，以 user_id 为键
            users_dict = {user.user_id: user for user in users}
            
            # 查找用户（O(1) 操作）
            if user_id in users_dict:
                # 更新现有用户 - 使用add_message方法正确记录历史，同时更新昵称
                user = users_dict[user_id]
                if nickname and (nickname not in {user_id, f"用户{user_id}"} or not user.nickname):
                    user.nickname = nickname  # 重要：更新昵称以反映最新变化，避免通知事件占位符覆盖真实昵称
                user.avatar_url = avatar_url or user.avatar_url or fallback_avatar_url
                today = datetime.now().date()
                message_date = MessageDate.from_date(today)
                user.add_message(message_date, is_sticker=is_sticker)
                user.last_message_time = current_timestamp
                if user.first_message_time is None:
                    user.first_message_time = current_timestamp
            else:
                # 如果用户不存在，创建新用户
                # 为新用户创建消息记录
                today = datetime.now().date()
                message_date = MessageDate.from_date(today)
                
                new_user = UserData(
                    user_id=user_id,
                    nickname=nickname,
                    message_count=0,  # 先设为0，add_message会增加到1
                    first_message_time=current_timestamp,
                    last_message_time=current_timestamp,
                    avatar_url=avatar_url or fallback_avatar_url,
                )
                # 添加第一条消息记录（这会将message_count增加到1）
                new_user.add_message(message_date, is_sticker=is_sticker)
                users_dict[user_id] = new_user
            
            # 将字典转换回列表
            updated_users = list(users_dict.values())
            
            # 保存更新后的数据
            await self.save_group_data(group_id, updated_users, group_name=group_name)
            
            # 返回更新后的总发言数
            updated_user = users_dict.get(user_id)
            message_count = updated_user.message_count if updated_user else 0
            return True, message_count
    
    @safe_data_operation(default_return=False)
    async def clear_group_data(self, group_id: str) -> bool:
        """清空群组数据
        
        删除指定群组的所有数据。
        
        Args:
            group_id (str): 群组ID
            
        Returns:
            bool: 操作是否成功
        """
        group_id = normalize_group_id(group_id)
        self.group_store._dirty_cache.pop(group_id, None)
        file_path = self.group_store._get_group_file_path(group_id)
        
        if await aiofiles.os.path.exists(file_path):
            await aiofiles.os.remove(file_path)
        await self.message_content_store.clear_group_messages(group_id)
        await self.sticker_stats_store.clear_group_stickers(group_id)
        
        # 清除缓存
        cache_key = f"group_data_{group_id}"
        if cache_key in self.data_cache:
            del self.data_cache[cache_key]
        
        self.logger.info(f"群组 {group_id} 数据已清空")
        return True
    
    @safe_data_operation(default_return=None)
    async def get_user_in_group(self, group_id: str, user_id: str) -> Optional[UserData]:
        """获取群组中的用户信息
        
        获取指定用户在群组中的详细信息。
        
        Args:
            group_id (str): 群组ID
            user_id (str): 用户ID
            
        Returns:
            Optional[UserData]: 用户信息，如果用户不存在则返回None
        """
        users = await self.get_group_data(group_id)
        for user in users:
            if user.user_id == user_id:
                return user
        return None
    
    @safe_data_operation(default_return=[])
    async def get_all_groups(self) -> List[str]:
        """获取所有群组ID列表
        
        扫描数据目录，返回所有已记录群组的ID列表。
        
        Returns:
            List[str]: 群组ID列表
        """
        group_files = list(self.groups_dir.glob("*.json"))
        group_ids = []
        for file in group_files:
            if not file.is_file():
                continue
            group_id = file.stem
            try:
                async with aiofiles.open(file, 'r', encoding='utf-8') as f:
                    data = json.loads(await f.read())
                if isinstance(data, dict) and data.get('group_id'):
                    group_id = normalize_group_id(data.get('group_id')) or group_id
            except (OSError, IOError, UnicodeDecodeError, json.JSONDecodeError):
                pass
            group_ids.append(group_id)
        return group_ids
    
    # ========== 配置管理 ==========
    
    @safe_config_operation(default_return=PluginConfig())
    async def get_config(self) -> PluginConfig:
        """获取插件基本配置
        
        从配置文件读取插件基本配置（显示设置和权限控制），支持缓存机制。
        注意：此方法不处理定时配置相关功能。
        
        Returns:
            PluginConfig: 插件配置对象，包含基本配置字段：
                - is_admin_restricted: 管理员限制设置
                - rand: 排行榜显示人数
                - if_send_pic: 图片模式设置
            
        Raises:
            IOError: 当配置文件读取失败时抛出
            json.JSONDecodeError: 当配置文件格式错误时抛出
        """
        cache_key = "plugin_config"
        
        # 检查缓存
        if cache_key in self.config_cache:
            return self.config_cache[cache_key]
        
        config = await self.config_manager.load_config()

        # 缓存配置
        self.config_cache[cache_key] = config
        return config
    
    @safe_config_operation(default_return=None)
    async def save_config(self, config: PluginConfig):
        """保存插件基本配置
        
        将插件基本配置保存到配置文件，并清除配置缓存。
        注意：此方法不处理定时配置相关功能。
        
        Args:
            config (PluginConfig): 要保存的配置对象，包含基本配置字段
            
        Raises:
            IOError: 当配置文件写入失败时抛出
        """
        # 使用ConfigManager保存配置
        success = await self.config_manager.save_config(config)
        
        if success:
            # 清除配置缓存
            cache_key = "plugin_config"
            if cache_key in self.config_cache:
                del self.config_cache[cache_key]
            
            self.logger.info("插件配置已保存")
        else:
            raise IOError("保存配置文件失败")
    
    async def update_config(self, updates: Dict[str, Any]) -> bool:
        """更新插件基本配置
        
        更新插件基本配置的指定字段（is_admin_restricted, rand, if_send_pic）。
        注意：此方法不处理定时配置相关字段的更新。
        
        Args:
            updates (Dict[str, Any]): 配置更新字典，只支持基本配置字段：
                - is_admin_restricted: 管理员限制设置
                - rand: 排行榜显示人数  
                - if_send_pic: 图片模式设置
            
        Returns:
            bool: 更新是否成功
        """
        try:
            config = await self.get_config()
            
            # 更新配置字段
            for key, value in updates.items():
                if hasattr(config, key):
                    setattr(config, key, value)
                else:
                    self.logger.warning(f"未知的配置项: {key}")
            
            # 保存更新后的配置
            await self.save_config(config)
            return True
            
        except (IOError, OSError) as e:
            self.logger.error(f"更新配置时文件操作失败: {e}")
            return False
        except (KeyError, TypeError, ValueError) as e:
            self.logger.error(f"配置数据格式错误: {e}")
            return False
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"更新配置时发生未知错误: {e}")
            return False
    
    # ========== 缓存管理 ==========
    
    @safe_cache_operation(default_return=None)
    async def get_cached_image(self, cache_key: str) -> Optional[str]:
        """获取缓存图片
        
        根据缓存键获取已缓存的图片路径。
        
        Args:
            cache_key (str): 缓存键
            
        Returns:
            Optional[str]: 图片路径，如果缓存不存在则返回None
        """
        try:
            image_cache_key = f"image_{cache_key}"
            if image_cache_key in self.data_cache:
                return self.data_cache[image_cache_key]
            return None
        except (KeyError, TypeError) as e:
            self.logger.error(f"缓存键格式错误: {e}")
            return None
        except (RuntimeError, MemoryError) as e:
            # 捕获运行时错误和内存错误
            self.logger.error(f"获取缓存图片时发生未知错误: {e}")
            return None
    
    @safe_cache_operation(default_return=False)
    async def cache_image(self, cache_key: str, image_path: str) -> bool:
        """缓存图片
        
        将生成的图片路径缓存起来。
        
        Args:
            cache_key (str): 缓存键
            image_path (str): 图片路径
            
        Returns:
            bool: 缓存是否成功
        """
        try:
            image_cache_key = f"image_{cache_key}"
            self.data_cache[image_cache_key] = image_path
            return True
        except (KeyError, TypeError) as e:
            self.logger.error(f"缓存键格式错误: {e}")
            return False
        except (RuntimeError, MemoryError) as e:
            # 捕获运行时错误和内存错误
            self.logger.error(f"缓存图片时发生未知错误: {e}")
            return False
    
    async def clear_cache(self, cache_type: str = "all"):
        """清空缓存
        
        清空指定类型的缓存。
        
        Args:
            cache_type (str): 缓存类型，'data', 'config', 'image', 或 'all'
        """
        try:
            if cache_type in ["all", "data"]:
                self.data_cache.clear()
                self.logger.info("数据缓存已清空")
            
            if cache_type in ["all", "config"]:
                self.config_cache.clear()
                self.logger.info("配置缓存已清空")
                
            if cache_type in ["all", "image"]:
                # 清除图片缓存
                image_keys = [key for key in self.data_cache.keys() if key.startswith("image_")]
                for key in image_keys:
                    del self.data_cache[key]
                self.logger.info("图片缓存已清空")
                
        except (KeyError, TypeError) as e:
            self.logger.error(f"缓存操作参数错误: {e}")
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"清空缓存时发生未知错误: {e}")
    
    def _generate_cache_key(self, prefix: str, *args) -> str:
        """生成缓存键
        
        根据前缀和参数生成唯一的缓存键。
        
        Args:
            prefix (str): 前缀
            *args: 参数
            
        Returns:
            str: 生成的缓存键
        """
        return f"{prefix}_{'_'.join(str(arg) for arg in args)}"
    
    async def get_cache_stats(self) -> Dict[str, Any]:
        """获取缓存统计
        
        返回缓存的使用统计信息。
        
        Returns:
            Dict[str, Any]: 缓存统计信息
        """
        try:
            return {
                "data_cache_size": len(self.data_cache),
                "data_cache_maxsize": self.data_cache.maxsize,
                "config_cache_size": len(self.config_cache),
                "config_cache_maxsize": self.config_cache.maxsize,
                "total_cache_size": len(self.data_cache) + len(self.config_cache)
            }
        except (KeyError, TypeError, AttributeError) as e:
            self.logger.error(f"缓存统计信息获取错误: {e}")
            return {}
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"获取缓存统计时发生未知错误: {e}")
            return {}
    
    # ========== 统计功能 ==========
    
    @safe_calculation(default_return={
                "total_users": 0,
                "total_messages": 0,
                "active_users": 0,
                "average_messages": 0,
                "top_user": None
            })
    async def get_group_statistics(self, group_id: str) -> Dict[str, Any]:
        """获取群组统计信息
        
        获取指定群组的详细统计信息。
        
        Args:
            group_id (str): 群组ID
            
        Returns:
            Dict[str, Any]: 群组统计信息
        """
        try:
            users = await self.get_group_data(group_id)
            
            if not users:
                return {
                    "total_users": 0,
                    "total_messages": 0,
                    "active_users": 0,
                    "average_messages": 0,
                    "top_user": None
                }
            
            total_messages = sum(user.message_count for user in users)
            active_users = len([user for user in users if user.message_count > 0])
            top_user = max(users, key=lambda x: x.message_count) if users else None
            
            return {
                "total_users": len(users),
                "total_messages": total_messages,
                "active_users": active_users,
                "average_messages": total_messages / len(users) if users else 0,
                "top_user": {
                    "user_id": top_user.user_id,
                    "nickname": top_user.nickname,
                    "message_count": top_user.message_count
                } if top_user else None
            }
        except (IOError, OSError) as e:
            self.logger.error(f"获取群组 {group_id} 统计信息时文件操作失败: {e}")
            return {
                "total_users": 0,
                "total_messages": 0,
                "active_users": 0,
                "average_messages": 0,
                "top_user": None
            }
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.logger.error(f"群组 {group_id} 统计数据格式错误: {e}")
            return {
                "total_users": 0,
                "total_messages": 0,
                "active_users": 0,
                "average_messages": 0,
                "top_user": None
            }
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"获取群组 {group_id} 统计信息时发生未知错误: {e}")
            return {
                "total_users": 0,
                "total_messages": 0,
                "active_users": 0,
                "average_messages": 0,
                "top_user": None
            }
    
    @safe_calculation(default_return=[])
    async def get_top_users(self, group_id: str, limit: int = 10) -> List[UserData]:
        """获取排行榜用户
        
        获取群组中消息数最多的用户列表。
        
        Args:
            group_id (str): 群组ID
            limit (int): 返回用户数量限制
            
        Returns:
            List[UserData]: 排序后的用户列表
        """
        try:
            users = await self.get_group_data(group_id)
            # 过滤掉0次发言的用户，然后按消息数降序排序
            active_users = [user for user in users if user.message_count > 0]
            sorted_users = sorted(active_users, key=lambda x: x.message_count, reverse=True)
            return sorted_users[:limit]
        except (IOError, OSError) as e:
            self.logger.error(f"获取群组 {group_id} 排行榜时文件操作失败: {e}")
            return []
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.logger.error(f"群组 {group_id} 用户数据格式错误: {e}")
            return []
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"获取群组 {group_id} 排行榜时发生未知错误: {e}")
            return []
    
    async def get_users_by_time_period(self, group_id: str, period: str) -> List[tuple]:
        """按时间段获取用户
        
        根据时间段获取活跃用户列表，返回用户对象和该时间段内消息数的元组列表。
        
        Args:
            group_id (str): 群组ID
            period (str): 时间段，'day', 'week', 'month'
            
        Returns:
            List[tuple]: 包含用户对象和消息数的元组列表，格式为[(UserData, count)]，按消息数降序排序
            
        Raises:
            ValueError: 当period参数无效时抛出
        """
        try:
            users = await self.get_group_data(group_id)
            
            if not users:
                return []
            
            # 计算时间范围
            current_date = datetime.now().date()
            
            if period == 'day':
                # 今日用户
                start_date = current_date
                end_date = current_date
            elif period == 'week':
                # 本周用户（从周一开始到当前日期）
                days_since_monday = current_date.weekday()
                start_date = current_date - timedelta(days=days_since_monday)
                end_date = current_date
            elif period == 'month':
                # 本月用户（从月初到当前日期）
                start_date = current_date.replace(day=1)
                end_date = current_date
            else:
                raise ValueError(f"无效的时间段参数: {period}，支持的值为: 'day', 'week', 'month'")
            
            # 过滤在指定时间段内有发言的用户，返回用户和计数的元组列表
            user_count_pairs = []
            for user in users:
                message_count_in_period = user.get_message_count_in_period(start_date, end_date)
                if message_count_in_period > 0:
                    user_count_pairs.append((user, message_count_in_period))
            
            # 按时间段内的消息数降序排序
            user_count_pairs.sort(key=lambda x: x[1], reverse=True)
            
            return user_count_pairs
            
        except ValueError as e:
            # 参数错误，直接抛出
            self.logger.error(f"时间段参数错误: {e}")
            raise
        except (IOError, OSError) as e:
            self.logger.error(f"获取群组 {group_id} 时间段用户时文件操作失败: {e}")
            return []
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.logger.error(f"群组 {group_id} 用户数据格式错误: {e}")
            return []
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"获取群组 {group_id} 时间段用户时发生未知错误: {e}")
            return []
    
    # ========== 数据导入导出 ==========
    
    async def export_group_data(self, group_id: str) -> Optional[Dict[str, Any]]:
        """导出群组数据
        
        将群组数据导出为字典格式。
        
        Args:
            group_id (str): 群组ID
            
        Returns:
            Optional[Dict[str, Any]]: 导出的数据，失败时返回None
        """
        try:
            users = await self.get_group_data(group_id)
            return {
                "group_id": group_id,
                "export_time": time.time(),
                "users": [user.to_dict() for user in users],
                "statistics": await self.get_group_statistics(group_id)
            }
        except (IOError, OSError) as e:
            self.logger.error(f"导出群组 {group_id} 数据时文件操作失败: {e}")
            return None
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.logger.error(f"群组 {group_id} 数据格式错误: {e}")
            return None
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"导出群组 {group_id} 数据时发生未知错误: {e}")
            return None
    
    async def import_group_data(self, group_id: str, data: Dict[str, Any]) -> bool:
        """导入群组数据
        
        从字典格式导入群组数据。
        
        Args:
            group_id (str): 群组ID
            data (Dict[str, Any]): 要导入的数据
            
        Returns:
            bool: 导入是否成功
        """
        try:
            # 处理不同的数据格式
            if isinstance(data, list):
                # 如果数据是列表格式，直接使用
                users_data = data
            elif isinstance(data, dict):
                # 如果数据是字典格式，获取users字段
                users_data = data.get("users", [])
            else:
                # 如果数据格式不正确，抛出异常
                raise ValueError(f"不支持的数据格式: {type(data)}")
            
            users = []
            
            for user_data in users_data:
                try:
                    user = UserData.from_dict(user_data)
                    users.append(user)
                except (KeyError, TypeError, ValueError) as e:
                    self.logger.warning(f"跳过无效的用户数据: {e}")
                    continue
            
            await self.save_group_data(group_id, users)
            self.logger.info(f"群组 {group_id} 数据导入成功，共 {len(users)} 个用户")
            return True
            
        except (IOError, OSError) as e:
            self.logger.error(f"导入群组 {group_id} 数据时文件操作失败: {e}")
            return False
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.logger.error(f"导入数据格式错误: {e}")
            return False
        except (RuntimeError, SystemError) as e:
            # 捕获运行时错误和系统错误
            self.logger.error(f"导入群组 {group_id} 数据时发生未知错误: {e}")
            return False
    
    async def cleanup_old_data(self, days: int = 30):
        """清理旧数据
        
        清理指定天数之前的群组数据。
        
        Args:
            days (int): 保留天数，默认为30天
        """
        try:
            current_time = time.time()
            cutoff_time = current_time - (days * 24 * 60 * 60)
            
            cleaned_count = 0
            
            # 获取所有群组文件
            group_files = list(self.groups_dir.glob("*.json"))
            
            # 并发执行 stat 检查
            async def check_and_clean(file_path):
                try:
                    # 使用 asyncio.to_thread 将同步的 stat() 调用移到工作线程
                    file_stat = await asyncio.to_thread(file_path.stat)
                    if file_stat.st_mtime < cutoff_time:
                        group_id = file_path.stem
                        await self.clear_group_data(group_id)
                        self.logger.info(f"已清理群组 {group_id} 的旧数据")
                        return True
                    return False
                except Exception as e:
                    self.logger.error(f"清理群组 {file_path.stem} 数据失败: {e}")
                    return False
            
            # 并发执行所有文件的检查和清理
            results = await asyncio.gather(*[check_and_clean(f) for f in group_files])
            cleaned_count = sum(results)
            
            self.logger.info(f"数据清理完成，共清理 {cleaned_count} 个群组")
            
        except (IOError, OSError) as e:
            self.logger.error(f"数据清理时文件操作失败: {e}")
        except (ValueError, TypeError) as e:
            self.logger.error(f"数据清理时参数错误: {e}")
    
    async def append_user_message_content(
        self,
        group_id: str,
        user_id: str,
        text: str,
        max_messages: int = 30,
    ) -> bool:
        """缓存一条群成员近期发言纯文本（仅在开启消息内容缓存开关时调用）。"""
        return await self.message_content_store.append_message(
            group_id=group_id,
            user_id=user_id,
            text=text,
            max_messages=max_messages,
        )

    async def get_group_message_contents(
        self,
        group_id: str,
        max_per_user: int = 30,
        since_date=None,
    ) -> Dict[str, List[str]]:
        """读取群内各成员缓存的近期发言样本。"""
        return await self.message_content_store.get_group_user_messages(
            group_id=group_id,
            max_per_user=max_per_user,
            since_date=since_date,
        )

    async def record_group_stickers(
        self,
        group_id: str,
        sticker_items: List[Dict[str, Any]],
    ) -> int:
        """记录群聊表情包使用频次并在后台按需缓存缩略图。"""
        return await self.sticker_stats_store.record_stickers(
            group_id=group_id,
            items=sticker_items,
        )

    async def get_top_group_stickers(
        self,
        group_id: str,
        target_dates: Optional[List[str]] = None,
        limit: int = 6,
    ) -> List[Dict[str, Any]]:
        """获取群组当日（及近期补足）使用最多的表情包列表。"""
        return await self.sticker_stats_store.get_top_stickers(
            group_id=group_id,
            target_dates=target_dates,
            limit=limit,
        )

    async def flush_all(self):
        """立即将所有脏数据写入磁盘（插件关闭时调用）
        
        委托给 GroupDataStore、MessageContentStore 与 StickerStatsStore 执行实际的刷盘操作。
        """
        await self.group_store.flush_all()
        await self.message_content_store.flush_all()
        await self.sticker_stats_store.flush_all()
